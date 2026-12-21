"""Servidor A2A do Testador: Agent Card, `AgentExecutor`, `TaskStore` em memória e a app Starlette.

O servidor só traduz mensagens A2A: quem verifica a hipótese é uma implementação da interface
`Tester` (LangGraph ou Google ADK), escolhida por `build_app(implementation=...)`. A tarefa passa
por `submitted`, `working` e `completed` (artefato com o `TesterResult`), `failed` com o erro, ou
`input-required` quando a hipótese chega sem nenhum fato para gerar checagens.

As implementações são importadas dentro de `_make_tester` por dois motivos: o ADK só carrega
(e pesa) quando é escolhido, e o cliente do LangGraph importa este módulo sem ciclo de import.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
from typing import Any, Literal, get_args

from a2a.helpers.proto_helpers import get_text_parts, new_text_artifact, new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    Role,
    Task,
    TaskState,
    TaskStatus,
)
from starlette.applications import Starlette

from agent.multiagent.contracts import Tester, TesterRequest
from agent.multiagent.domain.tester import DiffSource, evidence_gate
from agent.settings import get_settings
from agent.shop import DEFAULT_ROOT, ShopSource, default_source

Implementation = Literal["langgraph", "adk"]
SKILL_ID = "verify_hypothesis"
JSON_MEDIA_TYPE = "application/json"
MAX_CACHED_TESTERS = 16  # um Testador por cenário; o teto evita crescer sem limite
SourceFactory = Callable[[str | None], ShopSource]


def build_agent_card(base_url: str) -> AgentCard:
    """Agent Card `incident-tester` com a skill `verify_hypothesis` (protocolo 1.0, JSON-RPC)."""
    return AgentCard(
        name="incident-tester",
        description=(
            "Testador de incidentes: recebe uma hipótese com a evidência dos achados, gera "
            "checagens falsificáveis e devolve o veredito (approved, rejected ou unverifiable)."
        ),
        version="1.0.0",
        supported_interfaces=[
            AgentInterface(
                url=base_url.rstrip("/") + "/", protocol_binding="JSONRPC", protocol_version="1.0"
            )
        ],
        capabilities=AgentCapabilities(streaming=True),
        default_input_modes=[JSON_MEDIA_TYPE],
        default_output_modes=[JSON_MEDIA_TYPE],
        skills=[
            AgentSkill(
                id=SKILL_ID,
                name="Verificar hipótese",
                description=(
                    "Recebe uma hipótese (modo de falha), serviço, janela e achados; devolve o "
                    "TesterResult com as checagens executadas e o veredito."
                ),
                tags=["incidente", "tdg", "verificação"],
                input_modes=[JSON_MEDIA_TYPE],
                output_modes=[JSON_MEDIA_TYPE],
            )
        ],
    )


def _default_source(scenario: str | None) -> ShopSource:
    """Fonte do cenário pedido, só se ele for um arquivo gravado (o nome já veio validado)."""
    if scenario is not None and not (DEFAULT_ROOT / f"{scenario}.json").is_file():
        raise ValueError(f"Cenário desconhecido: {scenario!r}")
    return default_source(scenario or get_settings().investigation.scenario)


def _make_tester(
    implementation: Implementation, llm: Any, source: ShopSource, diff_source: DiffSource | None
) -> Tester:
    """Monta a implementação pedida; `llm` None usa o modelo padrão do projeto."""
    if implementation not in get_args(Implementation):
        raise ValueError(f"Implementação desconhecida do Testador: {implementation!r}")
    if implementation == "adk":
        from agent.multiagent.adapters.adk.tester import AdkTester

        return AdkTester(llm, source, diff_source)
    from agent.config import choose_llm
    from agent.multiagent.adapters.langgraph.tester.graph import LangGraphTester

    return LangGraphTester(llm or choose_llm(), source, diff_source)


class TesterExecutor(AgentExecutor):
    """Executor A2A: lê o `TesterRequest`, delega à implementação e publica os estados da tarefa."""

    def __init__(self, tester_for: Callable[[TesterRequest], Tester]) -> None:
        self._tester_for = tester_for

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        message = context.message
        task_id, context_id = context.task_id or "", context.context_id or ""
        if context.current_task is None and message is not None:
            await event_queue.enqueue_event(
                Task(
                    id=task_id,
                    context_id=context_id,
                    status=TaskStatus(state=TaskState.TASK_STATE_SUBMITTED),
                    history=[message],
                )
            )
        updater = TaskUpdater(event_queue, task_id, context_id)
        try:
            request = TesterRequest.model_validate_json("".join(get_text_parts(message.parts)))
        except ValueError as error:
            await updater.failed(_text(f"Pedido inválido: {error}"))
            return
        if evidence_gate(request.hypothesis, request.findings) is not None:
            await updater.requires_input(
                _text("Hipótese sem fato nos achados: envie a evidência para gerar checagens.")
            )
            return
        await updater.start_work()
        await self._verify(request, updater)

    async def _verify(self, request: TesterRequest, updater: TaskUpdater) -> None:
        try:
            result = await self._tester_for(request).verify(request)
        except Exception as error:  # noqa: BLE001 - qualquer falha da implementação vira `failed`
            await updater.failed(_text(f"Testador falhou: {type(error).__name__}: {error}"))
            return
        artifact = new_text_artifact(
            "tester_result", result.model_dump_json(), media_type=JSON_MEDIA_TYPE
        )
        await updater.add_artifact(list(artifact.parts), artifact.artifact_id, artifact.name)
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        updater = TaskUpdater(event_queue, context.task_id or "", context.context_id or "")
        await updater.cancel()


def _text(text: str):
    return new_text_message(text, role=Role.ROLE_AGENT)


def build_app(
    implementation: Implementation | None = None,
    *,
    llm: Any = None,
    source_factory: SourceFactory | None = None,
    diff_source: DiffSource | None = None,
    base_url: str | None = None,
) -> Starlette:
    """App Starlette do Testador A2A (card em `/.well-known/agent-card.json`, JSON-RPC em `/`).

    `implementation` e `base_url` (o endereço anunciado no card) vêm de `tester` nas configurações
    quando não são dados; uma implementação desconhecida falha aqui, não no primeiro pedido.
    `llm` é o modelo da implementação (LangChain no `langgraph`, `BaseLlm` ou nome no `adk`);
    `source_factory(scenario)` entrega a fonte de dados da hipótese (padrão: dummy ou loja ao
    vivo). O estado das tarefas fica num `InMemoryTaskStore`.
    """
    settings = get_settings().tester
    chosen = implementation or settings.implementation
    if chosen not in get_args(Implementation):
        raise ValueError(f"Implementação desconhecida do Testador: {chosen!r}")
    sources = source_factory or _default_source

    @lru_cache(maxsize=MAX_CACHED_TESTERS)
    def tester_for_scenario(scenario: str | None) -> Tester:
        return _make_tester(chosen, llm, sources(scenario), diff_source)

    card = build_agent_card(base_url or settings.announced_url)
    executor = TesterExecutor(lambda request: tester_for_scenario(request.scenario))
    handler = DefaultRequestHandler(executor, InMemoryTaskStore(), card)
    return Starlette(routes=[*create_agent_card_routes(card), *create_jsonrpc_routes(handler, "/")])


# Para o `uvicorn agent.multiagent.adapters.a2a.server:app`; o modelo só é criado no 1º pedido.
app = build_app()

__all__ = ["SKILL_ID", "TesterExecutor", "app", "build_agent_card", "build_app"]
