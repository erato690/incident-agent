import pytest
from pydantic import ValidationError

from agent.multiagent.contracts import HumanPause, HumanResponse, options_for_reason


@pytest.mark.parametrize("reason", ["record_cause", "record_fact"])
def test_record_reasons_options(reason):
    assert options_for_reason(reason) == ["approve", "edit", "reject"]


@pytest.mark.parametrize("reason", ["tester_rejected", "round_limit"])
def test_escalation_options_without_confirm(reason):
    assert options_for_reason(reason) == ["hint", "close"]


def test_unverifiable_allows_confirm():
    assert options_for_reason("unverifiable") == ["confirm", "hint", "close"]


def test_pause_defaults_options_from_reason():
    pause = HumanPause(reason="unverifiable", proposal={"gaps": ["x"]})
    assert pause.options == ["confirm", "hint", "close"]


def test_pause_rejects_option_not_allowed():
    with pytest.raises(ValidationError):
        HumanPause(reason="round_limit", proposal={}, options=["confirm", "close"])


def test_pause_rejects_unknown_reason():
    with pytest.raises(ValidationError):
        HumanPause(reason="other", proposal={})


def test_response_plain_options():
    assert HumanResponse(option="approve", who="ana").option == "approve"
    assert HumanResponse(option="close", who="ana").text is None


@pytest.mark.parametrize("option", ["edit", "hint"])
def test_response_requires_text(option):
    with pytest.raises(ValidationError):
        HumanResponse(option=option, who="ana")
    with pytest.raises(ValidationError):
        HumanResponse(option=option, text="  ", who="ana")
    assert HumanResponse(option=option, text="algo", who="ana").text == "algo"


def test_response_rejects_unknown_option():
    with pytest.raises(ValidationError):
        HumanResponse(option="maybe", who="ana")
