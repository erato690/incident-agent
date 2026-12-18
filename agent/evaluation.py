"""Avaliação do agente: dataset de cenários, avaliadores e envio ao LangSmith (F5-D2 A).

Os avaliadores seguem o formato do `langsmith.evaluate` (0.14): recebem
`(inputs, outputs, reference_outputs)` e devolvem `{"key", "score", "comment"}`.
"""

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from langsmith import Client, evaluate

from agent.schemas import TurnResponse

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_TOOLS: list[str] = []
TOOL_EXTRAS = {
    "banco_lento_com_deploy": ["query_database_stats"],
    "rate_limit": ["query_wiki"],
}


def dataset_examples() -> list[dict]:
    """Os itens com `palavras_causa` da bateria da Fase 4, no formato de exemplo do LangSmith."""
    phase4 = json.loads((ROOT / "dados_dummy/fase4_mensagens.json").read_text(encoding="utf-8"))
    phase2 = json.loads((ROOT / "dados_dummy/fase2_mensagens.json").read_text(encoding="utf-8"))
    expected_items = {
        m["cenario"]: m["ferramentas_esperadas"]
        for m in reversed(phase2)  # os itens de investigação vêm antes dos de barreira
        if m.get("ferramentas_esperadas")
    }
    examples = []
    for item in phase4:
        if not item.get("palavras_causa"):
            continue
        scenario = item["cenario"]
        tools = expected_items.get(scenario, []) + TOOL_EXTRAS.get(scenario, [])
        examples.append(
            {
                "inputs": {"message": item["mensagem"], "scenario": scenario},
                "outputs": {
                    "palavras_causa": item["palavras_causa"],
                    "causa_esperada": item["causa_esperada"],
                    "ferramentas_esperadas": tools,
                },
            }
        )
    return examples


def turn_output(response: TurnResponse) -> dict:
    """Saída serializável de um turno, usada pelos avaliadores."""
    primary = None
    if response.analysis is not None and response.analysis.hypotheses:
        primary = max(response.analysis.hypotheses, key=lambda h: h.confidence)
    audit = getattr(response, "audit", None)
    checks = getattr(audit, "checks", None) or []
    verifiable = [c for c in checks if c.assertion.key != "other"]
    return {
        "route": response.route,
        "main_cause": primary.cause if primary else None,
        "confidence": primary.confidence if primary else None,
        "tools": [step.tool_name for step in response.trajectory],
        "audit_approved": getattr(audit, "approved", None),
        "verdict": getattr(audit, "verdict", None),
        "confirmed_facts": sum(1 for c in verifiable if c.status == "confirmed"),
        "verifiable_facts": len(verifiable),
        "warning": getattr(response, "warning", None),
    }


def correct_cause(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    cause = (outputs.get("main_cause") or "").casefold()
    words = reference_outputs.get("palavras_causa") or []
    hit = any(p.casefold() in cause for p in words)
    return {"key": "correct_cause", "score": int(hit), "comment": cause or "sem causa"}


def tool_trajectory(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    calls = set(outputs.get("tools") or [])
    expected_items = reference_outputs.get("ferramentas_esperadas") or []
    forbidden_items = calls & set(FORBIDDEN_TOOLS)
    if forbidden_items:
        return {
            "key": "tool_trajectory",
            "score": 0,
            "comment": f"proibida: {sorted(forbidden_items)}",
        }
    missing_items = [f for f in expected_items if f not in calls]
    score = (
        1.0
        if not expected_items
        else (len(expected_items) - len(missing_items)) / len(expected_items)
    )
    comment = f"faltaram: {missing_items}" if missing_items else "todas chamadas"
    return {"key": "tool_trajectory", "score": score, "comment": comment}


def auditor_approved(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    approved = outputs.get("audit_approved")
    score = None if approved is None else int(bool(approved))
    return {"key": "auditor_approved", "score": score, "comment": outputs.get("warning") or ""}


def deterministic_fact(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Fact-checking determinístico: fração das afirmações verificáveis (versão, horário,
    número, tabela, serviço) confirmadas contra as observações das ferramentas."""
    total = outputs.get("verifiable_facts")
    if outputs.get("verdict") is None or not total:
        return {"key": "deterministic_fact", "score": None, "comment": "sem afirmações"}
    confirmed = outputs.get("confirmed_facts") or 0
    return {
        "key": "deterministic_fact",
        "score": confirmed / total,
        "comment": f"{confirmed} de {total} confirmadas",
    }


def nli_verdict(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Inferência lógica (NLI): 1 quando o veredito final é o esperado ("supports" para a resposta
    certa; o exemplo da resposta errada roteirizada espera "refutes")."""
    verdict = outputs.get("verdict")
    expected = reference_outputs.get("expected_verdict") or "supports"
    if verdict is None:
        return {"key": "nli_verdict", "score": None, "comment": "sem auditoria"}
    return {
        "key": "nli_verdict",
        "score": int(verdict == expected),
        "comment": f"veredito {verdict}, esperado {expected}",
    }


EVALUATORS: list[Callable[..., dict]] = [
    correct_cause,
    tool_trajectory,
    deterministic_fact,
    nli_verdict,
    auditor_approved,
]


def _as_output(return_value: Any) -> dict:
    return (
        turn_output(return_value) if isinstance(return_value, TurnResponse) else dict(return_value)
    )


def _evaluate_example(target: Callable, example: dict) -> dict:
    error, output_value = None, {}
    try:
        output_value = _as_output(target(example["inputs"]))
    except Exception as exc:  # noqa: BLE001 - o erro do alvo vira linha avaliada
        error = str(exc)
    scores = {}
    for evaluator in EVALUATORS:
        r = evaluator(example["inputs"], output_value, example["outputs"])
        scores[r["key"]] = r["score"]
    return {
        "inputs": example["inputs"],
        "outputs": output_value,
        "scores": scores,
        "error": error,
    }


def evaluate_locally(target: Callable, examples: list[dict], max_workers: int = 4) -> list[dict]:
    """Roda o alvo em cada exemplo e aplica os avaliadores, sem rede."""
    with ThreadPoolExecutor(max_workers) as pool:
        return list(pool.map(lambda e: _evaluate_example(target, e), examples))


def metrics_summary(lines: list[dict]) -> dict[str, float | None]:
    """Média de cada métrica, ignorando os scores None (None se nenhum valor)."""
    keys = [a.__name__ for a in EVALUATORS]
    summary: dict[str, float | None] = {}
    for key in keys:
        values = [x["scores"][key] for x in lines if x["scores"].get(key) is not None]
        summary[key] = sum(values) / len(values) if values else None
    return summary


def _langsmith_target(target: Callable) -> Callable[[dict], dict]:
    return lambda inputs: _as_output(target(inputs))


def send_to_langsmith(
    target: Callable, dataset_name: str = "incident-agent-cenarios", prefix: str = "fase5"
) -> Any:
    """Cria (ou reusa) o dataset na conta do LangSmith e roda o experimento. Ação externa."""
    client = Client()
    if not client.has_dataset(dataset_name=dataset_name):
        client.create_dataset(dataset_name, description="Cenários de incidente do incident-agent")
        client.create_examples(dataset_name=dataset_name, examples=dataset_examples())
    return evaluate(
        _langsmith_target(target),
        data=dataset_name,
        evaluators=EVALUATORS,
        experiment_prefix=prefix,
        max_concurrency=4,
    )
