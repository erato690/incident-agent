"""Adaptador LangGraph do Testador: o LLM propõe as checagens, o núcleo do domínio decide."""

from __future__ import annotations

from typing import Any, TypedDict

from langchain_core.prompts import ChatPromptTemplate
from langgraph.graph import END, START, StateGraph

from agent.multiagent.contracts import ChecksPlan, FailureMode, TesterRequest, TesterResult
from agent.multiagent.domain.tester import DiffSource, evidence_gate, run_pruned_checks
from agent.multiagent.domain.tester_prompt import (
    HUMAN_TEMPLATE,
    human_values,
    system_text,
)
from agent.shop import ShopSource


class TesterState(TypedDict, total=False):
    """Estado do adaptador: entrada da hipótese, plano gerado e resultado."""

    hypothesis: FailureMode
    service: str | None
    window: str | None
    findings: list[dict[str, Any]]
    plan: ChecksPlan
    result: TesterResult


def build_tester_graph(llm: Any, source: ShopSource, diff_source: DiffSource | None = None):
    """Compila `plan_checks` (LLM, saída `ChecksPlan`; sem evidência encerra antes) e
    `execute_checks` (domínio)."""
    prompt = ChatPromptTemplate.from_messages(
        [("system", system_text(diff_source is not None)), ("human", HUMAN_TEMPLATE)]
    )
    chain = prompt | llm.with_structured_output(ChecksPlan, method="function_calling")

    def plan_checks(state: TesterState) -> dict[str, Any]:
        gated = evidence_gate(state["hypothesis"], state.get("findings", []))
        if gated is not None:
            return {"result": gated}  # sem evidência, nada a planejar: o LLM não é chamado
        plan = chain.invoke(
            human_values(
                state["hypothesis"],
                state.get("service"),
                state.get("window"),
                state.get("findings", []),
                source,
            )
        )
        return {"plan": plan.model_copy(update={"hypothesis": state["hypothesis"]})}

    def execute_checks(state: TesterState) -> dict[str, Any]:
        return {"result": run_pruned_checks(state["plan"], source, diff_source)}

    graph = StateGraph(TesterState)
    graph.add_node("plan_checks", plan_checks)
    graph.add_node("execute_checks", execute_checks)
    graph.add_edge(START, "plan_checks")
    graph.add_conditional_edges(
        "plan_checks",
        lambda state: END if "result" in state else "execute_checks",
        ["execute_checks", END],
    )
    graph.add_edge("execute_checks", END)
    # O Testador é um agente separado, atrás do A2A: não herda o checkpointer do grafo que o
    # chama (o SqliteSaver do pai não tem métodos assíncronos, e o servidor usa `ainvoke`).
    return graph.compile(checkpointer=False)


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


class LangGraphTester:
    """Implementação LangGraph da interface `Tester`: `plan_checks` e `execute_checks`."""

    def __init__(self, llm: Any, source: ShopSource, diff_source: DiffSource | None = None) -> None:
        self._graph = build_tester_graph(llm, source, diff_source)

    async def verify(self, request: TesterRequest) -> TesterResult:
        """Roda o grafo (nós síncronos, em thread) e devolve o `TesterResult`."""
        state = await self._graph.ainvoke(
            {
                "hypothesis": request.hypothesis,
                "service": request.service,
                "window": request.window,
                "findings": request.findings,
            }
        )
        return state["result"]
