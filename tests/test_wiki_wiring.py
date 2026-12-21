"""Consulta à documentação no enriquecimento: da `query_wiki` ao prompt dos especialistas."""

from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.runnables import RunnableLambda

from agent.memory import LongTermMemory
from agent.multiagent.adapters.langgraph import graph as graph_module
from agent.multiagent.adapters.langgraph import wiki as wiki_module
from agent.multiagent.adapters.langgraph.investigation import build_enrich_node, build_execute_node
from agent.multiagent.adapters.langgraph.specialists import _format_task_prompt
from agent.multiagent.infra.topology import TopologyGraph
from agent.settings import reset_settings_cache
from tests.entry_fakes import make_graph
from tests.investigation_fakes import FakeSpecialists, finding
from tests.test_multiagent_investigation import _call_message

EMBEDDINGS = DeterministicFakeEmbedding(size=16)
NOW = datetime(2026, 12, 1, 12, 0)
DOCUMENT = Document(
    page_content="O pedidos-api aceita no máximo 100 conexões simultâneas.",
    metadata={"title": "Limites do pedidos-api", "kind": "documentacao", "subject": "pedidos-api"},
)


class FakeIndex:
    """Índice com a interface do FAISS: devolve sempre o mesmo trecho, bem perto (score baixo)."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def similarity_search_with_score(self, query: str, k: int = 4, filter: Any = None):
        self.calls.append({"query": query, "k": k, "filter": filter})
        return [(DOCUMENT, 0.1)]


@pytest.fixture
def memory() -> LongTermMemory:
    return LongTermMemory(EMBEDDINGS, now=lambda: NOW)


@pytest.fixture
def local_index(tmp_path: Path, monkeypatch) -> FakeIndex:
    """Chave de embeddings e pasta do índice presentes; o FAISS real é trocado pelo falso."""
    (tmp_path / "index.faiss").write_bytes(b"")
    monkeypatch.setenv("PATHS__INDEX_DIR", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "chave-falsa")
    reset_settings_cache()
    index = FakeIndex()
    monkeypatch.setattr(wiki_module, "default_embeddings", lambda: EMBEDDINGS)
    monkeypatch.setattr(wiki_module, "load_index", lambda folder, embeddings: index)
    return index


def test_wiki_tool_is_off_without_an_embeddings_key(memory, tmp_path, monkeypatch) -> None:
    (tmp_path / "index.faiss").write_bytes(b"")
    monkeypatch.setenv("PATHS__INDEX_DIR", str(tmp_path))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    reset_settings_cache()
    assert wiki_module.build_wiki_tool(memory) is None


def test_wiki_tool_is_off_without_a_saved_index_or_memory(memory, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PATHS__INDEX_DIR", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "chave-falsa")
    reset_settings_cache()
    assert wiki_module.build_wiki_tool(memory) is None
    assert wiki_module.build_wiki_tool(None) is None


def test_wiki_context_is_filled_and_reaches_the_specialists_task(memory, local_index) -> None:
    tool = wiki_module.build_wiki_tool(memory)
    assert tool is not None
    enrich = build_enrich_node(TopologyGraph(), tool)
    state = enrich({"service": "pedidos-api", "masked_message": "limite de conexões"})
    assert "100 conexões simultâneas" in state["wiki_context"]
    assert local_index.calls[0]["k"] == 3  # retrieval.wiki_chunks_per_search
    specialists = FakeSpecialists({"data": [finding("data", "banco_lento", 0.5)]})
    build_execute_node(specialists.tools())(
        {**state, "supervisor_messages": [_call_message("call_data", "c1")]}
    )
    task = specialists.tasks["data"][0]
    assert "100 conexões simultâneas" in (task.wiki_context or "")
    assert "100 conexões simultâneas" in _format_task_prompt(task)


def test_enrich_keeps_going_when_the_wiki_tool_fails() -> None:
    class Broken:
        def invoke(self, args: Any) -> str:
            raise RuntimeError("índice fora do ar")

    update = build_enrich_node(TopologyGraph(), Broken())({"service": "pedidos-api"})  # type: ignore[arg-type]
    assert update["wiki_context"] == ""


def _capture_investigation(monkeypatch) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    def fake(llm: Any, scenario: Any, memory: Any, **options: Any) -> Any:
        seen.update(options)
        return RunnableLambda(lambda state: state)

    monkeypatch.setattr(graph_module, "build_default_investigation", fake)
    return seen


def test_build_graph_passes_the_wiki_tool_to_the_investigation(
    memory, local_index, monkeypatch
) -> None:
    seen = _capture_investigation(monkeypatch)
    make_graph(investigation=None, llm=MagicMock(), memory=memory)
    assert seen["wiki_tool"] is not None and seen["wiki_tool"].name == "query_wiki"


def test_build_graph_without_embeddings_key_runs_with_no_wiki_tool(memory, monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    seen = _capture_investigation(monkeypatch)
    make_graph(investigation=None, llm=RunnableLambda(lambda _: None), memory=memory)
    assert seen["wiki_tool"] is None


def test_default_investigation_hands_the_tool_to_the_enrich_node(monkeypatch) -> None:
    from unittest.mock import MagicMock

    captured: list[Any] = []
    original = graph_module.build_enrich_node

    def spy(topology: Any, wiki_tool: Any = None, **options: Any) -> Any:
        captured.append(wiki_tool)
        return original(topology, wiki_tool, **options)

    monkeypatch.setattr(graph_module, "build_enrich_node", spy)
    marker = MagicMock()
    graph_module.build_default_investigation(MagicMock(), wiki_tool=marker)
    assert captured == [marker]
