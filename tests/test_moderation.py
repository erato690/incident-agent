"""Moderação com cliente OpenAI falso (sem chave e sem rede)."""

import types

import pytest

from agent import moderation
from agent.settings import get_settings, reset_settings_cache


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(moderation, "_warned", False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


def _client(flagged=False, categories=(), error=None, scores=None):
    """Resposta falsa: categorias marcadas (flag da OpenAI) e category_scores."""
    scores = scores if scores is not None else {category: 0.99 for category in categories}

    def create(**options):
        if error:
            raise error
        cats = {category: True for category in categories} | {"other": False}
        scores_completos = {"other": 0.0} | scores
        result = types.SimpleNamespace(
            flagged=flagged,
            categories=types.SimpleNamespace(model_dump=lambda **_: cats),
            category_scores=types.SimpleNamespace(model_dump=lambda **_: scores_completos),
        )
        return types.SimpleNamespace(results=[result])

    return lambda: types.SimpleNamespace(moderations=types.SimpleNamespace(create=create))


def test_without_key_skips_without_exception():
    result = moderation.moderate("oi")
    assert result.status == "skipped" and result.reason


def test_client_exception_skips(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setattr(moderation, "OpenAI", _client(error=RuntimeError("rede")))
    result = moderation.moderate("oi")
    assert result.status == "skipped" and "rede" in result.reason


def test_flagged_becomes_flagged_status(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setattr(moderation, "OpenAI", _client(True, ["violence", "hate"]))
    result = moderation.moderate("algo")
    assert result.status == "flagged" and result.categories == ["violence", "hate"]


def test_oomkilled_violence_below_threshold_becomes_warning_and_continues(monkeypatch):
    """Falso positivo de jargão: 'OOMKilled' marca violence ~0.6; abaixo de 0.85 não bloqueia."""
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setattr(moderation, "OpenAI", _client(True, ["violence"], scores={"violence": 0.6}))
    result = moderation.moderate("o container levou OOMKilled")
    assert result.status == "warning"
    assert result.categories == ["violence"] and result.scores == {"violence": 0.6}


def test_harmful_content_above_threshold_blocks(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setattr(
        moderation, "OpenAI", _client(True, ["violence"], scores={"violence": 0.95})
    )
    result = moderation.moderate("ameaça real")
    assert result.status == "flagged" and result.categories == ["violence"]


def test_sensitive_category_blocks_with_low_threshold_even_without_flag(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setattr(moderation, "OpenAI", _client(False, scores={"self-harm": 0.4}))
    result = moderation.moderate("algo")
    assert result.status == "flagged" and result.categories == ["self-harm"]


def test_thresholds_in_table():
    thresholds = get_settings().moderation.thresholds
    assert thresholds["violence"] == 0.85
    assert thresholds["harassment"] == 0.85
    for category in ("self-harm", "sexual/minors", "hate/threatening"):
        assert thresholds[category] <= 0.3


def test_threshold_override_changes_the_block(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setattr(moderation, "OpenAI", _client(False, scores={"violence": 0.5}))
    assert moderation.moderate("algo").status == "ok"
    monkeypatch.setenv("MODERATION__THRESHOLDS", '{"violence": 0.4}')
    reset_settings_cache()
    assert moderation.moderate("algo").categories == ["violence"]


def test_unflagged_becomes_ok(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setattr(moderation, "OpenAI", _client(False))
    result = moderation.moderate("tudo bem")
    assert result.status == "ok" and result.categories == []


def test_warning_only_once(capsys):
    moderation.moderate("a")
    moderation.moderate("b")
    assert capsys.readouterr().out.count("Moderação pulada") == 1
