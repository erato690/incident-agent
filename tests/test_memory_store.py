"""`LongTermMemory` sobre a interface `VectorStore`: store padrão e store injetado, sem `.store`."""

from datetime import datetime
from typing import Any

from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding, Embeddings
from langchain_core.runnables import RunnableLambda
from langchain_core.vectorstores import InMemoryVectorStore, VectorStore

from agent.memory import LongTermMemory
from agent.schemas import Episode, MemoryResolution, SemanticFact

NOW = datetime(2026, 11, 2, 12, 0)
EMBEDDINGS = DeterministicFakeEmbedding(size=64)
INSERT = RunnableLambda(lambda _: MemoryResolution(action="insert_new", reason="novo"))


class DictFilterStore(VectorStore):
    """VectorStore mínimo, com filtro de metadado em dicionário (como pgvector ou Chroma) e sem
    nenhum atributo `store`: prova que a memória só usa a interface."""

    def __init__(self, embedding: Embeddings) -> None:
        self.embedding = embedding
        self.rows: dict[str, Document] = {}

    @property
    def embeddings(self) -> Embeddings:
        return self.embedding

    @classmethod
    def from_texts(cls, texts: Any, embedding: Any, metadatas: Any = None, **kwargs: Any):
        raise NotImplementedError

    def add_documents(self, documents: list[Document], **kwargs: Any) -> list[str]:
        ids = kwargs["ids"]
        for document, doc_id in zip(documents, ids, strict=True):
            self.rows[doc_id] = Document(
                id=doc_id, page_content=document.page_content, metadata=dict(document.metadata)
            )
        return list(ids)

    def delete(self, ids: list[str] | None = None, **kwargs: Any) -> None:
        for doc_id in ids or []:
            self.rows.pop(doc_id, None)

    def get_by_ids(self, ids: Any) -> list[Document]:
        return [self.rows[i] for i in ids if i in self.rows]

    def similarity_search(self, query: str, k: int = 4, **kwargs: Any) -> list[Document]:
        return [d for d, _ in self.similarity_search_with_score(query, k, **kwargs)]

    def similarity_search_with_score(
        self, query: str, k: int = 4, **kwargs: Any
    ) -> list[tuple[Document, float]]:
        wanted = kwargs.get("filter") or {}
        assert isinstance(wanted, dict), "este store só aceita filtro em dicionário"
        vector = self.embedding.embed_query(query)
        hits = [
            (d, _cosine(vector, self.embedding.embed_query(d.page_content)))
            for d in self.rows.values()
            if all(d.metadata.get(key) == value for key, value in wanted.items())
        ]
        return sorted(hits, key=lambda hit: hit[1], reverse=True)[:k]


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (sum(x * x for x in a) ** 0.5 * sum(y * y for y in b) ** 0.5)


def _plain_store() -> InMemoryVectorStore:
    return InMemoryVectorStore(embedding=EMBEDDINGS)


def _episode(service: str = "pedidos-api", cause: str = "pool esgotado", **extra: Any) -> Episode:
    data = {
        "incident_id": "inc-1",
        "session_id": "s-1",
        "summary": "500 no checkout",
        "origin": "engineer",
        "created_at": NOW,
        **extra,
    }
    return Episode(service=service, cause=cause, **data)


def _memory(store: Any = None) -> LongTermMemory:
    return LongTermMemory(EMBEDDINGS, None, lambda: NOW, store=store)


def test_default_store_is_an_in_memory_vector_store() -> None:
    assert isinstance(_memory()._store, InMemoryVectorStore)


def test_injected_store_receives_the_documents() -> None:
    store = _plain_store()
    memory = _memory(store)
    episode = memory.record_episode(_episode(), INSERT).episode
    [document] = store.get_by_ids([episode.memory_id])
    assert document.metadata["kind"] == "episodica"
    assert memory._store is store


def test_get_by_id_and_listing_by_service_work_on_the_injected_store() -> None:
    memory = _memory(_plain_store())
    mine = memory.record_episode(_episode(), INSERT).episode
    memory.record_episode(_episode(service="estoque-api", cause="deploy"), INSERT)
    assert memory.get_episode("pedidos-api", mine.memory_id).cause == "pool esgotado"
    assert memory.get_episode("estoque-api", mine.memory_id) is None
    assert [e.memory_id for e in memory.list_episodes("pedidos-api")] == [mine.memory_id]
    assert len(memory.session_episodes("s-1")) == 2


def test_updating_metadata_rewrites_the_document_with_the_same_id() -> None:
    store = _plain_store()
    memory = _memory(store)
    episode = memory.record_episode(_episode(), INSERT).episode
    memory._update_metadata(episode.memory_id, status="archived", accesses=4)
    [document] = store.get_by_ids([episode.memory_id])
    assert document.metadata["status"] == "archived" and document.metadata["accesses"] == 4
    assert document.page_content == memory._episode_document(episode).page_content
    assert memory.list_episodes("pedidos-api", include_archived=False) == []
    assert len(memory.list_episodes("pedidos-api")) == 1


def test_update_of_unknown_id_is_a_no_op() -> None:
    memory = _memory(_plain_store())
    memory._update_metadata("nao-existe", status="archived")
    assert memory.list_episodes("pedidos-api") == []


def test_query_counts_access_and_archived_leaves_the_search() -> None:
    memory = _memory(_plain_store())
    old = memory.record_episode(_episode(cause="deploy v3.2.0"), INSERT).episode
    found = memory.query_episodes("pedidos-api", "deploy v3.2.0 500 no checkout", min_similarity=0)
    assert [f.episode.memory_id for f in found] == [old.memory_id]
    assert memory.get_episode("pedidos-api", old.memory_id).accesses == 1
    memory._update_metadata(old.memory_id, status="archived")
    assert memory.query_episodes("pedidos-api", "deploy v3.2.0", min_similarity=0) == []


def test_semantic_facts_are_filtered_by_subject() -> None:
    memory = _memory(_plain_store())
    for subject, text in (
        ("Stripe", "limite de 100 req/s"),
        ("Redis", "limite de 10 mil conexões"),
    ):
        fact = SemanticFact(subject=subject, fact=text, source="user", verified_at=NOW)
        memory.record_semantic_fact(fact)
    found = memory.query_semantic_facts(" stripe ", "limite")
    assert [f.fact for f in found] == ["limite de 100 req/s"]


def test_save_and_load_round_trip_with_an_injected_store(tmp_path: Any) -> None:
    file = tmp_path / "memory.json"
    memory = LongTermMemory(EMBEDDINGS, file, lambda: NOW, store=_plain_store())
    memory.record_episode(_episode(), INSERT)
    memory.record_semantic_fact(
        SemanticFact(subject="Stripe", fact="limite", source="user", verified_at=NOW)
    )
    loaded = LongTermMemory.load(file, EMBEDDINGS, lambda: NOW)
    assert [e.cause for e in loaded.list_episodes("pedidos-api")] == ["pool esgotado"]
    assert [f.fact for f in loaded.query_semantic_facts("Stripe", "limite")] == ["limite"]


def test_memory_works_on_a_store_with_dict_filters_and_no_store_attribute() -> None:
    store = DictFilterStore(EMBEDDINGS)
    memory = _memory(store)
    first = memory.record_episode(_episode(), INSERT).episode
    memory.record_episode(_episode(service="estoque-api", cause="deploy"), INSERT)
    memory.record_semantic_fact(
        SemanticFact(subject="Stripe", fact="limite", source="user", verified_at=NOW)
    )
    memory._update_metadata(first.memory_id, accesses=2)
    assert not hasattr(store, "store")
    assert memory.get_episode("pedidos-api", first.memory_id).accesses == 2
    assert [e.service for e in memory.list_episodes("pedidos-api")] == ["pedidos-api"]
    found = memory.query_episodes("pedidos-api", "pool esgotado 500 no checkout", min_similarity=0)
    assert [f.episode.memory_id for f in found] == [first.memory_id]
    assert [f.fact for f in memory.query_semantic_facts("stripe", "limite")] == ["limite"]
