"""Duplas do subgrafo de investigação: especialistas, Supervisor, Testador, sínteses e Auditor."""

from collections.abc import Callable
from typing import Any

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langgraph.types import Command

from agent.multiagent.adapters.langgraph.agent_tool import AgentTool
from agent.multiagent.adapters.langgraph.consensus import make_debate_node
from agent.multiagent.adapters.langgraph.graph import build_investigation_graph
from agent.multiagent.adapters.langgraph.investigation import (
    build_complete_votes_node,
    build_dispatch_node,
    build_enrich_node,
    build_escalation_pause,
    build_execute_node,
    build_query_memory_node,
)
from agent.multiagent.adapters.langgraph.synthesis import build_review_node, build_synthesize_node
from agent.multiagent.adapters.langgraph.tester import build_local_tester
from agent.multiagent.contracts import (
    FAILURE_MODES,
    ChecksPlan,
    FalsifiableCheck,
    Finding,
    HumanResponse,
    ReviewedVote,
    Task,
)
from agent.multiagent.infra.topology import TopologyGraph
from agent.schemas import Audit, Hypothesis, IncidentAnalysis
from agent.shop import ShopSource

TOOL_NAMES = {
    "observability": "call_observability",
    "data": "call_data",
    "code": "call_code",
}


def finding(worker: str, hypothesis: str | None, confidence: float = 0.8, **extra: Any) -> Finding:
    data = {
        "worker": worker,
        "hypothesis": hypothesis,
        "confidence": confidence,
        "new_fact": True,
        "summary": f"{worker} viu {hypothesis}",
        **extra,
    }
    return Finding(**data)


class FakeSpecialists:
    """Um executor por especialista: achados em ordem (repete o último) e guarda as Tasks."""

    def __init__(self, script: dict[str, list[Finding | Exception]]) -> None:
        self.script = script
        self.tasks: dict[str, list[Task]] = {name: [] for name in TOOL_NAMES}

    def _executor(self, worker: str) -> Callable[[Task], Finding]:
        def run(task: Task) -> Finding:
            self.tasks[worker].append(task)
            items = self.script.get(worker) or [finding(worker, None, 0.0, new_fact=False)]
            item = items[min(len(self.tasks[worker]) - 1, len(items) - 1)]
            if isinstance(item, Exception):
                raise item
            return item

        return run

    def tools(self) -> dict[str, AgentTool]:
        return {
            name: AgentTool(
                worker=name,
                tool_name=tool,
                description_text=f"{name} specialist",
                executor=self._executor(name),
            )
            for name, tool in TOOL_NAMES.items()
        }


class FakeSupervisor:
    """LLM do Supervisor: roteiro de chamadas (nome da ferramenta ou None para parar)."""

    def __init__(self, *steps: str | None, repeat_last: bool = False) -> None:
        self.steps = list(steps)
        self.repeat_last = repeat_last
        self.bound: list[tuple[list[Any], dict[str, Any]]] = []
        self.prompts: list[list[Any]] = []
        self.count = 0

    def bind_tools(self, tools: list[Any], **kwargs: Any) -> RunnableLambda:
        self.bound.append((tools, kwargs))
        return RunnableLambda(self._answer)

    def _answer(self, messages: Any) -> AIMessage:
        self.prompts.append(list(messages))
        index = self.count
        self.count += 1
        if index >= len(self.steps):
            index = len(self.steps) - 1 if self.repeat_last else None
        name = self.steps[index] if index is not None else None
        if name is None:
            return AIMessage(content="coleta suficiente")
        args = {"goal": f"investigar {name}"}
        return AIMessage(
            content="", tool_calls=[{"name": name, "args": args, "id": f"call-{self.count}"}]
        )


class FakePlanner:
    """LLM do Testador: devolve as checagens da hipótese pedida no prompt."""

    def __init__(self, checks: dict[str, list[FalsifiableCheck]]) -> None:
        self.checks = checks

    def with_structured_output(self, schema: Any, **kwargs: Any) -> RunnableLambda:
        def respond(prompt: Any) -> ChecksPlan:
            text = prompt.to_string()
            name = next(key for key in self.checks if f"Hypothesis: {key}" in text)
            return ChecksPlan(hypothesis="banco_lento", checks=self.checks[name])

        return RunnableLambda(respond)


class FakeDebate:
    """LLM do debate: cada especialista revisa para o voto programado (ou mantém o voto)."""

    def __init__(self, revised: dict[str, ReviewedVote]) -> None:
        self.revised = revised

    def with_structured_output(self, schema: Any, **kwargs: Any) -> "FakeDebate":
        return self

    def invoke(self, messages: Any) -> ReviewedVote:
        system = messages[0].content
        worker = next(w for w in TOOL_NAMES if f"the {w} specialist" in system)
        return self.revised[worker]


class FakeSynth:
    """Sintetizador falso: categoria e resumo vêm da hipótese do veredito no prompt."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def with_structured_output(self, schema: Any, **kwargs: Any) -> RunnableLambda:
        def respond(value: Any) -> IncidentAnalysis:
            text = value.to_string()
            self.prompts.append(text)
            tester = text.split("Tester verdict: ")[1].split("\nReviewer")[0]
            mode = next((m for m in FAILURE_MODES if m in tester), "banco_lento")
            return analysis(category=mode, summary=f"Causa apontada pelo Testador: {mode}")

        return RunnableLambda(respond)


def analysis(**overrides: Any) -> IncidentAnalysis:
    data = {
        "severity": "alta",
        "category": "banco_lento",
        "service": "pedidos-api",
        "summary": "Operação lenta no banco",
        "hypotheses": [Hypothesis(cause="banco lento", confidence=0.8, evidence="lock wait")],
        "next_steps": ["acompanhar a reindexação"],
    }
    return IncidentAnalysis(**{**data, **overrides})


class FakeAuditor:
    """Auditor falso: devolve as auditorias em ordem (repete a última)."""

    def __init__(self, *verdicts: bool) -> None:
        self.verdicts = verdicts
        self.calls = 0

    def runnable(self) -> RunnableLambda:
        def run(_: Any) -> Audit:
            approved = self.verdicts[min(self.calls, len(self.verdicts) - 1)]
            self.calls += 1
            return Audit(approved=approved, reasons=[] if approved else ["fato sem fonte"])

        return RunnableLambda(run)


def build_graph(
    scenario: str,
    specialists: FakeSpecialists,
    supervisor: FakeSupervisor,
    planner: FakePlanner,
    *,
    debate: FakeDebate | None = None,
    auditor: FakeAuditor | None = None,
    memory: Any = None,
    synth: FakeSynth | None = None,
    checkpointer: Any = None,
    pause_screen: Any = None,
    tester: Any = None,
):
    """Subgrafo de investigação completo com tudo falso e o cenário gravado; `pause_screen` é a
    triagem do texto da pausa de escalada (None = só o padrão fixo de injeção); `tester` é o nó do
    Testador já construído (None = `build_local_tester`, sem A2A)."""
    tools = specialists.tools()
    return build_investigation_graph(
        enrich=build_enrich_node(TopologyGraph()),
        dispatch=build_dispatch_node(supervisor, tools),
        execute=build_execute_node(tools),
        query_memory=build_query_memory_node(memory),
        complete_votes=build_complete_votes_node(tools),
        debate=make_debate_node(debate or FakeDebate({})),
        tester=tester or build_local_tester(planner, ShopSource.recorded(scenario)),
        synthesize=build_synthesize_node(synth or FakeSynth()),
        review=build_review_node(auditor=(auditor or FakeAuditor(True)).runnable()),
        escalation_pause=build_escalation_pause(pause_screen),
        checkpointer=checkpointer,
    )


def answer(option: str, text: str | None = None, who: str = "eng-1") -> dict[str, Any]:
    """Valor de `Command(resume=...)`: a resposta do engenheiro a uma pausa."""
    return HumanResponse(option=option, text=text, who=who).model_dump()  # type: ignore[arg-type]


def run_with_answers(graph: Any, state: dict[str, Any], *answers: dict[str, Any]) -> dict[str, Any]:
    """Roda o grafo (com checkpointer) e responde a cada pausa, em ordem; devolve o último
    resultado, que traz `__interrupt__` se ainda sobrar pausa."""
    config = {"configurable": {"thread_id": "t"}}
    result = graph.invoke(state, config)
    for reply in answers:
        assert "__interrupt__" in result, "o grafo terminou antes de usar todas as respostas"
        result = graph.invoke(Command(resume=reply), config)
    return result


def initial_state(service: str, message: str = "incidente em andamento") -> dict[str, Any]:
    return {"masked_message": message, "service": service, "window": None}
