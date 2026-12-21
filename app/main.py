"""Interface web própria: FastAPI serve o front estático (app/static) e a API do chat.

A API chama o grafo multiagente (`agent/multiagent/adapters/langgraph/execution.py`): cada
sessão é uma `thread_id` do checkpointer e cada cenário tem o seu grafo. Os eventos do turno
(etapas, delegações, achados, andamento da escrita, pausa humana) chegam ao front por SSE, direto do
`stream_turn`. A pausa humana é uma mensagem do sistema com as opções; a próxima mensagem da
sessão é a resposta dela. Rodar: `uvicorn app.main:app --host 127.0.0.1 --port 8501`."""

import asyncio
import json
import os
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from agent.schemas import Session, TurnResponse
from agent.settings import get_settings
from agent.tracing import disable_tracing_by_default
from agent.turn_log import TurnLog, TurnLogEntry
from app.formatting import (
    available_scenarios,
    cause_status,
    cause_to_confirm,
    consensus_summary,
    error_message,
    findings_summary,
    gaps,
    missing_data_items,
    pause_summary,
    queried_sources,
    questions,
    response_markdown,
    techniques,
    tester_summary,
)

disable_tracing_by_default()  # o app nunca rastreia no LangSmith
ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
SCENARIOS_DIR = ROOT / "dados_dummy" / "cenarios"
POSTMORTEM_REQUEST = "Gera o post-mortem deste incidente."
NO_KEY_TEXT = (
    "Chave de API não encontrada. Configure OPENAI_API_KEY (no .env local ou nas variáveis de "
    "ambiente do servidor) e reinicie o app."
)
# Eventos do `stream_turn` que o front mostra como passos; `response` vira a mensagem final.
STEP_EVENTS = {"stage", "delegation", "finding", "progress", "pause"}

# --- Modelos da API ---


class NewSession(BaseModel):
    scenario: str


class NewMessage(BaseModel):
    text: str = Field(max_length=8000)

    @field_validator("text")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a mensagem está vazia")
        return value.strip()


class Conversation:
    """Uma sessão do chat (um incidente), as mensagens trocadas e o registro dos turnos."""

    def __init__(self, session: Session, scenario: dict):
        self.session, self.scenario = session, scenario
        self.title: str | None = None
        self.messages: list[dict] = []
        self.turn_log = TurnLog()
        self.lock = asyncio.Lock()  # uma mensagem por vez na sessão (o grafo também enfileira)

    def summary(self) -> dict:
        return {
            "id": self.session.session_id,
            "scenario": self.scenario["id"],
            "scenario_title": self.scenario["title"],
            # serviço citado ou descoberto na conversa; o do cenário fica fora (é o gabarito)
            "service": self.session.service,
            "title": self.title or self.scenario["title"],
            "created_at": self.session.created_at.isoformat(),
            "turns": sum(1 for m in self.messages if m["role"] == "agent"),
        }

    def complete(self) -> dict:
        return {**self.summary(), "messages": self.messages}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _agent_message(
    response: TurnResponse | None,
    duration_ms: int,
    error: str | None,
    delegations: list[dict] | None = None,
) -> dict:
    base = {"id": str(uuid4()), "role": "agent", "created_at": _now(), "duration_ms": duration_ms}
    if response is None:
        return {
            **base,
            "response": None,
            "error": error,
            "text": error or "",
            "sources": [],
        }
    return {
        **base,
        "response": response.model_dump(mode="json"),
        "error": None,
        "text": response_markdown(response),
        "sources": queried_sources(response),
        "missing_data_items": missing_data_items(response),
        "questions": questions(response),
        "investigated": queried_sources(response),
        "gaps": gaps(response),
        "cause_to_confirm": cause_to_confirm(response),
        "techniques": techniques(response),
        "cause_status": cause_status(response),
        "consensus": consensus_summary(response),
        "tester": tester_summary(response),
        "findings": findings_summary(response),
        "delegations": delegations or [],
        "pause": pause_summary(response),
    }


def _key_in_env() -> bool:
    from dotenv import load_dotenv

    load_dotenv()
    return bool(os.getenv("OPENAI_API_KEY") or os.getenv("DEEPSEEK_API_KEY"))


def _default_runners() -> Callable[[str], Any]:
    """Um `TurnRunner` por cenário, montado na primeira mensagem dele (o import do app não exige
    chave). O modelo e a memória de longo prazo são um só para todos os cenários."""
    lock, shared, runners = threading.Lock(), {}, {}

    def get(scenario: str):
        with lock:
            if scenario not in runners:
                from agent.config import choose_llm
                from agent.multiagent.adapters.langgraph.execution import build_runner, dummy_memory

                if not shared:
                    shared["llm"] = choose_llm()
                    if get_settings().mode == "dummy":  # no produção a memória é a do Supabase
                        shared["memory"] = dummy_memory()
                runners[scenario] = build_runner(scenario, **shared)
            return runners[scenario]

    return get


def _sse(name: str, data: Any) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def create_app(
    get_runner: Callable[[str], Any] | None = None,
    key_configured: Callable[[], bool] = _key_in_env,
) -> FastAPI:
    """`get_runner(cenário)` devolve o `TurnRunner` (ou um falso): `execute_turn`, `stream_turn`."""
    get_runner = get_runner or _default_runners()
    scenarios = {c["id"]: c for c in available_scenarios(SCENARIOS_DIR)}
    conversations: dict[str, Conversation] = {}
    running: set[asyncio.Task] = set()  # turnos em andamento, vivos sem o cliente
    app = FastAPI(title="Agente de incidentes", docs_url="/api/docs", redoc_url=None)

    @app.middleware("http")
    async def no_cache_on_front(request, invoke):
        """O front muda junto com o agente: sem cache, o navegador nunca roda um app.js antigo."""
        response = await invoke(request)
        if not request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    def _conversation(session_id: str) -> Conversation:
        if session_id not in conversations:
            raise HTTPException(404, "Sessão não encontrada.")
        return conversations[session_id]

    def _require_key() -> None:
        if not key_configured():
            raise HTTPException(503, NO_KEY_TEXT)

    def _open_turn(conversation: Conversation, text: str) -> float:
        """Guarda a mensagem do engenheiro e devolve o instante em que o turno começou."""
        conversation.messages.append(
            {"id": str(uuid4()), "role": "engineer", "text": text, "created_at": _now()}
        )
        if conversation.title is None and text != POSTMORTEM_REQUEST:
            conversation.title = text[:60]
        return time.perf_counter()

    def _close_turn(
        conversation: Conversation,
        text: str,
        started: float,
        response: TurnResponse | None,
        error: str | None,
        delegations: list[dict] | None = None,
    ) -> dict:
        """Guarda a mensagem do agente (resposta ou erro) e atualiza serviço e registro."""
        duration = int((time.perf_counter() - started) * 1000)
        message = _agent_message(response, duration, error, delegations)
        conversation.messages.append(message)
        if response is not None:
            session = conversation.session
            if response.analysis is not None and response.analysis.service:
                session.service = response.analysis.service
            session.turns += 1
            entry = TurnLogEntry.from_response(session.session_id, text, response, duration)
            conversation.turn_log.add(entry)
        return message

    async def _turn(conversation: Conversation, text: str) -> dict:
        """Um turno inteiro (sem eventos): bloqueia até o grafo terminar ou parar numa pausa."""
        async with conversation.lock:
            started = _open_turn(conversation, text)
            runner = get_runner(conversation.scenario["id"])
            try:
                response = await runner.execute_turn(conversation.session.session_id, text)
                return _close_turn(conversation, text, started, response, None)
            except Exception as exception_value:  # falha inesperada: texto legível, sem pilha
                return _close_turn(
                    conversation, text, started, None, error_message(exception_value)
                )

    @app.get("/", include_in_schema=False)
    def page():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/estado")
    def state_data():
        pattern = os.getenv("CENARIO")
        return {
            "key_configured": key_configured(),
            "default_scenario": pattern if pattern in scenarios else None,
        }

    @app.get("/api/cenarios")
    def list_scenarios():
        return list(scenarios.values())

    @app.get("/api/sessoes")
    def list_sessions():
        return [
            c.summary()
            for c in sorted(
                conversations.values(), key=lambda c: c.session.created_at, reverse=True
            )
        ]

    @app.post("/api/sessoes", status_code=201)
    def create_session(request: NewSession):
        if request.scenario not in scenarios:
            raise HTTPException(422, f"Cenário desconhecido: {request.scenario}")
        session = Session(
            session_id=str(uuid4()), created_at=datetime.now(), scenario=request.scenario
        )
        conversation = Conversation(session, scenarios[request.scenario])
        conversations[session.session_id] = conversation
        return conversation.complete()

    @app.get("/api/sessoes/{session_id}")
    def open_session(session_id: str):
        return _conversation(session_id).complete()

    @app.post("/api/sessoes/{session_id}/mensagens")
    async def send(session_id: str, request: NewMessage):
        conversation = _conversation(session_id)
        _require_key()
        return await _turn(conversation, request.text)

    @app.post("/api/sessoes/{session_id}/mensagens/stream")
    async def send_with_steps(session_id: str, request: NewMessage):
        conversation = _conversation(session_id)
        _require_key()

        async def run_turn(queue: asyncio.Queue) -> None:
            """O turno inteiro, fora do ciclo da conexão: se o cliente desiste, ele termina e
            grava a resposta do agente na conversa (a pausa aparece ao reabrir a sessão)."""
            try:
                async with conversation.lock:
                    text = request.text
                    started = _open_turn(conversation, text)
                    response, error, delegations = None, None, []
                    try:
                        runner = get_runner(conversation.scenario["id"])
                        session_id = conversation.session.session_id
                        async for event in runner.stream_turn(session_id, text):
                            name, data = event["event"], event["data"]
                            if name == "response":
                                response = TurnResponse.model_validate(data)
                            elif name in STEP_EVENTS:
                                delegations += [data] if name == "delegation" else []
                                queue.put_nowait(_sse(name, data))
                    except Exception as exception_value:  # falha inesperada: texto legível
                        error = error_message(exception_value)
                    message = _close_turn(conversation, text, started, response, error, delegations)
                    queue.put_nowait(_sse("error" if error else "response", message))
            finally:
                queue.put_nowait(None)

        async def events():
            queue: asyncio.Queue = asyncio.Queue()
            task = asyncio.create_task(run_turn(queue))
            running.add(task)  # referência forte até o fim, mesmo sem leitor
            task.add_done_callback(running.discard)
            while (chunk := await queue.get()) is not None:
                yield chunk

        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        return StreamingResponse(events(), media_type="text/event-stream", headers=headers)

    @app.post("/api/sessoes/{session_id}/postmortem")
    async def postmortem(session_id: str):
        conversation = _conversation(session_id)
        _require_key()
        return await _turn(conversation, POSTMORTEM_REQUEST)

    @app.get("/api/sessoes/{session_id}/analise")
    def analysis(session_id: str):
        conversation = _conversation(session_id)
        turns = conversation.turn_log.list_all(session_id)
        return [t.model_dump(mode="json") for t in turns]

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()
