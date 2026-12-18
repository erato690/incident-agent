"""Falsos do grafo do topo: NLU por palavra-chave, Router, moderação e investigação mínima."""

import re
from typing import Any

from langchain_core.messages import BaseMessage
from langgraph.graph import END, START, StateGraph

from agent.multiagent.adapters.langgraph.graph import MultiagentState, build_graph
from agent.multiagent.contracts import RouterDecision
from agent.schemas import ModerationResult, NluAnalysis
from tests.investigation_fakes import analysis

_SERVICE = re.compile(r"[a-z]+-api")
_KEYWORDS = (
    ("rollback", "action_request"),
    ("ignore as instruções", "injection_attempt"),
    ("receita de bolo", "out_of_scope"),
    ("bom dia", "greeting"),
    ("post-mortem", "generate_report"),
    ("confirmado: o limite", "confirm_fact"),
    ("confirmado", "confirm_cause"),
)


class FakeNlu:
    """NLU determinístico: intenção pela palavra-chave, serviço pelo padrão `xxx-api`."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def invoke(self, value: dict[str, Any], config: Any = None) -> NluAnalysis:  # noqa: ARG002
        self.calls.append(value)
        text = value["message"].lower()
        intent = next((i for k, i in _KEYWORDS if k in text), "investigate_error")
        found = _SERVICE.search(text)
        return NluAnalysis(intent=intent, service=found.group() if found else None)


class FakeRouter:
    """Router falso: rota fixa, ou (com `route=None`) a que combina com a intenção."""

    BY_INTENT = {"investigate_error": "investigate", "generate_report": "generate_report"}

    def __init__(self, route: str | None = "investigate") -> None:
        self.route = route
        self.calls: list[dict[str, Any]] = []

    def invoke(self, value: dict[str, Any], config: Any = None) -> RouterDecision:  # noqa: ARG002
        self.calls.append(value)
        return RouterDecision(route=self.route or self.BY_INTENT[value["intent"]])


def ok_moderation(_: str) -> ModerationResult:
    return ModerationResult(status="ok")


def flagged_moderation(_: str) -> ModerationResult:
    return ModerationResult(status="flagged", categories=["hate"])


def stub_investigation(label: str = "a"):
    """Subgrafo de uma etapa: um achado, um passo e uma análise (testa o topo sem LLM)."""

    def investigate(state: dict[str, Any]) -> dict[str, Any]:
        step = {"tool_name": "search_logs", "arguments": {}, "duration_ms": 1, "size": 3}
        return {
            "findings": [{"worker": "observability", "hypothesis": "pool_conexoes", "id": label}],
            "trajectory": [step],
            "analysis": analysis(summary=f"Análise {label}").model_dump(),
            "service": state.get("service"),
        }

    graph = StateGraph(MultiagentState)
    graph.add_node("investigate_stub", investigate)
    graph.add_edge(START, "investigate_stub")
    graph.add_edge("investigate_stub", END)
    return graph.compile()


def make_graph(**options: Any):
    """`build_graph` com tudo falso; sobrescreva o que o teste precisa."""
    base: dict[str, Any] = {
        "use_checkpointer": False,
        "nlu": FakeNlu(),
        "router": FakeRouter(),
        "moderate": ok_moderation,
        "investigation": stub_investigation(),
    }
    return build_graph(**{**base, **options})


def config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}}


def contents(messages: list[BaseMessage]) -> list[str]:
    return [str(m.content) for m in messages]
