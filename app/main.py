"""Interface web própria: FastAPI serve o front estático (app/static) e a API do chat.

A API chama o mesmo agente integrado (`agent/integrated_agent.py`), uma sessão por incidente.
Os passos
do turno ("masking", "understanding", "investigating", "auditing") chegam por SSE a partir dos
callbacks do LangChain: um handler entra em todas as execuções do turno por
`register_configure_hook`,
sem mudar o agente. Rodar: `uvicorn app.main:app --host 127.0.0.1 --port 8501`."""

import asyncio
import json
import os
import threading
import time
from collections.abc import Callable
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.tracers.context import register_configure_hook
from pydantic import BaseModel, Field, field_validator

from agent.conversation import open_session as open_local_session
from agent.schemas import Session, TurnResponse
from agent.tracing import disable_tracing_by_default
from app.formatting import (
    available_scenarios,
    cause_to_confirm,
    error_message,
    gaps,
    missing_data_items,
    queried_sources,
    questions,
    response_markdown,
    techniques,
    tool_label,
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

# --- Passos do turno por callback (peça do LangChain, sem mudar o agente) ---

# Nome da execução no pipeline -> (etapa, texto mostrado ao engenheiro)
STAGES = {
    "step1_mask": ("masking", "Mascarando dados sensíveis"),
    "step3_moderation": ("moderating", "Checando a moderação"),
    "step4_nlu": ("understanding", "Entendendo a pergunta"),
    "audit": ("auditing", "Auditando a resposta"),
}
_progress: ContextVar[BaseCallbackHandler | None] = ContextVar("progresso_turno", default=None)
register_configure_hook(_progress, inheritable=True)


class Progress(BaseCallbackHandler):
    """Converte o início das etapas e das ferramentas em eventos para o front."""

    def __init__(self, emit_event: Callable[[dict], None]):
        self._emit = emit_event
        self._seen: set[str] = set()

    def _once(self, stage: str, text: str) -> None:
        if stage not in self._seen:
            self._seen.add(stage)
            self._emit({"stage": stage, "text": text})

    def on_chain_start(self, serialized, inputs, *, name: str | None = None, **kwargs) -> None:
        if name in STAGES:
            self._once(*STAGES[name])

    def on_tool_start(self, serialized, input_str, *, name: str | None = None, **kwargs) -> None:
        tool_name = name or (serialized or {}).get("name") or "tool_name"
        self._once("investigating", "Investigando")
        self._emit({"stage": "querying", "text": f"Consultando {tool_label(tool_name)}"})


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
    """Uma sessão do chat (um incidente) e as mensagens trocadas."""

    def __init__(self, session: Session, scenario: dict):
        self.session, self.scenario = session, scenario
        self.title: str | None = None
        self.messages: list[dict] = []
        self.lock = threading.Lock()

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


def _agent_message(response: TurnResponse | None, duration_ms: int, error: str | None) -> dict:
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
    }


def _key_in_env() -> bool:
    from dotenv import load_dotenv

    load_dotenv()
    return bool(os.getenv("OPENAI_API_KEY") or os.getenv("DEEPSEEK_API_KEY"))


def _default_agent() -> Callable[[], Any]:
    """Monta o agente integrado na primeira mensagem (o import do app não exige chave)."""
    lock, stored_value = threading.Lock(), {}

    def get():
        with lock:
            if "agent" not in stored_value:
                from agent.config import choose_llm
                from agent.integrated_agent import build_integrated_agent

                stored_value["agent"] = build_integrated_agent(choose_llm())
            return stored_value["agent"]

    return get


def create_app(
    get_agent: Callable[[], Any] | None = None,
    key_configured: Callable[[], bool] = _key_in_env,
) -> FastAPI:
    get_agent = get_agent or _default_agent()
    scenarios = {c["id"]: c for c in available_scenarios(SCENARIOS_DIR)}
    conversations: dict[str, Conversation] = {}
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

    def _turn(
        conversation: Conversation, text: str, emit_event: Callable[[dict], None] | None
    ) -> dict:
        """Roda um turno do agente (bloqueante) e guarda as duas mensagens na sessão."""
        with conversation.lock:
            conversation.messages.append(
                {"id": str(uuid4()), "role": "engineer", "text": text, "created_at": _now()}
            )
            if conversation.title is None and text != POSTMORTEM_REQUEST:
                conversation.title = text[:60]
            token = _progress.set(Progress(emit_event)) if emit_event else None
            start = time.perf_counter()
            try:
                response, error = get_agent().turn(conversation.session, text), None
            except Exception as exception_value:  # falha inesperada: texto legível, sem pilha
                response, error = None, error_message(exception_value)
            finally:
                if token is not None:
                    _progress.reset(token)
            message = _agent_message(response, int((time.perf_counter() - start) * 1000), error)
            conversation.messages.append(message)
            return message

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
        if key_configured():
            session = get_agent().open_session(request.scenario)
        else:
            session = open_local_session(request.scenario)
        conversation = Conversation(session, scenarios[request.scenario])
        conversations[session.session_id] = conversation
        return conversation.complete()

    @app.get("/api/sessoes/{session_id}")
    def open_session(session_id: str):
        return _conversation(session_id).complete()

    @app.post("/api/sessoes/{session_id}/mensagens")
    def send(session_id: str, request: NewMessage):
        conversation = _conversation(session_id)
        _require_key()
        return _turn(conversation, request.text, None)

    @app.post("/api/sessoes/{session_id}/mensagens/stream")
    async def send_with_steps(session_id: str, request: NewMessage):
        conversation = _conversation(session_id)
        _require_key()
        queue: asyncio.Queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def emit_event(event: dict) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, ("step", event))

        async def work():
            message = await asyncio.to_thread(_turn, conversation, request.text, emit_event)
            await queue.put(("error" if message["error"] else "response", message))

        async def events():
            task = asyncio.create_task(work())
            while True:
                name, data = await queue.get()
                yield f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                if name != "step":
                    break
            await task

        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        return StreamingResponse(events(), media_type="text/event-stream", headers=headers)

    @app.post("/api/sessoes/{session_id}/postmortem")
    def postmortem(session_id: str):
        conversation = _conversation(session_id)
        _require_key()
        return _turn(conversation, POSTMORTEM_REQUEST, None)

    @app.get("/api/sessoes/{session_id}/analise")
    def analysis(session_id: str):
        _conversation(session_id)
        if not key_configured():
            return []
        turns = get_agent().turn_log.list_all(session_id)
        return [t.model_dump(mode="json") for t in turns]

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()
