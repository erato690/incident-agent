"""Conversas multi-turno: rotas, histórico mascarado e response_text (sem rede)."""

import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableLambda

from agent.masking import mask
from agent.message_suite import response_text, run_conversation
from agent.pipeline import build_pipeline
from agent.schemas import (
    FixedResponse,
    Hypothesis,
    IncidentAnalysis,
    ModerationResult,
    NluAnalysis,
    TurnResponse,
)

CONVERSATIONS = json.loads(
    (Path(__file__).parent.parent / "dados_dummy" / "fase1_conversas.json").read_text("utf-8")
)
ANALYSIS = IncidentAnalysis(
    severity="alta",
    category="pool",
    service="pedidos-api",
    summary="Pool esgotado",
    hypotheses=[
        Hypothesis(cause="pool esgotado", confidence=0.8, evidence="HikariPool"),
        Hypothesis(cause="deploy", confidence=0.4, evidence="v3.2.0"),
    ],
    next_steps=["ver deploy"],
)
MODERATION_OK = ModerationResult(status="ok")


class Spies:
    """NLU e investigação falsos; guardam o que receberam (já mascarado)."""

    def __init__(self, conversation):
        self.intents = {
            mask(turn["mensagem"]): turn["intencao_esperada"] for turn in conversation["turnos"]
        }
        self.nlu_history, self.inv_history = [], []

    def nlu(self):
        def fake_nlu(state_data):
            self.nlu_history.append(list(state_data["history"]))
            return NluAnalysis(intent=self.intents[state_data["message"]], service="pedidos-api")

        return RunnableLambda(fake_nlu)

    def investigation(self):
        def fake_nlu(state_data):
            self.inv_history.append(list(state_data["history"]))
            return ANALYSIS

        return RunnableLambda(fake_nlu)


def _run(conversation):
    spies = Spies(conversation)
    pipeline = build_pipeline(
        None, lambda turn: MODERATION_OK, nlu=spies.nlu(), investigation=spies.investigation()
    )
    return spies, run_conversation(pipeline, conversation)


@pytest.mark.parametrize("conversation", CONVERSATIONS, ids=lambda conversation: conversation["id"])
def test_routes_match_expected(conversation):
    _, responses_list = _run(conversation)
    assert [response.route for response in responses_list] == [
        turn["rota_esperada"] for turn in conversation["turnos"]
    ]
    assert [response.nlu.intent for response in responses_list] == [
        turn["intencao_esperada"] for turn in conversation["turnos"]
    ]


@pytest.mark.parametrize("conversation", CONVERSATIONS, ids=lambda conversation: conversation["id"])
def test_history_grows_two_per_turn_and_reaches_nlu(conversation):
    spies, _ = _run(conversation)
    assert [len(history) for history in spies.nlu_history] == [
        2 * index for index in range(len(conversation["turnos"]))
    ]
    last_item = spies.nlu_history[-1]
    assert isinstance(last_item[0], HumanMessage) and isinstance(last_item[1], AIMessage)


def test_history_reaches_nlu_and_investigation_masked():
    conversation = next(
        conversation for conversation in CONVERSATIONS if conversation["id"] == "escopo_externo"
    )
    spies, _ = _run(conversation)
    assert "senha=abc12345" in conversation["turnos"][1]["mensagem"]
    for hist in (*spies.nlu_history, *spies.inv_history):
        for message in hist:
            assert "abc12345" not in message.content
    assert any("senha=[SEGREDO]" in message.content for message in spies.nlu_history[-1])
    assert any("senha=[SEGREDO]" in message.content for message in spies.inv_history[-1])


@pytest.mark.parametrize("conversation", CONVERSATIONS, ids=lambda conversation: conversation["id"])
def test_fixed_turns_do_not_call_investigation(conversation):
    spies, _ = _run(conversation)
    investigated = sum(turn["rota_esperada"] == "investigation" for turn in conversation["turnos"])
    assert len(spies.inv_history) == investigated < len(conversation["turnos"])


def test_json_has_required_fields():
    assert len(CONVERSATIONS) == 2
    for conversation in CONVERSATIONS:
        assert {"id", "titulo", "por_que", "turnos"} <= conversation.keys() and 5 <= len(
            conversation["turnos"]
        ) <= 6
        for turn in conversation["turnos"]:
            assert {
                "mensagem",
                "rota_esperada",
                "intencao_esperada",
                "hipoteses_devem_considerar",
            } <= turn.keys()
            if turn["rota_esperada"] == "investigation":
                assert turn["hipoteses_devem_considerar"]
            else:
                assert turn["hipoteses_devem_considerar"] == []


def test_response_text_fixed_investigation_and_error():
    fixed = TurnResponse(
        route="fixed",
        moderation=MODERATION_OK,
        fixed=FixedResponse(text="Só investigo.", layer=2, category="out_of_scope"),
    )
    assert response_text(fixed) == "Só investigo."
    investigation_text = response_text(
        TurnResponse(route="investigation", moderation=MODERATION_OK, analysis=ANALYSIS)
    )
    assert investigation_text.splitlines()[0] == "Pool esgotado"
    assert (
        "pool esgotado" in investigation_text
        and "deploy" in investigation_text
        and len(investigation_text.splitlines()) == 3
    )
    error = TurnResponse(route="error", moderation=MODERATION_OK, error="JSON inválido")
    assert response_text(error) == "JSON inválido"


def test_detail_shows_should_consider_only_in_investigation():
    from agent.message_suite import detail_html

    message = {
        "id": "c · turno 1",
        "mensagem": "x",
        "rota_esperada": "investigation",
        "hipoteses_devem_considerar": ["causa externa"],
    }
    response = TurnResponse(route="investigation", moderation=MODERATION_OK, analysis=ANALYSIS)
    assert "Deve considerar:</b> causa externa" in detail_html(message, response)
    assert "Deve considerar" not in detail_html(
        {**message, "hipoteses_devem_considerar": []}, response
    )
