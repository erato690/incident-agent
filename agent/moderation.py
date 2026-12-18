"""Moderação (camada 1) via API gratuita da OpenAI; nunca quebra o fluxo (R4)."""

import os

from openai import OpenAI

from agent.schemas import ModerationResult

_warned = False

# Limiar de bloqueio por categoria (category_scores de 0 a 1). Jargão técnico ("OOMKilled",
# "kill -9", "matar o processo") puxa violence/harassment para cima sem ser nocivo, então essas
# categorias só bloqueiam com score alto. Categorias graves bloqueiam com score baixo.
THRESHOLDS = {
    "violence": 0.85,
    "violence/graphic": 0.85,
    "harassment": 0.85,
    "harassment/threatening": 0.6,
    "hate": 0.6,
    "hate/threatening": 0.3,
    "illicit": 0.85,
    "illicit/violent": 0.6,
    "sexual": 0.6,
    "sexual/minors": 0.1,
    "self-harm": 0.3,
    "self-harm/intent": 0.3,
    "self-harm/instructions": 0.3,
}
DEFAULT_THRESHOLD = 0.5  # categoria nova que ainda não está na tabela


def _skip(reason: str) -> ModerationResult:
    """Devolve 'skipped' e avisa só na primeira vez da sessão."""
    global _warned
    if not _warned:
        _warned = True
        print(f"Moderação pulada: {reason}")
    return ModerationResult(status="skipped", reason=reason)


def moderate(text: str) -> ModerationResult:
    """Classifica o texto (já mascarado) com limiar por categoria; sem chave ou com erro, pula."""
    if not os.getenv("OPENAI_API_KEY"):
        return _skip("OPENAI_API_KEY ausente")
    try:
        result = OpenAI().moderations.create(model="omni-moderation-latest", input=text)
        result = result.results[0]
    except Exception as error:  # qualquer falha de rede ou API
        return _skip(f"erro no cliente: {error}")
    scores = result.category_scores.model_dump(by_alias=True)
    blocked = [
        category
        for category, score in scores.items()
        if score >= THRESHOLDS.get(category, DEFAULT_THRESHOLD)
    ]
    if blocked:
        return ModerationResult(
            status="flagged",
            categories=blocked,
            scores={category: scores[category] for category in blocked},
        )
    if result.flagged:  # a OpenAI marcou, mas abaixo do nosso limiar: registra e segue
        marked_items = [
            category
            for category, marked in result.categories.model_dump(by_alias=True).items()
            if marked
        ]
        return ModerationResult(
            status="warning",
            categories=marked_items,
            scores={category: scores.get(category, 0.0) for category in marked_items},
        )
    return ModerationResult(status="ok")
