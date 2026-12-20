"""Execução de um turno no grafo do topo: fila por sessão e conversão do estado em `TurnResponse`.

A interface web e a CLI chamam `execute_turn`; cada sessão é uma `thread_id` do checkpointer.
Quando a sessão está numa pausa humana (`interrupt`), a próxima mensagem é a resposta à pausa:
vira `HumanResponse` e retoma o grafo com `Command(resume=...)`; texto que não casa com as
opções repete a pergunta (research R3, opção A).
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Iterator
from typing import Any

from langgraph.types import Command

from agent.masking import mask
from agent.multiagent.adapters.langgraph.entry import fixed, masked_input
from agent.multiagent.adapters.langgraph.pause import parse_reply, render_pause, safe_pause
from agent.multiagent.adapters.langgraph.streaming import ChunkConverter, StreamEvent, mask_data
from agent.multiagent.contracts import HumanPause
from agent.multiagent.domain.guardrails import leaks_instructions
from agent.schemas import (
    Audit,
    FixedResponse,
    IncidentAnalysis,
    ModerationResult,
    TrajectoryStep,
    TurnResponse,
)

NO_ANALYSIS_ERROR = "A investigação terminou sem análise."
NOT_UNDERSTOOD = "Não entendi a resposta. "
STREAM_MODES = ["updates", "messages"]
_DONE = object()  # fim do fluxo de eventos entre a thread do grafo e o laço assíncrono


def _optional(model: Any, data: dict[str, Any] | None) -> Any:
    return model.model_validate(data) if data else None


def _pause(state: dict[str, Any]) -> dict[str, Any] | None:
    pending = state.get("__interrupt__") or []
    if not pending:
        return None
    value = pending[0].value
    return value.model_dump() if hasattr(value, "model_dump") else dict(value)


def _strings(value: Any) -> list[str]:
    """Todos os textos de um valor aninhado, para a checagem de vazamento."""
    if isinstance(value, str):
        return [value]
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    return [text for item in items for text in _strings(item)]


def _blocked(base: dict[str, Any]) -> TurnResponse:
    """A análise não sai: resposta fixa `output_blocked`, sem hipóteses nem evidências."""
    return TurnResponse(route="fixed", fixed=FixedResponse(**fixed("output_blocked")), **base)


def _may_leave(state: dict[str, Any], analysis: dict[str, Any]) -> bool:
    """O guardrail de saída liberou o rascunho e nenhum campo da análise traz as instruções
    internas (a checagem determinística da saída, aplicada a tudo o que sai)."""
    verdict = state.get("output_verdict")
    if not verdict or not verdict.get("is_safe"):
        return False
    return not any(leaks_instructions(text) for text in _strings(analysis))


def _investigation(state: dict[str, Any], base: dict[str, Any]) -> TurnResponse:
    """Só a investigação desta rodada: `route == investigate` (o resto do estado é de rodada
    anterior da mesma sessão). A análise só sai se o guardrail de saída liberou (FR-012a), e
    com os textos mascarados."""
    if not state.get("analysis"):
        return TurnResponse(route="error", error=NO_ANALYSIS_ERROR, **base)
    analysis = mask_data(state["analysis"])
    if not _may_leave(state, analysis):
        return _blocked(base)
    return TurnResponse(
        route="investigation",
        analysis=IncidentAnalysis.model_validate(analysis),
        trajectory=[
            TrajectoryStep.model_validate(s) for s in mask_data(state.get("trajectory") or [])
        ],
        audit=_optional(Audit, mask_data(state.get("audit_review"))),
        consensus=mask_data(state.get("consensus")),
        tester_verdict=mask_data(state.get("tester_verdict")),
        findings=mask_data(list(state.get("findings") or [])),
        **base,
    )


def pause_response(state: dict[str, Any], prefix: str = "") -> TurnResponse:
    """A pausa como mensagem do sistema: proposta, opções e como responder (R3, opção A)."""
    raw = _pause(state)
    assert raw is not None
    pause = safe_pause(raw)
    reason = HumanPause.model_validate(pause).reason
    return TurnResponse(
        route="pause",
        moderation=_optional(ModerationResult, state.get("moderation"))
        or ModerationResult(status="skipped"),
        pause=pause,
        fixed=FixedResponse(text=prefix + render_pause(pause), layer=2, category=f"pause_{reason}"),
        consensus=mask_data(state.get("consensus")),
        tester_verdict=mask_data(state.get("tester_verdict")),
        findings=mask_data(list(state.get("findings") or [])),
    )


def state_to_response(state: dict[str, Any]) -> TurnResponse:
    """Estado final do grafo do topo -> `TurnResponse` (research T5)."""
    if _pause(state):
        return pause_response(state)
    base: dict[str, Any] = {
        "moderation": _optional(ModerationResult, state.get("moderation"))
        or ModerationResult(status="skipped"),
        "pause": None,
    }
    if state.get("fixed_response"):
        fixed = FixedResponse.model_validate(state["fixed_response"])
        return TurnResponse(route="fixed", fixed=fixed, **base)
    if state.get("route") == "investigate":
        return _investigation(state, base)
    return TurnResponse(route="error", error=NO_ANALYSIS_ERROR, **base)


def final_events(response: TurnResponse) -> list[StreamEvent]:
    """Fecha o turno: `pause` (se houver) e `response`, com o `TurnResponse` serializado."""
    events: list[StreamEvent] = []
    if response.pause is not None:
        events.append({"event": "pause", "data": {**response.pause, "text": _pause_text(response)}})
    events.append({"event": "response", "data": response.model_dump(mode="json")})
    return events


def _pause_text(response: TurnResponse) -> str:
    return response.fixed.text if response.fixed else ""


class TurnRunner:
    """Roda turnos num grafo com um `asyncio.Lock` por `thread_id`: mensagens da mesma sessão
    esperam a anterior; sessões diferentes correm em paralelo."""

    def __init__(self, graph: Any) -> None:
        self.graph = graph
        self._locks: dict[str, list[Any]] = {}  # sessão -> [lock, turnos esperando ou rodando]
        self._guard = threading.Lock()

    def _acquire(self, session_id: str) -> asyncio.Lock:
        with self._guard:
            entry = self._locks.setdefault(session_id, [asyncio.Lock(), 0])
            entry[1] += 1
            return entry[0]

    def _release(self, session_id: str) -> None:
        with self._guard:
            entry = self._locks[session_id]
            entry[1] -= 1
            if entry[1] == 0:  # ocioso: o lock sai do mapa (e não fica preso a um loop antigo)
                del self._locks[session_id]

    def _pending(self, config: dict[str, Any]) -> dict[str, Any] | None:
        """Estado com `__interrupt__` se a sessão está parada numa pausa; senão `None`."""
        try:
            snapshot = self.graph.get_state(config)
        except ValueError:  # grafo sem checkpointer: não há pausa para retomar
            return None
        if not snapshot.next or not snapshot.interrupts:
            return None
        return {
            **self._with_subgraph_values(snapshot, config),
            "__interrupt__": list(snapshot.interrupts),
        }

    def _with_subgraph_values(self, snapshot: Any, config: dict[str, Any]) -> dict[str, Any]:
        """Valores do topo mais os do subgrafo parado na pausa: os achados, o consenso e o
        veredito do Testador ainda não subiram ao estado do topo e a pausa os mostra."""
        values = dict(snapshot.values)
        detailed = self.graph.get_state(config, subgraphs=True)
        for task in detailed.tasks:
            inner = getattr(task.state, "values", None)
            if inner:
                values.update(inner)
        return values

    def _run(self, session_id: str, text: str) -> TurnResponse:
        config = {"configurable": {"thread_id": session_id}}
        pending = self._pending(config)
        if pending is None:
            return state_to_response(self.graph.invoke(masked_input(text), config))
        pause = HumanPause.model_validate(_pause(pending))
        response = parse_reply(mask(text), pause, session_id)
        if response is None:
            return pause_response(pending, NOT_UNDERSTOOD)
        resumed = self.graph.invoke(Command(resume=response.model_dump()), config)
        return state_to_response(resumed)

    def _settled(self, config: dict[str, Any]) -> dict[str, Any]:
        """Estado depois do fluxo: o da pausa (com `__interrupt__`) ou o final do turno."""
        pending = self._pending(config)
        if pending is not None:
            return pending
        try:
            return dict(self.graph.get_state(config).values)
        except ValueError as error:
            raise RuntimeError("stream_turn precisa de um grafo com checkpointer") from error

    def _graph_input(self, session_id: str, text: str, config: dict[str, Any]) -> Any:
        """Entrada do turno, ou a resposta pronta quando o texto não responde à pausa."""
        pending = self._pending(config)
        if pending is None:
            return masked_input(text), None
        pause = HumanPause.model_validate(_pause(pending))
        reply = parse_reply(mask(text), pause, session_id)
        if reply is None:
            return None, pause_response(pending, NOT_UNDERSTOOD)
        return Command(resume=reply.model_dump()), None

    def _events(self, session_id: str, text: str) -> Iterator[StreamEvent]:
        config = {"configurable": {"thread_id": session_id}}
        graph_input, answer = self._graph_input(session_id, text, config)
        if answer is not None:
            yield from final_events(answer)
            return
        convert = ChunkConverter()
        for namespace, mode, chunk in self.graph.stream(
            graph_input, config, stream_mode=STREAM_MODES, subgraphs=True
        ):
            yield from convert(namespace, mode, chunk)
        yield from final_events(state_to_response(self._settled(config)))

    async def stream_turn(self, session_id: str, text: str) -> AsyncIterator[StreamEvent]:
        """Um turno em eventos (`stage`, `delegation`, `finding`, `progress`, `pause`, `response`).

        Usa a mesma fila por sessão de `execute_turn`; o grafo roda numa thread e o turno vai até
        o fim mesmo se quem lê desistir, para o estado da sessão não ficar pela metade."""
        lock = self._acquire(session_id)
        try:
            async with lock:
                loop = asyncio.get_running_loop()
                queue: asyncio.Queue[Any] = asyncio.Queue()

                def produce() -> None:
                    try:
                        for event in self._events(session_id, text):
                            loop.call_soon_threadsafe(queue.put_nowait, event)
                    finally:
                        loop.call_soon_threadsafe(queue.put_nowait, _DONE)

                task = asyncio.create_task(asyncio.to_thread(produce))
                try:
                    while (event := await queue.get()) is not _DONE:
                        yield event
                finally:
                    await task
        finally:
            self._release(session_id)

    async def execute_turn(self, session_id: str, text: str) -> TurnResponse:
        lock = self._acquire(session_id)
        try:
            async with lock:
                return await asyncio.to_thread(self._run, session_id, text)
        finally:
            self._release(session_id)


def dummy_memory() -> Any:
    """Memória de longo prazo do modo dummy: arquivo temporário e embeddings do projeto."""
    import tempfile
    from pathlib import Path

    from agent.memory import LongTermMemory, default_embeddings

    return LongTermMemory(default_embeddings(), Path(tempfile.mkdtemp(prefix="memory_")) / "m.json")


def build_runner(
    scenario: str | None = None,
    mode: str | None = None,
    *,
    llm: Any = None,
    memory: Any = None,
) -> TurnRunner:
    """`TurnRunner` sobre o grafo do cenário. Sem `mode`, vale o `mode` do `config.yml`; sem `llm`,
    escolhe o das configurações; sem `memory`, o modo dummy usa `dummy_memory()` (o de produção
    deixa a escolha ao `build_graph`)."""
    from agent.config import choose_llm
    from agent.multiagent.adapters.langgraph.graph import build_graph
    from agent.settings import get_settings

    mode = mode or get_settings().mode

    if memory is None and mode == "dummy":
        memory = dummy_memory()
    graph = build_graph(mode=mode, llm=llm or choose_llm(), memory=memory, scenario=scenario)  # type: ignore[arg-type]
    return TurnRunner(graph)


_runner: TurnRunner | None = None


def configure_runner(graph: Any) -> TurnRunner:
    """Define o grafo que `execute_turn` usa (a interface e os testes injetam o deles)."""
    global _runner
    _runner = TurnRunner(graph)
    return _runner


def _default_runner() -> TurnRunner:
    """O runner configurado; sem `configure_runner`, monta o grafo padrão na primeira chamada."""
    if _runner is None:
        from agent.multiagent.adapters.langgraph.graph import build_graph

        configure_runner(build_graph())
    assert _runner is not None
    return _runner


async def execute_turn(session_id: str, text: str) -> TurnResponse:
    """Um turno da sessão, devolvido inteiro no fim."""
    return await _default_runner().execute_turn(session_id, text)


def stream_turn(session_id: str, text: str) -> AsyncIterator[StreamEvent]:
    """Um turno da sessão, em eventos conforme o grafo avança."""
    return _default_runner().stream_turn(session_id, text)
