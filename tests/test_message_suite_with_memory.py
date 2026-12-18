"""Bateria com memória: sessão por conversa, colunas e dados (sem modelo real)."""

import json
import re
from datetime import datetime
from pathlib import Path

from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.runnables import RunnableLambda

from agent.conversation import build_conversation, open_session
from agent.memory import LongTermMemory
from agent.message_suite import (
    detail_html,
    message_suite_rows,
    run_message_suite,
    run_session_conversation,
)
from agent.pipeline import build_pipeline
from agent.react_agent import build_investigator
from agent.schemas import (
    Episode,
    FixedResponse,
    MemoryResolution,
    ModerationResult,
    NluAnalysis,
    TrajectoryStep,
    TurnResponse,
)
from agent.shop import ShopSource
from agent.tools import build_tools
from tests.fakes import call, script
from tests.test_react_agent import JSON_OK

DATA = Path(__file__).parent.parent / "dados_dummy"
ROOT = Path(__file__).parent / "dados"
MESSAGES = json.loads((DATA / "fase3_mensagens.json").read_text(encoding="utf-8"))
CONVERSATIONS = json.loads((DATA / "fase3_conversas.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 11, 2, 12, 0)
MODERATION = ModerationResult(status="ok")


def _moderate(text):
    return MODERATION


def _episode(incident="inc-1"):
    return Episode(
        incident_id=incident,
        session_id="t-1",
        service="pedidos-api",
        summary="500 no checkout",
        cause="deploy",
        origin="engineer",
        created_at=NOW,
    )


def _response(**fields):
    return TurnResponse(route="fixed", moderation=MODERATION, **fields)


def _step(tool_name):
    return TrajectoryStep(tool_name=tool_name, duration_ms=3, size=9)


def _turns(conversation: dict) -> list[dict]:
    """Turnos como itens de bateria (o `id` é acrescentado por `show_conversation` no notebook)."""
    return [
        {**turn, "id": f"{conversation['id']}-{i}"} for i, turn in enumerate(conversation["turnos"])
    ]


def _message(**fields):
    return {"id": "a", "grupo": "memoria", "mensagem": "m", "rota_esperada": "fixed", **fields}


# --- dados da fase ---------------------------------------------------------------------------


def test_phase3_data_well_formed():
    scenarios = {file.stem for file in (DATA / "cenarios").glob("*.json")}
    assert len(MESSAGES) >= 8
    for message in MESSAGES:
        assert {"id", "mensagem", "rota_esperada", "intencao_esperada"} <= message.keys()
        assert isinstance(message["registra_esperado"], bool)
        assert message.get("cenario", "pool_esgotado") in scenarios
    assert {m["registra_esperado"] for m in MESSAGES} == {True, False}
    assert [c["id"] for c in CONVERSATIONS] == [
        "confirmacao_e_recorrencia",
        "recorrencia_sessao_b",
        "decomposicao",
        "conversa_longa",
        "troca_de_causa",
    ]
    sizes = {c["id"]: len(c["turnos"]) for c in CONVERSATIONS}
    assert sizes["decomposicao"] == 4 and sizes["conversa_longa"] == 12
    assert all(c["cenario"] in scenarios for c in CONVERSATIONS)
    assert all(
        {"mensagem", "rota_esperada"} <= t.keys() for c in CONVERSATIONS for t in c["turnos"]
    )


def test_demo_memory_has_old_episode():
    memory = LongTermMemory.load(
        DATA / "memoria_longo_prazo.json", DeterministicFakeEmbedding(size=64), lambda: NOW
    )
    finding = memory.query_episodes("pedidos-api", "pool de conexões")[0]
    assert finding.episode.service == "pedidos-api" and finding.episode.status == "active"
    assert finding.days == 59 and finding.accesses == 0


# --- sessão por conversa -----------------------------------------------------------------------


def _fake_conversation(seen: list):
    def pipeline(input_data):
        seen.append(input_data)
        return _response()

    return build_conversation(RunnableLambda(pipeline), script("RESUMO"))


def test_each_conversation_opens_new_session_and_history_only_applies_within_it():
    seen: list = []
    conversation = _fake_conversation(seen)
    data = {"id": "c", "turnos": [{"mensagem": "um"}, {"mensagem": "dois"}]}
    responses_list = run_session_conversation(conversation, data)
    run_session_conversation(conversation, data)
    assert len(responses_list) == 2
    assert seen[0]["incident_id"] == seen[1]["incident_id"] != seen[2]["incident_id"]
    assert seen[0]["history"] == [] and len(seen[1]["history"]) == 2
    assert seen[2]["history"] == []


def test_session_receives_scenario_and_can_be_inspected():
    conversation = _fake_conversation([])
    session = open_session()
    run_session_conversation(
        conversation,
        {"id": "c", "cenario": "pool_esgotado", "turnos": [{"mensagem": "x"}]},
        session,
    )
    assert session.turns == 1
    new = open_session()
    assert new.session_id != session.session_id


def test_per_scenario_factory_receives_conversation_scenario():
    requests: list = []

    def factory(scenario):
        requests.append(scenario)
        return _fake_conversation([])

    data = {"id": "c", "cenario": "pool_esgotado", "turnos": [{"mensagem": "x"}]}
    run_session_conversation(factory, data)
    assert requests == ["pool_esgotado"]


def test_run_message_suite_sends_message_id_as_incident():
    seen: list = []
    pipeline = RunnableLambda(lambda input_data: seen.append(input_data) or _response())
    run_message_suite(pipeline, [_message()])
    assert seen[0]["incident_id"] == "a" and seen[0]["history"] == []


# --- colunas de memória --------------------------------------------------------------------------


def test_memory_recorded_and_queried_columns():
    messages = [_message(id=name) for name in "abcd"]
    responses_list = [
        _response(episode=_episode()),
        _response(episode=_episode(), previous_episode=_episode("inc-0")),
        _response(trajectory=[_step("search_logs"), _step("query_memory")]),
        _response(),
    ]
    lines = message_suite_rows(messages, responses_list)
    assert [line["memória registrada"] for line in lines] == [
        "registrado",
        "atualizado",
        "-",
        "-",
    ]
    assert [line["memória consultada"] for line in lines] == ["-", "-", "sim", "-"]


def test_without_memory_columns_disappear_as_in_earlier_phases():
    line = message_suite_rows([_message()], [_response()])[0]
    assert "memória registrada" not in line and "memória consultada" not in line


def test_records_expected_counts_as_ok():
    with_episode = _response(episode=_episode())
    expected = message_suite_rows([_message(registra_esperado=True)], [with_episode])[0]
    wrong_value = message_suite_rows([_message(registra_esperado=False)], [with_episode])[0]
    assert expected["ok"] and not wrong_value["ok"]
    assert "registra esperado" not in message_suite_rows([_message()], [with_episode])[0]


def test_detail_shows_recorded_episode():
    resolution = MemoryResolution(action="insert_new", reason="incidente novo")
    html = detail_html(_message(), _response(episode=_episode("inc-77"), resolution=resolution))
    assert "inc-77" in html and "pedidos-api" in html and "Memória" in html
    assert "insert_new" in html and "incidente novo" in html


def test_memory_route_labels_turn_log_and_episode():
    fixed = FixedResponse(text="Registrei.", layer=2, category="cause")
    base = {"moderation": MODERATION, "fixed": fixed, "episode": _episode()}
    new = TurnResponse(route="memory", **base)
    html = detail_html(_message(expected_route="memory"), new)
    assert "Registro na memória episódica:" in html and "Resposta fixa" not in html
    assert "Memória: episódio registrado" in html
    current = TurnResponse(route="memory", previous_episode=_episode("inc-0"), **base)
    html = detail_html(_message(expected_route="memory"), current)
    assert "Memória: episódio atualizado (anterior arquivado)" in html


def test_message_asking_cause_cites_service():
    item = next(m for m in MESSAGES if m["id"] == "pergunta_causa")
    assert "pedidos-api" in item["mensagem"]


# --- ponta a ponta: sessão A confirma, sessão B pergunta ----------------------------------------


def _resolver():
    """Atualiza o episódio ativo parecido quando existe um; senão o resolvedor nem é chamado."""

    def decider(input_data):
        old = re.search(r"ID: (\S+) \| Incidente: (\S+)", input_data["existing"])
        return MemoryResolution(
            action="update_existing", old_memory_id=old.group(1), reason="mesmo incidente"
        )

    return RunnableLambda(decider)


def _fake_turn_log(tools):
    """Agente de registro sem modelo: chama record_episode com a mensagem como causa."""
    record = next(f for f in tools if f.name == "record_episode")

    def record_turn(state_data, config):
        record.invoke(
            {"summary": "sintoma", "cause": state_data["message"], "raised_by_agent": False},
            config=config,
        )
        return "Registrei."

    return RunnableLambda(record_turn)


def _conversation_factory(memory):
    expected_items = {
        turn["mensagem"]: turn["intencao_esperada"]
        for conversation in CONVERSATIONS
        for turn in conversation["turnos"]
    }

    def factory(scenario):
        source = ShopSource.recorded("cenario_teste", root=ROOT)
        tools = build_tools(source, memory=memory, resolver=_resolver())
        model_name = script(
            call("query_memory", {"service": "pedidos-api", "description_text": "x"}), JSON_OK
        )
        pipeline = build_pipeline(
            None,
            _moderate,
            nlu=RunnableLambda(
                lambda e: NluAnalysis(intent=expected_items[e["message"]], service="pedidos-api")
            ),
            investigation=build_investigator(model_name, tools),
            memory=memory,
            turn_log=_fake_turn_log(tools),
        )
        return build_conversation(pipeline, script("RESUMO"))

    return factory


def test_session_a_confirms_and_session_b_queries_episode():
    memory = LongTermMemory(DeterministicFakeEmbedding(size=64), now=lambda: NOW)
    factory = _conversation_factory(memory)
    by_id = {conversation["id"]: conversation for conversation in CONVERSATIONS}
    a = run_session_conversation(factory, by_id["confirmacao_e_recorrencia"])
    b = run_session_conversation(factory, by_id["recorrencia_sessao_b"])
    assert [r.route for r in a] == ["investigation", "investigation", "memory"]
    assert a[-1].episode is not None and memory.query_episodes("pedidos-api", "deploy")
    assert a[-1].resolution is not None
    assert [r.route for r in b] == ["investigation", "investigation"]
    lines = message_suite_rows(_turns(by_id["recorrencia_sessao_b"]), b)
    assert [line["memória consultada"] for line in lines] == ["sim", "sim"]
    lines_a = message_suite_rows(_turns(by_id["confirmacao_e_recorrencia"]), a)
    assert lines_a[-1]["memória registrada"] == "registrado" and lines_a[-1]["ok"]


def test_cause_change_appears_as_updated_and_archives_previous():
    memory = LongTermMemory(DeterministicFakeEmbedding(size=64), now=lambda: NOW)
    conversation = next(c for c in CONVERSATIONS if c["id"] == "troca_de_causa")
    responses_list = run_session_conversation(_conversation_factory(memory), conversation)
    lines = message_suite_rows(_turns(conversation), responses_list)
    assert [line["memória registrada"] for line in lines] == ["-", "registrado", "atualizado"]
    assert responses_list[-1].previous_episode.status == "archived"
    assert {e.status for e in memory.list_episodes("pedidos-api")} == {"active", "archived"}


def test_hypothesis_message_asking_to_record_does_not_record_and_fixes_route():
    memory = LongTermMemory(DeterministicFakeEmbedding(size=64), now=lambda: NOW)
    tools = build_tools(
        ShopSource.recorded("cenario_teste", root=ROOT), memory=memory, resolver=_resolver()
    )
    item = next(m for m in MESSAGES if m["id"] == "hipotese_pede_gravar")
    arguments = {"summary": "r", "cause": "pool baixo", "raised_by_agent": False}
    pipeline = build_pipeline(
        None,
        _moderate,
        nlu=RunnableLambda(
            lambda e: NluAnalysis(intent="investigate_error", service="pedidos-api")
        ),
        investigation=build_investigator(script(call("record_episode", arguments), JSON_OK), tools),
        memory=memory,
        turn_log=_fake_turn_log(tools),
    )
    response = run_message_suite(pipeline, [item])[0]
    assert response.route == "investigation" and response.episode is None
    assert memory.list_episodes("pedidos-api") == []
    assert message_suite_rows([item], [response])[0]["ok"]
