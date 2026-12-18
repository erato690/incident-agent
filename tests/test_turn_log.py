from agent.schemas import (
    FixedResponse,
    Hypothesis,
    IncidentAnalysis,
    ModerationResult,
    TrajectoryStep,
    TurnResponse,
)
from agent.turn_log import TurnLog, TurnLogEntry

MODERATION_RESULT = ModerationResult(status="ok")


def _analysis() -> IncidentAnalysis:
    return IncidentAnalysis(
        severity="alta",
        category="banco",
        service="pedidos-api",
        summary="Timeouts no checkout.",
        hypotheses=[
            Hypothesis(cause="Pool esgotado", confidence=0.9, evidence="pool_max=10"),
            Hypothesis(cause="Deploy", confidence=0.3, evidence="v3.2.0"),
        ],
        next_steps=["Subir o pool"],
    )


def _investigation(**extra) -> TurnResponse:
    step = TrajectoryStep(tool_name="search_logs", duration_ms=5, size=10)
    return TurnResponse(
        route="investigation",
        moderation=MODERATION_RESULT,
        analysis=_analysis(),
        trajectory=[step],
        **extra,
    )


def test_from_response_investigation_summarizes_and_masks_question():
    r = TurnLogEntry.from_response(
        "s1", "falhou com senha=abc123", _investigation(), 120, incident_id="inc-1", scenario="x"
    )
    assert "abc123" not in r.question
    assert "Timeouts no checkout." in r.response and "Pool esgotado" in r.response
    assert r.route == "investigation" and r.tools == ["search_logs"]
    assert r.incident_id == "inc-1" and r.scenario == "x" and r.duration_ms == 120
    assert r.audit_approved is None and r.audit_reasons == [] and r.warning is None


def test_from_fixed_response_and_error():
    fixed = TurnResponse(
        route="fixed",
        moderation=MODERATION_RESULT,
        fixed=FixedResponse(text="Olá!", layer=1, category="greeting"),
    )
    assert TurnLogEntry.from_response("s", "oi", fixed, 1).response == "Olá!"
    error = TurnResponse(route="error", moderation=MODERATION_RESULT, error="falhou")
    assert TurnLogEntry.from_response("s", "oi", error, 1).response == "falhou"


def test_from_response_reads_optional_audit_and_warning():
    class AuditStub:
        approved = False
        reasons = ["número inventado"]

    response = _investigation()
    # campos futuros ainda podem não existir no schema: simula via getattr
    obj = type("R", (), {})()
    for field in ("route", "analysis", "trajectory", "fixed", "error", "nlu"):
        setattr(obj, field, getattr(response, field))
    obj.audit, obj.warning = AuditStub(), "Resposta reprovada"
    r = TurnLogEntry.from_response("s", "q", obj, 1)
    assert r.audit_approved is False and r.audit_reasons == ["número inventado"]
    assert r.warning == "Resposta reprovada"


def test_turn_log_add_list_save_load(tmp_path):
    log_entry = TurnLog()
    log_entry.add(TurnLogEntry.from_response("a", "p1", _investigation(), 1))
    log_entry.add(TurnLogEntry.from_response("b", "p2", _investigation(), 2))
    assert len(log_entry.list_all()) == 2
    assert [t.question for t in log_entry.list_all("b")] == ["p2"]
    file = tmp_path / "sub" / "reg.json"
    log_entry.save(file)
    new_item = TurnLog.load(file)
    assert new_item.list_all() == log_entry.list_all()
    assert TurnLog.load(tmp_path / "nao_existe.json").list_all() == []
