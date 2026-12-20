"""Modo produção: Supabase (PGVector) para documentos e memória, e `PostgresSaver` no checkpoint.

Segue a Aula 6: `SupabaseVectorStore` sobre o cliente `supabase`, com a tabela `documents` e a
função `match_documents` (SQL em `scripts/supabase/create_tables.sql`). A memória de longo prazo
usa o mesmo mecanismo em outra tabela (`memory_documents`, id de texto). Os segredos vêm do
ambiente (`.env`): SUPABASE_URL, SUPABASE_SERVICE_KEY e SUPABASE_DB_URL; os nomes das tabelas vêm
de `production` no `config.yml`.
"""

from __future__ import annotations

import contextlib
import os
import warnings
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from dotenv import load_dotenv
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_core.vectorstores import VectorStore

from agent.memory import _CachedEmbeddings, default_embeddings
from agent.settings import ProductionSettings, env_file_path, get_settings

with warnings.catch_warnings():
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    from langchain_community.vectorstores import SupabaseVectorStore

__all__ = [
    "DEFAULT_DB_URL",
    "ProductionBackends",
    "DistanceIndex",
    "ProductionError",
    "SupabaseCredentials",
    "SupabaseStore",
    "build_postgres_saver",
    "build_production",
    "connect_postgres",
    "read_credentials",
]

# Postgres do `supabase start` (porta 54322, usuário e senha padrão do ambiente local).
DEFAULT_DB_URL = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
LOCAL_HOSTS = ("127.0.0.1", "localhost")


class ProductionError(RuntimeError):
    """Configuração do modo produção ausente ou inválida."""


@dataclass(frozen=True)
class SupabaseCredentials:
    """Onde está o Supabase: API (`url` e `key`) e Postgres direto (`db_url`, do checkpointer).
    `db_url` só tem padrão (o Postgres do `supabase start`) quando a URL da API é local."""

    url: str
    key: str
    db_url: str | None = None

    def require_db_url(self) -> str:
        if not self.db_url:
            raise ProductionError(
                "Supabase remoto precisa de SUPABASE_DB_URL no .env (string de conexão do "
                "Postgres, usada pelo checkpointer e pelo --schema)."
            )
        return self.db_url


@dataclass
class ProductionBackends:
    """O que o modo produção entrega ao grafo: documentos, memória e checkpointer."""

    documents: VectorStore
    memory_store: VectorStore
    embeddings: Embeddings
    checkpointer: Any = None

    @property
    def documents_index(self) -> DistanceIndex:
        """Os documentos com score em distância, como o índice FAISS, para `retrieval`."""
        return DistanceIndex(self.documents)


class SupabaseStore(SupabaseVectorStore):
    """`SupabaseVectorStore` com a interface que a `LongTermMemory` usa: busca com score e
    leitura por id. O score é a similaridade de cosseno (1 - distância) da função `match_*`."""

    def similarity_search_with_score(
        self, query: str, k: int = 4, filter: dict[str, Any] | None = None, **kwargs: Any
    ) -> list[tuple[Document, float]]:
        vector = self._embedding.embed_query(query)
        return self.similarity_search_by_vector_with_relevance_scores(
            vector, k=k, filter=filter, **kwargs
        )

    def clear(self) -> None:
        """Apaga todas as linhas da tabela (recarga idempotente)."""
        self._client.from_(self.table_name).delete().not_.is_("id", "null").execute()

    def get_by_ids(self, ids: Sequence[str], /) -> list[Document]:
        if not ids:
            return []
        query = self._client.from_(self.table_name).select("id,content,metadata")
        rows = query.in_("id", list(ids)).execute().data
        return [
            Document(id=str(row["id"]), page_content=row["content"], metadata=row["metadata"])
            for row in rows
        ]


class DistanceIndex:
    """Visão de um store de documentos com o score do FAISS: distância L2 ao quadrado (menor =
    melhor). A função `match_*` devolve similaridade de cosseno; com vetores unitários (os da
    OpenAI) a distância é 2 * (1 - cosseno), então o limiar `no_coverage_threshold` vale igual."""

    def __init__(self, store: VectorStore) -> None:
        self._store = store

    def similarity_search_with_score(
        self, query: str, k: int = 4, filter: dict[str, Any] | None = None, **kwargs: Any
    ) -> list[tuple[Document, float]]:
        found = self._store.similarity_search_with_score(query, k=k, filter=filter, **kwargs)
        return [(doc, 2 * (1 - similarity)) for doc, similarity in found]


def _is_local(url: str) -> bool:
    return urlparse(url).hostname in LOCAL_HOSTS


def read_credentials(env: Mapping[str, str] | None = None) -> SupabaseCredentials:
    """Lê SUPABASE_URL, SUPABASE_SERVICE_KEY e SUPABASE_DB_URL; sem `env`, usa o ambiente do
    processo depois de carregar o `.env`. Sem URL ou chave, a mensagem diz o que fazer."""
    if env is None:
        path = env_file_path()
        if path is not None:
            load_dotenv(path)
        env = os.environ
    missing = [name for name in ("SUPABASE_URL", "SUPABASE_SERVICE_KEY") if not env.get(name)]
    if missing:
        raise ProductionError(
            f"Modo production precisa de {' e '.join(missing)} no .env "
            "(rode `supabase start`; `supabase status` mostra a URL e a service_role key)."
        )
    url = env["SUPABASE_URL"]
    db_url = env.get("SUPABASE_DB_URL") or (DEFAULT_DB_URL if _is_local(url) else None)
    return SupabaseCredentials(url, env["SUPABASE_SERVICE_KEY"], db_url)


def _create_client(url: str, key: str) -> Any:
    from supabase import create_client

    return create_client(url, key)


def _store(
    client: Any, embeddings: Embeddings, table: str, query: str, settings: ProductionSettings
) -> SupabaseStore:
    return SupabaseStore(
        client,
        embeddings,
        table_name=table,
        query_name=query,
        chunk_size=settings.upload_chunk_size,
    )


def connect_postgres(db_url: str) -> Any:
    from psycopg import Connection
    from psycopg.rows import dict_row

    return Connection.connect(db_url, autocommit=True, prepare_threshold=0, row_factory=dict_row)


def _close(connection: Any) -> None:
    """Fecha a conexão que ficou aberta depois de uma falha, sem mascarar o erro original."""
    close = getattr(connection, "close", None)
    if close is not None:
        with contextlib.suppress(Exception):
            close()


def _embeddings_or_fail() -> Embeddings:
    try:
        return default_embeddings()
    except Exception as error:
        raise ProductionError(
            "Modo production precisa de OPENAI_API_KEY no .env para os embeddings "
            f"(vale mesmo com o LLM DeepSeek): {error}"
        ) from error


def build_postgres_saver(
    db_url: str,
    *,
    connect: Callable[[str], Any] = connect_postgres,
    saver_cls: Any = None,
) -> Any:
    """`PostgresSaver` numa conexão própria (autocommit, como pede o saver) e com as tabelas
    de checkpoint criadas (`setup()` é idempotente)."""
    if saver_cls is None:
        from langgraph.checkpoint.postgres import PostgresSaver

        saver_cls = PostgresSaver
    connection = None
    try:
        connection = connect(db_url)
        saver = saver_cls(connection)
        saver.setup()
    except Exception as error:
        _close(connection)
        raise ProductionError(
            f"Não consegui abrir o Postgres do Supabase em SUPABASE_DB_URL: {error}"
        ) from error
    return saver


def build_production(
    embeddings: Embeddings | None = None,
    *,
    use_checkpointer: bool = True,
    env: Mapping[str, str] | None = None,
    settings: ProductionSettings | None = None,
    client_factory: Callable[[str, str], Any] = _create_client,
    saver_factory: Callable[[str], Any] = build_postgres_saver,
) -> ProductionBackends:
    """Monta os `SupabaseVectorStore` (documentos e memória) e, se pedido, o `PostgresSaver`.

    Sem SUPABASE_URL ou SUPABASE_SERVICE_KEY levanta `ProductionError`. Os clientes e o saver
    entram por argumento para os testes não abrirem rede.
    """
    cfg = settings or get_settings().production
    credentials = read_credentials(env)
    model = embeddings or _embeddings_or_fail()
    client = client_factory(credentials.url, credentials.key)
    return ProductionBackends(
        documents=_store(client, model, cfg.documents_table, cfg.documents_query, cfg),
        # `_update_metadata` regrava o documento (e reembeda): o cache evita a chamada repetida.
        memory_store=_store(
            client, _CachedEmbeddings(model), cfg.memory_table, cfg.memory_query, cfg
        ),
        embeddings=model,
        checkpointer=saver_factory(credentials.require_db_url()) if use_checkpointer else None,
    )
