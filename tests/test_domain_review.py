"""Regras de revisão da análise (domínio puro, sem framework)."""

import pytest

from agent.multiagent.domain.review import (
    derive_cause_status,
    presentable_cause,
    require_no_cause,
)


def test_approved_asserts_cause():
    assert derive_cause_status("approved", None) == "asserted"


def test_approved_ignores_human_option():
    assert derive_cause_status("approved", "close") == "asserted"


def test_unverifiable_confirmed_is_probable():
    assert derive_cause_status("unverifiable", "confirm") == "probable"


def test_close_is_inconclusive():
    assert derive_cause_status("unverifiable", "close") == "inconclusive"
    assert derive_cause_status("rejected", "close") == "inconclusive"


def test_confirm_only_valid_for_unverifiable():
    assert derive_cause_status("rejected", "confirm") == "inconclusive"


@pytest.mark.parametrize("option", [None, "hint"])
def test_end_without_approval_is_inconclusive(option):
    assert derive_cause_status("unverifiable", option) == "inconclusive"
    assert derive_cause_status("rejected", option) == "inconclusive"


def test_inconclusive_presents_no_cause():
    assert presentable_cause("inconclusive", "fila de pagamentos") is None


@pytest.mark.parametrize("status", ["asserted", "probable"])
def test_other_statuses_present_cause(status):
    assert presentable_cause(status, "fila de pagamentos") == "fila de pagamentos"


def test_require_no_cause_raises_when_inconclusive_has_cause():
    with pytest.raises(ValueError):
        require_no_cause("inconclusive", "fila de pagamentos")


def test_require_no_cause_accepts_valid_combinations():
    require_no_cause("inconclusive", None)
    require_no_cause("asserted", "fila de pagamentos")
