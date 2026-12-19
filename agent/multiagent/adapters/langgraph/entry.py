"""Barreiras de entrada e Agent Router como nós do grafo do topo (antes de qualquer agente).

Fluxo: `mask` -> `check_empty` -> `moderate` -> histórico -> `understand` -> `router`. Cada
barreira que barra grava `fixed_response`; o nó `fixed_response` só devolve o texto. A decisão da
rota (lista fixa, compatibilidade com a intenção, fallback) é do domínio (`domain/routing.py`).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Literal

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.prompts import ChatPromptTemplate

from agent.masking import mask
from agent.multiagent.contracts import RouterDecision
from agent.multiagent.domain.routing import (
    ROUTES,
    fixed_category,
    needs_router,
    resolve_route,
)
from agent.prompts import fixed_responses
from agent.quality import sanitize_nlu
from agent.schemas import ModerationResult, NluAnalysis

logger = logging.getLogger(__name__)

State = dict[str, Any]
Node = Callable[[State], State]

SYSTEM_ROUTER = """Persona:
You are the router of an incident investigation assistant.

Task:
You receive the engineer's message and the intent already classified by the NLU. Choose the route
that handles the message. Allowed routes: {routes}.
- investigate: investigate an incident, a deploy, a metric or the incident history.
- record_cause: the engineer states the confirmed cause of an incident.
- record_fact: the engineer states a confirmed fact about a product or service.
- generate_report: the engineer asks for the post-mortem of the investigated incident.
- fixed_response: nothing above fits; the assistant answers with a fixed text.

Rules:
- Answer only with one of the allowed routes.
- Never invent a route.

Always answer in Brazilian Portuguese."""

HUMAN_ROUTER = "Intent: {intent}\nService: {service}\nMessage: {message}"


def build_router(llm: Any) -> Any:
    """Router: prompt | LLM com saída estruturada `RouterDecision`."""
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", SYSTEM_ROUTER.replace("{routes}", ", ".join(ROUTES))),
            ("human", HUMAN_ROUTER),
        ]
    )
    return prompt | llm.with_structured_output(RouterDecision, method="function_calling")


def fixed(category: str, layer: Literal[1, 2] = 2) -> dict[str, Any]:
    """Resposta fixa (texto, camada e categoria) no formato do estado."""
    text = fixed_responses[category].format()
    return {"text": text, "layer": layer, "category": category}


def masked_input(text: str) -> dict[str, Any]:
    """Entrada de um turno já mascarada. O LangGraph grava a entrada no checkpoint antes de
    qualquer nó rodar, então quem chama `graph.invoke` deve mascarar aqui, nunca depois."""
    return {"messages": [HumanMessage(content=mask(text))]}


def _last_human(state: State) -> HumanMessage | None:
    for message in reversed(state.get("messages") or []):
        if isinstance(message, HumanMessage):
            return message
    return None


def _text(state: State) -> str:
    return state.get("masked_message") or ""


# --- nós -----------------------------------------------------------------------------------


def mask_node(state: State) -> State:
    """Mascara a mensagem do turno, troca a mensagem guardada pela mascarada e zera o turno.

    Nada do que veio do usuário fica sem máscara no estado nem no checkpointer (FR-000). Os campos
    do turno anterior (`route`, `nlu`, `fixed_response`...) recomeçam; `service` e a análise da
    última investigação continuam, porque a conversa e o post-mortem precisam deles.
    """
    last = _last_human(state)
    masked = mask(str(last.content)) if last is not None else ""
    update: State = {
        "masked_message": masked,
        "nlu": None,
        "route": "",
        "window": None,
        "moderation": None,
        "fixed_response": None,
        "final_answer": "",
    }
    if last is not None:
        update["messages"] = [HumanMessage(content=masked, id=last.id)]
    return update


def check_empty_node(state: State) -> State:
    """Mensagem vazia: resposta fixa sem moderar nem chamar modelo."""
    if _text(state).strip():
        return {}
    skipped = ModerationResult(status="skipped", reason="mensagem vazia")
    return {
        "moderation": skipped.model_dump(),
        "route": "fixed_response",
        "fixed_response": fixed("empty"),
    }


def build_moderate_node(moderate: Callable[[str], ModerationResult]) -> Node:
    """Nó `moderate`: sinalizada vira resposta fixa; sem chave a moderação pula com aviso."""

    def moderate_node(state: State) -> State:
        result = moderate(_text(state))
        update: State = {"moderation": result.model_dump()}
        if result.status == "flagged":
            update.update(route="fixed_response", fixed_response=fixed("flagged", layer=1))
        return update

    return moderate_node


def _history_for_nlu(state: State, text: str) -> list[Any]:
    window = list(state.get("filtered_messages") or [])
    if window and isinstance(window[-1], HumanMessage) and window[-1].content == text:
        window = window[:-1]
    return window


def build_understand_node(nlu: Any) -> Node:
    """Nó `understand`: NLU com o histórico cortado; herda o serviço da conversa."""

    def understand(state: State) -> State:
        text = _text(state)
        try:
            raw = nlu.invoke({"message": text, "history": _history_for_nlu(state, text)})
        except Exception:  # NLU fora do ar: sem intenção, o Router cai no fallback
            logger.warning("NLU falhou; resposta fixa de fallback", exc_info=True)
            return {"nlu": None}
        parsed = NluAnalysis.model_validate(raw)
        result = sanitize_nlu(parsed, text, state.get("service")) or parsed
        return {
            "nlu": result.model_dump(),
            "service": result.service or state.get("service"),
            "window": result.time_window,
        }

    return understand


def _propose(router: Any, state: State, intent: str | None) -> str | None:
    """Rota proposta pelo LLM; só pergunta quando a intenção deixa o Router decidir."""
    if not needs_router(intent):
        return None
    try:
        decision = router.invoke(
            {"intent": intent, "service": state.get("service"), "message": _text(state)}
        )
    except Exception:  # falha do modelo: o fallback é a resposta fixa
        logger.warning("Router falhou; resposta fixa de fallback", exc_info=True)
        return None
    return getattr(decision, "route", None)


def build_router_node(router: Any) -> Node:
    """Nó `router`: grava `route` (sempre da lista fixa) e, se for a fixa, o texto."""

    def route_node(state: State) -> State:
        intent = (state.get("nlu") or {}).get("intent")
        route = resolve_route(intent, _propose(router, state, intent))
        update: State = {"route": route}
        if route == "fixed_response":
            update["fixed_response"] = fixed(fixed_category(intent))
        return update

    return route_node


def fixed_response_node(state: State) -> State:
    """Devolve a resposta fixa como mensagem da conversa e como `final_answer`."""
    text = (state.get("fixed_response") or {}).get("text", "")
    return {"messages": [AIMessage(content=text)], "final_answer": text}


def respond_node(state: State) -> State:
    """Fecha o turno de investigação: o resumo da análise vira a mensagem da conversa."""
    summary = (state.get("analysis") or {}).get(
        "summary"
    ) or "Não consegui concluir a investigação."
    return {"messages": [AIMessage(content=summary)], "final_answer": summary}


# --- arestas -------------------------------------------------------------------------------


def route_after_gate(state: State) -> Literal["fixed_response", "continue"]:
    """Depois de uma barreira: resposta fixa gravada encerra o turno; senão segue."""
    return "fixed_response" if state.get("fixed_response") else "continue"


def route_after_router(
    state: State,
) -> Literal["begin_investigation", "record", "writer", "fixed_response"]:
    """Da rota da lista fixa ao nó que a atende."""
    destinations = {
        "investigate": "begin_investigation",
        "record_cause": "record",
        "record_fact": "record",
        "generate_report": "writer",
    }
    return destinations.get(state.get("route", ""), "fixed_response")  # type: ignore[return-value]
