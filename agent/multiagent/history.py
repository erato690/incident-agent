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

MAX_TOKENS_PADRAO = 2000


def contar_tokens_aproximado(mensagens: Sequence[BaseMessage]) -> int:
    """Contador determinístico offline (~4 caracteres por token + overhead por mensagem)."""
    total = 0
    for msg in mensagens:
        conteudo = msg.content if isinstance(msg.content, str) else str(msg.content)
        total += max(1, len(conteudo) // 4) + 4
    return total


def preparar_historico(
    mensagens: Sequence[BaseMessage],
    *,
    max_tokens: int = MAX_TOKENS_PADRAO,
    token_counter: Callable[[Sequence[BaseMessage]], int] | Any | None = None,
    excluir_nomes: Sequence[str] = ("debug", "interno_privado"),
) -> list[BaseMessage]:
    """Pipeline declarativo filtering -> merging -> trimming (Aula 1 §3.4).

    Mantém a lista original intacta (para o checkpointer) e devolve apenas a janela
    tratada pronta para envio ao LLM.
    """
    if not mensagens:
        return []

    filtradas = filter_messages(
        list(mensagens),
        include_types=["system", "human", "ai", "tool"],
        exclude_names=list(excluir_nomes),
    )
    if not filtradas:
        return []

    mescladas = merge_message_runs(filtradas)
    contador = token_counter or contar_tokens_aproximado
    recortadas = trim_messages(
        mescladas,
        max_tokens=max_tokens,
        strategy="last",
        token_counter=contador,
        include_system=True,
        allow_partial=False,
        start_on="human",
    )
    return list(recortadas)


def montar_no_gerenciar_historico(
    *,
    max_tokens: int = MAX_TOKENS_PADRAO,
    token_counter: Callable[[Sequence[BaseMessage]], int] | Any | None = None,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Cria o nó de gerenciamento de histórico do StateGraph.

    - Atualiza `mensagens_filtradas` com a janela filtrada/mesclada/recortada;
    - Nunca altera `messages` (o checkpointer preserva a conversa inteira);
    - Nunca corta `observacoes` (Decisão D2).
    """

    def gerenciar_historico(state: dict[str, Any]) -> dict[str, Any]:
        janela = preparar_historico(
            state.get("messages") or [],
            max_tokens=max_tokens,
            token_counter=token_counter,
        )
        return {"mensagens_filtradas": janela}

    return gerenciar_historico
