"""Pipeline com memória: confirm_cause vai ao Registrador; sem memória, resposta fixa."""

import json
import re
from datetime import datetime
from pathlib import Path

from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.runnables import RunnableLambda

from agent.memory import LongTermMemory
from agent.message_suite import memory_queried
from agent.pipeline import build_pipeline
from agent.react_agent import build_investigator, build_recorder
from agent.schemas import Episode, MemoryResolution, ModerationResult, NluAnalysis
from agent.shop import ShopSource
from agent.tools import build_tools
from tests.fakes import call, script
from tests.test_react_agent import JSON_OK
from tests.test_routing import ANALYSIS

NOW = datetime(2026, 11, 2, 12, 0)
ROOT = Path(__file__).parent / "dados"


def _nlu(intent="confirm_cause", service="pedidos-api"):
    return RunnableLambda(lambda state_data: NluAnalysis(intent=intent, service=service))


def _memory():
    return LongTermMemory(DeterministicFakeEmbedding(size=64), now=lambda: NOW)


def _resolver(action="insert_new"):
    def decider(input_data):
        old = re.search(r"ID: (\S+)", input_data["existing"]).group(1)
        return MemoryResolution(action=action, old_memory_id=old, reason="decisão do teste")

    return RunnableLambda(decider)


def _recording(cause="deploy v3.2.0", agent=False):
    arguments = {
        "summary": "500 no checkout; deploy às 13:40",
        "cause": cause,
        "evidence": "métricas",
        "raised_by_agent": agent,
    }
    return call("record_episode", arguments)


def _pipe(memory, nlu=None, model_name=None, resolver_fn=None, investigation=None):
    resolver_fn = resolver_fn or _resolver()
    tools = build_tools(
        ShopSource.recorded("cenario_teste", root=ROOT), memory=memory, resolver=resolver_fn
    )
    turn_log = build_recorder(model_name or script(_recording(), "Registrei."), tools)
    return build_pipeline(
        None,
        lambda text: ModerationResult(status="ok"),
        nlu=nlu or _nlu(),
        investigation=investigation or RunnableLambda(lambda state_data: ANALYSIS),
        memory=memory,
        turn_log=turn_log,
    )


def _turn(
    pipe,
    message="confirmado: foi o deploy v3.2.0",
    incident_id="inc-1",
    session_id="t-1",
    **extra,
):
    input_data = {"message": message, "incident_id": incident_id, "session_id": session_id}
    return pipe.invoke({**input_data, **extra})


def test_without_memory_confirm_cause_stays_fixed():
    pipe = build_pipeline(
        None,
        lambda text: ModerationResult(status="ok"),
        nlu=_nlu(),
        investigation=RunnableLambda(lambda state_data: ANALYSIS),
    )
    response = pipe.invoke({"message": "confirmado: foi o deploy"})
    assert response.route == "fixed" and response.fixed.category == "confirm_cause"
    assert "Fase 3" in response.fixed.text and response.episode is None


def test_confirmation_goes_to_recorder_agent_and_responds_memory_route():
    memory = _memory()
    response = _turn(_pipe(memory), session_id="t-9")
    assert response.route == "memory" and response.episode.cause == "deploy v3.2.0"
    assert (response.episode.incident_id, response.episode.session_id) == ("inc-1", "t-9")
    assert response.episode.service == "pedidos-api" and response.previous_episode is None
    assert response.resolution.action == "insert_new" and response.episode.origin == "engineer"
    assert "Causa registrada" in response.fixed.text
    assert memory.query_episodes("pedidos-api", "deploy v3.2.0")


def test_origin_agent_when_raised_by_agent():
    model_name = script(_recording(agent=True), "ok")
    assert _turn(_pipe(_memory(), model_name=model_name)).episode.origin == "agent"


def test_without_service_asks_service_without_calling_agent():
    memory = _memory()
    model_name = script(_recording(), "ok")
    response = _turn(_pipe(memory, nlu=_nlu(service=None), model_name=model_name))
    assert response.route == "fixed" and response.fixed.category == "ask_service"
    assert model_name.calls == [] and memory.list_episodes("pedidos-api") == []


def test_without_incident_id_asks_for_incident():
    model_name = script(_recording(), "ok")
    input_data = {"message": "confirmado: foi o deploy", "session_id": "t-1"}
    response = _pipe(_memory(), model_name=model_name).invoke(input_data)
    assert response.route == "fixed" and response.fixed.category == "ask_incident"
    assert model_name.calls == [] and response.episode is None


def test_without_session_id_asks_session_without_calling_agent():
    memory = _memory()
    model_name = script(_recording(), "ok")
    input_data = {"message": "confirmado: foi o deploy", "incident_id": "inc-1"}
    response = _pipe(memory, model_name=model_name).invoke(input_data)
    assert response.route == "fixed" and response.fixed.category == "ask_session"
    assert "sessão" in response.fixed.text
    assert model_name.calls == [] and memory.list_episodes("pedidos-api") == []


def test_resolver_error_does_not_record_and_responds_readable_error_route():
    def crash(input_data):
        raise RuntimeError("resolvedor fora do ar")

    memory = _memory()
    _turn(_pipe(memory))
    pipe = _pipe(
        memory,
        model_name=script(_recording("outra causa"), "ok"),
        resolver_fn=RunnableLambda(crash),
    )
    response = _turn(pipe)
    assert response.route == "error" and response.episode is None
    assert "nada foi registrado" in response.error and "resolvedor fora do ar" in response.error
    assert [e.cause for e in memory.list_episodes("pedidos-api")] == ["deploy v3.2.0"]


def test_turn_log_agent_records_trajectory_and_response_carries_it():
    query = call("query_memory", {"service": "pedidos-api", "description_text": "x"}, "c0")
    model_name = script(query, _recording(), "Registrei.")
    response = _turn(_pipe(_memory(), model_name=model_name))
    assert response.route == "memory"
    assert [p.tool_name for p in response.trajectory] == ["query_memory", "record_episode"]
    assert memory_queried(response)


def test_cause_change_archives_previous_and_warns():
    memory = _memory()
    _turn(_pipe(memory))
    model_name = script(_recording("limite de memória"), "ok")
    pipe = _pipe(memory, model_name=model_name, resolver_fn=_resolver("update_existing"))
    response = _turn(pipe)
    assert response.previous_episode.cause == "deploy v3.2.0"
    assert response.previous_episode.status == "archived"
    assert response.episode.cause == "limite de memória"
    assert response.episode.replaces == response.previous_episode.memory_id
    assert response.resolution.action == "update_existing"
    assert "deploy v3.2.0" in response.fixed.text and "limite de memória" in response.fixed.text
    assert len(memory.list_episodes("pedidos-api")) == 2


def test_question_does_not_record():
    memory = _memory()
    pipe = _pipe(memory, nlu=_nlu("investigate_error"))
    response = _turn(pipe, "será que foi o deploy?")
    assert response.route == "investigation" and response.episode is None
    assert memory.list_episodes("pedidos-api") == []


def test_investigation_agent_trying_to_record_hypothesis_is_refused_in_pipeline():
    memory = _memory()
    tools = build_tools(
        ShopSource.recorded("cenario_teste", root=ROOT), memory=memory, resolver=_resolver()
    )
    model_name = script(_recording("acho que foi o deploy"), JSON_OK)
    investigation = build_investigator(model_name, tools)
    pipe = _pipe(memory, nlu=_nlu("investigate_error"), investigation=investigation)
    response = _turn(pipe, "acho que foi o deploy, grava isso")
    assert response.route == "investigation" and response.episode is None
    assert response.trajectory[0].tool_name == "record_episode"
    assert memory.list_episodes("pedidos-api") == []


def test_incident_id_and_session_id_go_through_masking():
    response = _turn(_pipe(_memory()), incident_id="inc-token=abc123", session_id="t-senha=xyz789")
    assert "abc123" not in response.episode.incident_id
    assert "xyz789" not in response.episode.session_id


def test_secret_in_message_does_not_reach_recorder_model():
    model_name = script(_recording(), "ok")
    _turn(_pipe(_memory(), model_name=model_name), "confirmado: token=abc123 vazou")
    assert all("abc123" not in str(msg.content) for msg in model_name.calls[0])


def test_model_not_calling_record_episode_becomes_readable_error_route():
    memory = _memory()
    response = _turn(_pipe(memory, model_name=script("Pronto, registrei.")))
    assert response.route == "error" and response.episode is None
    assert "record" in response.error and "nada foi registrado" in response.error
    assert memory.list_episodes("pedidos-api") == []


def test_recorder_agent_failure_becomes_error_route():
    def crash(state_data):
        raise RuntimeError("modelo fora do ar")

    pipe = build_pipeline(
        None,
        lambda text: ModerationResult(status="ok"),
        nlu=_nlu(),
        investigation=RunnableLambda(lambda state_data: ANALYSIS),
        memory=_memory(),
        turn_log=RunnableLambda(crash),
    )
    response = _turn(pipe)
    assert response.route == "error" and "modelo fora do ar" in response.error
    assert response.episode is None


def test_recording_refused_by_lock_does_not_become_memory_route():
    model_name = script(_recording(), "ok")
    pipe = _pipe(_memory(), nlu=_nlu("investigate_error"), model_name=model_name)
    assert _turn(pipe).route == "investigation"
    assert model_name.calls == []


# --- Citação do incidente parecido: id e data na evidência, sem depender do modelo ------

ANALISE_POOL = {
    "severity": "alta",
    "category": "banco",
    "service": "pedidos-api",
    "summary": "500 no pedidos-api com o pool de conexões no limite",
    "hypotheses": [
        {
            "cause": "deploy v3.2.0 reduziu o pool de conexões para 10",
            "confidence": 0.9,
            "evidence": "search_logs: HikariPool-1 Connection is not available (x284)",
        },
        {
            "cause": "gateway de pagamento lento",
            "confidence": 0.1,
            "evidence": None,
            "insufficient_evidence": True,
            "missing_item": "latência do gateway",
        },
    ],
    "next_steps": ["Conferir o pool_max"],
}


def _memory_with_pool_episode():
    memory = _memory()
    memory._record_episode(
        Episode(
            incident_id="inc-2026-09-03-pedidos",
            service="pedidos-api",
            cause="Pool de conexões esgotado: um deploy reduziu o pool_max de 20 para 10.",
            summary="500 no checkout",
            created_at=datetime(2026, 9, 3, 14, 30),
            origin="engineer",
            session_id="t-antiga",
        )
    )
    return memory


def _investigator_that_queries(memory, run_query=True):
    tools = build_tools(ShopSource.recorded("cenario_teste", root=ROOT), memory=memory)
    memory_ = call("query_memory", {"service": "pedidos-api", "description_text": "HikariPool"})
    # sem consultar a memória, o agente ainda observa (os logs): concluir sem ferramenta não vale
    logs = call("search_logs", {"service": "pedidos-api"})
    model_name = script(memory_ if run_query else logs, json.dumps(ANALISE_POOL))
    return build_investigator(model_name, tools)


def _hypotheses(memory, run_query=True):
    pipe = _pipe(
        memory,
        nlu=_nlu("investigate_error"),
        investigation=_investigator_that_queries(memory, run_query),
    )
    response = _turn(pipe, message="o pedidos-api voltou a dar 500")
    return response.analysis.hypotheses


def test_queried_episode_enters_evidence_of_matching_hypothesis():
    primary, other = _hypotheses(_memory_with_pool_episode())
    assert "search_logs: HikariPool-1" in primary.evidence
    assert "query_memory: incidente inc-2026-09-03-pedidos em 2026-09-03" in primary.evidence
    assert "histórico, não é observação atual" in primary.evidence
    assert other.evidence is None


def test_without_querying_memory_evidence_stays_as_model_wrote():
    primary, _ = _hypotheses(_memory_with_pool_episode(), run_query=False)
    assert primary.evidence == ANALISE_POOL["hypotheses"][0]["evidence"]


def test_episode_below_threshold_not_in_evidence(monkeypatch):
    monkeypatch.setattr(LongTermMemory.query_episodes, "__defaults__", (3, 1.01))
    primary, _ = _hypotheses(_memory_with_pool_episode())
    assert "query_memory" not in primary.evidence


def test_id_already_cited_by_model_is_not_repeated():
    cited = "query_memory: incidente inc-2026-09-03-pedidos em 2026-09-03: pool"
    ANALISE_POOL["hypotheses"][0]["evidence"] += f"; {cited}"
    try:
        primary, _ = _hypotheses(_memory_with_pool_episode())
    finally:
        ANALISE_POOL["hypotheses"][0]["evidence"] = ANALISE_POOL["hypotheses"][0]["evidence"][
            : -len(f"; {cited}")
        ]
    assert primary.evidence.count("inc-2026-09-03-pedidos") == 1
