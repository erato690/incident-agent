"""Estado do grafo do topo; build_graph vem depois."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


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
    tester_verdict: dict[str, Any] | None
    tester_rejections: int
    human_hint: str | None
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
