"""Grafos do topo com tudo falso, para os testes de streaming e da interface web."""

from pathlib import Path
from typing import Any, TypedDict

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from agent.multiagent.contracts import FalsifiableCheck
from agent.schemas import IncidentAnalysis
from tests.entry_fakes import make_graph
from tests.investigation_fakes import (
    FakePlanner,
    FakeSpecialists,
    FakeSupervisor,
    FakeSynth,
    build_graph,
    finding,
)


class InnerState(TypedDict, total=False):
    text: str


OBS, DATA = "call_observability", "call_data"
GATEWAY = FalsifiableCheck(
    description_text="gateway 503", kind="log_contains", service="pagamentos-api", target="503"
)
WRONG_LOG = FalsifiableCheck(
    description_text="no such log",
    kind="log_contains",
    service="pedidos-api",
    target="texto que não existe",
)


class StreamingSynth(FakeSynth):
    """Sintetizador que passa por um modelo de chat falso, para o `messages` ter tokens."""

    def with_structured_output(self, schema: Any, **kwargs: Any) -> RunnableLambda:
        inner = super().with_structured_output(schema, **kwargs)

        def respond(value: Any) -> Any:
            words = iter([AIMessage(content="Redigindo causa apontada")])
            GenericFakeChatModel(messages=words).invoke("redija")
            return inner.invoke(value)

        return RunnableLambda(respond)


def gateway_graph(
    tmp_path: Path,
    *,
    synth: FakeSynth | None = None,
    specialists: FakeSpecialists | None = None,
    **options: Any,
):
    """Investigação aprovada pelo Testador; `options` vão ao `make_graph` (ex.: guardrail)."""
    specialists = specialists or FakeSpecialists(
        {"observability": [finding("observability", "dependencia_externa", 0.9)]}
    )
    investigation = build_graph(
        "gateway_fora",
        specialists,
        FakeSupervisor(OBS, None),
        FakePlanner({"dependencia_externa": [GATEWAY]}),
        synth=synth or StreamingSynth(),
    )
    return make_graph(
        investigation=investigation,
        use_checkpointer=True,
        checkpoint_path=tmp_path / "c.sqlite",
        **options,
    )


class FixedSynth(FakeSynth):
    """Sintetizador que devolve sempre a análise dada, para testar o que sai do servidor."""

    def __init__(self, analysis: IncidentAnalysis) -> None:
        super().__init__()
        self.analysis = analysis

    def with_structured_output(self, schema: Any, **kwargs: Any) -> RunnableLambda:
        return RunnableLambda(lambda _: self.analysis)


class SpecialistGraphs(FakeSpecialists):
    """Especialistas que rodam um subgrafo compilado de verdade, com nós internos próprios."""

    INTERNAL = ("agent", "tools", "structure", "reflect", "model", "make_plan", "execute")

    def _executor(self, worker: str):
        inner = super()._executor(worker)
        graph = self._internal_graph()

        def run(task: Any) -> Any:
            graph.invoke({"text": task.goal})
            return inner(task)

        return run

    def _internal_graph(self) -> Any:
        builder = StateGraph(InnerState)
        names = self.INTERNAL
        for name in names:
            builder.add_node(name, lambda state: {})
        builder.add_edge(START, names[0])
        for first, second in zip(names, names[1:], strict=False):
            builder.add_edge(first, second)
        builder.add_edge(names[-1], END)
        return builder.compile()


def pool_graph(tmp_path: Path):
    """Testador reprova duas vezes: a investigação escala e pausa para o engenheiro."""
    specialists = FakeSpecialists(
        {n: [finding(n, "pool_conexoes", 0.8)] for n in ("observability", "data", "code")}
    )
    investigation = build_graph(
        "pool_esgotado",
        specialists,
        FakeSupervisor(OBS, None, DATA, None),
        FakePlanner({"pool_conexoes": [WRONG_LOG]}),
        checkpointer=MemorySaver(),
    )
    return make_graph(
        investigation=investigation,
        use_checkpointer=True,
        checkpoint_path=tmp_path / "c.sqlite",
    )
