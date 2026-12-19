"""Schemas e MemoriaLongoPrazo: memória episódica (com resolução) e semântica separadas."""

import json
import logging
import re
from datetime import datetime, timedelta
from uuid import UUID

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.runnables import RunnableLambda
from langchain_core.vectorstores import InMemoryVectorStore
from pydantic import ValidationError

from agent.memory import LongTermMemory, default_embeddings
from agent.schemas import (
    ConfirmedCause,
    Episode,
    FixedResponse,
    MemoryResolution,
    ModerationResult,
    SemanticFact,
    Session,
    TurnResponse,
)

NOW = datetime(2026, 11, 2, 12, 0)
MODERATION = ModerationResult(status="ok")


def _episode(cause="pool de conexões esgotado", incident_id="inc-1", service="pedidos-api", **kw):
    data = {
        "created_at": NOW,
        "origin": "engineer",
        "session_id": "t-1",
        "summary": "500 no checkout",
    }
    return Episode(incident_id=incident_id, service=service, cause=cause, **{**data, **kw})


def _memory(file=None, now=lambda: NOW):
    return LongTermMemory(DeterministicFakeEmbedding(size=64), file, now)


def _resolve(action="insert_new", old=None, reason="porque sim"):
    """Resolvedor falso; `antigo` pode ser uma função que recebe o texto dos candidatos."""
    inputs = []

    def decider(input_data):
        inputs.append(input_data)
        old_id = old(input_data) if callable(old) else old
        return MemoryResolution(action=action, old_memory_id=old_id, reason=reason)

    resolver_fn = RunnableLambda(decider)
    resolver_fn.inputs = inputs
    return resolver_fn


def _first_id(input_data):
    return re.search(r"ID: (\S+)", input_data["existing"]).group(1)


# --- schemas ---------------------------------------------------------------------------------


def test_new_episode_has_default_id_status_and_accesses():
    episode = _episode()
    assert str(UUID(episode.memory_id, version=4)) == episode.memory_id
    assert (episode.status, episode.replaces, episode.accesses) == ("active", None, 0)
    assert not hasattr(episode, "historico_causas")
    assert _episode().memory_id != episode.memory_id
    with pytest.raises(ValidationError):
        _episode(origin="another")


def test_memory_resolution_accepts_only_the_two_actions():
    assert MemoryResolution(action="insert_new", reason="x").old_memory_id is None
    with pytest.raises(ValidationError):
        MemoryResolution(action="delete", reason="x")


def test_semantic_fact_source_and_validity_optional():
    fact = SemanticFact(subject="github", fact="60/h", source="documentation", verified_at=NOW)
    assert fact.valid_until is None
    with pytest.raises(ValidationError):
        SemanticFact(subject="g", fact="f", source="boato", verified_at=NOW)


def test_session_and_confirmed_cause():
    session = Session(session_id="t", created_at=NOW)
    assert session.turns == 0 and session.service is None and session.scenario is None
    cause = ConfirmedCause(summary="500", cause="deploy", raised_by_agent=False)
    assert cause.evidence is None and "service" not in ConfirmedCause.model_fields


def test_turn_response_memory_route_with_episodes_and_resolution():
    episode = _episode()
    resolution = MemoryResolution(action="insert_new", reason="new_item")
    response = TurnResponse(
        route="memory",
        moderation=MODERATION,
        fixed=FixedResponse(text="ok", layer=2, category="confirm_cause"),
        episode=episode,
        previous_episode=None,
        resolution=resolution,
    )
    assert response.episode == episode and response.resolution == resolution


# --- memória episódica -----------------------------------------------------------------------


def test_insert_new_creates_active_episode_and_indexed_text_has_four_fields():
    memory = _memory()
    result = memory.record_episode(
        _episode(evidence="HikariPool no log", summary="500 no checkout"), _resolve()
    )
    assert result.decision.action == "insert_new" and result.archived is None
    assert (
        result.episode.status == "active" and result.episode.record_reason == result.decision.reason
    )
    document = memory._store.get_by_ids([result.episode.memory_id])[0]
    assert document.page_content == (
        "500 no checkout pedidos-api pool de conexões esgotado HikariPool no log"
    )
    findings = memory.query_episodes("pedidos-api", "pool de conexões esgotado")
    assert [a.episode.memory_id for a in findings] == [result.episode.memory_id]


def test_without_candidates_resolver_is_not_even_called():
    resolver_fn = _resolve()
    _memory().record_episode(_episode(), resolver_fn)
    assert resolver_fn.inputs == []


def test_resolver_receives_only_active_of_same_service_with_id_and_incident():
    memory = _memory()
    memory.record_episode(_episode(incident_id="inc-a"), _resolve())
    memory.record_episode(_episode(service="outro-api", incident_id="inc-b"), _resolve())
    resolver_fn = _resolve()
    memory.record_episode(_episode(incident_id="inc-c"), resolver_fn)
    existing = resolver_fn.inputs[0]["existing"]
    assert "inc-a" in existing and "inc-b" not in existing
    assert "inc-c" in resolver_fn.inputs[0]["new_item"]


def test_update_archives_old_and_creates_new_with_replaces():
    memory = _memory()
    old = memory.record_episode(_episode("deploy v3.2.0"), _resolve()).episode
    result = memory.record_episode(
        _episode("limite de memória", session_id="t-2"),
        _resolve("update_existing", _first_id, "causa corrigida"),
    )
    assert result.decision.action == "update_existing"
    assert result.archived.memory_id == old.memory_id
    assert result.archived.status == "archived"
    assert result.episode.replaces == old.memory_id
    assert result.episode.status == "active" and result.episode.record_reason == "causa corrigida"
    stored_value = memory.get_episode("pedidos-api", old.memory_id)
    assert stored_value.status == "archived" and stored_value.cause == "deploy v3.2.0"


def test_cause_change_preserves_old_archived_and_search_finds_only_active():
    memory = _memory()
    memory.record_episode(_episode("deploy v3.2.0 reduziu o pool"), _resolve())
    memory.record_episode(
        _episode("limite de memória do container"),
        _resolve("update_existing", _first_id),
    )
    findings = memory.query_episodes("pedidos-api", "deploy v3.2.0 reduziu o pool", k=5)
    assert [a.episode.cause for a in findings] == ["limite de memória do container"]
    every_item = memory.list_episodes("pedidos-api")
    assert {e.status for e in every_item} == {"active", "archived"} and len(every_item) == 2
    assert [e.status for e in memory.list_episodes("pedidos-api", include_archived=False)] == [
        "active"
    ]


def test_lock_update_episode_from_other_incident_becomes_insertion(caplog):
    memory = _memory()
    old = memory.record_episode(_episode("pool", incident_id="inc-1"), _resolve()).episode
    with caplog.at_level(logging.WARNING):
        result = memory.record_episode(
            _episode("pool de novo", incident_id="inc-2"),
            _resolve("update_existing", old.memory_id, "parece o mesmo"),
        )
    assert result.decision.action == "insert_new" and result.decision.old_memory_id is None
    assert "parece o mesmo" in result.decision.reason and "inc-1" in result.decision.reason
    assert result.archived is None and result.episode.replaces is None
    assert memory.get_episode("pedidos-api", old.memory_id).status == "active"
    assert len(memory.list_episodes("pedidos-api")) == 2
    assert any(r.levelname == "WARNING" for r in caplog.records)


def test_missing_or_absent_id_becomes_insertion_with_noted_reason():
    memory = _memory()
    memory.record_episode(_episode(), _resolve())
    for old in ("nao-existe", None):
        result = memory.record_episode(
            _episode("other", incident_id="inc-1"), _resolve("update_existing", old, "m")
        )
        assert result.decision.action == "insert_new" and result.archived is None
        assert result.decision.reason.startswith("m")
        assert len(result.decision.reason) > 1


def test_does_not_update_already_archived_episode():
    memory = _memory()
    first_item = memory.record_episode(_episode("a"), _resolve()).episode
    memory.record_episode(_episode("b"), _resolve("update_existing", first_item.memory_id))
    result = memory.record_episode(_episode("c"), _resolve("update_existing", first_item.memory_id))
    assert result.decision.action == "insert_new" and result.archived is None


def test_relevance_uses_the_material_formula():
    clock = [NOW]
    memory = _memory(now=lambda: clock[0])
    memory.record_episode(_episode("pool"), _resolve())
    clock[0] = NOW + timedelta(days=20)
    first_item = memory.query_episodes("pedidos-api", "pool")[0]
    assert (first_item.days, first_item.accesses) == (20, 0)
    expected = 0.7 * first_item.similarity + 0.2 * (1 / (1 + 0.05 * 20)) + 0.0
    assert first_item.score == pytest.approx(expected)
    second_one = memory.query_episodes("pedidos-api", "pool")[0]
    assert second_one.accesses == 1
    assert second_one.score == pytest.approx(expected + 0.01)


def test_access_bonus_is_capped_at_015():
    memory = _memory()
    episode = memory.record_episode(_episode("pool"), _resolve()).episode
    for _ in range(20):
        finding = memory.query_episodes("pedidos-api", "pool")[0]
    assert memory.get_episode("pedidos-api", episode.memory_id).accesses == 20
    assert finding.score == pytest.approx(0.7 * finding.similarity + 0.2 + 0.15, abs=1e-6)


def test_query_increments_accesses_only_of_returned():
    memory = _memory()
    for incident in ("inc-1", "inc-2", "inc-3"):
        memory.record_episode(_episode(f"causa {incident}", incident), _resolve())
    memory.query_episodes("pedidos-api", "cause", k=1)
    accesses = sorted(e.accesses for e in memory.list_episodes("pedidos-api"))
    assert accesses == [0, 0, 1]


def test_list_does_not_count_access():
    memory = _memory()
    memory.record_episode(_episode(), _resolve())
    memory.list_episodes("pedidos-api")
    assert memory.list_episodes("pedidos-api")[0].accesses == 0


def test_filter_by_service():
    memory = _memory()
    memory.record_episode(_episode("pool", "inc-1", "pedidos-api"), _resolve())
    memory.record_episode(_episode("pool", "inc-2", "pagamentos-api"), _resolve())
    findings = memory.query_episodes("pagamentos-api", "pool")
    assert [finding.episode.incident_id for finding in findings] == ["inc-2"]
    assert memory.query_episodes("outro-servico", "pool") == []


def test_decay_puts_recent_first():
    memory = _memory()
    old = NOW - timedelta(days=60)
    memory.record_episode(_episode("pool", "velho", created_at=old), _resolve())
    memory.record_episode(_episode("pool", "new_item"), _resolve("insert_new"))
    findings = memory.query_episodes("pedidos-api", "pool")
    assert [finding.episode.incident_id for finding in findings] == ["new_item", "velho"]
    assert [finding.days for finding in findings] == [0, 60]


# --- memória semântica -----------------------------------------------------------------------


def test_separate_namespaces():
    memory = _memory()
    memory.record_episode(_episode("pool", service="github"), _resolve())
    memory.record_semantic_fact(
        SemanticFact(subject="github", fact="pool", source="user", verified_at=NOW)
    )
    assert len(memory.query_episodes("github", "pool")) == 1
    facts = memory.query_semantic_facts("github", "pool")
    assert [fact.fact for fact in facts] == ["pool"]


def test_fact_expired_by_valid_until():
    memory = _memory()
    for name, validity in (("expired", NOW - timedelta(days=1)), ("vigente", None)):
        memory.record_semantic_fact(
            SemanticFact(
                subject="github",
                fact=name,
                source="documentation",
                verified_at=NOW,
                valid_until=validity,
            )
        )
    findings = {f.fact: f.expired for f in memory.query_semantic_facts("github", "x")}
    assert findings == {"expired": True, "vigente": False}


# --- persistência e máscara ------------------------------------------------------------------


def test_save_and_load_preserve_active_and_archived(tmp_path):
    file = tmp_path / "memoria.json"
    memory = _memory(file)
    old = memory.record_episode(_episode("deploy v3.2.0"), _resolve()).episode
    memory.record_episode(_episode("limite de memória"), _resolve("update_existing", old.memory_id))
    memory.record_semantic_fact(
        SemanticFact(subject="github", fact="60/h", source="documentation", verified_at=NOW)
    )
    memory.save()
    assert set(json.loads(file.read_text())) == {"episodica", "semantica"}
    other = LongTermMemory.load(file, DeterministicFakeEmbedding(size=64), lambda: NOW)
    active = other.query_episodes("pedidos-api", "limite de memória")[0].episode
    assert active.cause == "limite de memória" and active.replaces == old.memory_id
    archived = other.get_episode("pedidos-api", old.memory_id)
    assert archived.status == "archived" and archived.cause == "deploy v3.2.0"
    assert other.query_semantic_facts("github", "60/h")[0].fact == "60/h"


def test_record_episode_saves_itself_when_file_exists(tmp_path):
    file = tmp_path / "memoria.json"
    memory = _memory(file)
    assert not file.exists()
    memory.record_episode(_episode("deploy v3.2.0"), _resolve())
    assert [e["cause"] for e in json.loads(file.read_text())["episodica"]] == ["deploy v3.2.0"]
    memory.record_semantic_fact(
        SemanticFact(subject="github", fact="60/h", source="documentation", verified_at=NOW)
    )
    data = json.loads(file.read_text())
    assert len(data["episodica"]) == 1 and data["semantica"][0]["fact"] == "60/h"


def test_query_does_not_save_access_increment(tmp_path):
    file = tmp_path / "memoria.json"
    memory = _memory(file)
    memory.record_episode(_episode("deploy v3.2.0"), _resolve())
    memory.query_episodes("pedidos-api", "deploy v3.2.0")
    assert json.loads(file.read_text())["episodica"][0]["accesses"] == 0


def test_load_does_not_rewrite_file(tmp_path):
    file = tmp_path / "memoria.json"
    memory = _memory(file)
    memory.record_episode(_episode("deploy v3.2.0"), _resolve())
    memory.record_semantic_fact(
        SemanticFact(subject="github", fact="60/h", source="documentation", verified_at=NOW)
    )
    before = file.read_text()
    LongTermMemory.load(file, DeterministicFakeEmbedding(size=64), lambda: NOW)
    assert file.read_text() == before


def test_without_file_record_writes_nothing(tmp_path):
    _memory().record_episode(_episode("deploy v3.2.0"), _resolve())
    assert list(tmp_path.iterdir()) == []


def test_load_missing_file_returns_empty_memory(tmp_path):
    other = LongTermMemory.load(tmp_path / "nao.json", DeterministicFakeEmbedding(size=8))
    assert other.query_episodes("x", "y") == []


def test_text_with_secret_is_stored_masked():
    memory = _memory()
    memory.record_episode(
        _episode(
            "senha=abc123 vazou", evidence="token=xyz789 no log", summary="api_key=k9 exposta"
        ),
        _resolve(),
    )
    episode = memory.query_episodes("pedidos-api", "vazou")[0].episode
    assert "abc123" not in episode.cause and "xyz789" not in episode.evidence
    assert "k9" not in episode.summary and "[SEGREDO]" in episode.cause


def test_default_embeddings_uses_small_model(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-teste-nao-usado")
    assert default_embeddings().model == "text-embedding-3-small"


# --- InMemoryVectorStore ---------------------------------------------------------------------


class _CountedEmbeddings(DeterministicFakeEmbedding):
    """Conta as chamadas de embedding, para provar que ler/atualizar não reembeda."""

    calls: int = 0

    def embed_documents(self, texts):
        self.calls += 1
        return super().embed_documents(texts)

    def embed_query(self, text):
        self.calls += 1
        return super().embed_query(text)


def test_store_is_vector_and_episodic_document_carries_metadata():
    memory = _memory()
    episode = memory.record_episode(_episode(evidence="log"), _resolve()).episode
    assert isinstance(memory._store, InMemoryVectorStore)
    document = memory._store.get_by_ids([episode.memory_id])[0]
    assert document.id == episode.memory_id
    meta = document.metadata
    assert meta["kind"] == "episodica"
    assert meta["memory_id"] == episode.memory_id
    assert (meta["incident_id"], meta["service"], meta["session_id"]) == (
        "inc-1",
        "pedidos-api",
        "t-1",
    )
    assert (meta["status"], meta["accesses"], meta["replaces"]) == ("active", 0, None)
    assert meta["created_at"].startswith("2026-11-02")


def test_episodic_search_never_returns_semantic_document():
    memory = _memory()
    memory.record_episode(_episode("pool esgotado"), _resolve())
    memory.record_semantic_fact(
        SemanticFact(
            subject="pedidos-api", fact="pool esgotado", source="documentation", verified_at=NOW
        )
    )
    findings = memory.query_episodes("pedidos-api", "pool esgotado")
    assert len(findings) == 1 and findings[0].episode.cause == "pool esgotado"
    facts = memory.query_semantic_facts("pedidos-api", "pool esgotado", k=10)
    assert [f.fact for f in facts] == ["pool esgotado"]
    assert {d["metadata"]["kind"] for d in memory._store.store.values()} == {
        "episodica",
        "semantica",
    }


def test_accesses_persist_in_store_without_reembedding():
    embeddings = _CountedEmbeddings(size=64)
    memory = LongTermMemory(embeddings, None, lambda: NOW)
    episode = memory.record_episode(_episode(), _resolve()).episode
    memory.list_episodes("pedidos-api")  # a consulta da listagem fica em cache
    before = embeddings.calls
    memory.query_episodes("pedidos-api", "pool")
    after_search = embeddings.calls
    memory.list_episodes("pedidos-api")
    memory.get_episode("pedidos-api", episode.memory_id)
    assert after_search == before + 1  # só o embedding da consulta
    assert embeddings.calls == after_search
    stored_value = memory._store.get_by_ids([episode.memory_id])[0]
    assert stored_value.metadata["accesses"] == 1
    assert memory.get_episode("pedidos-api", episode.memory_id).accesses == 1


def test_archived_stays_in_store_but_not_in_search():
    memory = _memory()
    old = memory.record_episode(_episode("deploy v3.2.0"), _resolve()).episode
    new_item = memory.record_episode(
        _episode("limite de memória"), _resolve("update_existing", old.memory_id)
    ).episode
    docs = {d.id: d for d in memory._store.get_by_ids([old.memory_id, new_item.memory_id])}
    assert docs[old.memory_id].metadata["status"] == "archived"
    assert docs[new_item.memory_id].metadata["replaces"] == old.memory_id
    findings = memory.query_episodes("pedidos-api", "deploy v3.2.0")
    assert [a.episode.memory_id for a in findings] == [new_item.memory_id]


def test_default_threshold_of_the_tool_follows_settings(monkeypatch):
    from agent.settings import reset_settings_cache
    from agent.tools import _threshold

    assert _threshold(None) == 0.55
    monkeypatch.setenv("MEMORY__MIN_SIMILARITY", "0.9")
    reset_settings_cache()
    assert _threshold(None) == 0.9
