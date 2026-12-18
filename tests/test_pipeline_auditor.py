"""Auditor no pipeline: depois da investigação, só na rota "investigacao"."""

from langchain_core.runnables import RunnableLambda

from agent.pipeline import build_pipeline, build_stages
from agent.schemas import (
    Audit,
    InvestigationResult,
    ModerationResult,
    NluAnalysis,
    TrajectoryStep,
)
from tests.test_routing import ANALYSIS

STEP = TrajectoryStep(tool_name="f", duration_ms=1, size=2, observation="obs")


def _auditor(approved, received_items):
    def audits(input_data):
        received_items.append(input_data)
        reasons = [] if approved else ["número inventado", "versão inexistente"]
        return Audit(approved=approved, reasons=reasons)

    return RunnableLambda(audits)


def _pipe(auditor, investigation=None, intent="investigate_error"):
    return build_pipeline(
        None,
        lambda text: ModerationResult(status="ok"),
        nlu=RunnableLambda(lambda state_data: NluAnalysis(intent=intent)),
        investigation=investigation
        or RunnableLambda(lambda e: InvestigationResult(analysis=ANALYSIS, trajectory=[STEP])),
        auditor=auditor,
    )


def _run(pipe, message="erro 500 no pagamentos-api"):
    return pipe.invoke({"message": message, "history": []})


def test_approved_records_audit_without_warning_and_receives_analysis_trajectory_and_message():
    received_items = []
    response = _run(_pipe(_auditor(True, received_items)))
    assert response.audit.approved and response.warning is None
    assert received_items[0]["analysis"] == ANALYSIS and received_items[0]["trajectory"] == [STEP]
    assert received_items[0]["message"] == "erro 500 no pagamentos-api"
    assert (
        response.route == "investigation" and response.analysis == ANALYSIS
    )  # resposta preservada


def test_rejected_exits_with_warning_and_reasons_without_retry():
    calls = []
    investigation = RunnableLambda(
        lambda e: calls.append(1) or InvestigationResult(analysis=ANALYSIS)
    )
    response = _run(_pipe(_auditor(False, []), investigation))
    assert response.warning == (
        "Resposta reprovada pelo auditor: número inventado; versão inexistente"
    )
    assert not response.audit.approved and response.analysis == ANALYSIS
    assert len(calls) == 1


def test_outside_investigation_route_auditor_does_not_run():
    received_items = []
    pipe = _pipe(_auditor(False, received_items), intent="greeting")
    response = _run(pipe, "oi")
    assert received_items == [] and response.audit is None and response.warning is None
    error = _run(_pipe(_auditor(False, received_items), RunnableLambda(lambda e: "falhou")))
    assert received_items == [] and error.route == "error" and error.audit is None


def test_without_auditor_nothing_changes_and_stage_named_only_with_auditor():
    none_value = RunnableLambda(lambda e: e)
    args = (None, lambda t: ModerationResult(status="ok"), none_value, none_value)
    without = build_stages(*args)
    with_ = build_stages(*args, auditor=_auditor(True, []))
    assert "step6b_audit" not in without
    names = list(with_)
    assert names[names.index("step6b_audit") - 1] == "step6_investigation"
    assert with_["step6b_audit"].name == "step6b_audit"
    assert _run(_pipe(None)).audit is None
