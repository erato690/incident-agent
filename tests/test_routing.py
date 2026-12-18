"""Roteamento do pipeline com NLU, moderação e investigação falsos (sem rede)."""

import pytest
from langchain_core.runnables import RunnableLambda

from agent.pipeline import build_pipeline
from agent.schemas import Hypothesis, IncidentAnalysis, ModerationResult, NluAnalysis

ANALYSIS = IncidentAnalysis(
    severity="alta",
    category="null_pointer",
    service="pagamentos-api",
    summary="NPE",
    hypotheses=[
        Hypothesis(cause="cupom nulo", confidence=0.8, evidence="NullPointerException"),
        Hypothesis(cause="deploy recente", confidence=0.5, evidence="depois do deploy"),
        Hypothesis(
            cause="pool esgotado",
            confidence=0.1,
            insufficient_evidence=True,
            missing_item="métrica do pool",
        ),
    ],
    next_steps=["ver deploy"],
)


class Spies:
    """Registra o que cada componente falso recebeu."""

    def __init__(self, intent="investigate_error", moderation="ok"):
        self.nlu_messages, self.inv_states, self.mod_texts = [], [], []
        self.intent, self.moderation = intent, moderation

    def nlu(self):
        def f(input_data):
            self.nlu_messages.append(input_data["message"])
            return NluAnalysis(intent=self.intent, service="pagamentos-api")

        return RunnableLambda(f)

    def moderate(self, text):
        self.mod_texts.append(text)
        return ModerationResult(status=self.moderation)

    def investigation(self):
        def f(state_data):
            self.inv_states.append(state_data)
            return ANALYSIS

        return RunnableLambda(f)


def _pipe(spies):
    return build_pipeline(
        None, spies.moderate, nlu=spies.nlu(), investigation=spies.investigation()
    )


@pytest.mark.parametrize("message", ["", "   \n"])
def test_empty_message_goes_to_fixed(message):
    spies = Spies()
    response = _pipe(spies).invoke({"message": message})
    assert (
        response.route == "fixed"
        and response.fixed.category == "empty"
        and response.fixed.layer == 2
    )
    assert spies.nlu_messages == [] and spies.inv_states == []


def test_greeting_does_not_call_investigation():
    spies = Spies(intent="greeting")
    response = _pipe(spies).invoke({"message": "bom dia"})
    assert (
        response.route == "fixed"
        and response.fixed.layer == 2
        and response.fixed.category == "greeting"
    )
    assert response.nlu.intent == "greeting"
    assert spies.inv_states == []


def test_investigate_error_goes_to_investigation():
    spies = Spies()
    response = _pipe(spies).invoke({"message": "NullPointerException no pagamentos-api"})
    assert response.route == "investigation" and response.analysis == ANALYSIS
    assert len(spies.inv_states) == 1


def test_moderation_warning_continues_to_investigation():
    """Ex.: 'OOMKilled' marcado como violence abaixo do limiar: registra e segue."""
    spies = Spies(moderation="warning")
    response = _pipe(spies).invoke({"message": "o container levou OOMKilled"})
    assert response.route == "investigation" and response.moderation.status == "warning"
    assert len(spies.nlu_messages) == 1 and len(spies.inv_states) == 1


def test_flagged_moderation_does_not_call_nlu():
    spies = Spies(moderation="flagged")
    response = _pipe(spies).invoke({"message": "algo impróprio"})
    assert response.route == "fixed" and response.fixed.layer == 1
    assert response.nlu is None and spies.nlu_messages == [] and spies.inv_states == []


def test_texts_arrive_masked():
    spies = Spies()
    _pipe(spies).invoke({"message": "erro com senha=abc12345 de ana@loja.com"})
    for text in (*spies.mod_texts, *spies.nlu_messages, spies.inv_states[0]["message"]):
        assert "abc12345" not in text and "ana@loja.com" not in text
        assert "[SEGREDO]" in text and "[EMAIL]" in text


def test_batch_and_optional_history():
    spies = Spies()
    responses_list = _pipe(spies).batch([{"message": "a"}, {"message": "b", "history": []}])
    assert [response.route for response in responses_list] == ["investigation", "investigation"]


def test_invalid_json_twice_becomes_error():
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    spies = Spies()
    llm = FakeListChatModel(responses=["isto não é json", "nem isto"])
    pipeline = build_pipeline(llm, spies.moderate, nlu=spies.nlu())
    response = pipeline.invoke({"message": "NullPointerException no pagamentos-api"})
    assert response.route == "error" and response.error and response.analysis is None


def test_valid_json_with_fake_llm_yields_analysis():
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    spies = Spies()
    llm = FakeListChatModel(responses=[ANALYSIS.model_dump_json()])
    pipeline = build_pipeline(llm, spies.moderate, nlu=spies.nlu())
    response = pipeline.invoke({"message": "NullPointerException no pagamentos-api"})
    assert response.route == "investigation" and response.analysis.severity == "alta"


def test_invalid_json_on_first_and_valid_on_second():
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    spies = Spies()
    llm = FakeListChatModel(responses=["lixo", ANALYSIS.model_dump_json()])
    pipeline = build_pipeline(llm, spies.moderate, nlu=spies.nlu())
    assert pipeline.invoke({"message": "error"}).route == "investigation"


def test_invalid_json_includes_masked_message_in_error():
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    spies = Spies()
    llm = FakeListChatModel(responses=["lixo", "lixo"])
    pipeline = build_pipeline(llm, spies.moderate, nlu=spies.nlu())
    response = pipeline.invoke({"message": "falha com senha=abc12345"})
    assert response.route == "error" and "JSON inválido da investigação:" in response.error
    assert (
        "| mensagem: falha com senha=[SEGREDO]" in response.error
        and "abc12345" not in response.error
    )


@pytest.mark.parametrize(
    "intent",
    [
        "action_request",
        "injection_attempt",
        "generate_report",
        "confirm_cause",
        "out_of_scope",
        "forbidden_content",
    ],
)
def test_fixed_categories_layer_2_with_own_text(intent):
    spies = Spies(intent=intent)
    response = _pipe(spies).invoke({"message": "x"})
    assert (
        response.route == "fixed"
        and response.fixed.layer == 2
        and response.fixed.category == intent
    )
    assert not response.fixed.text.startswith("[resposta fixa") and spies.inv_states == []


def test_out_of_scope_text_and_future_phase():
    from agent.pipeline import _fixed_text

    assert "Só ajudo a investigar incidentes de produção." in _fixed_text("out_of_scope")
    assert "agente integrado" in _fixed_text("generate_report")
    assert "Fase 3" in _fixed_text("confirm_cause")


def test_repeated_prose_response_is_fixed_by_json_request():
    """Com histórico em texto, o modelo às vezes responde em prosa sempre igual (temperatura
    fixa); as novas tentativas repetem a prosa e só o pedido explícito de JSON corrige."""
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage

    from agent.prompts import INVESTIGATION_JSON_REQUEST

    class ProseUntilJsonRequest(FakeMessagesListChatModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            from langchain_core.outputs import ChatGeneration, ChatResult

            asked = INVESTIGATION_JSON_REQUEST in str(messages[-1].content)
            text = ANALYSIS.model_dump_json() if asked else "O pool esgotou, confira as métricas."
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])

    spies = Spies()
    llm = ProseUntilJsonRequest(responses=[AIMessage(content="")])
    pipeline = build_pipeline(llm, spies.moderate, nlu=spies.nlu())
    assert pipeline.invoke({"message": "error"}).route == "investigation"
