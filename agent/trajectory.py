"""Callback que registra cada chamada de ferramenta do agente (trajetória)."""

import time
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler

from agent.github import FALLBACK_MARK, REASON_PREFIX
from agent.schemas import TrajectoryStep

OBSERVATION_LIMIT = 6000


def _reason(text: str) -> str | None:
    for line in text.splitlines():
        if line.startswith(REASON_PREFIX):
            return line.removeprefix(REASON_PREFIX)
    return None


class TrajectoryCallback(BaseCallbackHandler):
    """Acumula `TrajectoryStep` na ordem em que as ferramentas terminam."""

    def __init__(self) -> None:
        self.steps: list[TrajectoryStep] = []
        self._open_items: dict[UUID, tuple[str, dict, float]] = {}

    def on_tool_start(
        self,
        serialized: dict,
        input_str: str,
        *,
        run_id: UUID,
        inputs: dict | None = None,
        **kwargs: Any,
    ) -> None:
        name = (serialized or {}).get("name") or kwargs.get("name") or "desconhecida"
        self._open_items[run_id] = (name, dict(inputs or {}), time.perf_counter())

    def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        text = str(getattr(output, "content", output))
        self._close(
            run_id,
            size=len(text),
            fallback=FALLBACK_MARK in text,
            reason=_reason(text),
            observation=text[:OBSERVATION_LIMIT],
        )

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._close(run_id, size=0, error=str(error))

    def _close(
        self,
        run_id: UUID,
        size: int,
        fallback: bool = False,
        error: str | None = None,
        reason: str | None = None,
        observation: str | None = None,
    ) -> None:
        name, args, start = self._open_items.pop(run_id, ("desconhecida", {}, time.perf_counter()))
        self.steps.append(
            TrajectoryStep(
                tool_name=name,
                arguments=args,
                duration_ms=int((time.perf_counter() - start) * 1000),
                size=size,
                error=error,
                fallback=fallback,
                fallback_reason=reason,
                observation=observation,
            )
        )
