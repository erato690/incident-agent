"""Nó `writer`: post-mortem só com episódio confirmado da sessão."""

from datetime import datetime
from pathlib import Path

from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.messages import HumanMessage

from agent.memory import LongTermMemory
from agent.multiagent.adapters.langgraph.writing import (
    CATEGORY_WITHOUT_CONFIRMATION,
    NO_ANALYSIS_TEXT,
)
from agent.schemas import Episode
from tests.entry_fakes import FakeRouter, config, make_graph

SESSION = "sessao-1"


def _memory() -> LongTermMemory:
    return LongTermMemory(DeterministicFakeEmbedding(size=8))


def _episode(session_id: str = SESSION, origin: str = "engineer") -> Episode:
    return Episode(
        incident_id=session_id,
        session_id=session_id,
        service="pedidos-api",
        summary="pool esgotado",
        cause="pool de conexões esgotado",
        evidence="Connection is not available",
        origin=origin,
        created_at=datetime.now(),
    )


def _graph(tmp_path: Path, memory: LongTermMemory):
    return make_graph(
        router=FakeRouter(None),
        memory=memory,
        postmortem_folder=tmp_path / "pm",
        use_checkpointer=True,
        checkpoint_path=tmp_path / "c.sqlite",
    )


def _say(graph, text: str) -> dict:
    return graph.invoke({"messages": [HumanMessage(text)]}, config(SESSION))


def test_report_without_investigation_asks_for_one_and_writes_nothing(tmp_path: Path) -> None:
    state = _say(_graph(tmp_path, _memory()), "gera o post-mortem")
    assert state["fixed_response"]["text"] == NO_ANALYSIS_TEXT
    assert not (tmp_path / "pm").exists()


def test_report_without_confirmed_episode_asks_for_confirmation(tmp_path: Path) -> None:
    graph = _graph(tmp_path, _memory())
    _say(graph, "erro na pedidos-api")
    state = _say(graph, "gera o post-mortem")
    assert state["fixed_response"]["category"] == CATEGORY_WITHOUT_CONFIRMATION
    assert "Confirmado:" in state["fixed_response"]["text"]
    assert not (tmp_path / "pm").exists()


def test_report_with_confirmed_episode_saves_the_file(tmp_path: Path) -> None:
    memory = _memory()
    graph = _graph(tmp_path, memory)
    _say(graph, "erro na pedidos-api")
    memory._record_episode(_episode())
    state = _say(graph, "gera o post-mortem")
    files = list((tmp_path / "pm").glob("postmortem_*.md"))
    assert [f.name for f in files] == [f"postmortem_{SESSION}.md"]
    assert state["fixed_response"]["text"].startswith("Post-mortem gerado em")


def test_episode_of_another_session_does_not_unlock_the_report(tmp_path: Path) -> None:
    memory = _memory()
    graph = _graph(tmp_path, memory)
    _say(graph, "erro na pedidos-api")
    memory._record_episode(_episode("outra-sessao"))
    state = _say(graph, "gera o post-mortem")
    assert state["fixed_response"]["category"] == CATEGORY_WITHOUT_CONFIRMATION


def test_confirmation_of_a_previous_incident_does_not_unlock_the_next(tmp_path: Path) -> None:
    memory = _memory()
    graph = _graph(tmp_path, memory)
    _say(graph, "erro na pedidos-api")  # incidente A
    memory._record_episode(_episode())  # A confirmado
    _say(graph, "outro erro na pedidos-api")  # incidente B, sem confirmação
    state = _say(graph, "gera o post-mortem")
    assert state["fixed_response"]["category"] == CATEGORY_WITHOUT_CONFIRMATION
    assert not (tmp_path / "pm").exists()


def test_episode_not_confirmed_by_the_engineer_does_not_unlock_the_report(tmp_path: Path) -> None:
    memory = _memory()
    graph = _graph(tmp_path, memory)
    _say(graph, "erro na pedidos-api")
    memory._record_episode(_episode(origin="agent"))
    state = _say(graph, "gera o post-mortem")
    assert state["fixed_response"]["category"] == CATEGORY_WITHOUT_CONFIRMATION
