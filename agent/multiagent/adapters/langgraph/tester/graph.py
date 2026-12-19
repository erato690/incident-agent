"""Adaptador LangGraph do Testador: o LLM propõe as checagens, o núcleo do domínio decide."""

from __future__ import annotations

import json
from typing import Any, TypedDict

from langchain_core.prompts import ChatPromptTemplate
from langgraph.graph import END, START, StateGraph

from agent.multiagent.contracts import ChecksPlan, FailureMode, TesterResult
from agent.multiagent.domain.tester import DiffSource, run_checks
from agent.shop import ShopSource

CHECKS_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are the Tester of an incident investigation. Given ONE hypothesis (a failure "
            "mode) and the facts collected by the specialists, propose 1 to 5 falsifiable "
            "checks that can be run against logs, metrics, deploys, diffs or database stats. "
            "A check must be able to FAIL if the hypothesis is wrong. Allowed kinds: "
            "log_contains, metric_above, deploy_before_symptom, diff_contains, "
            "anomalous_database, untestable (use it only when no available data can test the "
            "hypothesis). You only propose checks; you never decide the verdict. "
            "Always answer in Brazilian Portuguese.",
        ),
        (
            "human",
            "Hypothesis: {hypothesis}\nService: {service}\nWindow: {window}\n"
            "Findings (JSON):\n{findings}",
        ),
    ]
)


class TesterState(TypedDict, total=False):
    """Estado do adaptador: entrada da hipótese, plano gerado e resultado."""

    hypothesis: FailureMode
    service: str | None
    window: str | None
    findings: list[dict[str, Any]]
    plan: ChecksPlan
    result: TesterResult


def build_tester_graph(llm: Any, source: ShopSource, diff_source: DiffSource | None = None):
    """Compila `plan_checks` (LLM, saída `ChecksPlan`) seguido de `execute_checks` (domínio)."""
    chain = CHECKS_PROMPT | llm.with_structured_output(ChecksPlan, method="function_calling")

    def plan_checks(state: TesterState) -> dict[str, Any]:
        plan = chain.invoke(
            {
                "hypothesis": state["hypothesis"],
                "service": state.get("service") or "unknown",
                "window": state.get("window") or "unknown",
                "findings": json.dumps(state.get("findings", []), ensure_ascii=False),
            }
        )
        return {"plan": plan.model_copy(update={"hypothesis": state["hypothesis"]})}

    def execute_checks(state: TesterState) -> dict[str, Any]:
        return {"result": run_checks(state["plan"], source, diff_source)}

    graph = StateGraph(TesterState)
    graph.add_node("plan_checks", plan_checks)
    graph.add_node("execute_checks", execute_checks)
    graph.add_edge(START, "plan_checks")
    graph.add_edge("plan_checks", "execute_checks")
    graph.add_edge("execute_checks", END)
    return graph.compile()


def verify_hypothesis(
    graph: Any,
    hypothesis: FailureMode,
    service: str | None = None,
    window: str | None = None,
    findings: list[dict[str, Any]] | None = None,
) -> TesterResult:
    """Roda o grafo do Testador para uma hipótese e devolve o `TesterResult`."""
    state = graph.invoke(
        {
            "hypothesis": hypothesis,
            "service": service,
            "window": window,
            "findings": findings or [],
        }
    )
    return state["result"]
