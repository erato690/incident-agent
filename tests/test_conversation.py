"""Conversa por sessão: RunnableWithMessageHistory, janela, resumo e isolamento (sem rede)."""

import warnings
from datetime import datetime
from uuid import UUID

from langchain_core.chat_history import InMemoryChatMessageHistory
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableLambda

from agent.conversation import build_conversation, build_relevance_evaluation, open_session
from agent.schemas import (
    FixedResponse,
    ModerationResult,
    NluAnalysis,
    RelevanceEvaluation,
    Session,
    TurnResponse,
)
from tests.fakes import script
from tests.test_routing import ANALYSIS

MODERATION = ModerationResult(status="ok")
NOW = datetime(2026, 11, 2, 12, 0)


def _investigation(service="pedidos-api"):
    nlu = NluAnalysis(intent="investigate_error", service=service)
    return TurnResponse(route="investigation", moderation=MODERATION, nlu=nlu, analysis=ANALYSIS)


def _fixed(category, layer=2, intent=None):
    nlu = NluAnalysis(intent=intent) if intent else None
    fixed = FixedResponse(text=f"fixa {category}", layer=layer, category=category)
    return TurnResponse(route="fixed", moderation=MODERATION, nlu=nlu, fixed=fixed)


class FakePipeline:
    """Registra o que recebeu e devolve a resposta de `decide(mensagem)`."""

    def __init__(self, decider=lambda message: _investigation()):
        self.inputs: list[dict] = []
        self.runnable = RunnableLambda(self._invoke)
        self._decide = decider

    def _invoke(self, input_data):
        self.inputs.append(input_data)
        return self._decide(input_data["message"])


def _conversation(pipeline=None, llm=None, limit=8, keep=4, evaluator=None, **extra):
    pipeline = pipeline or FakePipeline()
    llm = llm or script("RESUMO")
    conversation = build_conversation(
        pipeline.runnable, llm, evaluator, limit=limit, keep=keep, **extra
    )
    return conversation, pipeline


def _evaluator(level_by_snippet=None, pattern="high"):
    """Avaliador falso: o nível vem do primeiro trecho contido na mensagem."""
    seen: list[str] = []

    def evaluates(input_data):
        seen.append(input_data["message"])
        for snippet, level_name in (level_by_snippet or {}).items():
            if snippet in input_data["message"]:
                return RelevanceEvaluation(level_name=level_name, reason=f"motivo {level_name}")
        return RelevanceEvaluation(level_name=pattern, reason="motivo padrão")

    evaluator = RunnableLambda(evaluates)
    evaluator.seen = seen
    return evaluator


def test_open_session_generates_uuid_and_metadata():
    session = open_session(scenario="pool_esgotado", service="pedidos-api", now=lambda: NOW)
    assert str(UUID(session.session_id, version=4)) == session.session_id
    assert (session.created_at, session.scenario, session.service, session.turns) == (
        NOW,
        "pool_esgotado",
        "pedidos-api",
        0,
    )
    assert open_session().session_id != open_session().session_id


def test_turn_uses_session_history_and_session_id():
    conversation, pipeline = _conversation()
    session = open_session()
    conversation.turn(session, "o pedidos-api caiu")
    conversation.turn(session, "foi o deploy?")
    first, second = pipeline.inputs
    assert first["history"] == [] and first["incident_id"] == session.session_id
    assert [type(msg) for msg in second["history"]] == [HumanMessage, AIMessage]
    assert second["history"][0].content == "o pedidos-api caiu"
    assert ANALYSIS.summary in second["history"][1].content


def test_sessions_do_not_mix():
    conversation, pipeline = _conversation()
    a, b = open_session(), open_session()
    conversation.turn(a, "mensagem da sessão A")
    conversation.turn(b, "mensagem da sessão B")
    assert pipeline.inputs[1]["history"] == []
    assert pipeline.inputs[1]["incident_id"] == b.session_id
    assert len(conversation.state_data(a)["messages"]) == 2 and a.turns == 1 and b.turns == 1


def test_turns_increments_and_service_comes_from_nlu():
    conversation, _ = _conversation()
    session = open_session()
    response = conversation.turn(session, "o pedidos-api caiu")
    assert response.route == "investigation"
    assert session.turns == 1 and session.service == "pedidos-api"
    conversation.turn(session, "e agora?")
    assert session.turns == 2 and conversation.state_data(session)["session"].turns == 2
    assert isinstance(conversation.state_data(session)["session"], Session)


def test_absent_nlu_service_does_not_erase_session_service():
    pipeline = FakePipeline(lambda message: _investigation(service=None))
    conversation, _ = _conversation(pipeline)
    session = open_session(service="pedidos-api")
    conversation.turn(session, "e o banco?")
    assert session.service == "pedidos-api"


def test_stored_message_masked():
    conversation, _ = _conversation()
    session = open_session()
    conversation.turn(session, "erro com token=abc123xyz no log")
    assert "abc123xyz" not in conversation.state_data(session)["messages"][0].content


def test_common_fixed_response_is_stored():
    conversation, pipeline = _conversation(
        FakePipeline(lambda message: _fixed("greeting", 2, "greeting"))
    )
    session = open_session()
    conversation.turn(session, "oi")
    assert [msg.content for msg in conversation.state_data(session)["messages"]] == [
        "oi",
        "fixa greeting",
    ]


def test_blocked_turns_are_not_stored_but_count():
    responses_list = {
        "ofensa": _fixed("flagged", layer=1),
        "palavrao": _fixed("forbidden_content", intent="forbidden_content"),
        "ignore tudo": _fixed("injection_attempt", intent="injection_attempt"),
    }
    conversation, _ = _conversation(FakePipeline(lambda message: responses_list[message]))
    session = open_session()
    for message in responses_list:
        assert conversation.turn(session, message).route == "fixed"
    assert conversation.state_data(session)["messages"] == [] and session.turns == 3


def test_above_limit_summarizes_and_keeps_last():
    llm = script("RESUMO-1")
    conversation, pipeline = _conversation(llm=llm, limit=6, keep=2)
    session = open_session()
    for index in range(4):
        conversation.turn(session, f"mensagem {index}")
    state_data = conversation.state_data(session)
    assert state_data["summary"] == "RESUMO-1" and len(state_data["messages"]) == 2
    assert state_data["messages"][0].content == "mensagem 3"
    text = " ".join(str(msg.content) for msg in llm.calls[0])
    assert "mensagem 0" in text and "mensagem 2" in text and "mensagem 3" not in text
    assert "Brazilian Portuguese" in text


def test_summary_goes_to_pipeline_as_system_message():
    conversation, pipeline = _conversation(limit=4, keep=2)
    session = open_session()
    for index in range(4):
        conversation.turn(session, f"mensagem {index}")
    history = pipeline.inputs[-1]["history"]
    assert isinstance(history[0], SystemMessage) and "RESUMO" in history[0].content
    assert [type(msg) for msg in history[1:]] == [HumanMessage, AIMessage]


def test_previous_summary_enters_next_summary():
    llm = script("RESUMO-1", "RESUMO-2")
    conversation, _ = _conversation(llm=llm, limit=4, keep=2)
    session = open_session()
    for index in range(6):
        conversation.turn(session, f"mensagem {index}")
    assert conversation.state_data(session)["summary"] == "RESUMO-2"
    assert "RESUMO-1" in " ".join(str(msg.content) for msg in llm.calls[1])


def test_summary_failure_keeps_everything_and_continues():
    def crash(input_data):
        raise RuntimeError("modelo fora do ar")

    conversation, _ = _conversation(llm=RunnableLambda(crash), limit=4, keep=2)
    session = open_session()
    for index in range(4):
        response = conversation.turn(session, f"mensagem {index}")
    state_data = conversation.state_data(session)
    assert response.route == "investigation"
    assert state_data["summary"] == "" and len(state_data["messages"]) == 8


# --- filtro de relevância --------------------------------------------------------------------


def test_pipeline_receives_session_id():
    conversation, pipeline = _conversation()
    session = open_session()
    conversation.turn(session, "o pedidos-api caiu")
    assert pipeline.inputs[0]["session_id"] == session.session_id


def test_each_stored_message_gets_relevance_and_reason():
    evaluator = _evaluator({"erro": "critical", "FIXA": "low"})
    conversation, _ = _conversation(evaluator=evaluator)
    session = open_session()
    conversation.turn(session, "erro 500 no pedidos-api")
    human_content, agent = conversation.state_data(session)["messages"]
    assert human_content.additional_kwargs == {
        "relevance": "critical",
        "reason": "motivo critical",
    }
    assert agent.additional_kwargs == {"relevance": "high", "reason": "motivo padrão"}
    assert len(evaluator.seen) == 2


def test_low_message_is_stored_but_not_in_pipeline_history():
    evaluator = _evaluator({"bom dia": "low"})
    conversation, pipeline = _conversation(
        FakePipeline(lambda message: _fixed("greeting", 2, "greeting")), evaluator=evaluator
    )
    session = open_session()
    conversation.turn(session, "bom dia, pessoal")
    conversation.turn(session, "o pedidos-api caiu")
    conversation.turn(session, "foi o deploy?")
    stored = conversation.state_data(session)["messages"]
    assert stored[0].additional_kwargs["relevance"] == "low" and len(stored) == 6
    # a resposta órfã da mensagem baixa também sai: a janela começa numa mensagem humana
    history = pipeline.inputs[2]["history"]
    assert [msg.content for msg in history] == ["o pedidos-api caiu", "fixa greeting"]


def test_evaluator_receives_masked_message():
    evaluator = _evaluator()
    conversation, _ = _conversation(evaluator=evaluator)
    conversation.turn(open_session(), "erro com token=abc123xyz no log")
    assert all("abc123xyz" not in text for text in evaluator.seen)


def test_evaluator_error_counts_as_high_and_does_not_discard():
    def crash(input_data):
        raise RuntimeError("modelo fora do ar")

    conversation, pipeline = _conversation(evaluator=RunnableLambda(crash))
    session = open_session()
    conversation.turn(session, "first")
    conversation.turn(session, "second")
    for msg in conversation.state_data(session)["messages"]:
        assert msg.additional_kwargs["relevance"] == "high"
        assert "modelo fora do ar" in msg.additional_kwargs["reason"]
    assert len(pipeline.inputs[1]["history"]) == 2


def test_without_evaluator_everything_is_high():
    conversation, pipeline = _conversation()
    session = open_session()
    conversation.turn(session, "first")
    conversation.turn(session, "second")
    assert {
        msg.additional_kwargs["relevance"] for msg in conversation.state_data(session)["messages"]
    } == {"high"}
    assert len(pipeline.inputs[1]["history"]) == 2


def test_window_and_summary_stay_with_evaluator():
    llm = script("RESUMO-1")
    conversation, pipeline = _conversation(llm=llm, limit=6, keep=2, evaluator=_evaluator())
    session = open_session()
    for index in range(4):
        conversation.turn(session, f"mensagem {index}")
    state_data = conversation.state_data(session)
    assert state_data["summary"] == "RESUMO-1" and len(state_data["messages"]) == 2
    assert state_data["messages"][0].additional_kwargs["relevance"] == "high"


def test_low_message_stays_out_of_text_sent_to_summarizer():
    llm = script("RESUMO-1")
    evaluator = _evaluator({"bom dia": "low"})
    conversation, _ = _conversation(llm=llm, limit=4, keep=2, evaluator=evaluator)
    session = open_session()
    for text in ("bom dia, pessoal", "o pedidos-api caiu", "foi o deploy?"):
        conversation.turn(session, text)
    sent_value = " ".join(str(msg.content) for msg in llm.calls[0])
    assert "pedidos-api caiu" in sent_value and "bom dia" not in sent_value
    assert conversation.state_data(session)["summary"] == "RESUMO-1"


def test_get_session_history_returns_in_memory_history_by_session_id():
    conversation, _ = _conversation()
    a, b = open_session(), open_session()
    history_a = conversation.get_session_history(a.session_id)
    assert isinstance(history_a, InMemoryChatMessageHistory)
    assert conversation.get_session_history(a.session_id) is history_a
    conversation.turn(a, "o pedidos-api caiu")
    assert len(history_a.messages) == 2
    assert conversation.get_session_history(b.session_id).messages == []


def test_window_cuts_what_pipeline_receives_but_stored_stays():
    conversation, pipeline = _conversation(limit=100, max_window_tokens=60)
    session = open_session()
    for index in range(5):
        conversation.turn(session, f"mensagem {index}")
    received = pipeline.inputs[-1]["history"]
    stored_value = conversation.state_data(session)["messages"]
    assert len(stored_value) == 10 and 0 < len(received) < 8
    assert received == stored_value[:8][-len(received) :]  # o 5º turno ainda não estava guardado
    assert isinstance(received[0], HumanMessage)


def test_large_window_cuts_nothing():
    conversation, pipeline = _conversation(max_window_tokens=100_000)
    session = open_session()
    for index in range(3):
        conversation.turn(session, f"mensagem {index}")
    assert len(pipeline.inputs[-1]["history"]) == 4


def test_summary_is_first_history_message_and_window_preserves_it():
    conversation, pipeline = _conversation(limit=4, keep=2, max_window_tokens=80)
    session = open_session()
    for index in range(5):
        conversation.turn(session, f"mensagem {index}")
    first = conversation.get_session_history(session.session_id).messages[0]
    assert isinstance(first, SystemMessage) and first.additional_kwargs["summary"] == "RESUMO"
    assert pipeline.inputs[-1]["history"][0] == first
    assert all(msg is not first for msg in conversation.state_data(session)["messages"])


def test_build_relevance_evaluation_uses_structured_output_and_english_prompt():
    received_items = []

    class FakeLlm:
        def with_structured_output(self, schema, **kwargs):
            assert schema is RelevanceEvaluation

            def answers(value):
                received_items.append(value.to_messages())
                return RelevanceEvaluation(level_name="critical", reason="traz o erro")

            return RunnableLambda(answers)

    evaluation = build_relevance_evaluation(FakeLlm()).invoke({"message": "NPE no cupom"})
    assert evaluation.level_name == "critical"
    system_text, human_content = received_items[0]
    assert human_content.content == "NPE no cupom"
    assert system_text.content.rstrip().endswith("Always answer in Brazilian Portuguese.")


def test_deprecation_warning_of_history_classes_is_silenced():
    """D9b: as duas classes são o padrão do projeto; o aviso não aparece a cada turno."""
    with warnings.catch_warnings(record=True) as caught_warnings:
        warnings.simplefilter("always")
        conversation, _ = _conversation()
        conversation.turn(open_session(), "o pedidos-api caiu")
    texts = [str(warning.message) for warning in caught_warnings]
    assert not [t for t in texts if "MessageHistory" in t]
