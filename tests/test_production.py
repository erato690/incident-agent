"""Modo produção: Supabase (documentos e memória) e PostgresSaver, com clientes falsos, sem rede."""

import json
import math
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import InMemorySaver

import agent.config
from agent.memory import LongTermMemory
from agent.multiagent.adapters.langgraph import graph as graph_module
from agent.multiagent.adapters.langgraph import platform as platform_module
from agent.multiagent.adapters.langgraph import production as production_module
from agent.multiagent.adapters.langgraph.production import (
    DEFAULT_DB_URL,
    DistanceIndex,
    ProductionBackends,
    ProductionError,
    SupabaseStore,
    build_postgres_saver,
    build_production,
    read_credentials,
)
from agent.schemas import Episode, MemoryResolution, SemanticFact
from agent.settings import ProductionSettings, get_settings, reset_settings_cache
from scripts import load_supabase
from tests.entry_fakes import config, make_graph

EMBEDDINGS = DeterministicFakeEmbedding(size=16)
ENV = {"SUPABASE_URL": "http://127.0.0.1:54321", "SUPABASE_SERVICE_KEY": "service-key"}
NOW = datetime(2026, 12, 1, 12, 0)
INSERT = RunnableLambda(lambda _: MemoryResolution(action="insert_new", reason="novo"))
ROOT = Path(__file__).resolve().parent.parent


# --- cliente Supabase falso -----------------------------------------------------------------


class FakeTable:
    """Tabela com a parte da API do PostgREST que o `SupabaseStore` usa."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.serial = 0
        self.action = "select"
        self.wanted: list[str] | None = None
        self.payload: list[dict[str, Any]] = []

    @property
    def not_(self) -> "FakeTable":
        return self

    def is_(self, *_: Any) -> "FakeTable":
        return self

    def upsert(self, rows: list[dict[str, Any]]) -> "FakeTable":
        self.action, self.payload = "upsert", rows
        return self

    def select(self, _: str) -> "FakeTable":
        self.action = "select"
        return self

    def in_(self, _: str, ids: list[str]) -> "FakeTable":
        self.wanted = [str(i) for i in ids]
        return self

    def eq(self, _: str, value: Any) -> "FakeTable":
        self.wanted = [str(value)]
        return self

    def delete(self) -> "FakeTable":
        self.action = "delete"
        return self

    def execute(self) -> SimpleNamespace:
        action, self.action = self.action, "select"
        if action == "delete":
            for key in list(self.rows) if self.wanted is None else self.wanted:
                self.rows.pop(key, None)
            self.wanted = None
            return SimpleNamespace(data=[])
        if action == "upsert":
            return SimpleNamespace(data=[self._put(row) for row in self.payload])
        wanted = self.wanted
        self.wanted = None
        return SimpleNamespace(
            data=[r for i, r in self.rows.items() if wanted is None or i in wanted]
        )

    def _put(self, row: dict[str, Any]) -> dict[str, Any]:
        if "id" not in row:
            self.serial += 1
            row = {**row, "id": self.serial}
        self.rows[str(row["id"])] = row
        return {"id": row["id"]}


class FakeRpc:
    """`match_*`: cosseno contra a tabela, com o filtro de metadado `@>` por igualdade."""

    def __init__(self, table: FakeTable, params: dict[str, Any]) -> None:
        self.table, self.params_in, self.count = table, params, 1000

    def limit(self, count: int) -> "FakeRpc":
        self.count = count
        return self

    def execute(self) -> SimpleNamespace:
        query, wanted = self.params_in["query_embedding"], self.params_in.get("filter") or {}
        hits = [
            {**row, "similarity": _cosine(query, row["embedding"])}
            for row in self.table.rows.values()
            if all(row["metadata"].get(k) == v for k, v in wanted.items())
        ]
        return SimpleNamespace(data=sorted(hits, key=lambda h: -h["similarity"])[: self.count])


class FakeSupabase:
    def __init__(self) -> None:
        self.tables: dict[str, FakeTable] = {}
        self.functions = {
            "match_documents": "documents",
            "match_memory_documents": "memory_documents",
        }

    def from_(self, name: str) -> FakeTable:
        return self.tables.setdefault(name, FakeTable())

    def rpc(self, name: str, params: dict[str, Any]) -> FakeRpc:
        return FakeRpc(self.from_(self.functions[name]), params)


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def _backends(client: FakeSupabase | None = None, **options: Any) -> ProductionBackends:
    client = client or FakeSupabase()
    return build_production(EMBEDDINGS, env=ENV, client_factory=lambda url, key: client, **options)


# --- credenciais ----------------------------------------------------------------------------


def test_missing_url_fails_with_a_clear_message() -> None:
    with pytest.raises(ProductionError, match="SUPABASE_URL"):
        read_credentials({"SUPABASE_SERVICE_KEY": "k"})


def test_missing_key_fails_naming_the_variable() -> None:
    with pytest.raises(ProductionError, match="SUPABASE_SERVICE_KEY"):
        read_credentials({"SUPABASE_URL": "http://x"})


def test_db_url_defaults_to_the_local_supabase_postgres() -> None:
    assert read_credentials(ENV).db_url == DEFAULT_DB_URL
    custom = read_credentials({**ENV, "SUPABASE_DB_URL": "postgresql://u:p@h:1/d"})
    assert custom.db_url == "postgresql://u:p@h:1/d"


# --- montagem -------------------------------------------------------------------------------


def test_builds_supabase_stores_with_the_configured_table_names() -> None:
    backends = _backends(use_checkpointer=False)
    assert isinstance(backends.documents, SupabaseStore)
    assert (backends.documents.table_name, backends.documents.query_name) == (
        "documents",
        "match_documents",
    )
    assert isinstance(backends.memory_store, SupabaseStore)
    assert backends.memory_store.table_name == "memory_documents"
    assert backends.checkpointer is None


def test_table_names_come_from_the_production_settings() -> None:
    settings = ProductionSettings(documents_table="docs", documents_query="match_docs")
    backends = _backends(settings=settings, use_checkpointer=False)
    assert (backends.documents.table_name, backends.documents.query_name) == ("docs", "match_docs")


def test_checkpointer_is_built_from_the_db_url() -> None:
    urls: list[str] = []
    backends = _backends(saver_factory=lambda url: urls.append(url) or "saver")
    assert backends.checkpointer == "saver"
    assert urls == [DEFAULT_DB_URL]


def test_build_postgres_saver_connects_and_creates_the_tables() -> None:
    created: list[Any] = []

    class FakeSaver:
        def __init__(self, conn: Any) -> None:
            self.conn, self.ready = conn, False
            created.append(self)

        def setup(self) -> None:
            self.ready = True

    saver = build_postgres_saver(
        "postgresql://x", connect=lambda url: f"conn:{url}", saver_cls=FakeSaver
    )
    assert saver is created[0] and saver.conn == "conn:postgresql://x" and saver.ready


def test_build_postgres_saver_wraps_connection_errors() -> None:
    def refuse(_: str) -> Any:
        raise OSError("recusada")

    with pytest.raises(ProductionError, match="SUPABASE_DB_URL.*recusada"):
        build_postgres_saver("postgresql://x", connect=refuse, saver_cls=object)


# --- store ----------------------------------------------------------------------------------


def test_documents_are_stored_searched_and_cleared() -> None:
    client = FakeSupabase()
    store = _backends(client, use_checkpointer=False).documents
    store.add_documents([_doc("pool de conexões esgotado"), _doc("certificado expirado")])
    assert len(client.tables["documents"].rows) == 2
    [(best, score)] = store.similarity_search_with_score("pool de conexões esgotado", k=1)
    assert best.page_content == "pool de conexões esgotado" and score == pytest.approx(1.0)
    store.clear()
    assert client.tables["documents"].rows == {}


def _doc(text: str) -> Any:
    from langchain_core.documents import Document

    return Document(page_content=text, metadata={"kind": "runbook"})


def test_get_by_ids_returns_documents_with_their_id() -> None:
    store = _backends(use_checkpointer=False).memory_store
    store.add_documents([_doc("a"), _doc("b")], ids=["x", "y"])
    [found] = store.get_by_ids(["y"])
    assert (found.id, found.page_content) == ("y", "b")
    assert store.get_by_ids([]) == []


def test_long_term_memory_works_on_the_supabase_store() -> None:
    client = FakeSupabase()
    backends = _backends(client, use_checkpointer=False)
    memory = LongTermMemory(EMBEDDINGS, None, lambda: NOW, store=backends.memory_store)
    episode = Episode(
        service="pedidos-api",
        cause="pool esgotado",
        incident_id="i-1",
        session_id="s-1",
        summary="500 no checkout",
        origin="engineer",
        created_at=NOW,
    )
    saved = memory.record_episode(episode, INSERT).episode
    found = memory.query_episodes("pedidos-api", "pool esgotado 500 no checkout", min_similarity=0)
    assert [f.episode.memory_id for f in found] == [saved.memory_id]
    assert memory.get_episode("pedidos-api", saved.memory_id).accesses == 1
    assert list(client.tables["memory_documents"].rows) == [saved.memory_id]


# --- build_graph(mode="production") ---------------------------------------------------------


def test_build_graph_in_production_without_supabase_url_fails(monkeypatch) -> None:
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_KEY", raising=False)
    with pytest.raises(ProductionError, match="SUPABASE_URL"):
        make_graph(mode="production", use_checkpointer=True)


def test_build_graph_in_production_uses_the_supabase_memory_and_postgres_checkpointer(
    monkeypatch,
) -> None:
    saver = InMemorySaver()
    backends = _backends(saver_factory=lambda _: saver)
    asked: list[bool] = []

    def fake_build_production(*, use_checkpointer: bool) -> ProductionBackends:
        asked.append(use_checkpointer)
        return backends

    monkeypatch.setattr(production_module, "build_production", fake_build_production)
    graph = make_graph(mode="production", use_checkpointer=True)
    assert graph.checkpointer is saver and asked == [True]
    result = graph.invoke({"messages": [("user", "o pedidos-api está com erro")]}, config("t1"))
    assert result["messages"]


def test_platform_mode_has_no_checkpointer_and_still_uses_supabase(monkeypatch) -> None:
    backends = _backends(use_checkpointer=False)
    monkeypatch.setattr(production_module, "build_production", lambda *, use_checkpointer: backends)
    graph = make_graph(mode="production", use_checkpointer=False)
    assert graph.checkpointer is None


# --- entrada da LangGraph Platform ----------------------------------------------------------


def test_platform_graph_builds_without_an_llm_key(monkeypatch) -> None:
    def no_key(*_: Any) -> Any:
        raise RuntimeError("Defina OPENAI_API_KEY no .env")

    monkeypatch.setattr(agent.config, "choose_llm", no_key)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    graph = platform_module.platform_graph()
    assert graph.checkpointer is None
    # a primeira chamada ao modelo falha e a barreira de entrada responde fechada (resposta fixa)
    result = graph.invoke({"messages": [("user", "pedidos-api com erro")]})
    assert result["fixed_response"]["category"] == "guardrail_unavailable"
    assert not result.get("analysis")
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        platform_module.UnconfiguredChatModel(reason="OPENAI_API_KEY").invoke("oi")


def test_langgraph_json_points_to_an_existing_function() -> None:
    spec = json.loads((ROOT / "langgraph.json").read_text(encoding="utf-8"))
    path, function = spec["graphs"]["incident_agent"].rsplit(":", 1)
    assert path == "./agent/multiagent/adapters/langgraph/platform.py"
    assert (ROOT / path).exists() and callable(getattr(platform_module, function))
    assert "env" not in spec, "segredos ficam no .env lido pelo código, não no langgraph.json"


# --- carga (scripts/load_supabase.py) -------------------------------------------------------


def test_load_documents_replaces_the_table_with_the_chunks(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("---\ntipo: runbook\ntitulo: A\n---\ncorpo do runbook", "utf-8")
    client = FakeSupabase()
    store = _backends(client, use_checkpointer=False).documents
    assert load_supabase.load_documents_to(store, tmp_path) == 1
    assert load_supabase.load_documents_to(store, tmp_path) == 1  # idempotente: apaga antes
    [row] = client.tables["documents"].rows.values()
    assert row["metadata"]["kind"] == "runbook" and row["content"] == "corpo do runbook"


def test_load_memory_copies_the_json_into_the_memory_table(tmp_path: Path) -> None:
    client = FakeSupabase()
    backends = _backends(client, use_checkpointer=False)
    episode = Episode(
        service="pedidos-api",
        cause="pool",
        incident_id="i",
        session_id="s",
        summary="500",
        origin="engineer",
        created_at=NOW,
    )
    file = tmp_path / "memoria.json"
    file.write_text(json.dumps({"episodica": [episode.model_dump(mode="json")], "semantica": []}))
    assert load_supabase.load_memory_to(backends, file) == 1
    assert list(client.tables["memory_documents"].rows) == [episode.memory_id]
    assert load_supabase.load_memory_to(backends, tmp_path / "nao-existe.json") == 0
    assert list(client.tables["memory_documents"].rows) == [episode.memory_id]  # não apagou
    empty = tmp_path / "vazia.json"
    empty.write_text(json.dumps({"episodica": [], "semantica": []}))
    assert load_supabase.load_memory_to(backends, empty) == 0
    assert len(client.tables["memory_documents"].rows) == 1  # origem vazia não apaga
    assert load_supabase.load_memory_to(backends, empty, replace=True) == 0
    assert client.tables["memory_documents"].rows == {}  # só com --replace


def test_empty_documents_folder_keeps_the_table_unless_replace(tmp_path: Path) -> None:
    client = FakeSupabase()
    store = _backends(client, use_checkpointer=False).documents
    store.add_documents([_doc("antigo")])
    assert load_supabase.load_documents_to(store, tmp_path) == 0
    assert len(client.tables["documents"].rows) == 1
    assert load_supabase.load_documents_to(store, tmp_path, replace=True) == 0
    assert client.tables["documents"].rows == {}


def test_default_memory_file_is_the_repository_sample() -> None:
    memory_file = get_settings().paths.memory_file
    assert memory_file == ROOT / "dados_dummy" / "memoria_longo_prazo.json"
    backends = _backends(use_checkpointer=False)
    assert load_supabase.load_memory_to(backends, memory_file) >= 1


def test_apply_schema_runs_the_sql_and_sets_up_the_checkpointer() -> None:
    executed: list[str] = []

    class Connection:
        def __enter__(self) -> "Connection":
            return self

        def __exit__(self, *_: Any) -> None:
            return None

        def execute(self, sql: str, prepare: bool | None = None) -> None:
            # vários comandos num arquivo só não podem ir como comando preparado
            assert prepare is False
            executed.append(sql)

    class Saver:
        setup_calls = 0

        def __init__(self, conn: Any) -> None: ...

        def setup(self) -> None:
            Saver.setup_calls += 1

    load_supabase.apply_schema("postgresql://x", connect=lambda _: Connection(), saver_cls=Saver)
    assert "match_documents" in executed[0] and "match_memory_documents" in executed[0]
    assert Saver.setup_calls == 1


def test_loader_main_without_supabase_variables_exits_with_an_error(monkeypatch, capsys) -> None:
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.setattr(load_supabase, "load_dotenv", lambda: None)
    assert load_supabase.main([]) == 1
    assert "SUPABASE_URL" in capsys.readouterr().err


# --- modo explícito no config.yml -----------------------------------------------------------


def test_mode_comes_from_config_and_the_mode_variable(monkeypatch) -> None:
    assert get_settings().mode == "dummy"
    monkeypatch.setenv("MODE", "production")
    reset_settings_cache()
    assert get_settings().mode == "production"


def test_build_graph_without_mode_uses_the_configured_one(monkeypatch) -> None:
    monkeypatch.setenv("MODE", "production")
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    reset_settings_cache()
    with pytest.raises(ProductionError, match="SUPABASE_URL"):
        make_graph()


def test_platform_graph_ignores_supabase_url_when_mode_is_dummy(monkeypatch) -> None:
    monkeypatch.setenv("SUPABASE_URL", "http://127.0.0.1:54321")
    monkeypatch.setattr(agent.config, "choose_llm", lambda *_: RunnableLambda(lambda _: None))
    seen: dict[str, Any] = {}
    monkeypatch.setattr(
        platform_module, "build_graph", lambda **options: seen.update(options) or "graph"
    )
    assert platform_module.platform_graph() == "graph"
    assert seen["mode"] == "dummy" and seen["use_checkpointer"] is False


# --- embeddings, credenciais remotas e conexão ---------------------------------------------


def test_production_without_openai_key_raises_a_clear_error(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ProductionError, match="OPENAI_API_KEY.*DeepSeek"):
        build_production(env=ENV, client_factory=lambda *_: FakeSupabase(), use_checkpointer=False)


def test_platform_graph_in_production_without_openai_key_raises_production_error(
    monkeypatch,
) -> None:
    monkeypatch.setenv("MODE", "production")
    monkeypatch.setenv("SUPABASE_URL", "http://127.0.0.1:54321")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "k")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    reset_settings_cache()
    monkeypatch.setattr(agent.config, "choose_llm", lambda *_: RunnableLambda(lambda _: None))
    with pytest.raises(ProductionError, match="OPENAI_API_KEY"):
        platform_module.platform_graph()


def test_db_url_default_only_for_a_local_supabase() -> None:
    remote = {"SUPABASE_URL": "https://abc.supabase.co", "SUPABASE_SERVICE_KEY": "k"}
    assert read_credentials({**ENV, "SUPABASE_URL": "http://localhost:54321"}).db_url
    assert read_credentials(remote).db_url is None
    with pytest.raises(ProductionError, match="SUPABASE_DB_URL"):
        build_production(EMBEDDINGS, env=remote, client_factory=lambda *_: FakeSupabase())
    explicit = {**remote, "SUPABASE_DB_URL": "postgresql://u:p@db.abc.supabase.co/postgres"}
    assert read_credentials(explicit).db_url == explicit["SUPABASE_DB_URL"]


def test_failed_saver_setup_closes_the_connection() -> None:
    class Connection:
        closed = False

        def close(self) -> None:
            self.closed = True

    class BrokenSaver:
        def __init__(self, conn: Any) -> None: ...

        def setup(self) -> None:
            raise OSError("sem permissão")

    connection = Connection()
    with pytest.raises(ProductionError, match="sem permissão"):
        build_postgres_saver("postgresql://x", connect=lambda _: connection, saver_cls=BrokenSaver)
    assert connection.closed


def test_dummy_path_does_not_import_the_production_module() -> None:
    import subprocess
    import sys

    code = (
        "import sys, agent.multiagent.adapters.langgraph.graph, "
        "agent.multiagent.adapters.langgraph.wiki\n"
        "assert 'agent.multiagent.adapters.langgraph.production' not in sys.modules"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


# --- a memória do grafo é a do Supabase -----------------------------------------------------


def _capture_writer_memory(monkeypatch) -> list[Any]:
    seen: list[Any] = []
    original = graph_module.build_writer_node

    def spy(memory: Any, *args: Any, **kwargs: Any) -> Any:
        seen.append(memory)
        return original(memory, *args, **kwargs)

    monkeypatch.setattr(graph_module, "build_writer_node", spy)
    return seen


def test_graph_memory_in_production_writes_to_the_supabase_table(monkeypatch) -> None:
    client = FakeSupabase()
    backends = _backends(client, use_checkpointer=False)
    monkeypatch.setattr(production_module, "build_production", lambda *, use_checkpointer: backends)
    seen = _capture_writer_memory(monkeypatch)
    make_graph(mode="production")
    [memory] = seen
    assert memory is not None
    fact = SemanticFact(
        subject="pedidos-api",
        fact="limite de 100 conexões",
        source="user",
        verified_at=NOW,
        valid_until=NOW,
    )
    memory.record_semantic_fact(fact)
    rows = client.tables["memory_documents"].rows
    assert [row["content"] for row in rows.values()] == [memory._fact_document(fact).page_content]


def test_given_memory_wins_in_production_and_the_checkpointer_is_still_built(
    monkeypatch,
) -> None:
    saver = InMemorySaver()
    backends = _backends(saver_factory=lambda _: saver)
    monkeypatch.setattr(production_module, "build_production", lambda *, use_checkpointer: backends)
    seen = _capture_writer_memory(monkeypatch)
    mine = LongTermMemory(EMBEDDINGS)
    graph = make_graph(mode="production", use_checkpointer=True, memory=mine)
    assert seen == [mine] and graph.checkpointer is saver


# --- documentos do Supabase como índice da wiki ---------------------------------------------


def test_distance_index_converts_similarity_to_the_faiss_distance() -> None:
    class Store:
        def similarity_search_with_score(self, query: str, k: int, filter: Any = None):
            self.asked = (query, k, filter)
            return [(_doc("a"), 1.0), (_doc("b"), 0.5), (_doc("c"), 0.0)]

    store = Store()
    found = DistanceIndex(store).similarity_search_with_score("q", k=3, filter={"kind": "x"})  # type: ignore[arg-type]
    assert [score for _, score in found] == [0.0, 1.0, 2.0]
    assert store.asked == ("q", 3, {"kind": "x"})


def _wiki_documents(client: FakeSupabase, backends: ProductionBackends) -> None:
    backends.documents.add_documents(
        [
            Document(
                page_content="pedidos-api limite de conexões",
                metadata={
                    "kind": "documentacao",
                    "subject": "pedidos-api",
                    "title": "Limites do pedidos-api",
                },
            )
        ]
    )


def test_wiki_tool_reads_the_supabase_documents_and_records_the_fact(monkeypatch) -> None:
    from agent.multiagent.adapters.langgraph.wiki import build_wiki_tool

    client = FakeSupabase()
    backends = _backends(client, use_checkpointer=False)
    _wiki_documents(client, backends)
    memory = LongTermMemory(EMBEDDINGS, now=lambda: NOW, store=backends.memory_store)
    tool = build_wiki_tool(memory, backends)
    assert tool is not None
    answer = tool.invoke({"subject": "pedidos-api", "question": "limite de conexões"})
    assert "FATO NOVO DA DOCUMENTAÇÃO" in answer and "limite de conexões" in answer
    assert len(client.tables["memory_documents"].rows) == 1  # fato gravado na wiki


def test_wiki_search_uses_the_configured_chunk_count(monkeypatch) -> None:
    from agent.multiagent.adapters.langgraph.wiki import build_wiki_tool

    monkeypatch.setenv("RETRIEVAL__WIKI_CHUNKS_PER_SEARCH", "7")
    reset_settings_cache()
    asked: list[int] = []

    class Store:
        def similarity_search_with_score(self, query: str, k: int, filter: Any = None):
            asked.append(k)
            return []

    backends = _backends(use_checkpointer=False)
    backends.documents = Store()  # type: ignore[assignment]
    tool = build_wiki_tool(LongTermMemory(EMBEDDINGS, now=lambda: NOW), backends)
    assert tool is not None
    tool.invoke({"subject": "pedidos-api", "question": "limite"})
    assert asked == [7]
