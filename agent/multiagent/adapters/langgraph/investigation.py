"""Nós e arestas do subgrafo de investigação (Supervisor, executor e coleta de votos).

Os nós são fábricas que recebem modelos, fontes e `AgentTool`s, para os testes injetarem
falsos. As arestas só leem o estado e chamam `domain/stopping.py` (princípio XI).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Literal

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.types import interrupt

from agent.masking import mask
from agent.memory import LongTermMemory
from agent.multiagent.adapters.langgraph.agent_tool import AgentTool
from agent.multiagent.adapters.langgraph.pause import (
    PauseScreen,
    parse_resume,
    pause_history,
    screen_note,
    usable_text,
)
from agent.multiagent.contracts import (
    SPECIALISTS,
    Finding,
    HumanPause,
    HumanResponse,
    PauseReason,
    SpecialistName,
    options_for_reason,
)
from agent.multiagent.domain.consensus import has_votes
from agent.multiagent.domain.stopping import (
    MAX_HINTS,
    MAX_ROUNDS,
    MAX_TESTER_REJECTIONS,
    can_accept_hint,
    continue_collection,
    missing_votes,
    next_after_tester,
)
from agent.multiagent.infra.topology import TopologyGraph
from agent.settings import get_settings

State = dict[str, Any]
Node = Callable[[State], State]

SYSTEM_DISPATCH = """Persona:
You are the supervisor of an incident investigation team with three specialists:
observability (logs and metrics), data (database statistics and SQL history) and code
(deploys and diffs).

Task:
You only dispatch work. You call one specialist tool with a precise goal, read its result and
decide who comes next. You never diagnose, never write the analysis and never invent facts.

Rules:
- Call at most one specialist per turn and read its result before the next call.
- Start with observability unless the engineer's message clearly points elsewhere.
- Shape each goal with the current hypotheses, the tester gap and the engineer hint, when given.
- Do not call a specialist again without a new question for it.
- When the collected facts are enough for the specialists to vote, answer without calling a tool.

Always answer in Brazilian Portuguese."""

HUMAN_DISPATCH = """Message: {message}
Service: {service}
Window: {window}
Specialists already called: {executed}
Current hypotheses: {hypotheses}
Round: {round_number} of {max_rounds}
Topology:
{topology}
Wiki:
{wiki}
History (not a current observation):
{memory}
Findings so far (JSON): {findings}"""

SKIPPED_CALL = "Chamada ignorada: apenas uma especialista por vez; peça de novo no próximo turno."
DEFAULT_GOAL = "Investigue o incidente no seu domínio e informe o modo de falha mais provável."
_FINDING_KEYS = ("worker", "status", "hypothesis", "confidence", "new_fact", "summary")


def _message(state: State) -> str:
    return state.get("masked_message") or state.get("original_message") or ""


def _hypotheses(findings: list[dict[str, Any]]) -> list[str]:
    """Modos de falha citados pelos achados, sem repetir, na ordem em que apareceram."""
    names = [f["hypothesis"] for f in findings if f.get("hypothesis")]
    return list(dict.fromkeys(names))


def _guidance(state: State) -> list[str]:
    """Hipóteses atuais mais a lacuna do Testador e a pista humana, para a `Task`."""
    lines = list(state.get("current_hypotheses") or [])
    gap = (state.get("tester_verdict") or {}).get("gap")
    lines += [
        f"Hipótese reprovada pelo Testador: {h}" for h in state.get("rejected_hypotheses", [])
    ]
    if gap:
        lines.append(f"Lacuna do Testador: {gap}")
    if state.get("human_hint"):
        lines.append(f"Pista do engenheiro: {state['human_hint']}")
    return lines


def _consult_wiki(wiki_tool: BaseTool | None, subject: str, question: str) -> str:
    """Documentação do assunto; sem ferramenta ou com falha, vazio (o enriquecimento segue)."""
    if wiki_tool is None:
        return ""
    try:
        return str(wiki_tool.invoke({"subject": subject, "question": question}))
    except Exception:  # noqa: BLE001 - a wiki é contexto extra, não pode derrubar a investigação
        return ""


# --- enrich (T019) -------------------------------------------------------------------------


def build_enrich_node(
    topology: TopologyGraph,
    wiki_tool: BaseTool | None = None,
    *,
    neighborhood_steps: int | None = None,
    max_rounds: int | None = None,
    max_tester_rejections: int | None = None,
    max_hints: int | None = None,
    max_syntheses: int | None = None,
) -> Node:
    """Nó `enrich` (sem LLM): vizinhança, wiki do assunto e contadores zerados.

    Os limites de parada entram no estado (`max_rounds`, `max_tester_rejections`, `max_hints`,
    `max_syntheses`) e as arestas os leem de lá. Sem argumento, valem os de
    `Settings.investigation`, lidos uma vez na montagem do nó.
    """
    cfg = get_settings().investigation
    steps = neighborhood_steps or cfg.neighborhood_steps
    limits = {
        "max_rounds": max_rounds or cfg.max_rounds,
        "max_tester_rejections": max_tester_rejections or cfg.max_tester_rejections,
        "max_hints": cfg.max_hints if max_hints is None else max_hints,
        "max_syntheses": max_syntheses or cfg.max_syntheses,
    }

    def enrich(state: State) -> State:
        service = state.get("service")
        wiki = _consult_wiki(wiki_tool, service, _message(state)) if service else ""
        return {
            "topology_context": topology.summarize_neighborhood(service, steps),
            "wiki_context": wiki,
            "memory_context": "",
            "memory_queried": False,
            "round_number": 0,
            **limits,
            "executed_specialists": [],
            "new_fact": False,
            "current_hypotheses": [],
            "consensus": None,
            "debate_votes": [],
            "tester_verdict": None,
            "tester_rejections": 0,
            "rejected_hypotheses": [],
            "synthesis_attempts": 0,
            "audit_review": None,
        }

    return enrich


# --- query_memory (T020) -------------------------------------------------------------------


def _main_log_line(findings: list[dict[str, Any]]) -> str | None:
    lines = [
        f["main_log_line"]
        for f in findings
        if f.get("worker") == "observability" and f.get("main_log_line")
    ]
    return lines[0] if lines else None


def _describe_episodes(found: list[Any]) -> str:
    lines = [
        f"- {item.episode.incident_id} ({item.episode.service}): {item.episode.summary}. "
        f"Causa confirmada: {item.episode.cause}"
        for item in found
    ]
    return "Incidentes parecidos já resolvidos (histórico):\n" + "\n".join(lines) if lines else ""


def build_query_memory_node(memory: LongTermMemory | None) -> Node:
    """Nó `query_memory` (sem LLM): episódios parecidos com a linha de erro principal."""

    def query_memory(state: State) -> State:
        line = _main_log_line(state.get("findings", []))
        service = state.get("service")
        context = ""
        if memory is not None and line and service:
            context = _describe_episodes(memory.query_episodes(service, line))
        return {"memory_context": context, "memory_queried": True}

    return query_memory


# --- dispatch (T021) -----------------------------------------------------------------------


def _dispatch_context(state: State) -> str:
    return HUMAN_DISPATCH.format(
        message=_message(state),
        service=state.get("service") or "unknown",
        window=state.get("window") or "unknown",
        executed=", ".join(state.get("executed_specialists") or []) or "none",
        hypotheses="; ".join(_guidance(state)) or "none",
        round_number=state.get("round_number", 0),
        max_rounds=state.get("max_rounds", MAX_ROUNDS),
        topology=state.get("topology_context") or "none",
        wiki=state.get("wiki_context") or "none",
        memory=state.get("memory_context") or "none",
        findings=json.dumps(
            [_brief(f) for f in state.get("findings", [])], ensure_ascii=False, default=str
        ),
    )


def build_dispatch_node(llm: Any, agent_tools: dict[SpecialistName, AgentTool]) -> Node:
    """Nó `dispatch`: LLM com os três `AgentTool` e uma chamada de ferramenta por vez."""
    tools = [agent_tools[name].as_tool() for name in SPECIALISTS]
    model = llm.bind_tools(tools, parallel_tool_calls=False)

    def dispatch(state: State) -> State:
        # O contexto vai por último: a lista nunca termina em AIMessage (sem prefill).
        messages: list[BaseMessage] = [
            SystemMessage(content=SYSTEM_DISPATCH),
            *state.get("supervisor_messages", []),
            HumanMessage(content=_dispatch_context(state)),
        ]
        return {"supervisor_messages": [model.invoke(messages)]}

    return dispatch


# --- execute e complete_votes (T022, T023, T076) -------------------------------------------


def _task_for(tool: AgentTool, args: dict[str, Any], state: State) -> Any:
    """`Task` com os argumentos da chamada e o contexto do estado (service, window incluídos)."""
    merged = {
        "service": state.get("service"),
        "window": state.get("window"),
        **{key: value for key, value in args.items() if value is not None},
    }
    return tool.build_task(
        merged,
        current_hypotheses=_guidance(state),
        topology_context=state.get("topology_context"),
        wiki_context=state.get("wiki_context"),
        memory_context=state.get("memory_context"),
    )


def _run(
    tool: AgentTool, args: dict[str, Any], state: State
) -> tuple[list[dict[str, Any]], Finding]:
    """Roda o especialista; devolve os envelopes de ida e de volta (mesmo `task_id`) e o achado."""
    request, reply, finding = tool.invoke_isolated(_task_for(tool, args, state))
    return [request.model_dump(mode="json"), reply.model_dump(mode="json")], finding


def _brief(finding: dict[str, Any]) -> dict[str, Any]:
    """Resumo de um achado (sem fatos nem trajetória) para o Supervisor."""
    return {key: finding[key] for key in (*_FINDING_KEYS, "error") if finding.get(key) is not None}


def _collect(
    runs: list[tuple[list[dict[str, Any]], Finding]], state: State, executed_new: list[str]
) -> State:
    """Atualização comum de `execute` e `complete_votes` a partir dos especialistas rodados."""
    findings = [finding.model_dump(mode="json") for _, finding in runs]
    executed = [*(state.get("executed_specialists") or []), *executed_new]
    return {
        "envelopes": [envelope for envelopes, _ in runs for envelope in envelopes],
        "findings": findings,
        "trajectory": [step for _, f in runs for step in _dump_steps(f)],
        "new_fact": any(f.new_fact for _, f in runs),
        "executed_specialists": list(dict.fromkeys(executed)),
        "current_hypotheses": _hypotheses([*state.get("findings", []), *findings]),
    }


def _dump_steps(finding: Finding) -> list[dict[str, Any]]:
    return [step.model_dump(mode="json") for step in finding.trajectory]


def _last_ai(messages: list[BaseMessage]) -> AIMessage | None:
    for message in reversed(messages):
        if isinstance(message, AIMessage):
            return message
    return None


def _answer_call(
    call: dict[str, Any], tools: dict[str, AgentTool], state: State
) -> tuple[ToolMessage, tuple[dict[str, Any], Finding] | None]:
    """Executa uma `tool_call`; sempre devolve a `ToolMessage` que a responde."""
    tool = tools.get(call["name"])
    if tool is None:
        return _tool_reply(call, f"Ferramenta desconhecida: {call['name']}"), None
    try:
        run = _run(tool, call.get("args") or {}, state)
    except ValueError as error:  # argumentos inválidos do Supervisor
        return _tool_reply(call, f"Argumentos inválidos: {error}"), None
    brief = json.dumps(_brief(run[1].model_dump(mode="json")), ensure_ascii=False)
    return _tool_reply(call, brief), run


def _tool_reply(call: dict[str, Any], content: str) -> ToolMessage:
    return ToolMessage(content=content, tool_call_id=call["id"], name=call["name"])


def build_execute_node(agent_tools: dict[SpecialistName, AgentTool]) -> Node:
    """Nó `execute`: roda cada `tool_call` do Supervisor isolada e responde com `ToolMessage`."""
    by_name = {tool.tool_name: tool for tool in agent_tools.values()}

    def execute(state: State) -> State:
        last = _last_ai(state.get("supervisor_messages", []))
        calls = list(last.tool_calls) if last else []
        answers = [_answer_call(calls[0], by_name, state)] if calls else []
        answers += [(_tool_reply(call, SKIPPED_CALL), None) for call in calls[1:]]
        runs = [run for _, run in answers if run is not None]
        new = [by_name[c["name"]].worker for c, (_, r) in zip(calls, answers, strict=True) if r]
        update = _collect(runs, state, new)
        update["supervisor_messages"] = [message for message, _ in answers]
        update["round_number"] = state.get("round_number", 0) + min(len(calls), 1)
        return update

    return execute


def build_complete_votes_node(agent_tools: dict[SpecialistName, AgentTool]) -> Node:
    """Nó `complete_votes`: roda os especialistas que ainda não votaram."""

    def complete_votes(state: State) -> State:
        pending = missing_votes(state.get("executed_specialists") or [])
        runs = [_run(agent_tools[name], {"goal": DEFAULT_GOAL}, state) for name in pending]
        return _collect(runs, state, list(pending))

    return complete_votes


# --- escalation_pause (T042) ---------------------------------------------------------------

INVALID_ANSWER_NOTE = "resposta não aceita; use uma das opções listadas"
HINT_REFUSED_NOTE = "a pista só é aceita uma vez por investigação"


def _escalation_reason(state: State) -> PauseReason:
    verdict = (state.get("tester_verdict") or {}).get("verdict")
    if verdict == "unverifiable":
        return "unverifiable"
    reached = state.get("round_number", 0) >= state.get("max_rounds", MAX_ROUNDS)
    return "round_limit" if reached else "tester_rejected"


def _gaps(state: State) -> list[str]:
    verdict = state.get("tester_verdict") or {}
    gaps = [verdict["gap"]] if verdict.get("gap") else []
    untestable = [
        c["description_text"] for c in verdict.get("checks", []) if c["status"] != "passed"
    ]
    return [*gaps, *untestable]


def _scoreboard(state: State) -> dict[str, Any] | None:
    board = (state.get("consensus") or {}).get("scoreboard")
    if not board or not board.get("rounds"):
        return None
    last = board["rounds"][-1]
    return {
        "winner": board.get("winner"),
        "tied": board.get("tied", []),
        "margin": board.get("margin"),
        "normalized": last.get("normalized", {}),
    }


def _escalation_proposal(state: State, note: str | None) -> dict[str, Any]:
    proposal: dict[str, Any] = {
        "hypotheses": list(state.get("current_hypotheses") or []),
        "rejected_hypotheses": list(state.get("rejected_hypotheses") or []),
        "scoreboard": _scoreboard(state),
        "gaps": _gaps(state),
        "max_rounds": state.get("max_rounds", MAX_ROUNDS),
    }
    if note:
        proposal["note"] = note
    return proposal


def _accepts(
    response: HumanResponse | None,
    pause: HumanPause,
    used_hint: bool,
    max_hints: int,
    screen: PauseScreen | None = None,
    history: list[Any] | None = None,
) -> str | None:
    """Motivo da recusa (ou `None` se vale): opção fora da pausa, pista repetida, texto suspeito
    ou texto barrado pela triagem."""
    if response is None or response.option not in pause.options:
        return HINT_REFUSED_NOTE if response and response.option == "hint" else INVALID_ANSWER_NOTE
    if response.option == "hint" and not can_accept_hint(used_hint, max_hints=max_hints):
        return HINT_REFUSED_NOTE
    if not usable_text(response):
        return INVALID_ANSWER_NOTE
    return screen_note(response, screen, history or [])


def _decision(response: HumanResponse) -> State:
    if response.option == "hint":
        return {"human_option": "hint", "human_hint": mask(response.text or ""), "used_hint": True}
    return {"human_option": response.option, "inconclusive": response.option == "close"}


def build_escalation_pause(screen: PauseScreen | None = None) -> Node:
    """Nó `escalation_pause`: o engenheiro vê hipóteses, placar e lacunas e responde `hint`,
    `close` ou (só `unverifiable`) `confirm`. Resposta inválida, segunda pista, texto barrado
    pela triagem (`screen`) ou triagem fora do ar gravam o aviso em `pause_note` e a aresta
    condicional volta ao nó, que pergunta de novo (uma pausa por execução: cada resposta passa
    pela triagem uma só vez); a pista só entra uma vez (`used_hint`)."""

    def escalation_pause(state: State) -> State:
        reason, used_hint = _escalation_reason(state), bool(state.get("used_hint"))
        max_hints = state.get("max_hints", MAX_HINTS)
        options = [
            o
            for o in options_for_reason(reason)
            if o != "hint" or can_accept_hint(used_hint, max_hints=max_hints)
        ]
        proposal = _escalation_proposal(state, state.get("pause_note"))
        pause = HumanPause(reason=reason, proposal=proposal, options=options)
        response = parse_resume(interrupt(pause.model_dump()))
        history = pause_history(state)
        note = _accepts(response, pause, used_hint, max_hints, screen, history)
        if note is None and response is not None:
            return {**_decision(response), "pause_note": None}
        return {"pause_note": note}

    return escalation_pause


escalation_pause = build_escalation_pause()


def route_after_escalation(
    state: State,
) -> Literal["escalation_pause", "dispatch", "synthesize"]:
    """Aviso pendente repete a pausa; a pista volta ao Supervisor; `close` e `confirm` seguem
    para a síntese."""
    if state.get("pause_note"):
        return "escalation_pause"
    return "dispatch" if state.get("human_option") == "hint" else "synthesize"


# --- arestas (T023) ------------------------------------------------------------------------


def route_after_dispatch(state: State) -> Literal["execute", "complete_votes"]:
    """Chamada de ferramenta vai ao executor; sem chamada, fecha a coleta.

    Sem chamada o `complete_votes` roda os especialistas que faltam: é o código, não o LLM,
    que garante os três votos antes do consenso.
    """
    last = _last_ai(state.get("supervisor_messages", []))
    return "execute" if last is not None and last.tool_calls else "complete_votes"


def route_after_collection(state: State) -> Literal["dispatch", "complete_votes"]:
    """Regra de parada: continua só com fato novo e abaixo do teto de rodadas."""
    if continue_collection(
        state.get("new_fact", False),
        state.get("round_number", 0),
        max_rounds=state.get("max_rounds", MAX_ROUNDS),
    ):
        return "dispatch"
    return "complete_votes"


def route_after_execute(state: State) -> Literal["query_memory", "dispatch", "complete_votes"]:
    """Memória de longo prazo depois do 1o achado da Observabilidade; senão, a parada."""
    if not state.get("memory_queried") and "observability" in (
        state.get("executed_specialists") or []
    ):
        return "query_memory"
    return route_after_collection(state)


def route_after_votes(state: State) -> Literal["evaluate", "tester_a2a"]:
    """Sem voto válido não há consenso: vai ao Testador, que devolve não verificável."""
    votes = has_votes(state.get("findings", []), state.get("rejected_hypotheses", []))
    return "evaluate" if votes else "tester_a2a"


def route_after_evaluate(state: State) -> Literal["debate", "tester_a2a"]:
    """Debate enquanto o consenso pedir; vencedora ou empate vão ao Testador."""
    outcome = (state.get("consensus") or {}).get("outcome")
    return "debate" if outcome == "debate" else "tester_a2a"


def route_after_tester(state: State) -> Literal["synthesize", "dispatch", "escalation_pause"]:
    """Destino depois do Testador, decidido por `next_after_tester`."""
    verdict = (state.get("tester_verdict") or {}).get("verdict", "unverifiable")
    destination = next_after_tester(
        verdict,
        state.get("tester_rejections", 0),
        state.get("round_number", 0),
        max_rounds=state.get("max_rounds", MAX_ROUNDS),
        max_tester_rejections=state.get("max_tester_rejections", MAX_TESTER_REJECTIONS),
    )
    return "escalation_pause" if destination == "pause" else destination
