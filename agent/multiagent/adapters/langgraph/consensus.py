"""Nós `evaluate` e `debate` do consenso ponderado (adaptador sobre domain/consensus.py)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from agent.multiagent.contracts import ReviewedVote, SpecialistName
from agent.multiagent.domain.consensus import (
    MAX_DEBATE_ROUNDS,
    TOLERANCE,
    ConsensusScoreboard,
    calculate_scoreboard,
    decide_consensus,
    is_vote,
)

SYSTEM_DEBATE = """You are the {specialist} specialist in an incident investigation.
You voted for a failure mode and now you see the arguments of the other specialists.
Review your vote: keep or change the hypothesis and adjust the confidence (0.0 to 1.0)
only if the peers' evidence is stronger than yours in the matter. Do not run tools and
do not invent facts: use only the finding and the arguments you were given.
Return worker, hypothesis, confidence and a short justification.
Always answer in Brazilian Portuguese."""

State = dict[str, Any]


def _initial_votes(
    findings: list[dict[str, Any]], rejected: list[str] | None = None
) -> list[ReviewedVote]:
    """Último achado que conta como voto de cada especialista (ver `is_vote`)."""
    latest = {f["worker"]: f for f in findings if is_vote(f, rejected)}
    return [
        ReviewedVote(
            worker=f["worker"],
            hypothesis=f["hypothesis"],
            confidence=f.get("confidence", 0.0),
            justification=f.get("summary", ""),
        )
        for f in latest.values()
    ]


def _previous_board(state: State) -> ConsensusScoreboard | None:
    consensus = state.get("consensus")
    if not consensus:
        return None
    return ConsensusScoreboard.model_validate(consensus["scoreboard"])


def build_evaluate_node(
    *, tolerance: float = TOLERANCE, max_debate_rounds: int = MAX_DEBATE_ROUNDS
) -> Callable[[State], State]:
    """Fábrica do nó `evaluate` com a tolerância e o teto de debate da configuração."""

    def node(state: State) -> State:
        return evaluate(state, tolerance=tolerance, max_debate_rounds=max_debate_rounds)

    return node


def evaluate(
    state: State, *, tolerance: float = TOLERANCE, max_debate_rounds: int = MAX_DEBATE_ROUNDS
) -> State:
    """Calcula o placar (sem LLM) e grava a decisão em `consensus`."""
    previous = _previous_board(state)
    rejected = state.get("rejected_hypotheses", [])
    votes = [
        v
        for v in (ReviewedVote.model_validate(d) for d in state.get("debate_votes") or [])
        if v.hypothesis not in rejected
    ]
    if not votes:
        votes = _initial_votes(state.get("findings", []), rejected)
        previous = None
    board = calculate_scoreboard(votes, previous)
    decision = decide_consensus(
        board, len(board.rounds), tolerance=tolerance, max_debate_rounds=max_debate_rounds
    )
    return {"consensus": decision.model_dump(mode="json"), "debate_votes": []}


def _own_finding(findings: list[dict[str, Any]], worker: str) -> dict[str, Any] | None:
    own = [f for f in findings if f.get("worker") == worker]
    return own[-1] if own else None


def _debate_prompt(
    vote: ReviewedVote, own: dict[str, Any] | None, peers: list[ReviewedVote]
) -> str:
    peer_arguments = [
        {
            "specialist": p.worker,
            "hypothesis": p.hypothesis,
            "confidence": p.confidence,
            "justification": p.justification,
        }
        for p in peers
    ]
    payload = {
        "specialist": vote.worker,
        "own_finding": {
            "hypothesis": vote.hypothesis,
            "confidence": vote.confidence,
            "justification": vote.justification,
            "facts": (own or {}).get("facts", []),
        },
        "peer_arguments": peer_arguments,
    }
    return str(payload)


def make_debate_node(model: Any) -> Callable[[State], State]:
    """Fábrica do nó `debate`: uma chamada estruturada por especialista, sem ferramentas."""
    structured = model.with_structured_output(ReviewedVote, method="function_calling")

    def debate(state: State) -> State:
        board = ConsensusScoreboard.model_validate(state["consensus"]["scoreboard"])
        last = board.rounds[-1].votes
        findings = state.get("findings", [])
        revised: list[ReviewedVote] = []
        for vote in last:
            peers = [p for p in last if p.worker != vote.worker]
            prompt = _debate_prompt(vote, _own_finding(findings, vote.worker), peers)
            messages = [
                SystemMessage(content=SYSTEM_DEBATE.format(specialist=vote.worker)),
                HumanMessage(content=prompt),
            ]
            revised.append(_review(structured, messages, vote.worker, vote))
        return {"debate_votes": [v.model_dump(mode="json") for v in revised]}

    return debate


def _review(
    structured: Any, messages: list[Any], worker: SpecialistName, fallback: ReviewedVote
) -> ReviewedVote:
    try:
        result = structured.invoke(messages)
    except Exception:  # noqa: BLE001 - falha do modelo mantém o voto anterior
        return fallback
    return ReviewedVote.model_validate(result).model_copy(update={"worker": worker})
