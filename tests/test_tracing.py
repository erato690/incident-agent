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


def _script(monkeypatch):
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "scripts" / "evaluate_langsmith.py"
    specification = importlib.util.spec_from_file_location("evaluate_langsmith", path)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    monkeypatch.setattr(module, "load_dotenv", lambda: None)
    monkeypatch.setattr(module, "build_target", lambda: lambda inputs: {})
    monkeypatch.setattr(tracing, "_wait_for_send", lambda: None)
    return module


def test_script_uploads_with_tracing_on_only_during_upload(monkeypatch, capsys):
    module = _script(monkeypatch)
    seen = []

    def send(target, prefix):
        seen.append((prefix, ls_utils.tracing_is_enabled()))
        return type("Experimento", (), {"experiment_name": "fase5-abc"})()

    monkeypatch.setattr(module, "send_to_langsmith", send)
    module.main(["--send"])
    assert seen == [("fase5", True)]
    assert "fase5-abc" in capsys.readouterr().out
    assert not ls_utils.tracing_is_enabled()


def test_script_with_exhausted_quota_warns_and_ends_without_error(monkeypatch, capsys):
    module = _script(monkeypatch)

    def send(target, prefix):
        raise ls_utils.LangSmithRateLimitError("429 monthly usage limit")

    monkeypatch.setattr(module, "send_to_langsmith", send)
    module.main(["--send"])
    output_value = capsys.readouterr().out
    assert "LangSmith indisponível" in output_value and "429" in output_value


def test_local_script_does_not_trace(monkeypatch, capsys):
    module = _script(monkeypatch)
    seen = []

    def evaluate(target, examples):
        seen.append(ls_utils.tracing_is_enabled())
        return []

    monkeypatch.setattr(module, "evaluate_locally", evaluate)
    module.main([])
    assert seen == [False]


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
