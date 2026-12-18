"""TrajetoriaCallback grava as chamadas de ferramenta em ordem."""

import contextlib

from langchain_core.tools import tool

from agent.github import FALLBACK_MARK, REASON_PREFIX
from agent.trajectory import OBSERVATION_LIMIT, TrajectoryCallback


@tool
def echo(text: str) -> str:
    """Devolve o texto."""
    return f"ok {text}"


@tool
def from_fallback(text: str) -> str:
    """Resposta da reserva."""
    return f"{FALLBACK_MARK}\n{REASON_PREFIX}no network: X\ndados"


@tool
def crash(text: str) -> str:
    """Sempre falha."""
    raise ValueError("falhou de propósito")


def test_records_tool_arguments_duration_and_size_in_order():
    callback = TrajectoryCallback()
    echo.invoke({"text": "a"}, config={"callbacks": [callback]})
    echo.invoke({"text": "bb"}, config={"callbacks": [callback]})
    steps = callback.steps
    assert [step.tool_name for step in steps] == ["echo", "echo"]
    assert steps[0].arguments == {"text": "a"} and steps[1].arguments == {"text": "bb"}
    assert steps[0].size == len("ok a") and steps[0].duration_ms >= 0
    assert steps[0].error is None and steps[0].fallback is False


def test_fallback_detected_in_observation():
    callback = TrajectoryCallback()
    from_fallback.invoke({"text": "1"}, config={"callbacks": [callback]})
    assert callback.steps[0].fallback is True
    assert callback.steps[0].fallback_reason == "no network: X"


def test_tool_error_stays_in_step():
    callback = TrajectoryCallback()
    with contextlib.suppress(ValueError):
        crash.invoke({"text": "1"}, config={"callbacks": [callback]})
    assert len(callback.steps) == 1 and "falhou de propósito" in callback.steps[0].error


def test_stored_observation_is_truncated_at_limit():
    from agent.schemas import TrajectoryStep

    callback = TrajectoryCallback()
    echo.invoke({"text": "a"}, config={"callbacks": [callback]})
    echo.invoke({"text": "x" * 9000}, config={"callbacks": [callback]})
    assert callback.steps[0].observation == "ok a"
    assert len(callback.steps[1].observation) == OBSERVATION_LIMIT
    assert callback.steps[1].size == 9003  # tamanho continua o original
    assert TrajectoryStep(tool_name="f", duration_ms=0, size=0).observation is None


def test_turn_response_has_optional_audit_and_warning():
    from agent.schemas import Audit, ModerationResult, TurnResponse

    base = {"route": "fixed", "moderation": ModerationResult(status="ok")}
    assert TurnResponse(**base).audit is None and TurnResponse(**base).warning is None
    response = TurnResponse(**base, audit=Audit(approved=True), warning="x")
    assert response.audit.approved and response.warning == "x"
