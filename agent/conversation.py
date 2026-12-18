"""Memória de curto prazo: `RunnableWithMessageHistory` em volta do pipeline.

Cada conversa é uma `Session` (`session_id = uuid4`). O histórico de cada sessão fica num
`InMemoryChatMessageHistory`, num dicionário por `session_id`. Antes de chegar ao pipeline, o
histórico passa pelo filtro de relevância e por uma janela deslizante (`trim_messages`). Acima de
`limite` mensagens, as antigas viram um resumo (mensagem de sistema no começo do histórico) e só
as últimas `manter` ficam. Depois de cada turno, o objeto `Session` recebido é atualizado no lugar
(turnos e serviço).
"""

import warnings
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime
from operator import itemgetter
from uuid import uuid4

from langchain_core._api import LangChainDeprecationWarning
from langchain_core.chat_history import InMemoryChatMessageHistory
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    get_buffer_string,
    trim_messages,
)
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.output_parsers import StrOutputParser
from langchain_core.runnables import Runnable, RunnableLambda
from langchain_core.runnables.history import RunnableWithMessageHistory

from agent.masking import mask
from agent.prompts import relevance_prompt, summary_prompt
from agent.schemas import RelevanceEvaluation, Session, TurnResponse

__all__ = [
    "Conversation",
    "open_session",
    "build_relevance_evaluation",
    "build_conversation",
    "response_text",
]

# Intenções que não entram na conversa guardada (camada 2 de guardrail).
NOT_STORED_INTENTS = {"forbidden_content", "injection_attempt"}


def open_session(
    scenario: str | None = None,
    service: str | None = None,
    now: Callable[[], datetime] = datetime.now,
) -> Session:
    """Sessão nova com `session_id` único (um por incidente)."""
    return Session(
        session_id=str(uuid4()), created_at=now(), service=service, scenario=scenario, turns=0
    )


def response_text(response: TurnResponse) -> str:
    """Texto curto da resposta do agente, para entrar no histórico da conversa."""
    if response.fixed:
        return response.fixed.text
    if response.analysis:
        hypotheses = [
            f"- {hyp.cause} ({hyp.confidence:.2f})" for hyp in response.analysis.hypotheses
        ]
        return "\n".join([response.analysis.summary, *hypotheses])
    return response.error or ""


def _blocked(response: TurnResponse) -> bool:
    """Moderação (camada 1), conteúdo proibido e injeção não entram na conversa guardada."""
    if response.fixed and response.fixed.layer == 1:
        return True
    return response.nlu is not None and response.nlu.intent in NOT_STORED_INTENTS


def build_relevance_evaluation(llm) -> Runnable:
    """Filtro de relevância: prompt | LLM com saída estruturada RelevanceEvaluation."""
    return relevance_prompt | llm.with_structured_output(RelevanceEvaluation)


def _evaluate(evaluate_relevance: Runnable | None, text: str) -> dict:
    """Relevância e motivo da mensagem; sem avaliador ou com erro dele, vale `high`."""
    if evaluate_relevance is None:
        return {"relevance": "high", "reason": "sem avaliador de relevância"}
    try:
        evaluation = evaluate_relevance.invoke({"message": text})
    except Exception as error:  # noqa: BLE001 - na dúvida, a mensagem fica no contexto
        return {"relevance": "high", "reason": f"falha na avaliação: {error}"}
    return {"relevance": evaluation.level_name, "reason": evaluation.reason}


def _relevant(message: BaseMessage) -> bool:
    return message.additional_kwargs.get("relevance") != "low"


def _is_summary(message: BaseMessage) -> bool:
    return "summary" in message.additional_kwargs


def _updated_session(session: Session, response: TurnResponse) -> Session:
    service = None if _blocked(response) or not response.nlu else response.nlu.service
    discovered = response.analysis.service if response.analysis and not _blocked(response) else None
    return session.model_copy(
        # ordem: serviço da mensagem, o que a conversa já tinha, o que a investigação descobriu
        update={"turns": session.turns + 1, "service": service or session.service or discovered}
    )


@contextmanager
def _without_deprecation_warning():
    """Silencia só o aviso de depreciação das duas classes de histórico, só nesta chamada.

    O `RunnableWithMessageHistory` e o `InMemoryChatMessageHistory` são o padrão de memória de
    conversa do projeto e estão marcados como deprecados no langchain-core 1.x; a justificativa
    está em specs/003-fase3-memoria/research.md (D9b) e no notebook (seção 3.3)."""
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message=r".*(RunnableWithMessageHistory|InMemoryChatMessageHistory).*",
            category=LangChainDeprecationWarning,
        )
        yield


class Conversation:
    """Conversas por sessão: histórico por `session_id`, janela, filtro de relevância e resumo."""

    def __init__(
        self,
        pipeline: Runnable,
        llm_summary,
        evaluate_relevance: Runnable | None = None,
        limit: int = 8,
        keep: int = 4,
        max_window_tokens: int = 16000,
    ):
        self._evaluate_relevance = evaluate_relevance
        self._limit, self._keep = limit, keep
        self._summarizer = summary_prompt | llm_summary | StrOutputParser()
        self._histories: dict[str, InMemoryChatMessageHistory] = {}
        self._sessions: dict[str, Session] = {}
        self._pipeline = pipeline
        # Janela deslizante: as últimas mensagens que cabem em `max_window_tokens`.
        # Sem modelo para contar tokens, usa a contagem aproximada.
        limiter = trim_messages(
            max_tokens=max_window_tokens,
            strategy="last",
            token_counter=count_tokens_approximately,
            include_system=True,
            allow_partial=False,
            start_on="human",
        )
        chain = {
            "message": itemgetter("message"),
            "session_id": itemgetter("session_id"),
            "session_service": lambda x: x.get("session_service"),
            "history": lambda x: limiter.invoke(list(filter(_relevant, x["history"]))),
        } | RunnableLambda(self._turn)
        # O turno guarda o par (pergunta mascarada, resposta) em "novas". `guardar_entrada` é
        # uma lista vazia de propósito: o `RunnableWithMessageHistory` guarda a entrada em
        # `input_messages_key` (_exit_history) e assim não guarda a mensagem crua, sem máscara.
        with _without_deprecation_warning():
            self._with_history = RunnableWithMessageHistory(
                chain,
                self.get_session_history,
                input_messages_key="guardar_entrada",
                history_messages_key="history",
                output_messages_key="new_items",
            )

    def get_session_history(self, session_id: str) -> InMemoryChatMessageHistory:
        """Histórico da sessão (criado na primeira vez); é o `get_session_history` do
        `RunnableWithMessageHistory`."""
        if session_id not in self._histories:
            with _without_deprecation_warning():
                self._histories[session_id] = InMemoryChatMessageHistory()
        return self._histories[session_id]

    def _turn(self, input_data: dict) -> dict:
        """Roda o pipeline e devolve a resposta com as mensagens novas a guardar."""
        message = input_data["message"]
        response = self._pipeline.invoke(
            {
                "message": message,
                "history": input_data["history"],
                "incident_id": input_data["session_id"],
                "session_id": input_data["session_id"],
                "session_service": input_data.get("session_service"),
            }
        )
        new_items: list[BaseMessage] = []
        if not _blocked(response) and message.strip():
            question, text = mask(message), response_text(response)
            new_items = [
                HumanMessage(
                    question, additional_kwargs=_evaluate(self._evaluate_relevance, question)
                ),
                AIMessage(text, additional_kwargs=_evaluate(self._evaluate_relevance, text)),
            ]
        return {"response": response, "new_items": new_items}

    def _summarize_if_needed(self, history: InMemoryChatMessageHistory) -> None:
        """Acima de `limite` mensagens, resume as antigas e mantém as últimas `manter`."""
        messages = history.messages
        current_summary = next((msg for msg in messages if _is_summary(msg)), None)
        stored = [msg for msg in messages if not _is_summary(msg)]
        if len(stored) <= self._limit:
            return
        old_ones, recent = stored[: -self._keep], stored[-self._keep :]
        previous = current_summary.additional_kwargs["summary"] if current_summary else "(none)"
        try:
            summary = self._summarizer.invoke(
                {
                    "summary": previous,
                    "conversation": get_buffer_string(list(filter(_relevant, old_ones))),
                }
            )
        except Exception:  # falha do modelo: mantém tudo e segue
            return
        history.clear()
        history.add_message(
            SystemMessage(
                f"Summary of the earlier conversation:\n{summary}",
                additional_kwargs={"summary": summary},
            )
        )
        history.add_messages(recent)

    def state_data(self, session: Session) -> dict:
        """Estado da sessão: mensagens sem o resumo, resumo e sessao (vazios antes do 1º turno)."""
        messages = self.get_session_history(session.session_id).messages
        summary = next((msg for msg in messages if _is_summary(msg)), None)
        return {
            "messages": [msg for msg in messages if not _is_summary(msg)],
            "summary": summary.additional_kwargs["summary"] if summary else "",
            "session": self._sessions.get(session.session_id, session),
        }

    def turn(self, session: Session, message: str) -> TurnResponse:
        """Processa um turno; os metadados guardados mandam e `session` é atualizada no lugar."""
        base = self.state_data(session)["session"]
        config = {"configurable": {"session_id": session.session_id}}
        output_value = self._with_history.invoke(
            {
                "message": message,
                "session_id": session.session_id,
                "session_service": base.service,
                "guardar_entrada": [],
            },
            config,
        )
        response = output_value["response"]
        self._summarize_if_needed(self.get_session_history(session.session_id))
        updated = _updated_session(base, response)
        self._sessions[session.session_id] = updated
        for field, value in updated:
            setattr(session, field, value)
        return response


def build_conversation(
    pipeline: Runnable,
    llm_summary,
    evaluate_relevance: Runnable | None = None,
    limit: int = 8,
    keep: int = 4,
    max_window_tokens: int = 16000,
) -> Conversation:
    """Conversa com `RunnableWithMessageHistory`; resume acima de `limite` mensagens.

    Com `evaluate_relevance`, cada mensagem guardada é classificada (low, high, critical) e as
    `low` ficam fora do histórico enviado ao pipeline, que também é cortado pela janela de
    `max_window_tokens` tokens."""
    return Conversation(pipeline, llm_summary, evaluate_relevance, limit, keep, max_window_tokens)
