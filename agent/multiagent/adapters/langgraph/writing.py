"""Caminhos de escrita do grafo do topo: Redator do post-mortem e gravação protegida.

O `writer` chama `agent/postmortem.py` só com episódio confirmado da sessão. A gravação de causa
ou fato na memória de longo prazo passa por quatro nós (constituição IV): `record_draft` (o
Registrador monta a proposta), `record_pause` (o engenheiro aprova, edita ou rejeita),
`fidelity_auditor` (PASS ou FAIL) e `recorder` (grava com `approved_by` e o veredito).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from agent.masking import mask
from agent.memory import LongTermMemory
from agent.multiagent.adapters.langgraph.pause import (
    PauseScreen,
    parse_resume,
    pause_history,
    screen_note,
    usable_text,
)
from agent.multiagent.contracts import (
    FactEvidence,
    FidelityAuditorVerdict,
    HumanPause,
    HumanResponse,
    RecordCauseDraft,
    RecordFactDraft,
)
from agent.multiagent.domain.fidelity import audit_fidelity
from agent.postmortem import (
    PostmortemData,
    generate_postmortem,
    incident_timeline,
    save_postmortem,
)
from agent.schemas import Audit, Episode, IncidentAnalysis, SemanticFact, TrajectoryStep
from agent.settings import get_settings

State = dict[str, Any]
Node = Callable[..., State]

NO_ANALYSIS_TEXT = "Ainda não há investigação nesta sessão para gerar o post-mortem."
CATEGORY_WITHOUT_CONFIRMATION = "postmortem_without_confirmation"
NO_CONFIRMATION_TEXT = (
    "Ainda não gero o post-mortem: falta confirmar a causa deste incidente.\n\n"
    "Hipótese principal: {cause} (confiança {confidence:.0%}).\nEvidência: {evidence}\n\n"
    'Você confirma essa causa? Se sim, responda começando com "Confirmado:" (por exemplo: '
    '"Confirmado: {cause}"). Eu registro a causa e, depois, gero o post-mortem com as lições '
    "aprendidas."
)
NO_CAUSE_TEXT = "uma causa a confirmar"


def confirmed_episode(
    memory: LongTermMemory | None, service: str, session_id: str, started_at: str | None
) -> Episode | None:
    """Último episódio ativo confirmado pelo engenheiro, desta sessão e deste serviço, criado
    depois que a investigação atual começou. Sem isso, a confirmação de um incidente anterior da
    mesma sessão liberaria o post-mortem de outro."""
    if memory is None or not started_at:
        return None
    since = datetime.fromisoformat(started_at)
    active = memory.list_episodes(service, include_archived=False)
    mine = [
        e
        for e in active
        if e.session_id == session_id and e.origin == "engineer" and e.created_at >= since
    ]
    return mine[-1] if mine else None


def _answer(text: str, category: str) -> State:
    return {
        "fixed_response": {"text": text, "layer": 2, "category": category},
        "messages": [AIMessage(content=text)],
        "final_answer": text,
    }


def _without_confirmation(analysis: IncidentAnalysis) -> State:
    primary = analysis.hypotheses[0] if analysis.hypotheses else None
    text = NO_CONFIRMATION_TEXT.format(
        cause=primary.cause if primary else NO_CAUSE_TEXT,
        confidence=primary.confidence if primary else 0.0,
        evidence=(primary.evidence if primary else None) or "sem evidência direta",
    )
    return _answer(text, CATEGORY_WITHOUT_CONFIRMATION)


def _postmortem_data(
    state: State, analysis: IncidentAnalysis, episode: Episode, session_id: str
) -> PostmortemData:
    trajectory = [TrajectoryStep.model_validate(s) for s in state.get("trajectory") or []]
    review = state.get("audit_review")
    now = datetime.now()
    return PostmortemData(
        incident_id=session_id,
        service=state.get("service") or analysis.service,
        generated_at=now,
        analysis=analysis,
        episode=episode,
        timeline=incident_timeline(trajectory),
        trajectory=trajectory,
        audit=Audit.model_validate(review) if review else None,
        audited_at=now,
    )


def build_writer_node(memory: LongTermMemory | None, folder: Path | str) -> Node:
    """Nó `writer`: post-mortem em arquivo só com episódio confirmado da sessão.

    Sem análise na sessão ou sem episódio confirmado, responde pedindo a confirmação e não grava
    arquivo nenhum.
    """

    def writer(state: State, config: RunnableConfig) -> State:
        session_id = config["configurable"]["thread_id"]
        if not state.get("analysis"):
            return _answer(NO_ANALYSIS_TEXT, "generate_report")
        analysis = IncidentAnalysis.model_validate(state["analysis"])
        service = state.get("service") or analysis.service
        episode = confirmed_episode(
            memory, service, session_id, state.get("investigation_started_at")
        )
        if episode is None:
            return _without_confirmation(analysis)
        data = _postmortem_data(state, analysis, episode, session_id)
        path = save_postmortem(data, folder)
        return _answer(
            f"Post-mortem gerado em {path}:\n\n{generate_postmortem(data)}", "generate_report"
        )

    return writer


# --- gravação protegida (T040, T041, T043) -------------------------------------------------

MEMORY_OFF_TEXT = "A memória de longo prazo está desligada nesta execução; nada foi gravado."
DRAFT_FAILED_TEXT = "Não consegui montar o registro a partir da conversa; nada foi gravado."
NO_SERVICE_TEXT = (
    "Não sei de qual serviço é essa causa; nada foi gravado. Diga o serviço (por exemplo, "
    "pedidos-api) e confirme de novo."
)
REJECTED_TEXT = "Registro rejeitado; nada foi gravado."
REFUSED_TEXT = "O auditor de fidelidade recusou a gravação (nada foi gravado): {reason}"
WRITE_FAILED_TEXT = "Falha ao gravar na memória de longo prazo; nada foi gravado."
INVALID_NOTE = "resposta não aceita; use uma das opções listadas"
RECORDED_CAUSE_TEXT = (
    "Gravei na memória de longo prazo a causa de {service}: {cause}. Aprovado por {who}."
)
RECORDED_FACT_TEXT = (
    "Gravei na memória de longo prazo o fato sobre {subject}: {fact}. Aprovado por {who}."
)
REPLACED_TEXT = " O episódio anterior do mesmo incidente foi arquivado."

SYSTEM_RECORD_CAUSE = """Persona:
You are the memory clerk of an on-call incident assistant.

Task:
The engineer just confirmed the cause of an incident. Draft the episode that will be proposed
for the long-term memory, using only the conversation and the last analysis: service (when the
conversation names it, otherwise null), cause (what the engineer confirmed, in one sentence),
summary (the symptom reported and what the investigation saw) and evidence (what the engineer
cited, or null).

Rules:
- Never invent a service, cause, symptom or evidence that is not in the conversation.
- Keep the engineer's own words for the cause.
- The engineer will approve, edit or reject your draft before anything is recorded.

Always answer in Brazilian Portuguese."""

SYSTEM_RECORD_FACT = """Persona:
You are the wiki clerk of an on-call incident assistant.

Task:
The engineer just stated and confirmed a fact about a product or service (a limit, a quota, a
rule). Draft the fact that will be proposed for the long-term memory: subject (the product or
service name) and fact (the fact the engineer confirmed, in one sentence).

Rules:
- Never invent a subject or a fact that is not in the conversation.
- Copy the engineer's wording for the fact as closely as possible.
- The engineer will approve, edit or reject your draft before anything is recorded.

Always answer in Brazilian Portuguese."""

HUMAN_RECORD = """Engineer's message: {message}
Conversation service: {service}
Last analysis (JSON): {analysis}
Recent conversation:
{history}"""

_DRAFTS = {
    "record_cause": (SYSTEM_RECORD_CAUSE, RecordCauseDraft),
    "record_fact": (SYSTEM_RECORD_FACT, RecordFactDraft),
}
LlmGetter = Callable[[], Any]


def _history_text(state: State, turns: int) -> str:
    window = list(state.get("filtered_messages") or state.get("messages") or [])[-turns:]

    def line(message: BaseMessage) -> str:
        who = "Engineer" if isinstance(message, HumanMessage) else "Assistant"
        return f"{who}: {mask(str(message.content))}"

    return "\n".join(line(m) for m in window if isinstance(m, HumanMessage | AIMessage))


def _draft_input(state: State, history_turns: int) -> dict[str, str]:
    analysis = state.get("analysis") or {}
    brief = {k: analysis.get(k) for k in ("summary", "hypotheses", "cause_status") if k in analysis}
    return {
        "message": state.get("masked_message") or "",
        "service": state.get("service") or "unknown",
        "analysis": str(brief) if brief else "none",
        "history": _history_text(state, history_turns) or "none",
    }


def _draft_chain(route: str, llm: Any) -> Any:
    system, schema = _DRAFTS[route]
    prompt = ChatPromptTemplate.from_messages([("system", system), ("human", HUMAN_RECORD)])
    return prompt | llm.with_structured_output(schema, method="function_calling")


def _proposal(route: str, draft: Any, state: State) -> dict[str, Any]:
    """Proposta mascarada; o serviço da causa cai no da conversa quando o rascunho não traz."""
    if route == "record_fact":
        return {"subject": mask(draft.subject.strip()), "fact": mask(draft.fact.strip())}
    return {
        "service": draft.service or state.get("service"),
        "cause": mask(draft.cause.strip()),
        "summary": mask(draft.summary.strip()),
        "evidence": mask(draft.evidence) if draft.evidence else None,
    }


def build_record_draft_node(
    memory: LongTermMemory | None, llm: LlmGetter, *, history_turns: int | None = None
) -> Node:
    """Nó `record_draft` (Registrador): rascunha a proposta de gravação com saída estruturada.

    Sem memória configurada, ou sem serviço para uma causa, responde e encerra sem pausar.
    `llm` é uma função que devolve o modelo, para só montá-lo quando houver o que registrar.
    `history_turns` (padrão: `Settings.history.record_turns`) é quantas mensagens recentes
    entram no rascunho.
    """
    turns = history_turns or get_settings().history.record_turns

    def record_draft(state: State) -> State:
        route = state.get("route", "record_cause")
        if memory is None:
            return _answer(MEMORY_OFF_TEXT, "record_memory_off")
        try:
            draft = _draft_chain(route, llm()).invoke(_draft_input(state, turns))
        except Exception:  # noqa: BLE001 - falha do modelo: nada é gravado
            return _answer(DRAFT_FAILED_TEXT, "record_failed")
        proposal = _proposal(route, draft, state)
        if route == "record_cause" and not proposal["service"]:
            return _answer(NO_SERVICE_TEXT, "record_missing_service")
        return {"record_proposal": proposal, "pause_note": None}

    return record_draft


def _confirmed(route: str, proposal: dict[str, Any], response: HumanResponse) -> dict[str, Any]:
    """O que o engenheiro confirmou: a proposta como veio, ou o texto editado."""
    if response.option == "edit":
        text = mask(response.text or "")
        return {"cause": text, "text": text} if route == "record_cause" else {"text": text}
    if route == "record_fact":
        return {"text": proposal["fact"]}
    return {"service": proposal["service"], "cause": proposal["cause"], "text": proposal["summary"]}


def _edited(route: str, proposal: dict[str, Any], text: str) -> dict[str, Any]:
    if route == "record_fact":
        return {**proposal, "fact": text}
    return {**proposal, "cause": text, "summary": text}


def route_after_record_pause(
    state: State,
) -> Literal["record_pause", "fixed_response", "continue"]:
    """Aviso pendente repete a pausa; resposta fixa encerra o turno; senão segue."""
    if state.get("pause_note"):
        return "record_pause"
    return "fixed_response" if state.get("fixed_response") else "continue"


def _refusal(
    pause: HumanPause, resume: Any, screen: PauseScreen | None, history: list[Any]
) -> tuple[HumanResponse | None, str | None]:
    """Resposta lida e o aviso de recusa (`None` = vale). A triagem roda uma vez por resposta."""
    response = parse_resume(resume)
    if response and response.option in pause.options and usable_text(response):
        return response, screen_note(response, screen, history)
    return None, INVALID_NOTE


def build_record_pause(screen: PauseScreen | None = None) -> Node:
    """Nó `record_pause`: `interrupt` com a proposta; `approve`, `edit` ou `reject`.

    Uma pausa por execução do nó: resposta inválida, texto barrado pela triagem ou triagem fora do
    ar gravam o aviso em `pause_note` e a aresta condicional volta ao próprio nó, que pergunta de
    novo. Assim cada resposta passa por `screen` (moderação e guardrail de entrada) uma só vez, e
    a retomada de um checkpoint não repete a triagem de resposta já julgada. Sem `screen` vale só
    o padrão fixo de injeção."""

    def record_pause(state: State) -> State:
        route, proposal = state["route"], state["record_proposal"]
        note = state.get("pause_note")
        shown = {**proposal, "note": note} if note else proposal
        pause = HumanPause(reason=route, proposal=shown)
        resume = interrupt(pause.model_dump())
        response, note = _refusal(pause, resume, screen, pause_history(state))
        if response is None or note is not None:
            return {"pause_note": note}
        if response.option == "reject":
            return {**_answer(REJECTED_TEXT, "record_rejected"), "pause_note": None}
        update: State = {
            "pause_note": None,
            "human_approval": {
                "option": response.option,
                "who": response.who,
                "confirmed": _confirmed(route, proposal, response),
            },
        }
        if response.option == "edit":
            update["record_proposal"] = _edited(route, proposal, mask(response.text or ""))
        return update

    return record_pause


record_pause = build_record_pause()


def _evidence(state: State, approval: dict[str, Any]) -> list[FactEvidence]:
    """Fatos dos especialistas mais a palavra do próprio engenheiro (mensagem e texto editado)."""
    items = [fact for f in state.get("findings") or [] for fact in f.get("facts", [])]
    spoken = [state.get("masked_message") or ""]
    if approval["option"] == "edit":
        spoken.append(approval["confirmed"].get("text") or "")
    return [FactEvidence.model_validate(item) for item in items] + [
        FactEvidence(fact=text, source="engineer") for text in spoken if text
    ]


def fidelity_auditor_node(state: State) -> State:
    """Nó `fidelity_auditor`: PASS grava; FAIL recusa, devolve o motivo e não tenta de novo."""
    approval = state["human_approval"]
    verdict = audit_fidelity(
        state["record_proposal"], approval["confirmed"], _evidence(state, approval)
    )
    update: State = {"writing_auditor_verdict": verdict.model_dump()}
    if verdict.audit_status == "FAIL":
        update |= _answer(REFUSED_TEXT.format(reason=verdict.reason), "record_refused")
    return update


def _audit_fields(state: State) -> dict[str, Any]:
    verdict = FidelityAuditorVerdict.model_validate(state["writing_auditor_verdict"])
    return {
        "approved_by": state["human_approval"]["who"],
        "audit_status": verdict.audit_status,
        "audit_reason": verdict.reason,
    }


def _record_cause(memory: LongTermMemory, resolver: Any, state: State, session_id: str) -> State:
    proposal = state["record_proposal"]
    episode = Episode(
        incident_id=session_id,
        session_id=session_id,
        service=proposal["service"],
        summary=proposal["summary"],
        cause=proposal["cause"],
        evidence=proposal.get("evidence"),
        origin="engineer",
        created_at=memory.now(),
        **_audit_fields(state),
    )
    result = memory.record_episode(episode, resolver)
    text = RECORDED_CAUSE_TEXT.format(
        service=result.episode.service, cause=result.episode.cause, who=result.episode.approved_by
    )
    return _answer(text + (REPLACED_TEXT if result.archived else ""), "record_done")


def _record_fact(memory: LongTermMemory, state: State, validity_days: int) -> State:
    proposal, now = state["record_proposal"], memory.now()
    fact = SemanticFact(
        subject=proposal["subject"],
        fact=mask(proposal["fact"]),
        source="user",
        verified_at=now,
        valid_until=now + timedelta(days=validity_days),
        **_audit_fields(state),
    )
    memory.record_semantic_fact(fact)
    text = RECORDED_FACT_TEXT.format(subject=fact.subject, fact=fact.fact, who=fact.approved_by)
    return _answer(text, "record_done")


def build_recorder_node(
    memory: LongTermMemory | None, resolver: LlmGetter, *, fact_validity_days: int | None = None
) -> Node:
    """Nó `recorder`: grava o episódio (com o resolvedor) ou o fato, já aprovado e auditado.

    `fact_validity_days` (padrão: `Settings.memory.fact_validity_days`) é o prazo de um fato
    da wiki antes de ser refeito pela documentação.
    """
    validity = fact_validity_days or get_settings().memory.fact_validity_days

    def recorder(state: State, config: RunnableConfig) -> State:
        if memory is None:  # o `record_draft` já encerra sem memória; defesa de quem monta à mão
            return _answer(MEMORY_OFF_TEXT, "record_memory_off")
        session_id = config["configurable"]["thread_id"]
        try:
            if state.get("route") == "record_fact":
                return _record_fact(memory, state, validity)
            return _record_cause(memory, resolver(), state, session_id)
        except Exception:  # noqa: BLE001 - nada é gravado pela metade
            return _answer(WRITE_FAILED_TEXT, "record_failed")

    return recorder
