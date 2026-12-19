"""Nós evaluate e debate do consenso (modelo falso, offline)."""

from agent.multiagent.adapters.langgraph.consensus import evaluate, make_debate_node
from agent.multiagent.contracts import ReviewedVote


def _finding(worker, hypothesis, confidence, summary="resumo"):
    return {
        "worker": worker,
        "status": "ok",
        "hypothesis": hypothesis,
        "confidence": confidence,
        "summary": summary,
        "facts": [],
    }


def _pool_esgotado_state():
    return {
        "findings": [
            _finding("observability", "pool_conexoes", 0.7),
            _finding("data", "pool_conexoes", 0.8),
            _finding("code", "deploy_com_bug", 0.9),
        ]
    }


class StubModel:
    """Imita `with_structured_output`: devolve votos prontos por especialista."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def with_structured_output(self, schema, **kwargs):
        assert schema is ReviewedVote
        return self

    def invoke(self, messages):
        text = messages[1].content
        worker = next(
            w for w in self.answers if f"'specialist': '{w}'" in text.split("own_finding")[0]
        )
        self.calls.append((worker, messages))
        answer = self.answers[worker]
        if isinstance(answer, Exception):
            raise answer
        return answer


def _vote(worker, hypothesis, confidence):
    return ReviewedVote(
        worker=worker, hypothesis=hypothesis, confidence=confidence, justification="rev"
    )


def test_evaluate_pool_esgotado_asks_debate():
    out = evaluate(_pool_esgotado_state())
    assert out["consensus"]["outcome"] == "debate"
    assert len(out["consensus"]["scoreboard"]["rounds"]) == 1
    assert out["debate_votes"] == []


def test_evaluate_skips_failed_findings_and_single_hypothesis_wins():
    state = {
        "findings": [
            _finding("observability", "dependencia_externa", 0.9),
            {"worker": "data", "status": "failure", "hypothesis": None},
        ]
    }
    out = evaluate(state)
    assert out["consensus"]["outcome"] == "winner"
    assert out["consensus"]["scoreboard"]["winner"] == "dependencia_externa"


def test_debate_one_call_per_specialist_no_tools():
    state = _pool_esgotado_state() | evaluate(_pool_esgotado_state())
    model = StubModel(
        {
            "observability": _vote("observability", "pool_conexoes", 0.9),
            "data": _vote("data", "pool_conexoes", 0.9),
            "code": _vote("code", "pool_conexoes", 0.4),
        }
    )
    out = make_debate_node(model)(state)
    assert [c[0] for c in model.calls] == ["observability", "data", "code"]
    assert "Brazilian Portuguese" in model.calls[0][1][0].content
    assert "peer_arguments" in model.calls[0][1][1].content
    assert len(out["debate_votes"]) == 3


def test_debate_then_evaluate_gives_winner():
    state = _pool_esgotado_state() | evaluate(_pool_esgotado_state())
    model = StubModel(
        {
            "observability": _vote("observability", "pool_conexoes", 0.9),
            "data": _vote("data", "pool_conexoes", 0.9),
            "code": _vote("code", "pool_conexoes", 0.4),
        }
    )
    state |= make_debate_node(model)(state)
    out = evaluate(state)
    assert out["consensus"]["outcome"] == "winner"
    assert out["consensus"]["scoreboard"]["winner"] == "pool_conexoes"
    assert len(out["consensus"]["scoreboard"]["rounds"]) == 2


def test_debate_model_failure_keeps_previous_vote_and_forces_worker():
    state = _pool_esgotado_state() | evaluate(_pool_esgotado_state())
    model = StubModel(
        {
            "observability": RuntimeError("boom"),
            "data": _vote("code", "pool_conexoes", 0.5),
            "code": _vote("code", "deploy_com_bug", 0.9),
        }
    )
    out = make_debate_node(model)(state)
    by_worker = {v["worker"]: v for v in out["debate_votes"]}
    assert by_worker["observability"]["confidence"] == 0.7
    assert by_worker["data"]["confidence"] == 0.5
    assert set(by_worker) == {"observability", "data", "code"}


def test_evaluate_ties_after_five_rounds():
    state = _pool_esgotado_state()
    state |= evaluate(state)
    for _ in range(4):
        votes = [
            _vote("observability", "pool_conexoes", 0.7).model_dump(),
            _vote("data", "pool_conexoes", 0.8).model_dump(),
            _vote("code", "deploy_com_bug", 0.9).model_dump(),
        ]
        state["debate_votes"] = votes
        state |= evaluate(state)
    assert state["consensus"]["outcome"] == "tied"
    assert set(state["consensus"]["scoreboard"]["tied"]) == {"pool_conexoes", "deploy_com_bug"}


def test_evaluate_ignores_zero_confidence_findings():
    findings = [
        {"worker": "data", "hypothesis": "banco_lento", "confidence": 0.0, "summary": ""},
        {"worker": "code", "hypothesis": "pool_conexoes", "confidence": 0.6, "summary": "diff"},
    ]
    out = evaluate({"findings": findings})
    votes = out["consensus"]["scoreboard"]["rounds"][0]["votes"]
    assert [v["worker"] for v in votes] == ["code"]
