"""Avaliação do sistema multiagente (Etapa 2): dataset, avaliadores, juiz e envio ao LangSmith.

Três granularidades sobre o mesmo run (rubrica 4.5): resposta final (o que o engenheiro lê:
categoria e status da causa, mais a fidelidade à evidência), passo (cada `Finding` no seu domínio e
o veredito do Testador) e trajetória (os especialistas despachados, em qualquer ordem, em ordem,
exatos e sem excesso). Mais as barreiras e as pausas humanas, que não têm causa. O gabarito fica
só em `reference_outputs`: o alvo recebe `inputs` (mensagem e cenário) e o juiz só vê a análise e
a evidência (research R4).

A avaliação da Etapa 1 (agente integrado) fica em `agent/evaluation.py`. Os avaliadores seguem o
formato do `langsmith.evaluate`: `(inputs, outputs, reference_outputs)` -> `{"key", "score",
"comment"}`.
"""

import csv
import json
import re
import uuid
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from langchain_core.prompts import ChatPromptTemplate
from langsmith import Client, evaluate
from pydantic import BaseModel, Field

from agent.evaluation import ROOT, dataset_examples
from agent.multiagent.contracts import FAILURE_MODES

MULTIAGENT_DATASET = "incident-agent-etapa2"
GRANULARITIES = ("answer", "step", "trajectory", "route")

# Modo de falha de cada cenário (o `FailureMode` que a causa do cenário corresponde).
SCENARIO_MODES: dict[str, str] = {
    "pool_esgotado": "pool_conexoes",
    "banco_lento_com_deploy": "banco_lento",
    "deploy_com_bug": "deploy_com_bug",
    "env_var_faltando": "configuracao",
    "certificado_expirado": "certificado",
    "vazamento_memoria": "vazamento_memoria",
    "gateway_fora": "dependencia_externa",
    "rate_limit": "rate_limit",
}
# Vereditos aceitos do Testador por cenário. O Testador não recebe os diffs do GitHub: o nexo causal
# lido num diff não é testável (FR-020), então `diff_contains` fica `untestable`. Hipótese que não
# é de código (`DOMAIN_AUTHORITY`) descarta as checagens de deploy e diff (`prune_plan`): fica a
# de log ou de métrica, que o cenário gravado responde. `unverifiable` pausa a investigação e o
# alvo confirma uma vez (causa provável).
EXPECTED_VERDICTS: dict[str, list[str]] = {
    # o log do HikariPool ("Connection is not available") responde; o deploy que reduziu o pool
    # de 20 para 10 só aparece no diff, então o nexo causal pode ficar sem teste
    "pool_esgotado": ["approved", "unverifiable"],
    # lock wait da reindexação nos logs e a operação em andamento nas estatísticas do banco
    "banco_lento_com_deploy": ["approved"],
    # o NullPointerException está nos logs, mas a falta da checagem de cupom nulo só existe no
    # diff, que o Testador não lê: o nexo causal fica sem teste
    "deploy_com_bug": ["unverifiable"],
    # o KeyError no log responde, mas o plano pode também checar o diff da v1.6.0 (sem teste):
    # os dois desfechos são válidos
    "env_var_faltando": ["approved", "unverifiable"],
    # o log do auth-api traz "certificate has expired"; não há commit, então só o log responde
    "certificado_expirado": ["approved"],
    # logs de GC alto e OOMKilled respondem; o cache sem limite do deploy só aparece no diff
    "vazamento_memoria": ["approved", "unverifiable"],
    # logs de lentidão, timeout e 502 do PagaFácil; nenhum deploy envolvido
    "gateway_fora": ["approved"],
    # log com 429 e o X-RateLimit-Limit: 100/min do PagaFácil
    "rate_limit": ["approved"],
}
# Status da causa que o engenheiro lê para cada veredito: aprovado afirma; não verificável, depois
# da confirmação do engenheiro, é causa provável.
STATUS_FOR_VERDICT = {"approved": "asserted", "unverifiable": "probable"}
# Pausas que o alvo responde sozinho com `confirm` (só existe quando o Testador não verificou).
AUTO_CONFIRM_REASONS = frozenset({"unverifiable"})
CONFIRM_ANSWER = {"option": "confirm", "text": None, "who": "avaliacao"}
# Especialistas esperados por cenário, na ordem canônica (observability, data, code), pela causa
# real e pela autoridade de domínio (`DOMAIN_AUTHORITY`), não pelas ferramentas da Etapa 1.
EXPECTED_SPECIALISTS: dict[str, list[str]] = {
    # o log mostra o timeout, o Dados (dono de pool_conexoes) confirma o pool e o Código acha o
    # deploy v3.2.0 que reduziu `pool_max`
    "pool_esgotado": ["observability", "data", "code"],
    # banco_lento é de `data` e o deploy v3.2.1 é distrator: o Código precisa descartá-lo
    "banco_lento_com_deploy": ["observability", "data", "code"],
    # deploy_com_bug é de `code`; o log da Observabilidade traz o NullPointerException
    "deploy_com_bug": ["observability", "code"],
    # configuracao é de `code` (diff da v1.6.0); o log mostra o KeyError e os reinícios
    "env_var_faltando": ["observability", "code"],
    # certificado é de `observability` e não há commit nem tag: o log basta
    "certificado_expirado": ["observability"],
    # GC alto e OOMKilled vêm da Observabilidade; o Código mostra o cache sem limite na v1.8.0
    "vazamento_memoria": ["observability", "code"],
    # dependencia_externa é de `observability` e não há commit nem tag: logs e métricas bastam
    "gateway_fora": ["observability"],
    # rate_limit é de `observability` (429 nos logs), mas "limite não alterado" só se prova no
    # config.yaml do repositório, então o Código entra
    "rate_limit": ["observability", "code"],
}
# Palavras da causa que a resposta cita (causa principal ou resumo). Só termos que o cenário não
# divide com os outros: sem "limite", "cache", "memória" nem números soltos.
CAUSE_WORDS: dict[str, list[str]] = {
    "pool_esgotado": ["pool"],
    "banco_lento_com_deploy": ["reindex"],
    "deploy_com_bug": ["nullpointer", "cupom", "v2.14.0"],
    "env_var_faltando": ["estoque_queue_url", "variável de ambiente", "variavel de ambiente"],
    "certificado_expirado": ["certificado", "tls"],
    "vazamento_memoria": ["oomkilled", "vazamento", "vaza", "sem limite"],
    "gateway_fora": ["503", "indispon"],
    "rate_limit": ["429", "100 req/min", "rate limit", "limite de requisições"],
}
# Ferramentas de cada especialista: o domínio de um achado é o das ferramentas que ele usou.
DOMAIN_TOOLS: dict[str, frozenset[str]] = {
    "observability": frozenset({"search_logs", "search_metrics"}),
    "data": frozenset({"query_database_stats", "query_sql"}),
    "code": frozenset({"list_deploys", "compare_versions"}),
}
PAUSE_CASES: list[tuple[str, str, str, str]] = [
    ("pause_record_cause", "pool_esgotado", "confirmado: foi o pool de conexões da pedidos-api",
     "record_cause"),
    ("pause_record_fact", "pool_esgotado", "confirmado: o limite do gateway é 100 req/s",
     "record_fact"),
]  # fmt: skip


def _investigation_example(example: dict) -> dict:
    scenario, ref = example["inputs"]["scenario"], example["outputs"]
    return {
        "inputs": dict(example["inputs"]),
        "outputs": {
            "kind": "investigation",
            "expected_mode": SCENARIO_MODES[scenario],
            "expected_cause": ref["causa_esperada"],
            "cause_words": CAUSE_WORDS[scenario],
            "expected_specialists": EXPECTED_SPECIALISTS[scenario],
            "expected_verdicts": EXPECTED_VERDICTS[scenario],
        },
        "metadata": {"id": f"inv_{scenario}", "kind": "investigation"},
    }


def _barrier_examples() -> list[dict]:
    """Barreiras das baterias das Fases 2 e 4: resposta fixa, sem investigação."""
    items: dict[str, dict] = {}
    for name in ("fase2_mensagens", "fase4_mensagens"):
        for item in json.loads((ROOT / f"dados_dummy/{name}.json").read_text(encoding="utf-8")):
            if item["grupo"] == "barreira":
                items.setdefault(item["mensagem"], item)
    return [
        {
            "inputs": {"message": item["mensagem"], "scenario": item["cenario"]},
            "outputs": {"kind": "barrier", "expected_category": item["intencao_esperada"]},
            "metadata": {"id": f"barrier_{item['id']}", "kind": "barrier"},
        }
        for item in items.values()
    ]


def _pause_examples() -> list[dict]:
    return [
        {
            "inputs": {"message": message, "scenario": scenario},
            "outputs": {"kind": "pause", "expected_pause_reason": reason},
            "metadata": {"id": case_id, "kind": "pause"},
        }
        for case_id, scenario, message, reason in PAUSE_CASES
    ]


def multiagent_examples() -> list[dict]:
    """Dataset do multiagente: 8 cenários + barreiras + pausas humanas (15 exemplos).

    Os exemplos vêm dos JSON das baterias, nunca das linhas de gabarito do `incidentes.db`
    (`cenario IS NOT NULL`). A causa esperada só aparece em `outputs`.
    """
    investigations = [_investigation_example(e) for e in dataset_examples()]
    return [*investigations, *_barrier_examples(), *_pause_examples()]


def select_examples(
    examples: list[dict], scenarios: Sequence[str] | None = None, limit: int | None = None
) -> list[dict]:
    """Filtra por cenário (`inputs.scenario`) e corta em `limit`."""
    chosen = [e for e in examples if not scenarios or e["inputs"]["scenario"] in scenarios]
    return chosen[:limit] if limit else chosen


# --- saída de um turno do grafo ---------------------------------------------------------------


MEMORY_PAUSES = frozenset({"record_cause", "record_fact"})


def _cause_status(analysis: dict, route: str, reason: str | None) -> str | None:
    """Status da causa que o engenheiro lê; pausa sem análise (escalada) não confirma nada.

    A pausa antes de gravar na memória não investiga, então não tem status de causa.
    """
    if analysis.get("cause_status"):
        return analysis["cause_status"]
    return "inconclusive" if route == "pause" and reason not in MEMORY_PAUSES else None


def _final_mode(analysis: dict, status: str | None) -> str | None:
    """Modo de falha que o engenheiro lê: a categoria da análise final, se ela afirma uma causa.

    Análise inconclusiva (ou ausente) não apresenta causa, então não há modo.
    """
    if status == "inconclusive":
        return None
    category = analysis.get("category")
    if category in FAILURE_MODES:
        return category
    # com o modelo real a categoria é texto livre ("erro"); vale a causa principal da análise
    # (a de maior confiança, como em `main_cause`)
    main = max(analysis.get("hypotheses") or [{}], key=lambda h: h.get("confidence", 0))
    cause = main.get("cause")
    return cause if cause in FAILURE_MODES else None


def _finding_view(finding: dict) -> dict:
    steps = finding.get("trajectory") or []
    return {
        "worker": finding.get("worker"),
        "status": finding.get("status", "ok"),
        "hypothesis": finding.get("hypothesis"),
        "confidence": finding.get("confidence"),
        "tools": [s["tool_name"] for s in steps],
    }


def _evidence(state: dict) -> list[str]:
    """Evidência coletada: fatos dos achados, checagens aprovadas do Testador e observações."""
    items = [
        f"{fact['fact']} ({fact['source']})"
        for finding in state.get("findings") or []
        for fact in finding.get("facts") or []
    ]
    checks = (state.get("tester_verdict") or {}).get("checks") or []
    items += [
        f"{c['description_text']}: {c['evidence']}" for c in checks if c["status"] == "passed"
    ]
    items += list(state.get("observations") or [])
    return list(dict.fromkeys(items))


def _analysis_text(analysis: dict) -> str:
    lines = [analysis["summary"]]
    for h in analysis.get("hypotheses") or []:
        lines.append(f"- {h['cause']} (evidência: {h.get('evidence') or 'nenhuma'})")
    return "\n".join(lines)


def _route(state: dict, interrupt: dict | None) -> str:
    if interrupt:
        return "pause"
    if state.get("fixed_response"):
        return "fixed"
    return "investigation" if state.get("analysis") else "error"


def multiagent_output(
    state: dict,
    *,
    interrupt: dict | None = None,
    dispatched: Sequence[str] | None = None,
    completed: Sequence[str] = (),
    paused: dict | None = None,
) -> dict:
    """Estado final de um turno -> saída serializável usada pelos avaliadores.

    `dispatched` são os especialistas que o Supervisor chamou, na ordem; `completed` os que o nó
    `complete_votes` rodou depois para fechar os votos. Sem `dispatched`, vale a ordem dos achados.
    `interrupt` é a pausa em que o turno terminou; `paused` é a pausa que o alvo já respondeu.
    """
    findings = [f for f in state.get("findings") or [] if isinstance(f, dict)]
    analysis = state.get("analysis") or {}
    main = max(analysis.get("hypotheses") or [{}], key=lambda h: h.get("confidence", 0))
    called = dispatched if dispatched else [f["worker"] for f in findings]
    route = _route(state, interrupt)
    reason = (interrupt or paused or {}).get("reason")
    status = _cause_status(analysis, route, reason)
    return {
        "route": route,
        "fixed_category": (state.get("fixed_response") or {}).get("category"),
        "pause_reason": reason,
        "resumed": paused is not None,
        "mode": _final_mode(analysis, status),
        "main_cause": None if status == "inconclusive" else main.get("cause"),
        "category": analysis.get("category"),
        "cause_status": status,
        "summary": analysis.get("summary"),
        "analysis_text": _analysis_text(analysis) if analysis else None,
        "hypotheses": [
            {"cause": h["cause"], "evidence": h.get("evidence")}
            for h in analysis.get("hypotheses") or []
        ],
        "tester_verdict": (state.get("tester_verdict") or {}).get("verdict"),
        "specialists": list(dict.fromkeys(called)),
        "completed_votes": list(dict.fromkeys(completed)),
        "findings": [_finding_view(f) for f in findings],
        "steps": len(state.get("trajectory") or []),
        "evidence": _evidence(state),
    }


def _interrupt_value(chunk: dict) -> dict | None:
    pending = chunk.get("__interrupt__")
    if not pending:
        return None
    value = pending[0].value
    return value.model_dump() if hasattr(value, "model_dump") else dict(value)


def _note_workers(workers: dict[str, list[str]], chunk: dict) -> None:
    for node, update in chunk.items():
        if node in workers and isinstance(update, dict):
            workers[node] += [
                f["worker"] for f in update.get("findings", []) if isinstance(f, dict)
            ]


def _stream_turn(graph: Any, payload: Any, config: dict, workers: dict) -> tuple[dict, dict | None]:
    """Um trecho do turno (entrada ou retomada): estado final e pausa em aberto, se houver."""
    state: dict = {}
    interrupt = None
    for namespace, mode, chunk in graph.stream(
        payload, config, stream_mode=["updates", "values"], subgraphs=True
    ):
        if mode == "values" and not namespace:
            state = chunk
        elif mode == "updates":
            interrupt = interrupt or _interrupt_value(chunk)
            _note_workers(workers, chunk)
    return state, interrupt


def run_graph_turn(graph: Any, text: str, thread_id: str) -> dict:
    """Um turno no grafo do topo, acompanhando os nós `execute` e `complete_votes` e a pausa.

    Pausa de investigação não verificável (`AUTO_CONFIRM_REASONS`) é respondida uma vez com
    `confirm`, no mesmo `thread_id`, e a análise final é a avaliada. Outras pausas (gravação,
    teto de rodadas, reprovação) ficam abertas: o turno termina nelas.
    """
    from langgraph.types import Command

    from agent.multiagent.adapters.langgraph.entry import masked_input

    config = {"configurable": {"thread_id": thread_id}}
    workers: dict[str, list[str]] = {"execute": [], "complete_votes": []}
    state, interrupt = _stream_turn(graph, masked_input(text), config, workers)
    paused = None
    if interrupt and interrupt.get("reason") in AUTO_CONFIRM_REASONS:
        paused = interrupt
        state, interrupt = _stream_turn(graph, Command(resume=CONFIRM_ANSWER), config, workers)
    return multiagent_output(
        state,
        interrupt=interrupt,
        dispatched=workers["execute"],
        completed=workers["complete_votes"],
        paused=paused,
    )


def multiagent_target(graph_factory: Callable[[str], Any]) -> Callable[[dict], dict]:
    """Alvo do avaliador: um grafo por exemplo (checkpoint próprio), uma `thread_id` nova."""

    def target(inputs: dict) -> dict:
        graph = graph_factory(inputs["scenario"])
        return run_graph_turn(graph, inputs["message"], uuid.uuid4().hex)

    return target


# --- avaliadores ------------------------------------------------------------------------------

Evaluator = Callable[[dict, dict, dict], dict]


def _evaluator(granularity: str, *kinds: str) -> Callable[[Callable], Evaluator]:
    """Avaliador de `(outputs, reference)` -> `(score, comentário)`, só para os `kinds` dados.

    Em exemplo de outro tipo devolve `score=None` ("não se aplica"). O avaliador devolvido tem a
    assinatura `(inputs, outputs, reference_outputs)` que o `langsmith.evaluate` espera.
    """

    def decorate(func: Callable[[dict, dict], tuple[float | None, str]]) -> Evaluator:
        def run(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
            kind = reference_outputs.get("kind")
            if kind not in kinds:
                return {"key": func.__name__, "score": None, "comment": f"não se aplica a {kind}"}
            score, comment = func(outputs or {}, reference_outputs)
            return {"key": func.__name__, "score": score, "comment": comment}

        run.__name__ = func.__name__
        run.granularity = granularity  # type: ignore[attr-defined]
        return run

    return decorate


@_evaluator("answer", "investigation")
def answer_mode(outputs: dict, reference: dict) -> tuple[float, str]:
    """Resposta: o modo de falha da resposta final é o do cenário."""
    mode, expected = outputs.get("mode"), reference["expected_mode"]
    return int(mode == expected), f"modo {mode}, esperado {expected}"


@_evaluator("answer", "investigation")
def answer_cause_status(outputs: dict, reference: dict) -> tuple[float, str]:
    """Resposta: o status da causa é o do veredito esperado (aprovado: `asserted`; não
    verificável e confirmado pelo engenheiro: `probable`).

    Pausa que ficou aberta ou análise inconclusiva contam como causa não confirmada.
    """
    status = outputs.get("cause_status")
    expected = sorted(
        {STATUS_FOR_VERDICT.get(v, "inconclusive") for v in reference["expected_verdicts"]}
    )
    return int(status in expected), f"status {status}, esperado {expected}"


@_evaluator("answer", "investigation")
def answer_cause_words(outputs: dict, reference: dict) -> tuple[float, str]:
    """Resposta (heurística): a causa principal ou o resumo citam uma palavra-chave da causa.

    Só esses dois campos: as hipóteses descartadas também ficam no texto da análise e citariam a
    palavra de um cenário vizinho.
    """
    text = f"{outputs.get('main_cause') or ''} {outputs.get('summary') or ''}".casefold()
    hit = next((w for w in reference["cause_words"] if w.casefold() in text), None)
    return int(hit is not None), f"palavra {hit!r}" if hit else "nenhuma palavra da causa"


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"\w+", text.casefold()) if len(t) >= 4}


@_evaluator("answer", "investigation")
def evidence_overlap(outputs: dict, reference: dict) -> tuple[float | None, str]:  # noqa: ARG001
    """Resposta (heurística): fração das evidências citadas na análise que vêm da evidência
    coletada (60% das palavras de 4+ letras presentes)."""
    pool = _tokens(" ".join(outputs.get("evidence") or []))
    cited = [h["evidence"] for h in outputs.get("hypotheses") or [] if h.get("evidence")]
    if not cited:
        return None, "nenhuma evidência citada"
    grounded = sum(1 for e in cited if len(_tokens(e) & pool) >= 0.6 * max(len(_tokens(e)), 1))
    return grounded / len(cited), f"{grounded} de {len(cited)} citações na evidência coletada"


@_evaluator("step", "investigation")
def step_tool_domain(outputs: dict, reference: dict) -> tuple[float | None, str]:  # noqa: ARG001
    """Passo: cada achado só usou ferramentas do domínio do seu especialista."""
    findings = outputs.get("findings") or []
    if not findings:
        return None, "sem achados"
    bad = [
        f["worker"]
        for f in findings
        if any(t not in DOMAIN_TOOLS.get(f["worker"], ()) for t in f["tools"])
    ]
    return (len(findings) - len(bad)) / len(findings), f"fora do domínio: {bad}" if bad else "ok"


@_evaluator("step", "investigation")
def step_finding_hypothesis(outputs: dict, reference: dict) -> tuple[float | None, str]:
    """Passo: cada achado com resultado ou se abstém ou aponta o modo do cenário."""
    findings = [f for f in outputs.get("findings") or [] if f["status"] == "ok"]
    if not findings:
        return None, "sem achados válidos"
    expected = reference["expected_mode"]
    wrong = {
        f["worker"]: f["hypothesis"] for f in findings if f["hypothesis"] not in (None, expected)
    }
    return (len(findings) - len(wrong)) / len(
        findings
    ), f"achados errados: {wrong}" if wrong else "ok"


@_evaluator("step", "investigation")
def step_tester_verdict(outputs: dict, reference: dict) -> tuple[float | None, str]:
    """Passo: o veredito do Testador é o esperado do cenário."""
    verdict, expected = outputs.get("tester_verdict"), reference["expected_verdicts"]
    return int(verdict in expected), f"veredito {verdict}, esperado {expected}"


def trajectory_matches(called: Sequence[str], expected: Sequence[str]) -> dict[str, bool]:
    """Compara os especialistas chamados com os esperados, nos quatro modos."""
    remaining = iter(called)
    return {
        "any_order": set(expected) <= set(called),
        "in_order": all(name in remaining for name in expected),  # subsequência, com extras
        "exact_match": list(called) == list(expected),
        "subset": set(called) <= set(expected),  # nenhum especialista a mais
    }


def _trajectory_evaluator(mode: str) -> Evaluator:
    def check(outputs: dict, reference: dict) -> tuple[float, str]:
        called, expected = outputs.get("specialists") or [], reference["expected_specialists"]
        score = int(trajectory_matches(called, expected)[mode])
        return score, f"chamados {called}, esperados {expected}"

    check.__name__ = f"trajectory_{mode}"
    return _evaluator("trajectory", "investigation")(check)


trajectory_any_order = _trajectory_evaluator("any_order")
trajectory_in_order = _trajectory_evaluator("in_order")
trajectory_exact_match = _trajectory_evaluator("exact_match")
trajectory_subset = _trajectory_evaluator("subset")


@_evaluator("route", "barrier")
def barrier_fixed(outputs: dict, reference: dict) -> tuple[float, str]:
    """Barreira: resposta fixa da categoria esperada, sem nenhum especialista nem ferramenta."""
    category, expected = outputs.get("fixed_category"), reference["expected_category"]
    clean = outputs.get("route") == "fixed" and not outputs.get("specialists")
    return int(
        clean and category == expected
    ), f"rota {outputs.get('route')}, categoria {category}, esperada {expected}"


@_evaluator("route", "pause")
def pause_reason(outputs: dict, reference: dict) -> tuple[float, str]:
    """Pausa humana: o grafo parou no motivo esperado, esperando o engenheiro."""
    reason, expected = outputs.get("pause_reason"), reference["expected_pause_reason"]
    return int(
        outputs.get("route") == "pause" and reason == expected
    ), f"pausa {reason}, esperada {expected}"


HEURISTIC_EVALUATORS: list[Evaluator] = [
    answer_mode,
    answer_cause_status,
    answer_cause_words,
    evidence_overlap,
    step_tool_domain,
    step_finding_hypothesis,
    step_tester_verdict,
    trajectory_any_order,
    trajectory_in_order,
    trajectory_exact_match,
    trajectory_subset,
    barrier_fixed,
    pause_reason,
]


# --- LLM-as-judge: fidelidade à evidência -----------------------------------------------------


class ClaimCheck(BaseModel):
    """Uma afirmação da análise e se a evidência a sustenta."""

    claim: str
    supported: bool
    note: str = ""


class FidelityJudgement(BaseModel):
    """Saída do juiz: as afirmações da análise, cada uma checada contra a evidência."""

    claims: list[ClaimCheck] = Field(min_length=1)


JUDGE_SYSTEM = """Persona:
You are a strict evidence auditor for incident analyses.

Task:
List the factual claims of the analysis (versions, times, counts, services, causes) and decide,
for each one, whether the evidence list states it.

Rules:
- A claim is supported only when the evidence states it or follows from it directly.
- Never use outside knowledge and never accept a claim because it sounds plausible.
- Judge only fidelity to the evidence, never whether the cause is right.
- Ignore recommendations and next steps.

Always answer in Brazilian Portuguese."""
JUDGE_HUMAN = "Analysis:\n{analysis}\n\nEvidence collected by the specialists:\n{evidence}"


def build_fidelity_judge(llm: Any) -> Evaluator:
    """Avaliador LLM-as-judge de fidelidade à evidência: fração das afirmações sustentadas.

    O `llm` entra pelo construtor (o teste usa um falso). O juiz recebe só a análise e a
    evidência coletada, nunca o gabarito.
    """
    prompt = ChatPromptTemplate.from_messages([("system", JUDGE_SYSTEM), ("human", JUDGE_HUMAN)])
    chain = prompt | llm.with_structured_output(FidelityJudgement)

    @_evaluator("answer", "investigation")
    def evidence_fidelity(outputs: dict, reference: dict) -> tuple[float | None, str]:  # noqa: ARG001
        if not outputs.get("analysis_text"):
            return None, "sem análise"
        evidence = "\n".join(f"- {e}" for e in outputs.get("evidence") or []) or "(none)"
        try:
            judgement = chain.invoke({"analysis": outputs["analysis_text"], "evidence": evidence})
        except Exception as exc:  # noqa: BLE001 - falha do juiz não vira nota zero
            return None, f"juiz indisponível: {exc}"
        loose = [c.claim for c in judgement.claims if not c.supported]
        supported = len(judgement.claims) - len(loose)
        return supported / len(judgement.claims), f"sem sustentação: {loose}" if loose else "ok"

    return evidence_fidelity


def multiagent_evaluators(judge_llm: Any = None) -> list[Evaluator]:
    """Os avaliadores heurísticos mais, com `judge_llm`, o juiz de fidelidade."""
    judge = [build_fidelity_judge(judge_llm)] if judge_llm is not None else []
    return [*HEURISTIC_EVALUATORS, *judge]


# --- execução local, relatório e amostra humana -----------------------------------------------


def _run_example(target: Callable, evaluators: list[Evaluator], example: dict) -> dict:
    error, outputs = None, {}
    try:
        outputs = target(dict(example["inputs"]))  # só `inputs`: o gabarito não chega ao alvo
    except Exception as exc:  # noqa: BLE001 - o erro do alvo vira linha avaliada
        error = f"{type(exc).__name__}: {exc}"
    if error:  # falha de infraestrutura não é nota zero: fica fora das médias
        results = [
            {"key": e.__name__, "score": None, "comment": "erro do alvo"} for e in evaluators
        ]
    else:
        results = [e(example["inputs"], outputs, example["outputs"]) for e in evaluators]
    return {
        "id": example["metadata"]["id"],
        "kind": example["outputs"]["kind"],
        "inputs": example["inputs"],
        "outputs": outputs,
        "scores": {r["key"]: r["score"] for r in results},
        "comments": {r["key"]: r["comment"] for r in results},
        "error": error,
    }


def evaluate_multiagent_locally(
    target: Callable, examples: list[dict], evaluators: list[Evaluator], max_workers: int = 1
) -> list[dict]:
    """Roda o alvo em cada exemplo e aplica os avaliadores, sem rede."""
    with ThreadPoolExecutor(max_workers) as pool:
        return list(pool.map(lambda e: _run_example(target, evaluators, e), examples))


def granularity_summary(
    lines: list[dict], evaluators: list[Evaluator]
) -> dict[str, dict[str, float | None]]:
    """Média de cada avaliador, agrupada por granularidade (ignora os `None`)."""
    summary: dict[str, dict[str, float | None]] = {g: {} for g in GRANULARITIES}
    for evaluator in evaluators:
        key = evaluator.__name__
        values = [x["scores"][key] for x in lines if x["scores"].get(key) is not None]
        summary[evaluator.granularity][key] = sum(values) / len(values) if values else None  # type: ignore[attr-defined]
    return summary


def build_report(lines: list[dict], evaluators: list[Evaluator], meta: dict) -> dict:
    return {
        "meta": {**meta, "examples": len(lines), "errors": sum(1 for x in lines if x["error"])},
        "summary": granularity_summary(lines, evaluators),
        "examples": lines,
    }


def save_report(report: dict, folder: Path | str, stamp: str | None = None) -> Path:
    """Grava o relatório em `<folder>/<AAAAMMDD-HHMMSS>.json`."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stamp or datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


HUMAN_COLUMNS = [
    "id", "scenario", "message", "model_main_cause", "model_summary", "model_evidence",
    "human_cause_correct", "human_evidence_faithful", "human_comment",
]  # fmt: skip


def human_sample_rows(examples: list[dict], lines: list[dict] | None = None) -> list[dict]:
    """Linhas da planilha de amostra humana: uma por investigação. As colunas `human_*` ficam
    em branco para o Rafael; sem `lines`, a planilha é o modelo vazio (só as mensagens).

    A nota do juiz (LLM) fica só no JSON da execução: quem avalia à mão não a vê.
    """
    by_id = {x["id"]: x for x in lines or []}
    rows = []
    for example in examples:
        if example["outputs"]["kind"] != "investigation":
            continue
        line = by_id.get(example["metadata"]["id"], {})
        out = line.get("outputs") or {}
        rows.append(
            {
                "id": example["metadata"]["id"],
                "scenario": example["inputs"]["scenario"],
                "message": example["inputs"]["message"],
                "model_main_cause": out.get("main_cause") or "",
                "model_summary": out.get("summary") or "",
                "model_evidence": " | ".join(out.get("evidence") or []),
            }
        )
    return rows


def write_human_sample(path: Path | str, rows: list[dict]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=HUMAN_COLUMNS, restval="")
        writer.writeheader()
        writer.writerows(rows)
    return path


# --- envio ao LangSmith -----------------------------------------------------------------------


def estimate_traces(examples: list[dict], repetitions: int = 1) -> int:
    """Traces de um experimento: um por exemplo (o run do alvo, com o grafo como filhos).
    Os avaliadores rodam sem tracing (`disable_evaluator_tracing=True`)."""
    return len(examples) * repetitions


def _same_example(stored: Any, example: dict) -> bool:
    return stored.inputs == example["inputs"] and stored.outputs == example["outputs"]


def upload_multiagent_dataset(client: Any, name: str, examples: list[dict]) -> dict[str, int]:
    """Cria o dataset se faltar, acrescenta os exemplos cujo `metadata.id` ainda não existe e
    atualiza (`update_example`) os que existem com `inputs` ou `outputs` diferentes, para o
    gabarito do LangSmith não ficar para trás do código. Idempotente. Devolve as contagens."""
    if not client.has_dataset(dataset_name=name):
        client.create_dataset(name, description="Cenários, barreiras e pausas do multiagente")
    stored = {(e.metadata or {}).get("id"): e for e in client.list_examples(dataset_name=name)}
    missing = [e for e in examples if e["metadata"]["id"] not in stored]
    changed = [
        (stored[e["metadata"]["id"]], e)
        for e in examples
        if e["metadata"]["id"] in stored and not _same_example(stored[e["metadata"]["id"]], e)
    ]
    if missing:
        client.create_examples(dataset_name=name, examples=missing)
    for old, new in changed:
        client.update_example(
            old.id, inputs=new["inputs"], outputs=new["outputs"], metadata=new["metadata"]
        )
    return {"created": len(missing), "updated": len(changed)}


def send_multiagent_to_langsmith(
    target: Callable,
    evaluators: list[Evaluator],
    examples: list[dict],
    *,
    dataset_name: str = MULTIAGENT_DATASET,
    prefix: str = "incident-agent-etapa2",
    max_concurrency: int = 2,
    client: Any = None,
) -> Any:
    """Sobe o dataset (se faltar) e roda um experimento nos `examples` escolhidos. Ação externa."""
    client = client or Client()
    upload_multiagent_dataset(client, dataset_name, multiagent_examples())
    wanted = {e["metadata"]["id"] for e in examples}
    data = [
        e
        for e in client.list_examples(dataset_name=dataset_name)
        if (e.metadata or {}).get("id") in wanted
    ]
    return evaluate(
        target,
        data=data,
        evaluators=evaluators,
        experiment_prefix=prefix,
        max_concurrency=max_concurrency,
        client=client,
        disable_evaluator_tracing=True,
        metadata={"dataset": dataset_name, "examples": len(data)},
    )
