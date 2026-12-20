"""Cliente A2A do Testador: implementa a interface `Tester` por cima do protocolo A2A.

Dois transportes: em memória (`httpx.ASGITransport` sobre a app, sem porta; padrão do modo dummy) e
HTTP (`uvicorn` servindo a mesma app; modo de demonstração). Servidor fora do ar, tarefa que falha
ou pede mais dados viram um `TesterResult` `unverifiable` com a lacuna, nunca uma exceção.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

import httpx
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers.proto_helpers import get_text_parts, new_text_message
from a2a.types import (
    Role,
    SendMessageRequest,
    StreamResponse,
    TaskState,
)
from starlette.applications import Starlette

from agent.multiagent.contracts import TesterRequest, TesterResult
from agent.multiagent.domain.tester import no_evidence_result

UNAVAILABLE_GAP = "Testador indisponível"
MEMORY_URL = "http://tester"
TIMEOUT_S = 120.0
STATE_NAMES = {
    TaskState.TASK_STATE_SUBMITTED: "submitted",
    TaskState.TASK_STATE_WORKING: "working",
    TaskState.TASK_STATE_COMPLETED: "completed",
    TaskState.TASK_STATE_FAILED: "failed",
    TaskState.TASK_STATE_INPUT_REQUIRED: "input-required",
    TaskState.TASK_STATE_CANCELED: "canceled",
    TaskState.TASK_STATE_REJECTED: "rejected",
}


@dataclass
class TesterOutcome:
    """Resultado de uma chamada ao Testador, com os estados da tarefa na ordem em que chegaram."""

    result: TesterResult
    states: list[str] = field(default_factory=list)
    status_text: str = ""


def unavailable(request: TesterRequest, reason: str = "") -> TesterResult:
    """Veredito de falha fechada: sem resposta do servidor, a hipótese fica `unverifiable`."""
    gap = f"{UNAVAILABLE_GAP}: {reason}" if reason else UNAVAILABLE_GAP
    return TesterResult(hypothesis=request.hypothesis, verdict="unverifiable", gap=gap)


def _state_name(state: int) -> str:
    return STATE_NAMES.get(state, TaskState.Name(state))


def _status(event: StreamResponse):
    if event.HasField("task"):
        return event.task.status
    if event.HasField("status_update"):
        return event.status_update.status
    return None


def _task_states(event: StreamResponse) -> list[str]:
    status = _status(event)
    return [_state_name(status.state)] if status else []


def _status_text(event: StreamResponse) -> str:
    """Mensagem de texto do status (o motivo de `failed` ou do pedido de mais dados)."""
    status = _status(event)
    if status is None or not status.HasField("message"):
        return ""
    return "".join(get_text_parts(status.message.parts))


def _artifact_json(event: StreamResponse) -> str | None:
    if event.HasField("artifact_update"):
        return "".join(get_text_parts(event.artifact_update.artifact.parts))
    if event.HasField("task") and event.task.artifacts:
        return "".join(get_text_parts(event.task.artifacts[-1].parts))
    return None


class A2ATesterClient:
    """Fala com o servidor A2A do Testador; `app` (memória) ou `url` (HTTP), um dos dois."""

    def __init__(self, *, app: Starlette | None = None, url: str | None = None) -> None:
        if (app is None) == (url is None):
            raise ValueError("Informe `app` (transporte em memória) ou `url` (HTTP), não os dois.")
        self._app = app
        self._url = url

    def _http_client(self) -> httpx.AsyncClient:
        if self._app is not None:
            transport = httpx.ASGITransport(app=self._app)
            return httpx.AsyncClient(transport=transport, base_url=MEMORY_URL, timeout=TIMEOUT_S)
        return httpx.AsyncClient(timeout=TIMEOUT_S)

    async def agent_card(self) -> dict:
        """Agent Card publicado pelo servidor (JSON de `/.well-known/agent-card.json`)."""
        async with self._http_client() as http:
            card = await A2ACardResolver(http, self._url or MEMORY_URL).get_agent_card()
        from google.protobuf.json_format import MessageToDict

        return MessageToDict(card)

    async def run(self, request: TesterRequest) -> TesterOutcome:
        """Uma mensagem, uma tarefa: devolve o resultado e os estados da tarefa."""
        states: list[str] = []
        notes: list[str] = []
        try:
            async with self._http_client() as http:
                client = await create_client(
                    self._url or MEMORY_URL, ClientConfig(httpx_client=http, streaming=True)
                )
                artifact = await self._send(client, request, states, notes)
            result = self._to_result(request, states, artifact, notes[-1] if notes else "")
        except Exception as error:  # noqa: BLE001 - fronteira de rede: qualquer falha fecha em unverifiable
            return TesterOutcome(unavailable(request, type(error).__name__), states)
        return TesterOutcome(result, states, notes[-1] if notes else "")

    async def _send(
        self, client, request: TesterRequest, states: list[str], notes: list[str]
    ) -> str | None:
        message = new_text_message(
            request.model_dump_json(), media_type="application/json", role=Role.ROLE_USER
        )
        message.message_id = str(uuid.uuid4())
        artifact: str | None = None
        async for event in client.send_message(SendMessageRequest(message=message)):
            states.extend(_task_states(event))
            if text := _status_text(event):
                notes.append(text)
            artifact = _artifact_json(event) or artifact
        return artifact

    @staticmethod
    def _to_result(
        request: TesterRequest, states: list[str], artifact: str | None, note: str = ""
    ) -> TesterResult:
        last = states[-1] if states else ""
        if last == "completed" and artifact:
            return TesterResult.model_validate_json(artifact)
        if last == "input-required":
            return no_evidence_result(request.hypothesis)
        reason = f"tarefa terminou em '{last or 'sem estado'}'"
        return unavailable(request, f"{reason}: {note}" if last == "failed" and note else reason)

    async def verify(self, request: TesterRequest) -> TesterResult:
        """Interface `Tester`: o `TesterResult` da hipótese."""
        return (await self.run(request)).result


__all__ = ["A2ATesterClient", "TesterOutcome", "UNAVAILABLE_GAP", "unavailable"]
