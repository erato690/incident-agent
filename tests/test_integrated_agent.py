"""Agente integrado com fakes: registro, post-mortem, query_sql e agente clássico."""

from datetime import datetime
from pathlib import Path

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.runnables import RunnableLambda

from agent.integrated_agent import (
    CATEGORY_WITHOUT_CONFIRMATION,
    NO_ANALYSIS_TEXT,
    IntegratedAgent,
    build_classic_agent,
    build_integrated_agent,
)
from agent.memory import LongTermMemory
from agent.retrieval import build_index, load_index
from agent.schemas import (
    Episode,
    InvestigationResult,
    MemoryResolution,
    NluAnalysis,
    TrajectoryStep,
)
from agent.sql import SqlDatabase
from scripts.build_sqlite import build
from tests.fakes import call, script
from tests.test_routing import ANALYSIS

DOCS = Path(__file__).resolve().parent.parent / "dados" / "documentos"
STEP = TrajectoryStep(tool_name="search_logs", arguments={"service": "x"}, duration_ms=1, size=9)


def _nlu(input_data):
    text = input_data["message"].lower()
    intent = "generate_report" if "post-mortem" in text else "investigate_error"
    return NluAnalysis(intent=intent, service="pagamentos-api")


def _investigation(input_data):
    return InvestigationResult(analysis=ANALYSIS, trajectory=[STEP])


@pytest.fixture
def agent(tmp_path):
    embeddings = DeterministicFakeEmbedding(size=64)
    build_index(embeddings, tmp_path / "index", DOCS)
    return build_integrated_agent(
        script("ok"),
        embeddings=embeddings,
        index=load_index(tmp_path / "index", embeddings),
        database=SqlDatabase(build(tmp_path / "i.db")),
        memory=LongTermMemory(embeddings, tmp_path / "memoria.json"),
        auditor=False,
        evaluate_relevance=False,
        postmortem_folder=tmp_path / "saida",
        nlu=RunnableLambda(_nlu),
        investigation=RunnableLambda(_investigation),
    )


def test_factory_returns_integrated_agent(agent):
    assert isinstance(agent, IntegratedAgent)
    assert agent.turn_log.list_all() == []


def test_turn_investigates_and_records_turn_log(agent):
    session = agent.open_session("pool_esgotado", "INC-1")
    response = agent.turn(session, "pagamentos-api com NullPointerException")
    assert response.route == "investigation"
    (turn,) = agent.turn_log.list_all(session.session_id)
    assert turn.route == "investigation" and turn.scenario == "pool_esgotado"
    assert turn.incident_id == "INC-1" and turn.tools == ["search_logs"]
    assert turn.duration_ms >= 0 and session.turns == 1


def test_postmortem_without_confirmed_cause_does_not_generate_and_asks_confirmation(
    agent, tmp_path
):
    session = agent.open_session("pool_esgotado")
    agent.turn(session, "pagamentos-api com NullPointerException")
    response = agent.turn(session, "gere o post-mortem")
    assert response.route == "fixed" and response.fixed.category == CATEGORY_WITHOUT_CONFIRMATION
    assert not (tmp_path / "saida").exists()
    text = response.fixed.text
    assert "falta confirmar a causa" in text and ANALYSIS.hypotheses[0].cause in text
    assert "Confirmado:" in text and "?" in text


def _confirm(agent, session):
    agent.memory.record_episode(
        Episode(
            incident_id=session.session_id,
            session_id=session.session_id,
            service="pagamentos-api",
            summary="Cupom nulo",
            cause="cupom nulo no checkout",
            origin="engineer",
            created_at=datetime.now(),
        ),
        RunnableLambda(lambda _: MemoryResolution(action="insert_new", reason="new_item")),
    )


def test_postmortem_with_confirmed_cause_generates_file(agent, tmp_path):
    session = agent.open_session("pool_esgotado")
    agent.turn(session, "pagamentos-api com NullPointerException")
    _confirm(agent, session)
    response = agent.turn(session, "gere o post-mortem")
    assert response.fixed.category == "generate_report"
    file = tmp_path / "saida" / f"postmortem_{session.session_id}.md"
    assert file.exists() and str(file) in response.fixed.text
    content = file.read_text(encoding="utf-8")
    assert "causa não confirmada" not in content and "## Lições aprendidas" in content


def test_postmortem_uses_confirmed_episode(agent, tmp_path):
    session = agent.open_session("pool_esgotado")
    agent.turn(session, "pagamentos-api com NullPointerException")
    _confirm(agent, session)
    response = agent.turn(session, "gere o post-mortem")
    assert "Causa confirmada: cupom nulo no checkout" in response.fixed.text


def test_postmortem_without_investigation(agent, tmp_path):
    session = agent.open_session("pool_esgotado")
    response = agent.turn(session, "gere o post-mortem")
    assert response.fixed.text == NO_ANALYSIS_TEXT
    assert not (tmp_path / "saida").exists()


def test_query_sql_is_in_tools(agent):
    names = [f.name for f in agent.tools("pool_esgotado")]
    assert "query_sql" in names and "search_logs" in names
    sql = next(f for f in agent.tools("pool_esgotado") if f.name == "query_sql")
    assert "incidentes(" in sql.description


def test_sql_rule_only_with_the_tool(agent):
    from agent.react_agent import build_agent_system

    tools = agent.tools("pool_esgotado")
    assert "SQL rule" in build_agent_system(tools)
    without = [f for f in tools if f.name != "query_sql"]
    assert "SQL rule" not in build_agent_system(without)


def test_classic_agent_builds_and_invokes(agent):
    tools = agent.tools("pool_esgotado")
    model_name = script(
        call("query_sql", {"query": "SELECT COUNT(*) FROM incidentes"}), "Há incidentes."
    )
    executor = build_classic_agent(model_name, tools)
    output_value = executor.invoke({"input": "Quantos incidentes?"})
    assert output_value["output"] == "Há incidentes."
    assert output_value["intermediate_steps"][0][0].tool == "query_sql"


def test_postmortem_ignores_response_that_only_queried_sql(agent, tmp_path):
    """Pergunta de histórico (só query_sql) não substitui a investigação do incidente."""
    from agent.schemas import IncidentAnalysis

    session = agent.open_session("pool_esgotado")
    agent.turn(session, "pagamentos-api com NullPointerException")
    only_sql = InvestigationResult(
        analysis=IncidentAnalysis.model_validate(
            {**ANALYSIS.model_dump(exclude={"suggested_actions"}), "summary": "contagem do SQL"}
        ),
        trajectory=[STEP.model_copy(update={"tool_name": "query_sql"})],
    )
    agent._store(session, FakeTurnResponse.from_(only_sql))
    _confirm(agent, session)
    text = agent.turn(session, "gere o post-mortem").fixed.text
    assert "contagem do SQL" not in text and ANALYSIS.summary in text


class FakeTurnResponse:
    @staticmethod
    def from_(result):
        from agent.schemas import ModerationResult, NluAnalysis, TurnResponse

        return TurnResponse(
            route="investigation",
            moderation=ModerationResult(status="ok"),
            nlu=NluAnalysis(intent="investigate_error", service="pagamentos-api"),
            analysis=result.analysis,
            trajectory=result.trajectory,
        )


def test_postmortem_finds_confirmed_cause_in_other_service(agent):
    """Confirmação que o NLU atribuiu a outro serviço (ex.: o fornecedor) vale para a sessão."""
    session = agent.open_session("pool_esgotado")
    agent.turn(session, "pagamentos-api com NullPointerException")
    agent.memory.record_episode(
        Episode(
            incident_id=session.session_id,
            session_id=session.session_id,
            service="PagaFácil",
            summary="Limite excedido",
            cause="limite de requisições excedido",
            origin="engineer",
            created_at=datetime.now(),
        ),
        RunnableLambda(lambda _: MemoryResolution(action="insert_new", reason="new_item")),
    )
    response = agent.turn(session, "gere o post-mortem")
    assert response.fixed.category == "generate_report"
    assert "limite de requisições excedido" in response.fixed.text


def _record_in(agent, session_key, service, archive=False):
    result = agent.memory.record_episode(
        Episode(
            incident_id=session_key,
            session_id=session_key,
            service=service,
            summary="r",
            cause="causa x",
            origin="engineer",
            created_at=datetime.now(),
        ),
        RunnableLambda(lambda _: MemoryResolution(action="insert_new", reason="new_item")),
    )
    if archive:
        agent.memory._update_metadata(result.episode.memory_id, status="archived")


def test_fallback_ignores_episode_from_other_session(agent):
    session = agent.open_session("pool_esgotado")
    agent.turn(session, "pagamentos-api com NullPointerException")
    _record_in(agent, "outra-sessao", "PagaFácil")
    response = agent.turn(session, "gere o post-mortem")
    assert response.fixed.category == CATEGORY_WITHOUT_CONFIRMATION


def test_fallback_ignores_archived_episode(agent):
    session = agent.open_session("pool_esgotado")
    agent.turn(session, "pagamentos-api com NullPointerException")
    _record_in(agent, session.session_id, "PagaFácil", archive=True)
    response = agent.turn(session, "gere o post-mortem")
    assert response.fixed.category == CATEGORY_WITHOUT_CONFIRMATION
