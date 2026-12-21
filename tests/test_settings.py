from pathlib import Path

import pytest
from pydantic import ValidationError

from agent.settings import (
    DEFAULT_CONFIG,
    ROOT,
    get_settings,
    load_settings,
    reset_settings_cache,
)


def _yml(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "c.yml"
    path.write_text(text, encoding="utf-8")
    return path


def test_config_yml_equals_code_defaults():
    from_file = load_settings(DEFAULT_CONFIG, None)
    defaults = load_settings(None, None)
    assert from_file.model_dump() == defaults.model_dump()


def test_known_defaults():
    s = load_settings(None, None)
    assert s.history.max_tokens == 2000
    assert s.consensus.tolerance == 0.15
    assert s.llm.models["deepseek"] == "deepseek-v4-flash"
    assert s.moderation.thresholds["sexual/minors"] == 0.1


def test_env_nested_beats_yml(monkeypatch):
    monkeypatch.setenv("HISTORY__MAX_TOKENS", "6000")
    assert load_settings(DEFAULT_CONFIG, None).history.max_tokens == 6000


def test_env_beats_dotenv_beats_yml(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("HISTORY__MAX_TOKENS=4000\nHISTORY__RECORD_TURNS=7\n", encoding="utf-8")
    assert load_settings(DEFAULT_CONFIG, env).history.max_tokens == 4000
    monkeypatch.setenv("HISTORY__MAX_TOKENS", "6000")
    s = load_settings(DEFAULT_CONFIG, env)
    assert (s.history.max_tokens, s.history.record_turns) == (6000, 7)


def test_legacy_aliases(monkeypatch):
    monkeypatch.setenv("LLM_PROVEDOR", "deepseek")
    monkeypatch.setenv("LOJA_URL", "http://loja:8000")
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("CENARIO", "oom")
    s = load_settings(DEFAULT_CONFIG, None)
    assert s.llm.provider == "deepseek"
    assert s.shop.url == "http://loja:8000"
    assert s.tracing.enabled is True
    assert s.investigation.scenario == "oom"


def test_new_style_provider(monkeypatch):
    monkeypatch.setenv("LLM__PROVIDER", "deepseek")
    assert load_settings(DEFAULT_CONFIG, None).llm.provider == "deepseek"


def test_empty_loja_url_is_none(monkeypatch):
    monkeypatch.setenv("LOJA_URL", "")
    assert load_settings(DEFAULT_CONFIG, None).shop.url is None


def test_yml_override(tmp_path):
    path = _yml(tmp_path, "history:\n  max_tokens: 6000\n")
    s = load_settings(path, None)
    assert s.history.max_tokens == 6000
    assert s.history.record_turns == 10


def test_init_kwargs_beat_env(monkeypatch):
    monkeypatch.setenv("HISTORY__MAX_TOKENS", "6000")
    s = load_settings(DEFAULT_CONFIG, None, history={"max_tokens": 1})
    assert s.history.max_tokens == 1


@pytest.mark.parametrize(
    "text",
    [
        "history:\n  max_tokens: 0\n",
        "history:\n  max_tokens: -5\n",
        "consensus:\n  tolerance: 1.0\n",
        "consensus:\n  tolerance: -0.1\n",
        "llm:\n  provider: gemini\n",
    ],
)
def test_invalid_values_raise(tmp_path, text):
    with pytest.raises(ValidationError):
        load_settings(_yml(tmp_path, text), None)


def test_paths_absolute_under_root(tmp_path):
    s = load_settings(DEFAULT_CONFIG, None)
    assert s.paths.checkpoint_file == ROOT / "saida" / "checkpoints.sqlite"
    assert s.paths.index_dir == ROOT / "dados" / "indice_faiss"
    assert all(p.is_absolute() for p in s.paths.model_dump().values())
    other = load_settings(_yml(tmp_path, "paths:\n  database: /tmp/x.db\n"), None)
    assert other.paths.database == Path("/tmp/x.db")


def test_get_settings_caches_and_resets():
    first = get_settings()
    assert get_settings() is first
    reset_settings_cache()
    assert get_settings() is not first


def test_incident_config_points_to_tmp_yml(monkeypatch, tmp_path):
    path = _yml(tmp_path, "history:\n  max_tokens: 6000\n")
    monkeypatch.setenv("INCIDENT_CONFIG", str(path))
    reset_settings_cache()
    assert get_settings().history.max_tokens == 6000


def test_empty_incident_env_file_skips_dotenv(monkeypatch):
    monkeypatch.setenv("INCIDENT_ENV_FILE", "")
    reset_settings_cache()
    assert get_settings().llm.provider in {"openai", "deepseek"}


def test_search_chunks_per_search_comes_from_settings(monkeypatch):
    """`retrieval.chunks_per_search` é o top-k padrão da busca nos documentos."""
    from agent.retrieval import search_with_score
    from agent.settings import reset_settings_cache

    class FakeIndex:
        def similarity_search_with_score(self, query, k, filter=None):
            self.k = k
            return []

    monkeypatch.setenv("RETRIEVAL__CHUNKS_PER_SEARCH", "5")
    reset_settings_cache()
    index = FakeIndex()
    search_with_score(index, "pool esgotado")
    assert index.k == 5
