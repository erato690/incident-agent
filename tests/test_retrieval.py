"""Recuperação sobre FAISS: corpus real, embeddings falsos, índice em pasta temporária."""

from pathlib import Path

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.messages import ToolMessage

from agent import retrieval
from agent.retrieval import (
    build_index,
    build_retrieval_agent,
    build_retrieval_tool,
    load_documents,
    load_index,
    retriever_comparison_tool,
    search_with_score,
    split,
)
from agent.settings import get_settings
from agent.tools import PREFIX
from tests.fakes import call, script

DIR = Path(__file__).resolve().parent.parent / "dados" / "documentos"


@pytest.fixture
def embeddings():
    return DeterministicFakeEmbedding(size=64)


@pytest.fixture
def index(embeddings, tmp_path):
    build_index(embeddings, tmp_path / "index", DIR)
    return load_index(tmp_path / "index", embeddings)


def test_loads_ten_documents_with_metadata():
    docs = load_documents(DIR)
    assert len(docs) == 10
    assert {d.metadata["kind"] for d in docs} == {"runbook", "documentacao"}
    assert sum(d.metadata["kind"] == "runbook" for d in docs) == 8
    for d in docs:
        assert d.metadata["title"] and d.metadata["service"] and d.metadata["subject"]
        assert d.metadata["file"].endswith(".md")
        assert "---" not in d.page_content.splitlines()[0]


def test_header_not_in_text():
    docs = load_documents(DIR)
    assert all("tipo:" not in d.page_content for d in docs)


def test_pool_runbook_does_not_use_raw_question_words():
    pool = next(d for d in load_documents(DIR) if "pool" in d.metadata["file"])
    text = pool.page_content.lower()
    assert not any(p in text for p in ("travando", "travado", "site", "lento"))


def test_split_preserves_metadata():
    chunks = split(load_documents(DIR))
    assert len(chunks) >= 10
    assert all("title" in p.metadata for p in chunks)


def test_index_round_trip(embeddings, tmp_path):
    build_index(embeddings, tmp_path / "i", DIR)
    assert (tmp_path / "i" / "index.faiss").exists()
    loaded = load_index(tmp_path / "i", embeddings)
    results_list = search_with_score(loaded, "pool de conexões", k=3)
    assert len(results_list) == 3
    assert all(isinstance(score, float) for _, score in results_list)


def test_missing_index_gives_clear_error(embeddings, tmp_path):
    with pytest.raises(FileNotFoundError, match="scripts/build_index.py"):
        load_index(tmp_path / "nao_existe", embeddings)


def test_filter_by_kind(index):
    results_list = search_with_score(index, "limit", k=5, filter_spec={"kind": "documentacao"})
    assert results_list
    assert {doc.metadata["kind"] for doc, _ in results_list} == {"documentacao"}


def test_tool_returns_title_kind_and_score(index):
    tool_name = build_retrieval_tool(index, threshold=1e6)
    output_value = tool_name.invoke({"query": "limite de requisições"})
    assert output_value.startswith(PREFIX)
    assert "tipo:" in output_value and "score" in output_value.lower()
    assert "sem cobertura" not in output_value.lower()


def test_tool_declares_no_coverage_with_low_threshold(index):
    tool_name = build_retrieval_tool(index, threshold=0.0)
    output_value = tool_name.invoke({"query": "qualquer coisa"})
    assert "sem cobertura" in output_value.lower()


def test_tool_filters_by_kind(index):
    tool_name = build_retrieval_tool(index, threshold=1e6)
    output_value = tool_name.invoke({"query": "limit", "kind": "documentacao"})
    assert "tipo: runbook" not in output_value


def test_default_threshold_is_the_course_one():
    assert get_settings().retrieval.no_coverage_threshold == 1.15


def test_agent_calls_search_documentation(index):
    model_name = script(
        call("search_documentation", {"query": "connection pool exhausted"}),
        "Sem cobertura suficiente.",
    )
    agent = build_retrieval_agent(model_name, index)
    result = agent.invoke({"messages": [("user", "o site está travando")]})
    observations = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(observations) == 1 and observations[0].name == "search_documentation"
    assert result["messages"][-1].content == "Sem cobertura suficiente."


def test_agent_prompt_ends_in_portuguese():
    assert retrieval.SYSTEM_RETRIEVAL.endswith("Always answer in Brazilian Portuguese.")
    assert "query transformation" in retrieval.SYSTEM_RETRIEVAL


def test_comparison_retriever(index):
    tool_name = retriever_comparison_tool(index)
    assert tool_name.name == "search_documentation_retriever"
    assert "pool" in tool_name.invoke({"query": "pool de conexões esgotado"}).lower()
