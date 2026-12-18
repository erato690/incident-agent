"""Testes das regras de parada do domínio (princípio XI), sem framework."""

from pathlib import Path

import pytest

from agent.multiagent.domain import stopping
from agent.multiagent.domain.stopping import (
    MAX_HINTS,
    MAX_ROUNDS,
    MAX_SYNTHESES,
    MAX_TESTER_REJECTIONS,
    can_accept_hint,
    can_redo_synthesis,
    continue_collection,
    missing_votes,
    next_after_tester,
)


def test_constants():
    assert (MAX_ROUNDS, MAX_TESTER_REJECTIONS, MAX_HINTS, MAX_SYNTHESES) == (8, 2, 1, 2)


@pytest.mark.parametrize(
    ("new_fact", "round_number", "expected"),
    [(True, 0, True), (True, 7, True), (True, 8, False), (False, 3, False), (False, 8, False)],
)
def test_continue_collection(new_fact, round_number, expected):
    assert continue_collection(new_fact, round_number) is expected


def test_missing_votes_returns_specialists_not_executed():
    assert missing_votes(["observability"]) == ["data", "code"]
    assert missing_votes(["code", "data", "observability"]) == []
    assert missing_votes([]) == ["observability", "data", "code"]


def test_approved_goes_to_synthesize():
    assert next_after_tester("approved", 0, 3) == "synthesize"


def test_approved_wins_over_round_limit():
    assert next_after_tester("approved", 0, 8) == "synthesize"


def test_first_rejection_goes_to_dispatch():
    assert next_after_tester("rejected", 1, 3) == "dispatch"


def test_second_rejection_pauses():
    assert next_after_tester("rejected", 2, 3) == "pause"


def test_unverifiable_pauses():
    assert next_after_tester("unverifiable", 0, 3) == "pause"


def test_rejection_at_round_limit_pauses():
    assert next_after_tester("rejected", 1, 8) == "pause"


def test_hint_accepted_only_once():
    assert can_accept_hint(False) is True
    assert can_accept_hint(True) is False


def test_synthesizer_redone_at_most_once():
    assert can_redo_synthesis(1) is True
    assert can_redo_synthesis(2) is False


def test_module_has_no_framework_imports():
    source = Path(stopping.__file__).read_text(encoding="utf-8")
    assert "langgraph" not in source and "google.adk" not in source
