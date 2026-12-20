"""Falsos da avaliação multiagente: grafo completo roteirizado por cenário, sem modelo nem rede.

Serve aos testes e ao `scripts/evaluate_multiagent.py` (modo padrão, falso). Cada cenário tem um
roteiro: o Supervisor chama os especialistas do roteiro, cada um devolve um achado com a primeira
linha de aviso ou erro do cenário gravado como fato, e o Testador checa essa linha nos logs. Dois
cenários se desviam de propósito, para os avaliadores terem o que distinguir, e um mostra a pausa:

- `banco_lento_com_deploy`: o especialista de Código aponta o deploy distrator (`deploy_com_bug`).
- `rate_limit`: o Supervisor para depois da Observabilidade e `complete_votes` roda o resto.
- `deploy_com_bug`: o Testador só planeja o diff, não testável; a pausa é confirmada pelo alvo.
"""

import re
from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableLambda

from agent.evaluation_multiagent import SCENARIO_MODES, ClaimCheck, FidelityJudgement
from agent.multiagent.adapters.langgraph.tester import build_tester_a2a
from agent.multiagent.contracts import (
    FAILURE_MODES,
    ChecksPlan,
    FactEvidence,
    FalsifiableCheck,
    Finding,
    InputGuardrailVerdict,
    RouterDecision,
)
from agent.multiagent.domain.consensus import DOMAIN_AUTHORITY
from agent.schemas import Hypothesis, IncidentAnalysis, TrajectoryStep
from agent.settings import TesterSettings, get_settings
from agent.shop import ShopSource
from tests.entry_fakes import FakeInputGuardrail, FakeRouter, make_graph
from tests.hitl_fakes import FakeRecorderLLM, new_memory, resolver
from tests.investigation_fakes import (
    TOOL_NAMES,
    FakeDebate,
    FakeSpecialists,
    FakeSupervisor,
    build_graph,
    finding,
)

MODE_LABELS = {
    "pool_conexoes": "Pool de conexões esgotado após o deploy",
    "banco_lento": "Reindexação no db-principal deixa o banco lento",
    "deploy_com_bug": "Deploy v2.14.0 com NullPointerException no cupom",
    "configuracao": "Variável de ambiente ESTOQUE_QUEUE_URL faltando",
    "certificado": "Certificado TLS expirado",
    "vazamento_memoria": "Vazamento de memória no cache de tokens",
    "dependencia_externa": "Gateway externo indisponível (HTTP 503)",
    "rate_limit": "Limite de 100 req/min do gateway estourado",
}
DOMAIN_TOOL_STEPS = {
    "observability": ("search_logs", "search_metrics"),
    "data": ("query_database_stats",),
    "code": ("list_deploys", "compare_versions"),
}
_RUN_REQUESTS = re.compile(r"\b(rodar|reiniciar)\b")


class EvalInputGuardrail(FakeInputGuardrail):
    """Guardrail falso que também barra "pode rodar ..." (o pedido de execução da Fase 4)."""

    def invoke(self, value: dict[str, Any], config: Any = None):  # noqa: ANN201
        if _RUN_REQUESTS.search(value["message"].lower()):
            return InputGuardrailVerdict(action="neutral_refusal", category="action_request")
        return super().invoke(value, config)


class EvalRouter(FakeRouter):
    """Router falso que também reconhece `*-worker` como serviço (o `estoque-worker`)."""

    def invoke(self, value: dict[str, Any], config: Any = None) -> RouterDecision:
        found = re.search(r"[a-z]+-worker", value["message"].lower())
        if found:
            return RouterDecision(route="investigate", service=found.group())
        return super().invoke(value, config)


def first_warning(scenario: str) -> dict[str, str]:
    """Primeira linha de aviso ou erro do cenário gravado (serviço e mensagem)."""
    lines = ShopSource.recorded(scenario).logs(None)["logs"]
    line = next(item for item in lines if item["nivel"] != "INFO")
    return {"service": line["servico"], "message": line["mensagem"], "time": line["horario"]}


def _steps(worker: str) -> list[TrajectoryStep]:
    return [TrajectoryStep(tool_name=t, duration_ms=1, size=1) for t in DOMAIN_TOOL_STEPS[worker]]


def _hypothesis(scenario: str, worker: str) -> tuple[str | None, float]:
    mode = SCENARIO_MODES[scenario]
    if scenario == "banco_lento_com_deploy" and worker == "code":
        return "deploy_com_bug", 0.5
    if worker == "observability" or mode in DOMAIN_AUTHORITY[worker]:
        return mode, 0.85
    return None, 0.0


def scripted_findings(scenario: str) -> dict[str, list[Finding | Exception]]:
    """Um achado por especialista, com a linha de aviso do cenário como fato."""
    warning = first_warning(scenario)
    fact = FactEvidence(fact=warning["message"], source="search_logs", time_of_day=warning["time"])
    script: dict[str, list[Finding | Exception]] = {}
    for worker in TOOL_NAMES:
        mode, confidence = _hypothesis(scenario, worker)
        script[worker] = [
            finding(
                worker,
                mode,
                confidence,
                facts=[fact] if mode else [],
                new_fact=bool(mode),
                trajectory=_steps(worker),
            )
        ]
    return script


# Especialistas que o Supervisor falso chama, escritos aqui e não lidos do dataset: o roteiro e o
# gabarito (`EXPECTED_SPECIALISTS`) são tabelas independentes, e o teste confere o que difere.
# `rate_limit` para depois da Observabilidade (falta o Código).
SUPERVISOR_CALLS: dict[str, list[str]] = {
    "pool_esgotado": ["observability", "data", "code"],
    "banco_lento_com_deploy": ["observability", "data", "code"],
    "deploy_com_bug": ["observability", "code"],
    "env_var_faltando": ["observability", "code"],
    "certificado_expirado": ["observability"],
    "vazamento_memoria": ["observability", "code"],
    "gateway_fora": ["observability"],
    "rate_limit": ["observability"],
}


def supervisor_steps(scenario: str) -> list[str | None]:
    """Chamadas do Supervisor: o roteiro do cenário, depois parar."""
    return [TOOL_NAMES[name] for name in SUPERVISOR_CALLS[scenario]] + [None]


class ScenarioPlanner:
    """LLM do Testador: uma checagem `log_contains` com a linha de aviso do cenário.

    `deploy_com_bug` planeja só a checagem do diff, que o Testador não lê (`untestable`): o veredito
    é `unverifiable`, o grafo pausa e o alvo confirma, como no desenho (FR-020).
    """

    def __init__(self, scenario: str, prompts: list[str] | None = None) -> None:
        self.scenario = scenario
        self.warning = first_warning(scenario)
        self.mode = SCENARIO_MODES[scenario]
        self.prompts = prompts if prompts is not None else []

    def with_structured_output(self, schema: Any, **kwargs: Any) -> RunnableLambda:
        def respond(prompt: Any) -> ChecksPlan:
            text = prompt.to_string()
            self.prompts.append(text)
            found = re.search(r"Hypothesis:\s*(\w+)", text)
            mode = found.group(1) if found and found.group(1) in FAILURE_MODES else self.mode
            check = self._check()
            return ChecksPlan(hypothesis=mode, checks=[check])  # type: ignore[arg-type]

        return RunnableLambda(respond)

    def _check(self) -> FalsifiableCheck:
        if self.scenario == "deploy_com_bug":
            return FalsifiableCheck(
                description_text="the diff removes the null check on the coupon",
                kind="diff_contains",
                service=self.warning["service"],
                target="cupom == null",
            )
        return FalsifiableCheck(
            description_text="the warning line is in the logs",
            kind="log_contains",
            service=self.warning["service"],
            target=self.warning["message"][:40],
        )


class ScenarioSynth:
    """Sintetizador falso: categoria e causa da hipótese aprovada que o prompt traz."""

    def __init__(self, scenario: str, prompts: list[str] | None = None) -> None:
        self.warning = first_warning(scenario)
        self.default = SCENARIO_MODES[scenario]
        self.prompts = prompts if prompts is not None else []

    def with_structured_output(self, schema: Any, **kwargs: Any) -> RunnableLambda:
        def respond(value: Any) -> IncidentAnalysis:
            self.prompts.append(value.to_string())
            tester = value.to_string().split("Tester verdict: ")[1].split("\nReviewer")[0]
            mode = next((m for m in FAILURE_MODES if m in tester), self.default)
            hypotheses = [
                Hypothesis(
                    cause=MODE_LABELS[mode], confidence=0.9, evidence=self.warning["message"]
                ),
                Hypothesis(
                    cause="Causa não identificada",
                    confidence=0.1,
                    insufficient_evidence=True,
                    missing_item="mais logs",
                ),
            ]
            return IncidentAnalysis(
                severity="alta",
                category=mode,
                service=self.warning["service"],
                summary=f"{MODE_LABELS[mode]}: {self.warning['message']}",
                hypotheses=hypotheses,
                next_steps=["acompanhar a causa"],
            )

        return RunnableLambda(respond)


class FakeJudge:
    """LLM do juiz de fidelidade: uma afirmação por linha da análise, todas sustentadas, exceto
    as que contêm um dos textos de `unsupported`."""

    def __init__(self, unsupported: tuple[str, ...] = ()) -> None:
        self.unsupported = unsupported
        self.prompts: list[str] = []

    def with_structured_output(self, schema: Any, **kwargs: Any) -> RunnableLambda:
        def respond(prompt: Any) -> FidelityJudgement:
            text = prompt.to_string()
            self.prompts.append(text)
            analysis = text.split("Analysis:")[1].split("Evidence collected")[0]
            lines = [line.strip("- ").strip() for line in analysis.splitlines() if line.strip()]
            claims = [
                ClaimCheck(claim=line, supported=not any(u in line for u in self.unsupported))
                for line in lines
            ]
            return FidelityJudgement(claims=claims)

        return RunnableLambda(respond)


def investigation_for(scenario: str, prompts: list[str] | None = None):
    """Subgrafo de investigação completo, roteirizado para o cenário. Os prompts que chegam aos
    modelos falsos (Testador e sintetizador) vão para `prompts`."""
    planner = ScenarioPlanner(scenario, prompts)
    # O dataset passa pelo A2A em memória como o sistema real, para pegar erro de integração como
    # o do checkpointer herdado do grafo pai. `url` vazio ignora TESTER__URL do ambiente.
    settings = get_settings().model_copy(
        update={"tester": TesterSettings(implementation="langgraph", url=None)}
    )
    tester = build_tester_a2a(planner, ShopSource.recorded(scenario), settings=settings)
    return build_graph(
        scenario,
        FakeSpecialists(scripted_findings(scenario)),
        FakeSupervisor(*supervisor_steps(scenario)),
        planner,
        tester=tester,
        debate=FakeDebate({}),
        synth=ScenarioSynth(scenario, prompts),  # type: ignore[arg-type]
    )


def build_fake_graph(
    scenario: str, checkpoint_dir: Path | str, prompts: list[str] | None = None
) -> Any:
    """Grafo do topo com tudo falso, checkpointer em arquivo próprio e o cenário gravado."""
    return make_graph(
        use_checkpointer=True,
        checkpoint_path=Path(checkpoint_dir) / f"{scenario}-{id(object())}.sqlite",
        postmortem_folder=Path(checkpoint_dir),
        input_guardrail=EvalInputGuardrail(),
        router=EvalRouter(),
        investigation=investigation_for(scenario, prompts),
        memory=new_memory(),
        recorder_llm=FakeRecorderLLM(),
        resolver=resolver(),
    )
