"""Moderação (camada 1) via API gratuita da OpenAI; nunca quebra o fluxo (R4).

Limiar de bloqueio por categoria em `moderation.thresholds` (category_scores de 0 a 1). Jargão
técnico ("OOMKilled", "kill -9") puxa violence/harassment para cima sem ser nocivo, então
essas categorias só bloqueiam com score alto; as graves bloqueiam com score baixo.
"""

import os

from openai import OpenAI

from agent.schemas import ModerationResult
from agent.settings import get_settings

_warned = False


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
    settings = get_settings()
    try:
        result = OpenAI().moderations.create(model=settings.llm.moderation_model, input=text)
        result = result.results[0]
    except Exception as error:  # qualquer falha de rede ou API
        return _skip(f"erro no cliente: {error}")
    scores = result.category_scores.model_dump(by_alias=True)
    limits = settings.moderation
    blocked = [
        category
        for category, score in scores.items()
        if score >= limits.thresholds.get(category, limits.default_threshold)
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
