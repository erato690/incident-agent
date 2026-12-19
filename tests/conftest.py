import sys
from pathlib import Path

# Coloca a raiz do repositório no sys.path para importar `agente`.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from agent.memory import LongTermMemory  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line("markers", "real_threshold: usa o limiar de similaridade real (D8)")


@pytest.fixture(autouse=True)
def _without_similarity_threshold(request, monkeypatch):
    """Os embeddings falsos não têm semântica: sem o limiar D8, salvo nos `real_threshold`."""
    if request.node.get_closest_marker("real_threshold") is None:
        monkeypatch.setattr(LongTermMemory.query_episodes, "__defaults__", (3, 0.0))


@pytest.fixture(autouse=True)
def _isolated_settings(monkeypatch):
    """Configuração dos testes: config.yml do repositório, sem ler o `.env` real."""
    from agent.settings import DEFAULT_CONFIG, reset_settings_cache

    monkeypatch.setenv("INCIDENT_CONFIG", str(DEFAULT_CONFIG))
    monkeypatch.setenv("INCIDENT_ENV_FILE", "")
    reset_settings_cache()
    yield
    reset_settings_cache()
