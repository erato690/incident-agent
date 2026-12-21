"""Regras de consenso ponderado, sem framework (Aula 7 §6)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from agent.multiagent.contracts import FailureMode, ReviewedVote, SpecialistName

TOLERANCE = 0.15
MAX_DEBATE_ROUNDS = 5

# Matriz de autoridade no domínio (Parte 5.3 / Aula 7 §6):
# peso 1.0 no próprio domínio e 0.5 fora dele.
DOMAIN_AUTHORITY: dict[SpecialistName, frozenset[str]] = {
    "data": frozenset({"banco_lento", "pool_conexoes"}),
    "code": frozenset({"deploy_com_bug", "configuracao"}),
    "observability": frozenset(
        {"dependencia_externa", "rate_limit", "certificado", "vazamento_memoria"}
    ),
}


def authority_weight(worker: SpecialistName, hypothesis: str | None) -> float:
    """Peso de autoridade do especialista sobre um modo de falha (1.0 no domínio, 0.5 fora)."""
    if hypothesis is None:
        return 0.0
    return 1.0 if hypothesis in DOMAIN_AUTHORITY[worker] else 0.5


class ConsensusRound(BaseModel):
    """Uma rodada de votos: pesos, placar `Σ weight × confidence` e placar normalizado."""

    votes: list[ReviewedVote]
    weights: list[float]
    scores: dict[str, float]
    normalized: dict[str, float]


class ConsensusScoreboard(BaseModel):
    """Placar acumulado do consenso: rodadas, margem, vencedora e empatadas."""

    rounds: list[ConsensusRound] = Field(default_factory=list)
    margin: float = 0.0
    winner: FailureMode | None = None
    tied: list[FailureMode] = Field(default_factory=list)


class ConsensusDecision(BaseModel):
    """Decisão da aresta: vencedora, novo debate ou empate (vai ao Testador)."""

    outcome: Literal["winner", "debate", "tied"]
    scoreboard: ConsensusScoreboard


def _normalize(scores: dict[str, float]) -> dict[str, float]:
    total = sum(scores.values())
    if total == 0:
        return dict.fromkeys(scores, 0.0)
    return {hypothesis: score / total for hypothesis, score in scores.items()}


def _margin(normalized: dict[str, float]) -> float:
    ranked = sorted(normalized.values(), reverse=True)
    second = ranked[1] if len(ranked) > 1 else 0.0
    return round(ranked[0] - second, 9)


def calculate_scoreboard(
    votes: list[ReviewedVote], previous: ConsensusScoreboard | None = None
) -> ConsensusScoreboard:
    """Soma `peso × confiança` por hipótese, normaliza e acrescenta a rodada ao placar."""
    if not votes:
        raise ValueError("Consenso exige ao menos um voto.")
    weights = [authority_weight(vote.worker, vote.hypothesis) for vote in votes]
    scores: dict[str, float] = {}
    for vote, weight in zip(votes, weights, strict=True):
        scores[vote.hypothesis] = scores.get(vote.hypothesis, 0.0) + weight * vote.confidence
    normalized = _normalize(scores)
    new_round = ConsensusRound(votes=votes, weights=weights, scores=scores, normalized=normalized)
    rounds = [*(previous.rounds if previous else []), new_round]
    return ConsensusScoreboard(rounds=rounds, margin=_margin(normalized))


def decide_consensus(
    scoreboard: ConsensusScoreboard,
    round_number: int,
    *,
    tolerance: float = TOLERANCE,
    max_debate_rounds: int = MAX_DEBATE_ROUNDS,
) -> ConsensusDecision:
    """Vencedora se a margem >= `tolerance`; senão debate até `max_debate_rounds`; depois empate."""
    normalized = scoreboard.rounds[-1].normalized
    ranked = sorted(normalized, key=lambda name: normalized[name], reverse=True)
    if scoreboard.margin >= tolerance:
        board = scoreboard.model_copy(update={"winner": ranked[0], "tied": []})
        return ConsensusDecision(outcome="winner", scoreboard=board)
    if round_number < max_debate_rounds:
        return ConsensusDecision(outcome="debate", scoreboard=scoreboard)
    top = normalized[ranked[0]]
    tied = [name for name in ranked if top - normalized[name] < tolerance]
    board = scoreboard.model_copy(update={"winner": None, "tied": tied})
    return ConsensusDecision(outcome="tied", scoreboard=board)


def is_vote(finding: dict[str, Any], rejected: list[str] | None = None) -> bool:
    """Achado que conta como voto: válido, com hipótese não reprovada e confiança acima de zero.

    Confiança 0.0 é abstenção: o especialista não sustenta a hipótese que citou.
    """
    return bool(
        finding.get("status", "ok") == "ok"
        and finding.get("hypothesis")
        and finding["hypothesis"] not in (rejected or [])
        and finding.get("confidence", 0.0) > 0
    )


def has_votes(findings: list[dict[str, Any]], rejected: list[str] | None = None) -> bool:
    """Há achado que conta como voto (senão o consenso não tem o que contar)."""
    return any(is_vote(f, rejected) for f in findings)
