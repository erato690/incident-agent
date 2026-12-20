"""Modelos falsos do Testador para as duas implementações (LangGraph e Google ADK).

O mesmo plano de checagens por hipótese serve aos dois: o `FakePlanner` (LangChain) e o
`FakeAdkModel` (`BaseLlm` do ADK) escolhem o plano pela linha `Hypothesis: <nome>` do pedido.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

from google.adk.models import BaseLlm, LlmRequest, LlmResponse
from google.genai import types
from langchain_core.runnables import RunnableLambda

from agent.multiagent.contracts import ChecksPlan, FalsifiableCheck
from tests.investigation_fakes import FakePlanner

SCENARIO_HYPOTHESIS = {
    "banco_lento_com_deploy": "banco_lento",
    "certificado_expirado": "certificado",
    "deploy_com_bug": "deploy_com_bug",
    "env_var_faltando": "configuracao",
    "gateway_fora": "dependencia_externa",
    "pool_esgotado": "pool_conexoes",
    "rate_limit": "rate_limit",
    "vazamento_memoria": "vazamento_memoria",
}

EVIDENCE = [{"worker": "observability", "confidence": 0.8, "summary": "erros no serviço"}]


def _check(kind: str, service: str, **extra: Any) -> FalsifiableCheck:
    return FalsifiableCheck(description_text=f"{kind} check", kind=kind, service=service, **extra)


def plans_for(service: str) -> dict[str, list[FalsifiableCheck]]:
    """Checagens que um modelo razoável proporia para cada modo de falha."""
    return {
        "pool_conexoes": [_check("log_contains", service, target="pool")],
        "banco_lento": [_check("anomalous_database", service)],
        "deploy_com_bug": [_check("deploy_before_symptom", service), _check("untestable", service)],
        "configuracao": [_check("deploy_before_symptom", service)],
        "certificado": [_check("log_contains", service, target="certificate")],
        "vazamento_memoria": [_check("metric_above", service, target="memoria", threshold=1.0)],
        "dependencia_externa": [_check("log_contains", service, target="timeout")],
        "rate_limit": [_check("log_contains", service, target="429")],
    }


def planner(service: str) -> FakePlanner:
    """Modelo falso para o LangGraph."""
    return FakePlanner(plans_for(service))


class FakeAdkModel(BaseLlm):
    """Modelo falso para o ADK: devolve o `ChecksPlan` da hipótese citada no pedido."""

    model: str = "fake-adk"
    plans: dict[str, list[FalsifiableCheck]]
    asked: list[str] = []
    instructions: list[str] = []
    temperatures: list[float | None] = []

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        text = llm_request.contents[-1].parts[0].text or ""
        self.asked.append(text)
        config = llm_request.config
        self.instructions.append(str(config.system_instruction) if config else "")
        self.temperatures.append(config.temperature if config else None)
        name = next(key for key in self.plans if f"Hypothesis: {key}" in text)
        plan = ChecksPlan(hypothesis="banco_lento", checks=self.plans[name])
        yield LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=plan.model_dump_json())])
        )


def adk_model(service: str) -> FakeAdkModel:
    return FakeAdkModel(plans=plans_for(service), asked=[], instructions=[], temperatures=[])


class ForbiddenPlanner:
    """LLM do LangGraph que falha se for chamado: prova que o Testador não o consultou."""

    def with_structured_output(self, schema: Any, **kwargs: Any) -> RunnableLambda:
        def respond(prompt: Any) -> ChecksPlan:
            raise AssertionError("o LLM não deveria ser chamado")

        return RunnableLambda(respond)


class ForbiddenAdkModel(BaseLlm):
    """Modelo do ADK que falha se for chamado."""

    model: str = "forbidden-adk"

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        raise AssertionError("o LLM não deveria ser chamado")
        yield  # pragma: no cover - torna a função um gerador assíncrono
