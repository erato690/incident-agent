"""Memória de longo prazo: episódica (incidentes) e semântica (fatos).

Um único `VectorStore` (por padrão o `InMemoryVectorStore`) guarda `Document`s; o campo `kind`
do metadata separa os dois espaços e toda busca filtra por ele. A persistência é um JSON sem
vetores. O código só usa a interface do `VectorStore`: `add_documents`, `delete`, `get_by_ids` e
`similarity_search_with_score` com filtro de metadado.
"""

import hashlib
import json
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_core.runnables import Runnable
from langchain_core.vectorstores import InMemoryVectorStore, VectorStore
from langchain_openai import OpenAIEmbeddings

from agent.masking import mask
from agent.schemas import (
    Episode,
    FoundEpisode,
    FoundSemanticFact,
    MemoryResolution,
    RecordResult,
    SemanticFact,
)
from agent.settings import get_settings

__all__ = ["LongTermMemory", "default_embeddings"]

SIMILARITY_WEIGHT, RECENCY_WEIGHT = 0.7, 0.2
BONUS_PER_ACCESS, BONUS_CAP = 0.01, 0.15
NO_CANDIDATES = "Nenhum episódio ativo parecido no serviço; é um incidente novo."

logger = logging.getLogger(__name__)


def default_embeddings() -> Embeddings:
    """Embeddings da OpenAI (o padrão da biblioteca é o ada-002, por isso o modelo explícito)."""
    return OpenAIEmbeddings(model=get_settings().llm.embeddings_model)


class _CachedEmbeddings(Embeddings):
    """Memoriza o vetor de cada texto. Regravar um documento para mudar o metadado (acessos,
    status) não refaz a chamada de embedding, e a listagem repete a mesma consulta."""

    def __init__(self, inner: Embeddings) -> None:
        self._inner = inner
        self._cache: dict[str, list[float]] = {}

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        missing = [text for text in dict.fromkeys(texts) if text not in self._cache]
        if missing:
            self._cache.update(zip(missing, self._inner.embed_documents(missing), strict=True))
        return [self._cache[text] for text in texts]

    def embed_query(self, text: str) -> list[float]:
        if text not in self._cache:
            self._cache[text] = self._inner.embed_query(text)
        return self._cache[text]


def _indexed_text(episode: Episode) -> str:
    """Único texto que entra no embedding: resumo + serviço + causa + evidência."""
    parts = [episode.summary, episode.service, episode.cause, episode.evidence]
    return " ".join(part for part in parts if part)


def _mask_episode(episode: Episode) -> Episode:
    return episode.model_copy(
        update={
            "summary": mask(episode.summary),
            "cause": mask(episode.cause),
            "evidence": mask(episode.evidence) if episode.evidence else None,
        }
    )


def _similarity(score: float | None) -> float:
    return min(1.0, max(0.0, score or 0.0))


def _describe(episode: Episode) -> str:
    return (
        f"ID: {episode.memory_id} | Incidente: {episode.incident_id} | "
        f"Resumo: {episode.summary} | Causa: {episode.cause}"
    )


def _score(similarity: float, days: int, accesses: int) -> float:
    recency = 1.0 / (1.0 + get_settings().memory.decay_per_day * days)
    bonus = min(BONUS_CAP, accesses * BONUS_PER_ACCESS)
    return SIMILARITY_WEIGHT * similarity + RECENCY_WEIGHT * recency + bonus


class LongTermMemory:
    """Dois espaços no mesmo store, separados pelo metadata `tipo`: "episodica" e "semantica"."""

    def __init__(
        self,
        embeddings: Embeddings,
        file: Path | None = None,
        now: Callable[[], datetime] = datetime.now,
        store: VectorStore | None = None,
    ):
        self._embeddings = embeddings
        self._store = (
            store
            if store is not None
            else InMemoryVectorStore(embedding=_CachedEmbeddings(embeddings))
        )
        self._file = file
        self.now = now

    # --- documentos ------------------------------------------------------------------------

    @staticmethod
    def _episode_document(episode: Episode) -> Document:
        return Document(
            id=episode.memory_id,
            page_content=_indexed_text(episode),
            metadata={"kind": "episodica", **episode.model_dump(mode="json")},
        )

    @staticmethod
    def _document_episode(document: Document) -> Episode:
        return Episode.model_validate(
            {key: value for key, value in document.metadata.items() if key != "kind"}
        )

    def _record_episode(self, episode: Episode) -> None:
        self._record_episodes([episode])

    def _record_episodes(self, episodes: list[Episode]) -> None:
        documents = [self._episode_document(episode) for episode in episodes]
        if documents:
            self._store.add_documents(documents, ids=[d.id for d in documents])

    def _filter(self, **equals: str) -> Any:
        """Filtro de metadado por igualdade no formato do store: função no `InMemoryVectorStore`,
        dicionário nos demais (pgvector, Chroma...); sem campos, nenhum filtro."""
        if not equals:
            return None
        if isinstance(self._store, InMemoryVectorStore):
            return lambda d: all(d.metadata.get(k) == v for k, v in equals.items())
        return dict(equals)

    def _list(self, query: str, **equals: str) -> list[Document]:
        """Documentos com o metadado pedido, por busca com filtro (um embedding da `query`)."""
        found = self._store.similarity_search_with_score(
            query, k=get_settings().memory.list_limit, filter=self._filter(**equals)
        )
        return [document for document, _ in found]

    def _update_metadata(self, memory_id: str, **fields: Any) -> None:
        """Muda o metadata de um documento guardado: regrava o documento com o mesmo id
        (apaga e adiciona), porque a interface do `VectorStore` não tem atualização parcial."""
        found = self._store.get_by_ids([memory_id])
        if not found:
            return
        document = found[0]
        updated = Document(
            id=memory_id,
            page_content=document.page_content,
            metadata={**document.metadata, **fields},
        )
        self._store.delete([memory_id])
        self._store.add_documents([updated], ids=[memory_id])

    def _episodic_documents(self, service: str | None = None) -> list[Document]:
        """Documentos episódicos do serviço (de todos, sem `service`)."""
        equals = {"kind": "episodica"}
        if service is not None:
            equals["service"] = service
        return self._list(service or "incidente", **equals)

    # --- episódica -------------------------------------------------------------------------

    def get_episode(self, service: str, memory_id: str) -> Episode | None:
        for document in self._store.get_by_ids([memory_id]):
            meta = document.metadata
            if meta["kind"] == "episodica" and meta["service"] == service:
                return self._document_episode(document)
        return None

    def _fetch_active(self, service: str, text: str, k: int) -> list[tuple[Document, float]]:
        """Busca por similaridade (cosseno) só nos episódios ativos do serviço."""
        return self._store.similarity_search_with_score(
            text,
            k=k,
            filter=self._filter(kind="episodica", service=service, status="active"),
        )

    def _candidates(self, episode: Episode) -> list[Episode]:
        """Episódios ativos parecidos do mesmo serviço (a busca do 'apêndice do cérebro')."""
        findings = self._fetch_active(
            episode.service, _indexed_text(episode), get_settings().memory.candidates
        )
        return [self._document_episode(document) for document, _ in findings]

    def _resolve(self, episode: Episode, resolver: Runnable) -> MemoryResolution:
        candidates = self._candidates(episode)
        if not candidates:
            return MemoryResolution(action="insert_new", reason=NO_CANDIDATES)
        decision = resolver.invoke(
            {
                "existing": "\n".join(_describe(c) for c in candidates),
                "new_item": f"Incidente: {episode.incident_id} | Resumo: {episode.summary} | "
                f"Causa: {episode.cause}",
            }
        )
        return self._validate_decision(decision, episode)

    def _validate_decision(self, decision: MemoryResolution, new_item: Episode) -> MemoryResolution:
        """Trava: só se atualiza um episódio ativo do mesmo incidente; o resto vira inserção."""
        if decision.action == "insert_new":
            return decision
        old = self.get_episode(new_item.service, decision.old_memory_id or "")
        if old is None or old.status != "active":
            correction = "id da memória antiga inexistente ou já arquivado; gravado como novo"
        elif old.incident_id != new_item.incident_id:
            correction = (
                f"o episódio {old.memory_id} é de outro incidente "
                f"({old.incident_id}); gravado como novo"
            )
        else:
            return decision
        logger.warning("Atualização recusada: %s", correction)
        return MemoryResolution(
            action="insert_new", reason=f"{decision.reason} [correção: {correction}]"
        )

    def record_episode(self, episode: Episode, resolver: Runnable) -> RecordResult:
        """Resolução de memória: insere o episódio novo ou arquiva o antigo e grava o novo."""
        decision = self._resolve(_mask_episode(episode), resolver)
        new_item = _mask_episode(episode).model_copy(
            update={"status": "active", "record_reason": decision.reason, "accesses": 0}
        )
        archived = None
        if decision.action == "update_existing":
            old = self.get_episode(new_item.service, decision.old_memory_id)
            archived = old.model_copy(update={"status": "archived"})
            new_item = new_item.model_copy(update={"replaces": old.memory_id})
            self._update_metadata(old.memory_id, status="archived")
        self._record_episodes([new_item])
        self.save()
        return RecordResult(decision=decision, episode=new_item, archived=archived)

    def query_episodes(
        self,
        service: str,
        text: str,
        k: int | None = None,
        min_similarity: float | None = None,
    ) -> list[FoundEpisode]:
        """Ativos do serviço por relevância (similaridade, recência e acessos); soma um acesso.
        Quem tem similaridade abaixo do limiar é descartado antes de ordenar e de contar acesso."""
        settings = get_settings().memory
        # Limiar D8 (specs/003-fase3-memoria/research.md): `memory.min_similarity` quando None.
        if min_similarity is None:
            min_similarity = settings.min_similarity
        if k is None:  # `memory.episodes_per_query`
            k = settings.episodes_per_query
        results_list = self._fetch_active(service, text, settings.search_limit)
        findings = [self._found(document, score) for document, score in results_list]
        findings = [a for a in findings if a.similarity >= min_similarity]
        findings.sort(key=lambda finding: finding.score, reverse=True)
        returned = findings[:k]
        for finding in returned:
            self._update_metadata(finding.episode.memory_id, accesses=finding.accesses + 1)
        return returned

    def _found(self, document: Document, score: float) -> FoundEpisode:
        episode = self._document_episode(document)
        days = max(0, (self.now() - episode.created_at).days)
        similarity = _similarity(score)
        return FoundEpisode(
            episode=episode,
            similarity=similarity,
            days=days,
            accesses=episode.accesses,
            score=_score(similarity, days, episode.accesses),
        )

    def list_episodes(self, service: str, include_archived: bool = True) -> list[Episode]:
        """Auditoria (antes x depois): do mais antigo ao mais novo, sem contar acesso."""
        episodes = [self._document_episode(d) for d in self._episodic_documents(service)]
        if not include_archived:
            episodes = [e for e in episodes if e.status == "active"]
        return sorted(episodes, key=lambda episode: episode.created_at)

    def session_episodes(self, session_id: str) -> list[Episode]:
        """Episódios ativos gravados nesta sessão, de qualquer serviço (o serviço do turno de
        confirmação pode diferir do da investigação), do mais antigo ao mais novo."""
        findings = [self._document_episode(d) for d in self._episodic_documents()]
        its = [e for e in findings if e.session_id == session_id and e.status == "active"]
        return sorted(its, key=lambda episode: episode.created_at)

    # --- semântica (só interface) ----------------------------------------------------------

    @staticmethod
    def _fact_document(fact: SemanticFact) -> Document:
        fact = fact.model_copy(update={"fact": mask(fact.fact)})
        return Document(
            id=hashlib.sha1(fact.fact.encode()).hexdigest(),
            page_content=fact.fact,
            metadata={"kind": "semantica", **fact.model_dump(mode="json")},
        )

    def _record_facts(self, facts: list[SemanticFact]) -> None:
        documents = [self._fact_document(fact) for fact in facts]
        if documents:
            self._store.add_documents(documents, ids=[d.id for d in documents])

    def record_semantic_fact(self, fact: SemanticFact) -> None:
        self._record_facts([fact])
        self.save()

    def query_semantic_facts(
        self, subject: str, text: str, k: int | None = None
    ) -> list[FoundSemanticFact]:
        if k is None:  # `memory.facts_per_query`
            k = get_settings().memory.facts_per_query
        key = subject.strip().casefold()  # o assunto gravado fica como veio
        results_list = self._store.similarity_search_with_score(
            text, k=get_settings().memory.list_limit, filter=self._filter(kind="semantica")
        )
        same_subject = [
            (document, score)
            for document, score in results_list
            if document.metadata["subject"].strip().casefold() == key
        ]
        findings = []
        for document, score in same_subject[:k]:
            fact = SemanticFact.model_validate(
                {key: value for key, value in document.metadata.items() if key != "kind"}
            )
            expired = fact.valid_until is not None and fact.valid_until < self.now()
            findings.append(
                FoundSemanticFact(
                    **fact.model_dump(exclude={"subject"}),
                    similarity=_similarity(score),
                    expired=expired,
                )
            )
        return findings

    # --- persistência ----------------------------------------------------------------------

    def save(self) -> None:
        """Grava os dois espaços em JSON (no-op sem arquivo); chamada após cada registro."""
        if self._file is None:
            return
        data: dict[str, list[dict]] = {"episodica": [], "semantica": []}
        for document in self._list("incidente"):
            meta = dict(document.metadata)
            data[meta.pop("kind")].append(meta)
        self._file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(
        cls,
        file: Path,
        embeddings: Embeddings,
        now: Callable[[], datetime] = datetime.now,
        store: VectorStore | None = None,
    ) -> "LongTermMemory":
        """Reinsere (e reembeda) o conteúdo do JSON; arquivo ausente dá memória vazia."""
        memory = cls(embeddings, file, now, store)
        if not file.exists():
            return memory
        data = json.loads(file.read_text(encoding="utf-8"))
        memory._record_episodes([Episode.model_validate(e) for e in data.get("episodica", [])])
        memory._record_facts([SemanticFact.model_validate(f) for f in data.get("semantica", [])])
        return memory
