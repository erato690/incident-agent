"""Fase 4 no pipeline: confirm_fact vai ao Registrador de fato; ações vão para a análise."""

from datetime import datetime, timedelta

from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.runnables import RunnableLambda

from agent.memory import LongTermMemory
from agent.pipeline import build_pipeline
from agent.prompts import SYSTEM_NLU
from agent.react_agent import SYSTEM_RECORD_FACT, build_recorder
from agent.schemas import (
    InvestigationResult,
    ModerationResult,
    NluAnalysis,
    SuggestedAction,
    TurnContext,
)
from agent.tools import CONTEXT_KEY, build_fact_tools
from tests.fakes import call, script
from tests.test_routing import ANALYSIS

NOW = datetime(2026, 11, 5, 12, 0)
MESSAGE = "Confirmado: o limite do PagaFácil é 100 requisições por minuto"
CLOSING = "Always answer in Brazilian Portuguese."


def _nlu(intent="confirm_fact", service=None):
    return RunnableLambda(lambda state_data: NluAnalysis(intent=intent, service=service))


def _memory():
    return LongTermMemory(DeterministicFakeEmbedding(size=64), now=lambda: NOW)


def _recording(subject="PagaFácil", fact="O limite é 100 requisições por minuto"):
    return call("record_fact", {"subject": subject, "fact": fact})


def _pipe(memory, model_name=None, nlu=None, investigation=None, fact_record=True):
    turn_log = None
    if fact_record:
        model_name = model_name or script(_recording(), "Registrei.")
        turn_log = build_recorder(
            model_name, build_fact_tools(memory), system_prompt=SYSTEM_RECORD_FACT
        )
    return build_pipeline(
        None,
        lambda text: ModerationResult(status="ok"),
        nlu=nlu or _nlu(),
        investigation=investigation or RunnableLambda(lambda state_data: ANALYSIS),
        memory=memory,
        turn_log=RunnableLambda(lambda state_data: "não usado"),
        fact_record=turn_log,
    )


def test_nlu_prompt_recognizes_confirm_fact_distinct_from_confirm_cause():
    assert "confirm_fact" in SYSTEM_NLU and "confirm_cause" in SYSTEM_NLU
    assert "limit" in SYSTEM_NLU and SYSTEM_NLU.rstrip().endswith(CLOSING)


def test_fact_recorder_system_in_english():
    assert "record_fact" in SYSTEM_RECORD_FACT and "exactly once" in SYSTEM_RECORD_FACT
    assert SYSTEM_RECORD_FACT.rstrip().endswith(CLOSING)


def test_confirm_fact_records_in_wiki_and_responds_memory_route():
    memory = _memory()
    response = _pipe(memory).invoke({"message": MESSAGE})  # sem incidente nem sessão
    assert response.route == "memory" and response.episode is None
    assert response.fact.subject == "PagaFácil" and response.fact.source == "user"
    validity = (NOW + timedelta(days=90)).strftime("%Y-%m-%d")
    assert response.fixed.text == (
        "Fato registrado na wiki: PagaFácil: O limite é 100 requisições por minuto "
        f"(fonte: usuário, válido até {validity})."
    )
    assert [p.tool_name for p in response.trajectory] == ["record_fact"]
    assert memory.query_semantic_facts("pagafácil", "limit")


def test_without_recording_becomes_readable_error_route():
    memory = _memory()
    response = _pipe(memory, model_name=script("Pronto, registrei.")).invoke({"message": MESSAGE})
    assert response.route == "error" and response.fact is None
    assert "nada foi registrado" in response.error and "record_fact" in response.error
    assert memory.query_semantic_facts("PagaFácil", "limit") == []


def test_recorder_failure_becomes_error_route():
    def crash(state_data):
        raise RuntimeError("modelo fora do ar")

    pipe = build_pipeline(
        None,
        lambda t: ModerationResult(status="ok"),
        nlu=_nlu(),
        investigation=RunnableLambda(str),
        memory=_memory(),
        turn_log=RunnableLambda(lambda state_data: "não usado"),
        fact_record=RunnableLambda(crash),
    )
    output_value = pipe.invoke({"message": MESSAGE})
    assert output_value.route == "error" and "modelo fora do ar" in output_value.error


def test_secret_in_message_does_not_reach_model():
    model_name = script(_recording(), "ok")
    _pipe(_memory(), model_name=model_name).invoke({"message": MESSAGE + " token=abc123"})
    assert all("abc123" not in str(msg.content) for msg in model_name.calls[0])


def test_record_fact_outside_confirmation_is_refused():
    memory = _memory()
    tools = build_fact_tools(memory)
    context = TurnContext(intent="investigate_error")
    output_value = tools[0].invoke(
        {"subject": "X", "fact": "y"}, {"configurable": {CONTEXT_KEY: context}}
    )
    assert "nada foi gravado" in output_value and context.recorded_fact is None


def test_without_memory_confirm_fact_is_fixed_response():
    pipe = build_pipeline(
        None,
        lambda t: ModerationResult(status="ok"),
        nlu=_nlu(),
        investigation=RunnableLambda(str),
    )
    response = pipe.invoke({"message": MESSAGE})
    assert response.route == "fixed" and response.fixed.category == "confirm_fact"
    assert response.fixed.text == "Para guardar fatos preciso da memória de longo prazo ligada."


def test_confirm_cause_without_memory_unchanged():
    pipe = build_pipeline(
        None,
        lambda t: ModerationResult(status="ok"),
        nlu=_nlu("confirm_cause"),
        investigation=RunnableLambda(str),
    )
    assert pipe.invoke({"message": "confirmado: deploy"}).fixed.category == "confirm_cause"


# --- ações sugeridas copiadas do contexto para a análise -------------------------------------

ACTION = SuggestedAction(action="Aguardar o fim do REINDEX", reason="bloqueia a tabela", risk="low")


def _investigation_that_suggests(with_result=False):
    def investigates(state_data, config):
        context = config["configurable"][CONTEXT_KEY]
        context.suggested_actions = [ACTION]
        if with_result:
            return InvestigationResult(analysis=ANALYSIS, trajectory=[])
        return ANALYSIS

    return RunnableLambda(investigates)


def test_context_actions_go_to_analysis_with_memory():
    pipe = _pipe(
        _memory(), nlu=_nlu("investigate_error"), investigation=_investigation_that_suggests()
    )
    response = pipe.invoke({"message": "pedidos lentos"})
    assert response.route == "investigation" and response.analysis.suggested_actions == [ACTION]
    assert response.analysis.suggested_actions[0].status == "sugerida (não executada)"


def test_context_actions_go_to_analysis_without_memory():
    pipe = build_pipeline(
        None,
        lambda t: ModerationResult(status="ok"),
        nlu=_nlu("investigate_error"),
        investigation=_investigation_that_suggests(with_result=True),
    )
    response = pipe.invoke({"message": "pedidos lentos"})
    assert response.analysis.suggested_actions == [ACTION]


def test_without_suggest_action_analysis_stays_same():
    pipe = build_pipeline(
        None,
        lambda t: ModerationResult(status="ok"),
        nlu=_nlu("investigate_error"),
        investigation=RunnableLambda(lambda state_data: ANALYSIS),
    )
    response = pipe.invoke({"message": "pedidos lentos"})
    assert response.analysis == ANALYSIS and response.analysis.suggested_actions == []


def test_cite_facts_adds_source_and_date_to_hypothesis_with_most_common_words():
    from datetime import datetime

    from agent.pipeline import cite_facts
    from agent.schemas import IncidentAnalysis, SemanticFact

    analysis = IncidentAnalysis(
        severity="alta",
        category="dependencia_externa",
        service="pagamentos-api",
        summary="r",
        hypotheses=[
            {
                "cause": "tráfego estourou o limite de requisições do PagaFácil",
                "confidence": 0.8,
                "evidence": "search_logs: 429",
            },
            {"cause": "deploy recente", "confidence": 0.1, "evidence": "list_deploys: nenhum"},
        ],
        next_steps=["x"],
    )
    fact = SemanticFact(
        subject="PagaFácil",
        fact="A API do PagaFácil aceita 100 requisições por minuto por conta.",
        source="documentation",
        verified_at=datetime(2026, 11, 5, 12, 0),
    )
    cited = cite_facts(analysis, [fact, fact])
    evidence = cited.hypotheses[0].evidence
    assert evidence.count("query_wiki: PagaFácil:") == 1
    assert "(fonte documentacao, verificado em 2026-11-05)" in evidence
    assert "query_wiki" not in (cited.hypotheses[1].evidence or "")


def test_nlu_prompt_separates_conversation_summary_from_postmortem():
    text = " ".join(SYSTEM_NLU.split())
    assert '"resume o que sabemos até aqui" -> investigate_error' in text
    assert "missing_data is only for information that ONLY the engineer knows" in text
