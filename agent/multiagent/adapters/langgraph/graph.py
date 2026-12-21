"""Estado do grafo do topo, montagem do subgrafo de investigação e do grafo do topo."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, TypedDict

from langchain_core.messages import BaseMessage, RemoveMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import REMOVE_ALL_MESSAGES, add_messages

from agent.memory import LongTermMemory
from agent.moderation import moderate as default_moderate
from agent.multiagent.adapters.langgraph.consensus import build_evaluate_node, make_debate_node
from agent.multiagent.adapters.langgraph.consensus import evaluate as evaluate_consensus
from agent.multiagent.adapters.langgraph.entry import (
    build_input_guardrail,
    build_input_guardrail_node,
    build_moderate_node,
    build_output_guardrail,
    build_output_guardrail_node,
    build_router,
    build_router_node,
    check_empty_node,
    fixed_response_node,
    mask_node,
    respond_node,
    route_after_gate,
    route_after_router,
    screen_injection_node,
)
from agent.multiagent.adapters.langgraph.history import build_manage_history_node
from agent.multiagent.adapters.langgraph.investigation import (
    build_complete_votes_node,
    build_dispatch_node,
    build_enrich_node,
    build_escalation_pause,
    build_execute_node,
    build_query_memory_node,
    route_after_collection,
    route_after_dispatch,
    route_after_escalation,
    route_after_evaluate,
    route_after_execute,
    route_after_tester,
    route_after_votes,
)
from agent.multiagent.adapters.langgraph.investigation import (
    escalation_pause as default_escalation_pause,
)
from agent.multiagent.adapters.langgraph.pause import PauseScreen, build_pause_text_screen
from agent.multiagent.adapters.langgraph.specialists import build_specialists_agent_tools
from agent.multiagent.adapters.langgraph.synthesis import (
    build_review_node,
    build_synthesize_node,
    route_after_review,
)
from agent.multiagent.adapters.langgraph.tester.client import build_tester_a2a
from agent.multiagent.adapters.langgraph.wiki import (
    build_action_tool_for,
    build_wiki_tool,
    documents_index,
)
from agent.multiagent.adapters.langgraph.writing import (
    build_record_draft_node,
    build_record_pause,
    build_recorder_node,
    build_writer_node,
    fidelity_auditor_node,
    route_after_record_pause,
)
from agent.multiagent.infra.topology import build_topology_graph
from agent.prompts import build_memory_resolution
from agent.settings import Settings, get_settings
from agent.shop import ShopSource
from agent.sql import SqlDatabase

if TYPE_CHECKING:
    from agent.multiagent.adapters.langgraph.production import ProductionBackends

RESET = "__reset__"


def accumulate(old: list[Any] | None, new: list[Any] | None) -> list[Any]:
    """Reducer das listas por investigação: acrescenta, ou recomeça quando `new` abre com `RESET`.

    Com checkpointer o estado atravessa os turnos da mesma `thread_id`; sem a zeragem, os achados
    de uma investigação se somariam aos da seguinte. O nó `begin_investigation` devolve `[RESET]`.
    """
    new = list(new or [])
    if new and new[0] == RESET:
        return new[1:]
    return [*(old or []), *new]


def append_unique(old: list[str] | None, new: list[str] | None) -> list[str]:
    """Reducer de `observations`: só acrescenta o que ainda não está na lista, sem nunca cortar.

    O subgrafo de investigação devolve o estado inteiro ao pai; com `operator.add` as
    observações do pai voltariam duplicadas a cada investigação.
    """
    merged = list(old or [])
    merged.extend(item for item in (new or []) if item not in merged)
    return merged


class MultiagentState(TypedDict, total=False):
    """Estado compartilhado do StateGraph do topo (serializável para checkpointer e HITL)."""

    # Memória de curto prazo (checkpointer) + janela gerenciada por trimming/filtering
    messages: Annotated[list[BaseMessage], add_messages]
    filtered_messages: list[BaseMessage]
    # Decisão D2: observações essenciais ficam fora do corte de trimming
    observations: Annotated[list[str], append_unique]

    # Entrada e barreiras / roteamento
    original_message: str
    masked_message: str
    input_verdict: dict[str, Any] | None
    output_verdict: dict[str, Any] | None
    draft_answer: str
    moderation: dict[str, Any] | None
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
    envelopes: Annotated[list[dict[str, Any]], accumulate]
    findings: Annotated[list[dict[str, Any]], accumulate]
    trajectory: Annotated[list[dict[str, Any]], accumulate]
    round_number: int
    max_rounds: int
    max_tester_rejections: int
    max_hints: int
    max_syntheses: int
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
    pause_note: str | None

    # Síntese e revisão
    analysis: dict[str, Any] | None
    audit_review: dict[str, Any] | None
    synthesis_attempts: int

    # Escrita protegida (HITL + Auditor PASS/FAIL) e saída final
    human_owner: str
    record_proposal: dict[str, Any] | None
    human_approval: dict[str, Any] | None
    writing_auditor_verdict: dict[str, Any] | None
    final_answer: str
    investigation_started_at: str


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
    escalation_pause: Node = default_escalation_pause,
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
    graph.add_conditional_edges("escalation_pause", route_after_escalation)
    graph.add_edge("synthesize", "review")
    graph.add_conditional_edges(
        "review", route_after_review, {"synthesize": "synthesize", "end": END}
    )
    return graph.compile(checkpointer=checkpointer)


# --- grafo do topo -------------------------------------------------------------------------


PER_INVESTIGATION_RESET: dict[str, Any] = {
    "analysis": None,
    "consensus": None,
    "debate_votes": [],
    "tester_verdict": None,
    "tester_rejections": 0,
    "rejected_hypotheses": [],
    "human_hint": None,
    "human_option": None,
    "used_hint": False,
    "pause_note": None,
    "audit_review": None,
    "synthesis_attempts": 0,
}


def begin_investigation(state: dict[str, Any]) -> dict[str, Any]:
    """Zera o que é de uma investigação só (achados, envelopes, trajetória, mensagens do
    Supervisor), para a próxima da mesma `thread_id` não herdar a anterior."""
    return {
        "findings": [RESET],
        "envelopes": [RESET],
        "trajectory": [RESET],
        "supervisor_messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES)],
        "investigation_started_at": datetime.now().isoformat(),
        **PER_INVESTIGATION_RESET,
    }


def build_default_investigation(
    llm: Any,
    scenario: str | None = None,
    memory: LongTermMemory | None = None,
    *,
    settings: Settings | None = None,
    pause_screen: PauseScreen | None = None,
    wiki_tool: BaseTool | None = None,
    action_tool: BaseTool | None = None,
    source: ShopSource | None = None,
):
    """Subgrafo de investigação sobre o cenário gravado, com o `llm` em todos os papéis.

    Cenário, limites de parada, consenso e passos dos especialistas vêm de `settings`
    (None = `get_settings()`); `scenario` sobrescreve o cenário da configuração. A pista na
    pausa de escalada passa por `pause_screen` (None = só o padrão fixo de injeção). O
    enriquecimento consulta a documentação por `wiki_tool` (None = sem consulta); o Sintetizador
    monta as `suggested_actions` por `action_tool` (None = sem ações sugeridas). `source` troca a
    fonte gravada (None = `ShopSource.recorded(cenário)`) para os especialistas e o Testador em
    memória (com `tester.url`, o servidor do Testador usa a fonte dele).
    """
    cfg = settings or get_settings()
    inv = cfg.investigation
    source = source or ShopSource.recorded(scenario or inv.scenario)
    # Dados consulta o histórico de incidentes por SQL; o `query_sql` já tira as linhas do gabarito
    tools = build_specialists_agent_tools(
        llm, source, settings=cfg, sql_database=SqlDatabase(cfg.paths.database)
    )
    topology = build_topology_graph(
        cfg.paths.database, cfg.paths.scenarios_dir, cfg.paths.documents_dir
    )
    enrich = build_enrich_node(
        topology,
        wiki_tool,
        neighborhood_steps=inv.neighborhood_steps,
        max_rounds=inv.max_rounds,
        max_tester_rejections=inv.max_tester_rejections,
        max_hints=inv.max_hints,
        max_syntheses=inv.max_syntheses,
    )
    return build_investigation_graph(
        enrich=enrich,
        evaluate=build_evaluate_node(
            tolerance=cfg.consensus.tolerance, max_debate_rounds=cfg.consensus.max_debate_rounds
        ),
        dispatch=build_dispatch_node(llm, tools),
        execute=build_execute_node(tools),
        query_memory=build_query_memory_node(memory),
        complete_votes=build_complete_votes_node(tools),
        debate=make_debate_node(llm),
        tester=build_tester_a2a(llm, source, settings=cfg),
        synthesize=build_synthesize_node(llm, action_tool),
        review=build_review_node(llm),
        escalation_pause=build_escalation_pause(pause_screen),
    )


def _lazy(factory: Callable[[], Any]) -> Callable[[], Any]:
    """Chama `factory` na primeira vez e guarda o resultado: o modelo do Registrador e o
    resolvedor só são montados quando há o que gravar."""
    cache: list[Any] = []

    def get() -> Any:
        if not cache:
            cache.append(factory())
        return cache[0]

    return get


def _choose_llm() -> Any:
    from agent.config import choose_llm

    return choose_llm()


def _sqlite_saver(path: Path | str) -> SqliteSaver:
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(file, check_same_thread=False))


def _checkpointer(
    use_checkpointer: bool,
    path: Path | str,
    production: ProductionBackends | None = None,
) -> Any:
    if not use_checkpointer:
        return None
    if production is not None:
        return production.checkpointer
    return _sqlite_saver(path)


def _add_entry_nodes(graph: StateGraph, parts: dict[str, Any]) -> None:
    graph.add_node("mask", mask_node)
    graph.add_node("check_empty", check_empty_node)
    graph.add_node("screen_injection", screen_injection_node)
    graph.add_node("moderate", build_moderate_node(parts["moderate"]))
    graph.add_node("manage_history", build_manage_history_node(max_tokens=parts["max_tokens"]))
    graph.add_node("input_guardrail", build_input_guardrail_node(parts["input_guardrail"]))
    graph.add_node("router", build_router_node(parts["router"]))
    graph.add_node("fixed_response", fixed_response_node)


def _add_paths(graph: StateGraph, parts: dict[str, Any]) -> None:
    graph.add_node("begin_investigation", begin_investigation)
    graph.add_node("investigate", parts["investigation"])
    graph.add_node("respond", respond_node)
    graph.add_node("output_guardrail", build_output_guardrail_node(parts["output_guardrail"]))
    graph.add_node(
        "record_draft",
        build_record_draft_node(
            parts["memory"], parts["recorder_llm"], history_turns=parts["history_turns"]
        ),
    )
    graph.add_node("record_pause", build_record_pause(parts["pause_screen"]))
    graph.add_node("fidelity_auditor", fidelity_auditor_node)
    graph.add_node(
        "recorder",
        build_recorder_node(
            parts["memory"], parts["resolver"], fact_validity_days=parts["fact_validity_days"]
        ),
    )
    graph.add_node("writer", build_writer_node(parts["memory"], parts["postmortem_folder"]))


def _add_edges(graph: StateGraph) -> None:
    gate = {"fixed_response": "fixed_response"}
    graph.add_edge(START, "mask")
    graph.add_edge("mask", "check_empty")
    graph.add_conditional_edges(
        "check_empty", route_after_gate, {**gate, "continue": "screen_injection"}
    )
    graph.add_conditional_edges(
        "screen_injection", route_after_gate, {**gate, "continue": "moderate"}
    )
    graph.add_conditional_edges(
        "moderate", route_after_gate, {**gate, "continue": "manage_history"}
    )
    graph.add_edge("manage_history", "input_guardrail")
    graph.add_conditional_edges("input_guardrail", route_after_gate, {**gate, "continue": "router"})
    graph.add_conditional_edges("router", route_after_router)
    graph.add_edge("begin_investigation", "investigate")
    graph.add_edge("investigate", "respond")
    graph.add_edge("respond", "output_guardrail")
    for last in ("output_guardrail", "writer", "fixed_response"):
        graph.add_edge(last, END)


def _add_record_edges(graph: StateGraph) -> None:
    """record_draft -> record_pause -> fidelity_auditor -> recorder; `record_pause` volta a si
    mesmo enquanto houver aviso de recusa; cada recusa ou resposta fixa gravada encerra o turno."""
    steps = {
        "record_draft": "record_pause",
        "record_pause": "fidelity_auditor",
        "fidelity_auditor": "recorder",
    }
    graph.add_edge("recorder", END)
    for node, following in steps.items():
        if node == "record_pause":
            targets = {"record_pause": node, "fixed_response": END, "continue": following}
            graph.add_conditional_edges(node, route_after_record_pause, targets)
            continue
        graph.add_conditional_edges(
            node, route_after_gate, {"fixed_response": END, "continue": following}
        )


def build_graph(
    use_checkpointer: bool = True,
    mode: Literal["dummy", "production"] | None = None,
    llm: Any = None,
    *,
    input_guardrail: Any = None,
    router: Any = None,
    output_guardrail: Any = None,
    moderate: Callable[[str], Any] = default_moderate,
    investigation: Any = None,
    memory: LongTermMemory | None = None,
    recorder_llm: Any = None,
    resolver: Any = None,
    scenario: str | None = None,
    postmortem_folder: Path | str | None = None,
    checkpoint_path: Path | str | None = None,
    history_max_tokens: int | None = None,
    settings: Settings | None = None,
):
    """Grafo do topo: barreiras, Agent Router e os caminhos de investigação, registro e
    post-mortem. `use_checkpointer=True` liga o `SqliteSaver` (modo dummy); as dependências
    (guardrails de entrada e saída, Router, moderação, investigação, memória) entram por argumento,
    e o `llm` monta as que faltarem. Os valores que não vêm por argumento (cenário, pastas,
    teto do histórico, limites da investigação) vêm de `settings` (None = `get_settings()`).
    `mode` None usa o `mode` de `config.yml` (ou da variável MODE). Em production, a `memory`
    recebida vale no lugar da memória do Supabase; o checkpointer do Postgres vale sempre."""
    cfg = settings or get_settings()
    production = _production_backends(mode or cfg.mode, use_checkpointer)
    if production is not None and memory is None:
        memory = LongTermMemory(production.embeddings, store=production.memory_store)
    guardrail_parts = (input_guardrail, router, output_guardrail, investigation)
    if llm is None and any(part is None for part in guardrail_parts):
        from agent.config import choose_llm

        llm = choose_llm()
    model = _lazy(lambda: recorder_llm or llm or _choose_llm())
    guardrail = input_guardrail or build_input_guardrail(llm)
    pause_screen = build_pause_text_screen(guardrail, moderate)
    parts = {
        "moderate": moderate,
        "pause_screen": pause_screen,
        "input_guardrail": guardrail,
        "router": router or build_router(llm),
        "output_guardrail": output_guardrail or build_output_guardrail(llm),
        "investigation": investigation
        or build_default_investigation(
            llm,
            scenario,
            memory,
            settings=cfg,
            pause_screen=pause_screen,
            **_document_tools(llm, memory, production),
        ),
        "memory": memory,
        "recorder_llm": model,
        "resolver": _lazy(lambda: resolver or build_memory_resolution(model())),
        "postmortem_folder": postmortem_folder or cfg.paths.postmortem_dir,
        "max_tokens": history_max_tokens or cfg.history.max_tokens,
        "history_turns": cfg.history.record_turns,
        "fact_validity_days": cfg.memory.fact_validity_days,
    }
    graph = StateGraph(MultiagentState)
    _add_entry_nodes(graph, parts)
    _add_paths(graph, parts)
    _add_edges(graph)
    _add_record_edges(graph)
    saver = _checkpointer(
        use_checkpointer, checkpoint_path or cfg.paths.checkpoint_file, production
    )
    return graph.compile(checkpointer=saver)


def _document_tools(
    llm: Any, memory: LongTermMemory | None, production: ProductionBackends | None
) -> dict[str, BaseTool | None]:
    """Ferramentas sobre o índice de documentos, carregado uma vez: `query_wiki` no
    enriquecimento e `suggest_action` (runbooks) no Sintetizador, como no desenho aprovado."""
    index = documents_index(production)
    return {
        "wiki_tool": build_wiki_tool(memory, production, index),
        "action_tool": build_action_tool_for(llm, index),
    }


def _production_backends(mode: str, use_checkpointer: bool) -> ProductionBackends | None:
    """Modo production: Supabase para a memória e `PostgresSaver` no checkpoint (falha clara
    sem SUPABASE_URL); no dummy, nada, e valem a memória em RAM e o `SqliteSaver`."""
    if mode != "production":
        return None
    from agent.multiagent.adapters.langgraph import production  # fora do caminho dummy

    return production.build_production(use_checkpointer=use_checkpointer)
