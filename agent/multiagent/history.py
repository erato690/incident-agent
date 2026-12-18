"""Gerenciamento do histórico de mensagens no grafo (Rubrica 1.3 / Aula 1 §3).

Combina filtering (`filter_messages`), merging (`merge_message_runs`) e trimming
(`trim_messages`), mantendo o histórico completo intacto no checkpointer e preservando
`state["observacoes"]` fora do corte (Decisão D2).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.messages import (
    BaseMessage,
    filter_messages,
    merge_message_runs,
    trim_messages,
)

DEFAULT_MAX_TOKENS = 2000


def count_approximate_tokens(messages: Sequence[BaseMessage]) -> int:
    """Contador determinístico offline (~4 caracteres por token + overhead por mensagem)."""
    total = 0
    for msg in messages:
        content = msg.content if isinstance(msg.content, str) else str(msg.content)
        total += max(1, len(content) // 4) + 4
    return total


def prepare_history(
    messages: Sequence[BaseMessage],
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    token_counter: Callable[[Sequence[BaseMessage]], int] | Any | None = None,
    exclude_names: Sequence[str] = ("debug", "interno_privado"),
) -> list[BaseMessage]:
    """Pipeline declarativo filtering -> merging -> trimming (Aula 1 §3.4).

    Mantém a lista original intacta (para o checkpointer) e devolve apenas a janela
    tratada pronta para envio ao LLM.
    """
    if not messages:
        return []

    filtered = filter_messages(
        list(messages),
        include_types=["system", "human", "ai", "tool"],
        exclude_names=list(exclude_names),
    )
    if not filtered:
        return []

    merged = merge_message_runs(filtered)
    counter = token_counter or count_approximate_tokens
    excerpted = trim_messages(
        merged,
        max_tokens=max_tokens,
        strategy="last",
        token_counter=counter,
        include_system=True,
        allow_partial=False,
        start_on="human",
    )
    return list(excerpted)


def build_manage_history_node(
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    token_counter: Callable[[Sequence[BaseMessage]], int] | Any | None = None,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Cria o nó de gerenciamento de histórico do StateGraph.

    - Atualiza `filtered_messages` com a janela filtrada/mesclada/recortada;
    - Nunca altera `messages` (o checkpointer preserva a conversa inteira);
    - Nunca corta `observacoes` (Decisão D2).
    """

    def manage_history(state: dict[str, Any]) -> dict[str, Any]:
        window = prepare_history(
            state.get("messages") or [],
            max_tokens=max_tokens,
            token_counter=token_counter,
        )
        return {"filtered_messages": window}

    return manage_history
