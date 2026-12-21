"""Entrada da LangGraph Platform (`langgraph.json`) e o modelo que a deixa subir sem chave."""

from __future__ import annotations

from typing import Any

from langchain_core.language_models import BaseChatModel

from agent.multiagent.adapters.langgraph.graph import build_graph
from agent.settings import get_settings


class UnconfiguredChatModel(BaseChatModel):
    """Modelo de chat sem chave: o grafo monta, e só a chamada ao modelo falha, dizendo o motivo.
    Serve à LangGraph Platform subir (e listar o assistant) num ambiente sem chave de API."""

    reason: str = "LLM sem chave de API"

    @property
    def _llm_type(self) -> str:
        return "unconfigured"

    def _generate(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(self.reason)

    def bind_tools(self, tools: Any, **kwargs: Any) -> UnconfiguredChatModel:
        return self

    def with_structured_output(self, schema: Any, **kwargs: Any) -> UnconfiguredChatModel:
        return self


def platform_graph():
    """Grafo sem checkpointer (a Platform guarda o estado), no modo de `mode` em `config.yml`
    (ou da variável MODE). Sem chave do LLM o grafo sobe com `UnconfiguredChatModel`."""
    from agent.config import choose_llm

    try:
        llm = choose_llm()
    except RuntimeError as error:
        llm = UnconfiguredChatModel(reason=str(error))
    return build_graph(use_checkpointer=False, mode=get_settings().mode, llm=llm)
