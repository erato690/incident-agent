"""Execução de um turno no grafo do topo: fila por sessão e conversão do estado em `TurnResponse`.

A interface web e a CLI chamam `execute_turn`; cada sessão é uma `thread_id` do checkpointer.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from agent.multiagent.adapters.langgraph.entry import masked_input
from agent.schemas import (
    Audit,
    FixedResponse,
    IncidentAnalysis,
    ModerationResult,
    NluAnalysis,
    TrajectoryStep,
    TurnResponse,
)

NO_ANALYSIS_ERROR = "A investigação terminou sem análise."


def _optional(model: Any, data: dict[str, Any] | None) -> Any:
    return model.model_validate(data) if data else None


def _pause(state: dict[str, Any]) -> dict[str, Any] | None:
    pending = state.get("__interrupt__") or []
    if not pending:
        return None
    value = pending[0].value
    return value.model_dump() if hasattr(value, "model_dump") else dict(value)


def _investigation(state: dict[str, Any], base: dict[str, Any]) -> TurnResponse:
    """Só a investigação desta rodada: `route == investigate` (o resto do estado é de rodada
    anterior da mesma sessão)."""
    if not state.get("analysis"):
        return TurnResponse(route="error", error=NO_ANALYSIS_ERROR, **base)
    return TurnResponse(
        route="investigation",
        analysis=IncidentAnalysis.model_validate(state["analysis"]),
        trajectory=[TrajectoryStep.model_validate(s) for s in state.get("trajectory") or []],
        audit=_optional(Audit, state.get("audit_review")),
        consensus=state.get("consensus"),
        tester_verdict=state.get("tester_verdict"),
        findings=list(state.get("findings") or []),
        **base,
    )


def state_to_response(state: dict[str, Any]) -> TurnResponse:
    """Estado final do grafo do topo -> `TurnResponse` (research T5)."""
    base: dict[str, Any] = {
        "moderation": _optional(ModerationResult, state.get("moderation"))
        or ModerationResult(status="skipped"),
        "nlu": _optional(NluAnalysis, state.get("nlu")),
        "pause": _pause(state),
    }
    if state.get("fixed_response"):
        fixed = FixedResponse.model_validate(state["fixed_response"])
        return TurnResponse(route="fixed", fixed=fixed, **base)
    if state.get("route") == "investigate" or base["pause"]:
        return _investigation(state, base)
    return TurnResponse(route="error", error=NO_ANALYSIS_ERROR, **base)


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

    async def execute_turn(self, session_id: str, text: str) -> TurnResponse:
        config = {"configurable": {"thread_id": session_id}}
        lock = self._acquire(session_id)
        try:
            async with lock:
                state = await asyncio.to_thread(self.graph.invoke, masked_input(text), config)
        finally:
            self._release(session_id)
        return state_to_response(state)


_runner: TurnRunner | None = None


def configure_runner(graph: Any) -> TurnRunner:
    """Define o grafo que `execute_turn` usa (a interface e os testes injetam o deles)."""
    global _runner
    _runner = TurnRunner(graph)
    return _runner


async def execute_turn(session_id: str, text: str) -> TurnResponse:
    """Um turno da sessão; sem `configure_runner`, monta o grafo padrão na primeira chamada."""
    if _runner is None:
        from agent.multiagent.adapters.langgraph.graph import build_graph

        configure_runner(build_graph())
    assert _runner is not None
    return await _runner.execute_turn(session_id, text)
