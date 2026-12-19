import pytest

from agent import config
from agent.settings import reset_settings_cache


@pytest.fixture(autouse=True)
def _without_env(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda *args, **kwargs: None)
    for variable in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "LLM_PROVEDOR"):
        monkeypatch.delenv(variable, raising=False)


def test_default_openai_without_llm_provider(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    assert config.choose_llm().model_name == "gpt-4o-mini"


def test_env_deepseek(monkeypatch):
    monkeypatch.setenv("LLM_PROVEDOR", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake")
    assert config.choose_llm().model_name == "deepseek-v4-flash"


def test_argument_overrides_env(monkeypatch):
    monkeypatch.setenv("LLM_PROVEDOR", "openai")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake")
    assert config.choose_llm("deepseek").model_name == "deepseek-v4-flash"


def test_invalid_value_lists_options():
    with pytest.raises(ValueError, match="deepseek.*openai|openai.*deepseek"):
        config.choose_llm("gemini")


def test_missing_key_cites_variable():
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        config.choose_llm()
    with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY"):
        config.choose_llm("deepseek")


def test_without_automatic_switch(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake")
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        config.choose_llm()


def test_normalizes_case_and_spaces(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake")
    assert config.choose_llm("DeepSeek ").model_name == "deepseek-v4-flash"


def test_prints_provider_and_model(monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    config.choose_llm()
    assert "LLM: openai · gpt-4o-mini" in capsys.readouterr().out


def test_nlu_uses_larger_model_and_rest_stays_default(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-teste")
    monkeypatch.delenv("MODELO_NLU", raising=False)
    llm = config.choose_llm("openai")
    nlu = config.nlu_llm(llm)
    assert llm.model_name == "gpt-4o-mini" and nlu.model_name == config.DEFAULT_NLU_MODEL
    assert config.DEFAULT_NLU_MODEL == "gpt-4.1" and nlu.temperature == 0


def test_configurable_nlu_model_equal_to_default_is_reused(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-teste")
    llm = config.choose_llm("openai")
    monkeypatch.setenv("MODELO_NLU", "gpt-4o")
    assert config.nlu_llm(llm).model_name == "gpt-4o"
    monkeypatch.setenv("MODELO_NLU", "gpt-4o-mini")
    assert config.nlu_llm(llm) is llm


def test_nlu_with_other_provider_or_fake_does_not_switch(monkeypatch):
    fake = object()
    assert config.nlu_llm(fake) is fake
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-teste")
    deepseek = config.choose_llm("deepseek")
    assert config.nlu_llm(deepseek) is deepseek


def test_model_comes_from_settings(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("LLM__MODELS", '{"openai": "gpt-4.1", "deepseek": "deepseek-v4-flash"}')
    reset_settings_cache()
    assert config.choose_llm().model_name == "gpt-4.1"


def test_temperature_comes_from_settings(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("LLM__TEMPERATURE", "0.3")
    reset_settings_cache()
    assert config.choose_llm().temperature == 0.3
