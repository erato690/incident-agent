"""Ações sugeridas no grafo padrão: o índice dos runbooks chega ao Sintetizador."""

from typing import Any
from unittest.mock import MagicMock

import pytest
from langchain_core.documents import Document
from langchain_core.runnables import RunnableLambda

from agent.memory import LongTermMemory
from agent.multiagent.adapters.langgraph import graph as graph_module
from agent.multiagent.adapters.langgraph import wiki as wiki_module
from agent.multiagent.adapters.langgraph.synthesis import build_synthesize_node
from agent.schemas import ActionList, SuggestedAction
from tests.entry_fakes import make_graph
from tests.test_multiagent_synthesis import FakeSynthLlm, _analysis, _state

RUNBOOK = Document(
    page_content="Restaurar o pool_max anterior.",
    metadata={"title": "Runbook do pool", "kind": "runbook"},
)


class FakeRunbookIndex:
    """Índice com a interface do FAISS: devolve sempre o mesmo runbook e guarda os filtros."""

    def __init__(self) -> None:
        self.filters: list[Any] = []

    def similarity_search_with_score(self, query: str, k: int = 4, filter: Any = None):
        self.filters.append(filter)
        return [(RUNBOOK, 0.1)]


class FakeActionLlm:
    def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:
        action = SuggestedAction(action="Restaurar pool_max", reason="diff", risk="low")
        return RunnableLambda(lambda _: ActionList(actions=[action]))


def _capture_investigation(monkeypatch) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    def fake(llm: Any, scenario: Any, memory: Any, **options: Any) -> Any:
        seen.update(options)
        return RunnableLambda(lambda state: state)

    monkeypatch.setattr(graph_module, "build_default_investigation", fake)
    return seen


@pytest.fixture
def memory() -> LongTermMemory:
    return MagicMock()


def test_build_graph_gives_the_synthesizer_an_action_tool_and_actions_come_out(
    memory, monkeypatch
) -> None:
    index = FakeRunbookIndex()
    monkeypatch.setattr(wiki_module, "local_index", lambda folder=None: index)
    seen = _capture_investigation(monkeypatch)
    make_graph(investigation=None, llm=FakeActionLlm(), memory=memory)
    tool = seen["action_tool"]
    assert tool is not None and tool.name == "suggest_action"
    node = build_synthesize_node(FakeSynthLlm(_analysis()), tool)
    actions = node(_state())["analysis"]["suggested_actions"]
    assert [a["action"] for a in actions] == ["Restaurar pool_max"]
    assert index.filters == [{"kind": "runbook"}]


def test_build_graph_loads_the_index_once_for_wiki_and_actions(memory, monkeypatch) -> None:
    loads: list[int] = []

    def local_index(folder: Any = None) -> FakeRunbookIndex:
        loads.append(1)
        return FakeRunbookIndex()

    monkeypatch.setattr(wiki_module, "local_index", local_index)
    seen = _capture_investigation(monkeypatch)
    make_graph(investigation=None, llm=FakeActionLlm(), memory=memory)
    assert seen["wiki_tool"] is not None and seen["action_tool"] is not None
    assert loads == [1]


def test_build_graph_without_an_index_runs_with_no_action_tool(memory, monkeypatch) -> None:
    monkeypatch.setattr(wiki_module, "local_index", lambda folder=None: None)
    seen = _capture_investigation(monkeypatch)
    make_graph(investigation=None, llm=FakeActionLlm(), memory=memory)
    assert seen["action_tool"] is None and seen["wiki_tool"] is None


def test_default_investigation_hands_the_action_tool_to_the_synthesizer(monkeypatch) -> None:
    captured: list[Any] = []
    original = graph_module.build_synthesize_node

    def spy(llm: Any, action_tool: Any = None) -> Any:
        captured.append(action_tool)
        return original(llm, action_tool)

    monkeypatch.setattr(graph_module, "build_synthesize_node", spy)
    marker = MagicMock()
    graph_module.build_default_investigation(MagicMock(), action_tool=marker)
    graph_module.build_default_investigation(MagicMock())
    assert captured == [marker, None]
