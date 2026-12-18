"""API web (FastAPI) com agente falso: sessões, mensagens, passos por SSE, post-mortem e análise."""

import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.runnables import RunnableLambda
from langchain_core.tools import tool

from agent.conversation import open_session
from agent.schemas import (
    Audit,
    FixedResponse,
    Hypothesis,
    IncidentAnalysis,
    SuggestedAction,
    TrajectoryStep,
    TurnResponse,
)
from agent.turn_log import TurnLog, TurnLogEntry
from app.main import create_app


@tool
def search_logs(service: str) -> str:
    """Logs falsos."""
    return "ok"


def _analysis() -> IncidentAnalysis:
    return IncidentAnalysis(
        severity="alta",
        category="banco",
        summary="Timeouts no pedidos-api.",
        hypotheses=[
            Hypothesis(cause="Deploy v3.2.1", confidence=0.8, evidence="deploy às 13:40"),
            Hypothesis(
                cause="Pool",
                confidence=0.3,
                insufficient_evidence=True,
                missing_item="métricas do pool",
            ),
        ],
        next_steps=["Verificar deploy"],
        suggested_actions=[SuggestedAction(action="Reverter", reason="Coincide.", risk="medium")],
    )


class FakeAgent:
    """Mesma fachada do IntegratedAgent; passa por runnables nomeados como o pipeline real."""

    def __init__(self):
        self.turn_log = TurnLog()
        self.messages: list[str] = []

    def open_session(self, scenario, incident_id=None):
        return open_session(scenario)

    def turn(self, session, message):
        self.messages.append(message)
        if "boom" in message:
            raise RuntimeError("timeout ao chamar o modelo\ndetalhe interno")
        RunnableLambda(lambda x: x).with_config(run_name="step1_mask").invoke(1)
        RunnableLambda(lambda x: x).with_config(run_name="step4_nlu").invoke(1)
        search_logs.invoke({"service": "pedidos-api"})
        RunnableLambda(lambda x: x).with_config(run_name="audit").invoke(1)
        if "post-mortem" in message:
            fixed = FixedResponse(
                text="# Post-mortem\n\nTexto", layer=2, category="generate_report"
            )
            response = TurnResponse(route="fixed", moderation={"status": "ok"}, fixed=fixed)
        else:
            response = TurnResponse(
                route="investigation",
                moderation={"status": "ok"},
                analysis=_analysis(),
                trajectory=[TrajectoryStep(tool_name="search_logs", duration_ms=7, size=2)],
                audit=Audit(approved=False, reasons=["hora divergente"]),
                warning="Hora divergente",
            )
        self.turn_log.add(TurnLogEntry.from_response(session.session_id, message, response, 50))
        return response


@pytest.fixture
def agent():
    return FakeAgent()


@pytest.fixture
def client(agent):
    return TestClient(create_app(get_agent=lambda: agent, key_configured=lambda: True))


def _new(client, scenario="pool_esgotado") -> dict:
    response = client.post("/api/sessoes", json={"scenario": scenario})
    assert response.status_code == 201
    return response.json()


def _events(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def test_home_page_and_static_files(client):
    page = client.get("/")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert "Nova conversa" in page.text
    assert client.get("/static/app.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_state_and_scenarios(client):
    state_data = client.get("/api/estado").json()
    assert state_data["key_configured"] is True
    ids = {c["id"] for c in client.get("/api/cenarios").json()}
    assert "banco_lento_com_deploy" in ids


def test_create_list_and_open_session(client):
    created = _new(client)
    assert created["scenario"] == "pool_esgotado" and created["messages"] == []
    assert created["service"] is None  # a sessão nasce sem serviço; o agente o descobre
    entries = client.get("/api/sessoes").json()
    assert [s["id"] for s in entries] == [created["id"]]
    opened = client.get(f"/api/sessoes/{created['id']}").json()
    assert opened["id"] == created["id"]
    assert client.get("/api/sessoes/nao-existe").status_code == 404


def test_unknown_scenario_rejected(client):
    assert client.post("/api/sessoes", json={"scenario": "x"}).status_code == 422


def test_send_message_returns_structured_response(client):
    session = _new(client)
    body = client.post(
        f"/api/sessoes/{session['id']}/mensagens", json={"text": "por que o 500?"}
    ).json()
    assert body["role"] == "agent"
    response = body["response"]
    assert response["analysis"]["hypotheses"][0]["cause"] == "Deploy v3.2.1"
    assert response["analysis"]["suggested_actions"][0]["status"] == "sugerida (não executada)"
    assert response["warning"] == "Hora divergente"
    assert body["missing_data_items"] == []  # dado da hipótese secundária não vira pergunta
    assert body["sources"] == ["logs da loja"]
    assert "Deploy v3.2.1" in body["text"]
    opened = client.get(f"/api/sessoes/{session['id']}").json()
    assert [m["role"] for m in opened["messages"]] == ["engineer", "agent"]
    assert opened["title"] == "por que o 500?"


def test_empty_message_rejected(client):
    session = _new(client)
    url = f"/api/sessoes/{session['id']}/mensagens"
    assert client.post(url, json={"text": "   "}).status_code == 422


def test_stream_shows_real_steps_and_response(client):
    session = _new(client)
    with client.stream(
        "POST", f"/api/sessoes/{session['id']}/mensagens/stream", json={"text": "e o banco?"}
    ) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        text = response.read().decode()
    events = _events(text)
    steps = [data["stage"] for name, data in events if name == "step"]
    assert steps == ["masking", "understanding", "investigating", "querying", "auditing"]
    query = next(d for n, d in events if n == "step" and d["stage"] == "querying")
    assert query["text"] == "Consultando logs da loja"
    assert events[-1][0] == "response"
    assert events[-1][1]["response"]["warning"] == "Hora divergente"


def test_agent_error_becomes_readable_text(client):
    session = _new(client)
    body = client.post(f"/api/sessoes/{session['id']}/mensagens", json={"text": "boom"}).json()
    assert body["role"] == "agent" and body["response"] is None
    assert "RuntimeError: timeout ao chamar o modelo" in body["error"]
    assert "detalhe interno" not in body["error"]
    with client.stream(
        "POST", f"/api/sessoes/{session['id']}/mensagens/stream", json={"text": "boom"}
    ) as response:
        events = _events(response.read().decode())
    assert events[-1][0] == "error" and "RuntimeError" in events[-1][1]["error"]


def test_postmortem_on_request(client, agent):
    session = _new(client)
    body = client.post(f"/api/sessoes/{session['id']}/postmortem").json()
    assert "post-mortem" in agent.messages[-1]
    assert body["response"]["fixed"]["category"] == "generate_report"


def test_session_analysis(client):
    session = _new(client)
    other = _new(client, "rate_limit")
    client.post(f"/api/sessoes/{session['id']}/mensagens", json={"text": "p1"})
    client.post(f"/api/sessoes/{other['id']}/mensagens", json={"text": "p2"})
    turns = client.get(f"/api/sessoes/{session['id']}/analise").json()
    assert [t["question"] for t in turns] == ["p1"]
    assert turns[0]["audit_approved"] is False
    assert turns[0]["trajectory"][0]["tool_name"] == "search_logs"


def test_without_key_refuses_message_with_readable_warning(agent):
    client = TestClient(create_app(get_agent=lambda: agent, key_configured=lambda: False))
    assert client.get("/api/estado").json()["key_configured"] is False
    session = _new(client)
    response = client.post(f"/api/sessoes/{session['id']}/mensagens", json={"text": "oi"})
    assert response.status_code == 503
    assert "OPENAI_API_KEY" in response.json()["detail"]
    assert agent.messages == []


def test_front_without_cache_to_avoid_running_old_js(client):
    for path in ("/", "/static/app.js"):
        assert client.get(path).headers["cache-control"] == "no-cache"


def test_message_brings_questions_and_gaps(client):
    session = _new(client)
    body = client.post(f"/api/sessoes/{session['id']}/mensagens", json={"text": "p"}).json()
    assert body["questions"] == [] and body["gaps"] == []
    assert "investigated" in body and body["investigated"] == ["logs da loja"]


def test_front_calls_only_defined_functions():
    """Regressão: uma edição apagou `chipVeredito` e o cartão quebrava ao desenhar."""
    import re
    from pathlib import Path

    js = (Path(__file__).resolve().parent.parent / "app" / "static" / "app.js").read_text()
    defined = set(re.findall(r"function\s+(\w+)\s*\(", js))
    defined |= set(re.findall(r"(?:const|let)\s+(\w+)\s*=\s*(?:async\s*)?\(", js))
    calls = set(re.findall(r"(?<![\w.$])([a-z]\w*)\(", js))
    for parameters in re.findall(r"function\s+\w+\s*\(([^)]*)\)", js):  # parâmetros (callbacks)
        defined |= {p.split("=")[0].strip() for p in parameters.split(",") if p.strip()}
    native = {
        "fetch",
        "setTimeout",
        "matchMedia",
        "requestAnimationFrame",
        "el",
        "icone",
        "chip",
        "if",
        "for",
        "while",
        "switch",
        "catch",
        "function",
        "return",
        "typeof",
        "async",
        "await",
        "new",
        "parseInt",
        "encodeURIComponent",
        "String",
        "Number",
        "Boolean",
    }
    still_missing = sorted(n for n in calls - defined - native if n not in js.split("=>")[0])
    still_missing = [n for n in still_missing if not re.search(rf"\b{n}\s*=", js)]
    assert not still_missing, still_missing


def test_default_scenario_comes_from_scenario_variable(agent, monkeypatch):
    monkeypatch.setenv("CENARIO", "rate_limit")
    client = TestClient(create_app(get_agent=lambda: agent, key_configured=lambda: True))
    assert client.get("/api/estado").json()["default_scenario"] == "rate_limit"
    monkeypatch.setenv("CENARIO", "nao_existe")
    client = TestClient(create_app(get_agent=lambda: agent, key_configured=lambda: True))
    assert client.get("/api/estado").json()["default_scenario"] is None
