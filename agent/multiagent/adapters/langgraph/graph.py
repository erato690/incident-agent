"""Estado do grafo do topo e montagem do subgrafo de investigação."""

from __future__ import annotations

import operator
from collections.abc import Callable
from typing import Annotated, Any, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from agent.multiagent.adapters.langgraph.consensus import evaluate as evaluate_consensus
from agent.multiagent.adapters.langgraph.investigation import (
    escalation_passthrough,
    route_after_collection,
    route_after_dispatch,
    route_after_evaluate,
    route_after_execute,
    route_after_tester,
    route_after_votes,
)
from agent.multiagent.adapters.langgraph.synthesis import route_after_review


class MultiagentState(TypedDict, total=False):
    """Estado compartilhado do StateGraph do topo (serializável para checkpointer e HITL)."""

    # Memória de curto prazo (checkpointer) + janela gerenciada por trimming/filtering
    messages: Annotated[list[BaseMessage], add_messages]
    filtered_messages: list[BaseMessage]
    # Decisão D2: observações essenciais ficam fora do corte de trimming
    observations: Annotated[list[str], operator.add]

    # Entrada e barreiras / roteamento
    original_message: str
    masked_message: str
    nlu: dict[str, Any] | None
    route: str
    service: str | None
    window: str | None
    fixed_response: dict[str, Any] | None

    # Contexto (Enriquecimento + Memória após 1º achado da Observabilidade)
    topology_context: str
    wiki_context: str
    memory_context: str
    memory_queried: bool

    # Coordenação da investigação (Supervisor + Especialistas + Consenso + Testador)
    supervisor_messages: Annotated[list[BaseMessage], add_messages]
    envelopes: Annotated[list[dict[str, Any]], operator.add]
    findings: Annotated[list[dict[str, Any]], operator.add]
    trajectory: Annotated[list[dict[str, Any]], operator.add]
    round_number: int
    max_rounds: int
    executed_specialists: list[str]
    new_fact: bool
    current_hypotheses: list[str]

    consensus: dict[str, Any] | None
    debate_votes: list[dict[str, Any]]
    tester_verdict: dict[str, Any] | None
    tester_rejections: int
    rejected_hypotheses: list[str]
    human_hint: str | None
    human_option: str | None
    used_hint: bool
    inconclusive: bool

    # Síntese e revisão
    analysis: dict[str, Any] | None
    audit_review: dict[str, Any] | None
    synthesis_attempts: int
    unreviewed: bool

    # Escrita protegida (HITL + Auditor PASS/FAIL) e saída final
    human_owner: str
    human_approval: dict[str, Any] | None
    writing_auditor_verdict: dict[str, Any] | None
    final_answer: str


Node = Callable[[dict[str, Any]], dict[str, Any]]


def build_investigation_graph(
    *,
    enrich: Node,
    dispatch: Node,
    execute: Node,
    query_memory: Node,
    complete_votes: Node,
    debate: Node,
    tester: Node,
    synthesize: Node,
    review: Node,
    evaluate: Node = evaluate_consensus,
    escalation_pause: Node = escalation_passthrough,
    checkpointer: Any = None,
):
    """Monta o subgrafo de investigação; cada nó entra pronto, as arestas só leem o estado."""
    graph = StateGraph(MultiagentState)
    nodes = {
        "enrich": enrich,
        "dispatch": dispatch,
        "execute": execute,
        "query_memory": query_memory,
        "complete_votes": complete_votes,
        "evaluate": evaluate,
        "debate": debate,
        "tester_a2a": tester,
        "escalation_pause": escalation_pause,
        "synthesize": synthesize,
        "review": review,
    }
    for name, node in nodes.items():
        graph.add_node(name, node)
    graph.add_edge(START, "enrich")
    graph.add_edge("enrich", "dispatch")
    graph.add_conditional_edges("dispatch", route_after_dispatch)
    graph.add_conditional_edges("execute", route_after_execute)
    graph.add_conditional_edges("query_memory", route_after_collection)
    graph.add_conditional_edges("complete_votes", route_after_votes)
    graph.add_conditional_edges("evaluate", route_after_evaluate)
    graph.add_edge("debate", "evaluate")
    graph.add_conditional_edges("tester_a2a", route_after_tester)
    graph.add_edge("escalation_pause", "synthesize")
    graph.add_edge("synthesize", "review")
    graph.add_conditional_edges(
        "review", route_after_review, {"synthesize": "synthesize", "end": END}
    )
    return graph.compile(checkpointer=checkpointer)
