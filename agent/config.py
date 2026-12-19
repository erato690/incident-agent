"""Escolha do LLM por provedor (`llm.provider`, ou LLM_PROVEDOR), sem troca automática."""

import importlib
import os

from dotenv import load_dotenv
from langchain_core.language_models import BaseChatModel

from agent.settings import get_settings
from agent.tracing import disable_tracing_by_default

# provedor: (módulo, classe, variável da chave); o modelo vem de `llm.models` no config.yml
PROVIDERS = {
    "deepseek": ("langchain_deepseek", "ChatDeepSeek", "DEEPSEEK_API_KEY"),
    "openai": ("langchain_openai", "ChatOpenAI", "OPENAI_API_KEY"),
}


def choose_llm(provider: str | None = None) -> BaseChatModel:
    """Provedor = argumento, senão `llm.provider` das configurações."""
    load_dotenv()
    disable_tracing_by_default()  # LangSmith só onde a seção 5 liga
    settings = get_settings().llm
    name = (provider or settings.provider).strip().lower()
    if name not in PROVIDERS or name not in settings.models:
        raise ValueError(f"Provedor inválido: {name!r}. Opções: {', '.join(PROVIDERS)}.")
    module, class_name, key_var = PROVIDERS[name]
    model_name = settings.models[name]
    if not os.getenv(key_var):
        raise RuntimeError(f"Defina {key_var} no .env para usar o provedor {name}.")
    llm = getattr(importlib.import_module(module), class_name)(
        model=model_name, temperature=settings.temperature
    )
    print(f"LLM: {name} · {model_name}")
    return llm


# Só o NLU usa um modelo maior (decisão do Rafael, research.md da Fase 5): o gpt-4o-mini confundia
# "dado faltante" com a causa a investigar. Investigador, Registrador, auditor e suggest_action
# continuam no modelo padrão. MODELO_NLU troca o modelo; igual ao padrão, reaproveita o mesmo LLM.
DEFAULT_NLU_MODEL = "gpt-4.1"


def nlu_llm(llm):
    """LLM do NLU: com OpenAI, o modelo de MODELO_NLU (padrão gpt-4.1); senão, o próprio `llm`."""
    from langchain_openai import ChatOpenAI

    if not isinstance(llm, ChatOpenAI):
        return llm
    model_name = (os.getenv("MODELO_NLU") or DEFAULT_NLU_MODEL).strip()
    if model_name == llm.model_name:
        return llm
    return ChatOpenAI(model=model_name, temperature=0)
