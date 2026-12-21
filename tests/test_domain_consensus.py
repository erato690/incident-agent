"""Regras de consenso ponderado (domínio puro, sem framework)."""

import pytest

from agent.multiagent.contracts import ReviewedVote
from agent.multiagent.domain.consensus import (
    MAX_DEBATE_ROUNDS,
    TOLERANCE,
    ConsensusScoreboard,
    authority_weight,
    calculate_scoreboard,
    decide_consensus,
    has_votes,
    is_vote,
)


def _vote(worker, hypothesis, confidence):
    return ReviewedVote(
        worker=worker, hypothesis=hypothesis, confidence=confidence, justification="x"
    )


def _pool_esgotado():
    return [
        _vote("observability", "pool_conexoes", 0.7),
        _vote("data", "pool_conexoes", 0.8),
        _vote("code", "deploy_com_bug", 0.9),
    ]


def test_authority_weight_domain_outside_and_none():
    assert authority_weight("data", "pool_conexoes") == 1.0
    assert authority_weight("observability", "pool_conexoes") == 0.5
    assert authority_weight("code", None) == 0.0


def test_constants():
    assert TOLERANCE == 0.15
    assert MAX_DEBATE_ROUNDS == 5


def test_scoreboard_sums_weight_times_confidence_normalized():
    board = calculate_scoreboard(_pool_esgotado())
    rnd = board.rounds[0]
    assert rnd.weights == [0.5, 1.0, 1.0]
    assert rnd.scores["pool_conexoes"] == pytest.approx(1.15)
    assert rnd.scores["deploy_com_bug"] == pytest.approx(0.9)
    assert sum(rnd.normalized.values()) == pytest.approx(1.0)
    assert rnd.normalized["pool_conexoes"] == pytest.approx(1.15 / 2.05)


def test_pool_esgotado_margin_is_012_and_asks_debate():
    board = calculate_scoreboard(_pool_esgotado())
    assert board.margin == pytest.approx(0.12, abs=0.005)
    decision = decide_consensus(board, round_number=1)
    assert decision.outcome == "debate"
    assert decision.scoreboard.winner is None


def test_winner_when_margin_at_least_tolerance():
    votes = [
        _vote("data", "pool_conexoes", 0.9),
        _vote("code", "deploy_com_bug", 0.3),
    ]
    decision = decide_consensus(calculate_scoreboard(votes), round_number=1)
    assert decision.outcome == "winner"
    assert decision.scoreboard.winner == "pool_conexoes"
    assert decision.scoreboard.tied == []


def test_single_hypothesis_wins_without_debate():
    votes = [_vote("data", "banco_lento", 0.6), _vote("observability", "banco_lento", 0.5)]
    board = calculate_scoreboard(votes)
    assert board.margin == pytest.approx(1.0)
    decision = decide_consensus(board, round_number=1)
    assert decision.outcome == "winner"
    assert decision.scoreboard.winner == "banco_lento"


def test_debate_below_round_limit_and_tie_at_limit():
    board = calculate_scoreboard(_pool_esgotado())
    assert decide_consensus(board, MAX_DEBATE_ROUNDS - 1).outcome == "debate"
    final = decide_consensus(board, MAX_DEBATE_ROUNDS)
    assert final.outcome == "tied"
    assert final.scoreboard.winner is None
    assert set(final.scoreboard.tied) == {"pool_conexoes", "deploy_com_bug"}


def test_new_round_appends_to_previous_board():
    board = calculate_scoreboard(_pool_esgotado())
    revised = [
        _vote("observability", "pool_conexoes", 0.9),
        _vote("data", "pool_conexoes", 0.9),
        _vote("code", "deploy_com_bug", 0.4),
    ]
    board = calculate_scoreboard(revised, previous=board)
    assert isinstance(board, ConsensusScoreboard)
    assert len(board.rounds) == 2
    assert decide_consensus(board, round_number=2).outcome == "winner"


def test_empty_votes_rejected():
    with pytest.raises(ValueError):
        calculate_scoreboard([])


def test_all_zero_confidence_has_no_winner():
    votes = [_vote("data", "pool_conexoes", 0.0), _vote("code", "deploy_com_bug", 0.0)]
    board = calculate_scoreboard(votes)
    assert board.margin == 0.0
    assert decide_consensus(board, MAX_DEBATE_ROUNDS).outcome == "tied"


def _finding(hypothesis, status="ok", confidence=0.8):
    return {"hypothesis": hypothesis, "status": status, "confidence": confidence}


def test_has_votes_true_with_valid_finding():
    assert has_votes([_finding("banco_lento")]) is True


def test_has_votes_false_without_findings_or_hypothesis():
    assert has_votes([]) is False
    assert has_votes([_finding(None)]) is False


def test_has_votes_ignores_failed_findings():
    assert has_votes([_finding("banco_lento", status="error")]) is False


def test_has_votes_ignores_rejected_hypotheses():
    assert has_votes([_finding("banco_lento")], ["banco_lento"]) is False
    assert has_votes([_finding("banco_lento"), _finding("rate_limit")], ["banco_lento"]) is True


def test_zero_confidence_is_abstention_not_a_vote():
    assert is_vote(_finding("pool_conexoes", confidence=0.0)) is False
    assert has_votes([_finding("pool_conexoes", confidence=0.0)]) is False
    assert has_votes([_finding("pool_conexoes", confidence=0.0), _finding("rate_limit")]) is True
