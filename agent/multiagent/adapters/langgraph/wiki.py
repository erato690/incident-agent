"""Consulta à documentação no enriquecimento: a ferramenta `query_wiki` sobre o índice certo.

No modo dummy o índice é o FAISS local (`paths.index_dir`); no production, a tabela de
documentos do Supabase. Sem chave de embeddings (OPENAI_API_KEY) ou sem índice gravado a
ferramenta fica desligada (`None`) e o enriquecimento segue com `wiki_context` vazio.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dotenv import load_dotenv
from langchain_core.tools import BaseTool

from agent.memory import LongTermMemory, default_embeddings
from agent.retrieval import load_index
from agent.settings import env_file_path, get_settings
from agent.tools import build_wiki_tools

if TYPE_CHECKING:
    from agent.multiagent.adapters.langgraph.production import ProductionBackends


def local_index(folder: Path | None = None) -> Any | None:
    """Índice FAISS gravado, ou `None` sem chave de embeddings ou sem índice na pasta."""
    path = env_file_path()
    if path is not None:
        load_dotenv(path)
    folder = folder or get_settings().paths.index_dir
    if not os.environ.get("OPENAI_API_KEY") or not (folder / "index.faiss").exists():
        return None
    return load_index(folder, default_embeddings())


def build_wiki_tool(
    memory: LongTermMemory | None, production: ProductionBackends | None = None
) -> BaseTool | None:
    """`query_wiki` sobre os documentos do Supabase (production) ou do FAISS local (dummy).
    Sem memória (o fato consultado e gravado mora nela) ou sem índice, `None`."""
    if memory is None:
        return None
    index = production.documents_index if production is not None else local_index()
    return None if index is None else build_wiki_tools(memory, index)[0]
