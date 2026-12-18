"""Caminhos de escrita do grafo do topo: Redator do post-mortem e registro provisório.

O `writer` chama `agent/postmortem.py` só com episódio confirmado da sessão. Os caminhos de
registro (`record`) respondem com texto fixo até a pausa humana existir (US3).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig

from agent.memory import LongTermMemory
from agent.multiagent.adapters.langgraph.entry import fixed
from agent.postmortem import (
    PostmortemData,
    generate_postmortem,
    incident_timeline,
    save_postmortem,
)
from agent.schemas import Audit, Episode, IncidentAnalysis, TrajectoryStep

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
RECORD_CATEGORIES = {"record_cause": "confirm_cause", "record_fact": "confirm_fact"}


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


def record_placeholder_node(state: State) -> State:
    """Registro de causa ou fato sem pausa humana ainda: resposta fixa; nada é gravado."""
    category = RECORD_CATEGORIES.get(state.get("route", ""), "confirm_cause")
    update = fixed(category)
    return {
        "fixed_response": update,
        "messages": [AIMessage(content=update["text"])],
        "final_answer": update["text"],
    }
