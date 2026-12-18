"""Registro dos turnos do agente integrado (base da aba de análise e da avaliação)."""

import json
import threading
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from agent.masking import mask
from agent.schemas import TrajectoryStep, TurnResponse


def _now() -> datetime:
    return datetime.now().astimezone()


def _response_text(response: TurnResponse) -> str:
    if response.analysis is not None:
        primary = max(response.analysis.hypotheses, key=lambda h: h.confidence)
        return f"{response.analysis.summary} Hipótese principal: {primary.cause}"
    if response.fixed is not None:
        return response.fixed.text
    return response.error or ""


class TurnLogEntry(BaseModel):
    session_id: str
    incident_id: str | None = None
    scenario: str | None = None
    question: str
    route: str
    response: str
    intent: str | None = None
    tools: list[str] = Field(default_factory=list)
    trajectory: list[TrajectoryStep] = Field(default_factory=list)
    audit_approved: bool | None = None
    verdict: str | None = None
    audit_reasons: list[str] = Field(default_factory=list)
    warning: str | None = None
    duration_ms: int = Field(ge=0)
    created_at: datetime = Field(default_factory=_now)

    @classmethod
    def from_response(
        cls,
        session_id: str,
        question: str,
        response: TurnResponse,
        duration_ms: int,
        incident_id: str | None = None,
        scenario: str | None = None,
    ) -> "TurnLogEntry":
        audit = getattr(response, "audit", None)
        nlu = response.nlu
        return cls(
            session_id=session_id,
            incident_id=incident_id,
            scenario=scenario,
            question=mask(question),
            route=response.route,
            response=_response_text(response),
            intent=nlu.intent if nlu else (response.fixed.category if response.fixed else None),
            tools=[p.tool_name for p in response.trajectory],
            trajectory=list(response.trajectory),
            audit_approved=getattr(audit, "approved", None),
            verdict=getattr(audit, "verdict", None),
            audit_reasons=list(getattr(audit, "reasons", None) or []),
            warning=getattr(response, "warning", None),
            duration_ms=duration_ms,
        )


class TurnLog:
    """Lista de turnos em memória, com persistência em JSON."""

    def __init__(self, entries: list[TurnLogEntry] | None = None) -> None:
        self._turns = list(entries or [])
        self._lock = threading.Lock()

    def add(self, entry: TurnLogEntry) -> None:
        with self._lock:
            self._turns.append(entry)

    def list_all(self, session_id: str | None = None) -> list[TurnLogEntry]:
        with self._lock:
            return [t for t in self._turns if session_id is None or t.session_id == session_id]

    def save(self, file: Path) -> None:
        file = Path(file)
        file.parent.mkdir(parents=True, exist_ok=True)
        data = [t.model_dump(mode="json") for t in self.list_all()]
        file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, file: Path) -> "TurnLog":
        file = Path(file)
        if not file.exists():
            return cls()
        data = json.loads(file.read_text(encoding="utf-8"))
        return cls([TurnLogEntry.model_validate(d) for d in data])
