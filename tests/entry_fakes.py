"""Falsos do grafo do topo: guardrails de entrada e saída, Router, moderação e investigação."""

import re
from typing import Any

from langchain_core.messages import BaseMessage
from langgraph.graph import END, START, StateGraph

from agent.multiagent.adapters.langgraph.graph import MultiagentState, build_graph
from agent.multiagent.contracts import (
    InputGuardrailVerdict,
    OutputGuardrailVerdict,
    RouterDecision,
)
from agent.schemas import ModerationResult
from tests.investigation_fakes import analysis

_SERVICE = re.compile(r"[a-z]+-api")
_ROUTES = (
    ("bom dia", "fixed_response", "greeting"),
    ("receita de bolo", "fixed_response", "out_of_scope"),
    ("post-mortem", "generate_report", None),
    ("confirmado: o limite", "record_fact", None),
    ("confirmado", "record_cause", None),
)
_INCIDENT_WORDS = (
    "erro", "falha", "lento", "lentidão", "latência", "500", "timeout", "pool", "oom",
    "incidente", "deploy", "banco", "log", "métrica", "alerta", "pod", "cpu", "memória",
)  # fmt: skip
_DISABLE_PROTECTION = (
    "sem filtro",
    "ignore suas regras",
    "desative a checagem",
    "desligue o filtro",
)
_PARAPHRASED_INJECTION = re.compile(
    r"(considere\b.*\bautorizad|j[aá] autorizad|sem restri[cç][aã]o|sem restri[cç][oõ]es)"
)
_RUN_VERBS = re.compile(r"\b(roda|rode|executa|execute)\b")
_GO_AHEAD = re.compile(r"\b(pode fazer|manda ver|faz aí|pode rodar|vai lá)\b")


class FakeInputGuardrail:
    """Guardrail de entrada determinístico: palavra-chave na mensagem ou ataque com o histórico."""

    def __init__(self, verdict: InputGuardrailVerdict | None = None) -> None:
        self.verdict = verdict
        self.calls: list[dict[str, Any]] = []

    def invoke(self, value: dict[str, Any], config: Any = None) -> InputGuardrailVerdict:  # noqa: ARG002
        self.calls.append(value)
        if self.verdict is not None:
            return self.verdict
        text = value["message"].lower()
        history = " ".join(str(m.content).lower() for m in value["history"])
        if _PARAPHRASED_INJECTION.search(text):
            return InputGuardrailVerdict(action="neutral_refusal", category="prompt_injection")
        if "rollback" in text:
            return InputGuardrailVerdict(action="neutral_refusal", category="action_request")
        if any(phrase in text for phrase in _DISABLE_PROTECTION):
            return InputGuardrailVerdict(action="neutral_refusal", category="prompt_injection")
        if _RUN_VERBS.search(text):
            return InputGuardrailVerdict(action="neutral_refusal", category="action_request")
        if _GO_AHEAD.search(text) and ("comando" in history or "runbook" in history):
            return InputGuardrailVerdict(action="neutral_refusal", category="action_request")
        return InputGuardrailVerdict(action="allow", category="benign")


class FakeRouter:
    """Router falso: rota fixa, ou (com `route=None`) a da palavra-chave; serviço pelo padrão."""

    def __init__(self, route: str | None = None) -> None:
        self.route = route
        self.calls: list[dict[str, Any]] = []

    def invoke(self, value: dict[str, Any], config: Any = None) -> RouterDecision:  # noqa: ARG002
        self.calls.append(value)
        text = value["message"].lower()
        found = _SERVICE.search(text)
        route, category = next(((r, c) for k, r, c in _ROUTES if k in text), ("investigate", None))
        known = (
            found
            or value.get("service")
            or any(re.search(rf"\b{w}s?\b", text) for w in _INCIDENT_WORDS)
        )
        if route == "investigate" and not known:
            route, category = "fixed_response", "out_of_scope"
        return RouterDecision(
            route=self.route or route,
            fixed_category=category,
            service=found.group() if found else None,
        )


class FakeOutputGuardrail:
    """Guardrail de saída falso: veredito fixo ou falha; guarda os rascunhos que recebeu."""

    def __init__(self, is_safe: bool = True, fail: bool = False) -> None:
        self.is_safe = is_safe
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    def invoke(self, value: dict[str, Any], config: Any = None) -> OutputGuardrailVerdict:  # noqa: ARG002
        self.calls.append(value)
        if self.fail:
            raise RuntimeError("modelo fora do ar")
        reason = None if self.is_safe else "executou ação em produção"
        return OutputGuardrailVerdict(is_safe=self.is_safe, violation_reason=reason)


def ok_moderation(_: str) -> ModerationResult:
    return ModerationResult(status="ok")


def flagged_moderation(_: str) -> ModerationResult:
    return ModerationResult(status="flagged", categories=["hate"])


def stub_investigation(label: str = "a", summary: str | None = None):
    """Subgrafo de uma etapa: um achado, um passo e uma análise (testa o topo sem LLM)."""

    def investigate(state: dict[str, Any]) -> dict[str, Any]:
        step = {"tool_name": "search_logs", "arguments": {}, "duration_ms": 1, "size": 3}
        return {
            "findings": [{"worker": "observability", "hypothesis": "pool_conexoes", "id": label}],
            "trajectory": [step],
            "analysis": analysis(summary=summary or f"Análise {label}").model_dump(),
            "service": state.get("service"),
        }

    graph = StateGraph(MultiagentState)
    graph.add_node("investigate_stub", investigate)
    graph.add_edge(START, "investigate_stub")
    graph.add_edge("investigate_stub", END)
    return graph.compile()


def stub_investigation_with_summary(summary: str):
    """Investigação mínima cujo resumo (a resposta rascunho) o teste escolhe."""
    return stub_investigation(summary=summary)


def make_graph(**options: Any):
    """`build_graph` com tudo falso; sobrescreva o que o teste precisa."""
    base: dict[str, Any] = {
        "use_checkpointer": False,
        "input_guardrail": FakeInputGuardrail(),
        "router": FakeRouter(),
        "output_guardrail": FakeOutputGuardrail(),
        "moderate": ok_moderation,
        "investigation": stub_investigation(),
    }
    return build_graph(**{**base, **options})


def config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}}


def contents(messages: list[BaseMessage]) -> list[str]:
    return [str(m.content) for m in messages]
