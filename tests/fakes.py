"""Duplas de teste da Fase 2: modelo falso com ferramentas e transporte HTTP falso."""

import json
from collections.abc import Callable
from typing import Any

import httpx
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, BaseMessage

from agent.schemas import Hypothesis, IncidentAnalysis


class FakeModelWithTools(FakeMessagesListChatModel):
    """Emite o roteiro de AIMessage em ordem (repete o roteiro ao terminar).

    `bind_tools` devolve o próprio modelo; cada chamada registra as mensagens recebidas
    em `chamadas`, para os testes inspecionarem o que "foi enviado ao modelo".
    """

    calls: list[list[BaseMessage]] = []

    def bind_tools(self, tools: Any, **kwargs: Any) -> "FakeModelWithTools":
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls.append(list(messages))
        result = super()._generate(messages, stop, run_manager, **kwargs)
        generated_message = result.generations[0].message
        # id único por emissão: o roteiro cicla e o agente ignora ids de chamadas já respondidas
        new_items = [
            {**request, "id": f"{request['id']}-{len(self.calls)}"}
            for request in generated_message.tool_calls
        ]
        result.generations[0].message = generated_message.model_copy(
            update={"tool_calls": new_items}
        )
        return result


def call(name: str, args: dict, id_: str = "c1") -> AIMessage:
    """AIMessage que pede uma ferramenta."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": id_}])


def script(*messages: AIMessage | str) -> FakeModelWithTools:
    """Modelo falso com o roteiro dado (str vira AIMessage de texto)."""
    responses_list = [
        AIMessage(content=item) if isinstance(item, str) else item for item in messages
    ]
    return FakeModelWithTools(responses=responses_list, calls=[])


def http_client(response: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    """httpx.Client sem rede: cada requisição passa por `resposta`."""
    return httpx.Client(transport=httpx.MockTransport(response))


def response_json(data: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status, content=json.dumps(data), headers={"content-type": "application/json"}
    )


# Análise padrão dos testes do auditor.
ANALYSIS = IncidentAnalysis(
    severity="alta",
    category="null_pointer",
    service="pagamentos-api",
    summary="NPE",
    hypotheses=[
        Hypothesis(cause="cupom nulo", confidence=0.8, evidence="NullPointerException"),
        Hypothesis(cause="deploy recente", confidence=0.5, evidence="depois do deploy"),
        Hypothesis(
            cause="pool esgotado",
            confidence=0.1,
            insufficient_evidence=True,
            missing_item="métrica do pool",
        ),
    ],
    next_steps=["ver deploy"],
)
