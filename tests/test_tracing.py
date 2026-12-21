"""Rastreamento do LangSmith desligado por padrão e ligado só onde a seção 5 pede (sem rede)."""

import logging

import pytest
from langsmith import utils as ls_utils

from agent import tracing
from agent.tracing import (
    disable_tracing_by_default,
    present_scenarios,
    with_tracing,
)


@pytest.fixture(autouse=True)
def _without_tracing(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.delenv("LANGCHAIN_TRACING_V2", raising=False)
    ls_utils.get_env_var.cache_clear()
    yield
    ls_utils.get_env_var.cache_clear()


def test_default_turns_off_when_variable_does_not_exist(monkeypatch):
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    disable_tracing_by_default()
    import os

    assert os.environ["LANGSMITH_TRACING"] == "false"


def test_default_respects_whoever_set_the_variable(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    disable_tracing_by_default()
    import os

    assert os.environ["LANGSMITH_TRACING"] == "true"


def test_choose_llm_turns_off_tracing(monkeypatch):
    from agent import config

    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    monkeypatch.setattr(config, "load_dotenv", lambda: None)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        config.choose_llm("openai")
    import os

    assert os.environ["LANGSMITH_TRACING"] == "false"


def test_turns_on_only_inside_block():
    assert not ls_utils.tracing_is_enabled()
    result, warning = with_tracing(lambda: ls_utils.tracing_is_enabled(), wait=False)
    assert result is True and warning is None
    assert not ls_utils.tracing_is_enabled()


def test_exhausted_quota_becomes_warning_without_exception():
    def sending():
        raise ls_utils.LangSmithRateLimitError("429 Too Many Requests: usage limit exceeded")

    result, warning = with_tracing(sending, wait=False)
    assert result is None
    assert "LangSmith" in warning and "429" in warning


def test_any_upload_failure_becomes_warning():
    def sending():
        raise ConnectionError("sem rede")

    result, warning = with_tracing(sending, wait=False)
    assert result is None and "ConnectionError" in warning


def test_background_upload_warning_becomes_warning():
    """O envio dos traces roda em outra thread e só registra no log; a célula mostra o aviso."""

    def turn():
        logging.getLogger("langsmith.client").warning("Failed to batch ingest runs: 429 quota")
        return "ok"

    result, warning = with_tracing(turn, wait=False)
    assert result == "ok"
    assert warning and "429" in warning


def test_waits_for_traces_upload(monkeypatch):
    waited = []
    monkeypatch.setattr(tracing, "_wait_for_send", lambda: waited.append(True))
    with_tracing(lambda: 1)
    assert waited == [True]


def test_presentation_runs_once_per_scenario_and_continues_after_failure():
    seen = []

    def run(scenario):
        seen.append((scenario, ls_utils.tracing_is_enabled()))
        if scenario == "b":
            raise RuntimeError("modelo fora")
        return f"resposta de {scenario}"

    lines, warning = present_scenarios(run, ["a", "b", "c"], wait=False)
    assert seen == [("a", True), ("b", True), ("c", True)]
    assert [line["scenario"] for line in lines] == ["a", "b", "c"]
    assert lines[0]["result"] == "resposta de a" and lines[0]["error"] is None
    assert lines[1]["result"] is None and "RuntimeError" in lines[1]["error"]
    assert warning is None
    assert not ls_utils.tracing_is_enabled()


def test_default_follows_tracing_enabled_setting(monkeypatch):
    from agent.settings import reset_settings_cache

    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    monkeypatch.setenv("TRACING__ENABLED", "true")
    reset_settings_cache()
    disable_tracing_by_default()
    import os

    assert os.environ["LANGSMITH_TRACING"] == "true"


def test_project_default_comes_from_settings_without_overwriting(monkeypatch):
    import os

    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    disable_tracing_by_default()
    assert os.environ["LANGSMITH_PROJECT"] == "incident-agent"
    monkeypatch.setenv("LANGSMITH_PROJECT", "outro")
    disable_tracing_by_default()
    assert os.environ["LANGSMITH_PROJECT"] == "outro"


def test_async_turns_on_only_inside_block_and_waits(monkeypatch):
    import asyncio

    waited = []
    monkeypatch.setattr(tracing, "_wait_for_send", lambda: waited.append(True))

    async def turn():
        await asyncio.sleep(0)
        return ls_utils.tracing_is_enabled()

    result, warning = asyncio.run(tracing.with_tracing_async(turn))
    assert result is True and warning is None and waited == [True]
    assert not ls_utils.tracing_is_enabled()


def test_async_failure_becomes_warning_without_exception():
    import asyncio

    async def sending():
        raise ConnectionError("sem rede")

    result, warning = asyncio.run(tracing.with_tracing_async(sending, wait=False))
    assert result is None and "ConnectionError" in warning
