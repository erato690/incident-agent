"""Travas de qualidade ligadas ao pipeline: NLU saneado e análise sem consulta repetida."""

from langchain_core.runnables import RunnableLambda

from agent.pipeline import build_pipeline
from agent.schemas import (
    InvestigationResult,
    ModerationResult,
    NluAnalysis,
    SuggestedAction,
    TrajectoryStep,
)
from tests.test_routing import ANALYSIS

QUESTION = "O pagamentos-api está com erros desde as 14h. Qual a causa provável?"


def _pipe(nlu, investigation):
    return build_pipeline(
        None, lambda text: ModerationResult(status="ok"), nlu=nlu, investigation=investigation
    )


def test_nlu_with_cause_as_missing_data_drops_the_data():
    nlu = RunnableLambda(
        lambda e: NluAnalysis(
            intent="investigate_error",
            service="pagamentos-api",
            missing_data="causa provável dos erros",
        )
    )
    response = _pipe(nlu, RunnableLambda(lambda e: ANALYSIS)).invoke({"message": QUESTION})
    assert response.nlu.missing_data is None and response.nlu.service == "pagamentos-api"


def test_investigation_without_step_or_action_repeating_query_done():
    analysis = ANALYSIS.model_copy(
        update={
            "next_steps": ["Verifique os logs do pagamentos-api.", "Enfileirar pagamentos."],
            "suggested_actions": [
                SuggestedAction(action="Consulte o limite documentado", reason="m", risk="low"),
                SuggestedAction(action="Respeitar o Retry-After de 30 s", reason="m", risk="low"),
            ],
        }
    )
    trajectory = [TrajectoryStep(tool_name="search_logs", duration_ms=1, size=1)]
    investigation = RunnableLambda(
        lambda e: InvestigationResult(analysis=analysis, trajectory=trajectory)
    )
    nlu = RunnableLambda(lambda e: NluAnalysis(intent="investigate_error"))
    response = _pipe(nlu, investigation).invoke({"message": QUESTION})
    assert response.analysis.next_steps == ["Enfileirar pagamentos."]
    assert [a.action for a in response.analysis.suggested_actions] == [
        "Respeitar o Retry-After de 30 s"
    ]
