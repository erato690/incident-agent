"""Adaptador Google ADK do Testador: o `LlmAgent` propõe as checagens, o domínio decide.

Mesmo papel do grafo LangGraph (`adapters/langgraph/tester/graph.py`): o LLM gera um `ChecksPlan`
e `run_pruned_checks` (`domain/tester.py`) executa e decide o veredito. O modelo é injetável:
em produção vai pelo `LiteLlm` no provedor de `agent/config.py`; nos testes, um `BaseLlm` falso.
"""

from __future__ import annotations

import uuid
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm
from google.adk.models.lite_llm import LiteLlm
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from agent.multiagent.contracts import ChecksPlan, TesterRequest, TesterResult
from agent.multiagent.domain.tester import DiffSource, evidence_gate, run_pruned_checks
from agent.multiagent.domain.tester_prompt import HUMAN_TEMPLATE, human_values, system_text
from agent.settings import get_settings
from agent.shop import ShopSource

APP_NAME = "incident-tester"
USER_ID = "supervisor"


def default_adk_model() -> LiteLlm:
    """`LiteLlm` no provedor e modelo de `llm.provider` e `llm.models` (a chave vem do `.env`)."""
    settings = get_settings().llm
    return LiteLlm(
        model=f"{settings.provider}/{settings.models[settings.provider]}",
        temperature=settings.temperature,
    )


def _final_text(events: list[Any]) -> str:
    """Texto da resposta final do agente (o JSON do `ChecksPlan`)."""
    for event in reversed(events):
        if event.is_final_response() and event.content and event.content.parts:
            return "".join(part.text or "" for part in event.content.parts)
    raise RuntimeError("O agente do ADK não devolveu resposta final.")


class AdkTester:
    """Implementação Google ADK da interface `Tester`."""

    def __init__(
        self,
        model: BaseLlm | str | None = None,
        source: ShopSource | None = None,
        diff_source: DiffSource | None = None,
    ) -> None:
        if source is None:
            raise ValueError("AdkTester precisa de uma fonte de dados (ShopSource).")
        self._source = source
        self._diff_source = diff_source
        self._agent = LlmAgent(
            name="tester",
            model=model or default_adk_model(),
            instruction=system_text(diff_source is not None),
            output_schema=ChecksPlan,
            generate_content_config=types.GenerateContentConfig(
                temperature=get_settings().llm.temperature
            ),
        )
        self._sessions = InMemorySessionService()
        self._runner = Runner(agent=self._agent, app_name=APP_NAME, session_service=self._sessions)

    async def plan_checks(self, request: TesterRequest) -> ChecksPlan:
        """Pede ao `LlmAgent` o `ChecksPlan` da hipótese (sessão nova, apagada ao fim)."""
        session = await self._sessions.create_session(
            app_name=APP_NAME, user_id=USER_ID, session_id=str(uuid.uuid4())
        )
        try:
            text = _final_text(await self._run(request, session.id))
        finally:
            await self._sessions.delete_session(
                app_name=APP_NAME, user_id=USER_ID, session_id=session.id
            )
        plan = ChecksPlan.model_validate_json(text)
        return plan.model_copy(update={"hypothesis": request.hypothesis})

    async def _run(self, request: TesterRequest, session_id: str) -> list[Any]:
        values = human_values(
            request.hypothesis, request.service, request.window, request.findings, self._source
        )
        message = types.Content(
            role="user", parts=[types.Part(text=HUMAN_TEMPLATE.format(**values))]
        )
        return [
            event
            async for event in self._runner.run_async(
                user_id=USER_ID, session_id=session_id, new_message=message
            )
        ]

    async def verify(self, request: TesterRequest) -> TesterResult:
        """Sem evidência, o resultado do domínio; senão, plano do ADK e veredito do núcleo."""
        gated = evidence_gate(request.hypothesis, request.findings)
        if gated is not None:
            return gated
        plan = await self.plan_checks(request)
        return run_pruned_checks(plan, self._source, self._diff_source)
