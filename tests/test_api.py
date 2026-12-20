"""API web (FastAPI) com agente falso: sessões, mensagens, passos por SSE, post-mortem e análise."""

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent.schemas import (
    Audit,
    FixedResponse,
    Hypothesis,
    IncidentAnalysis,
    SuggestedAction,
    TrajectoryStep,
    TurnResponse,
)
from app.main import create_app

ROOT = Path(__file__).resolve().parent.parent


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


class FakeRunner:
    """Mesma fachada do `TurnRunner`: `execute_turn` e `stream_turn` com eventos de um turno."""

    def __init__(self):
        self.messages: list[str] = []

    def _response(self, message: str) -> TurnResponse:
        if "post-mortem" in message:
            fixed = FixedResponse(
                text="# Post-mortem\n\nTexto", layer=2, category="generate_report"
            )
            return TurnResponse(route="fixed", moderation={"status": "ok"}, fixed=fixed)
        return TurnResponse(
            route="investigation",
            moderation={"status": "ok"},
            analysis=_analysis(),
            trajectory=[TrajectoryStep(tool_name="search_logs", duration_ms=7, size=2)],
            audit=Audit(approved=False, reasons=["hora divergente"]),
            warning="Hora divergente",
            findings=[
                {"worker": "observability", "hypothesis": "pool_conexoes", "confidence": 0.8}
            ],
            consensus={
                "outcome": "winner",
                "scoreboard": {"winner": "pool_conexoes", "margin": 0.4},
            },
            tester_verdict={
                "verdict": "approved",
                "hypothesis": "pool_conexoes",
                "checks": [
                    {
                        "description_text": "pool em 100%",
                        "kind": "k",
                        "status": "passed",
                        "evidence": "e",
                    }
                ],
            },
        )

    def _start(self, message: str) -> None:
        self.messages.append(message)
        if "boom" in message:
            raise RuntimeError("timeout ao chamar o modelo\ndetalhe interno")

    async def execute_turn(self, session_id, text):
        self._start(text)
        return self._response(text)

    async def stream_turn(self, session_id, text):
        self._start(text)
        yield {"event": "stage", "data": {"stage": "mask", "node": "mask", "text": "Mascarando"}}
        yield {"event": "stage", "data": {"stage": "router", "node": "router", "text": "Roteando"}}
        yield {
            "event": "delegation",
            "data": {"worker": "observability", "tool": "call_observability"},
        }
        yield {
            "event": "finding",
            "data": {"worker": "observability", "hypothesis": "pool_conexoes"},
        }
        yield {"event": "progress", "data": {"stage": "synthesize", "text": "Escrevendo a análise"}}
        yield {"event": "response", "data": self._response(text).model_dump(mode="json")}


@pytest.fixture
def runner():
    return FakeRunner()


@pytest.fixture
def client(runner):
    return TestClient(create_app(get_runner=lambda scenario: runner, key_configured=lambda: True))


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
    assert body["cause_status"] == {"status": "asserted", "label": "confirmada pelo Testador"}
    assert body["consensus"]["winner"] == "pool_conexoes"
    assert (
        body["tester"]["verdict"] == "approved" and body["tester"]["checks"][0]["label"] == "passou"
    )
    assert body["findings"][0]["label"] == "Observabilidade" and body["pause"] is None
    assert "**Testador:** aprovou a hipótese" in body["text"]
    opened = client.get(f"/api/sessoes/{session['id']}").json()
    assert [m["role"] for m in opened["messages"]] == ["engineer", "agent"]
    assert opened["title"] == "por que o 500?"


def test_empty_message_rejected(client):
    session = _new(client)
    url = f"/api/sessoes/{session['id']}/mensagens"
    assert client.post(url, json={"text": "   "}).status_code == 422


def test_stream_sends_the_graph_events_and_the_response(client):
    session = _new(client)
    with client.stream(
        "POST", f"/api/sessoes/{session['id']}/mensagens/stream", json={"text": "e o banco?"}
    ) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        text = response.read().decode()
    events = _events(text)
    assert [name for name, _ in events] == [
        "stage",
        "stage",
        "delegation",
        "finding",
        "progress",
        "response",
    ]
    assert events[0][1]["text"] == "Mascarando"
    assert events[2][1]["worker"] == "observability"
    final = events[-1][1]
    assert final["response"]["warning"] == "Hora divergente"
    assert [d["worker"] for d in final["delegations"]] == ["observability"]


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


def test_postmortem_on_request(client, runner):
    session = _new(client)
    body = client.post(f"/api/sessoes/{session['id']}/postmortem").json()
    assert "post-mortem" in runner.messages[-1]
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


def test_without_key_refuses_message_with_readable_warning(runner):
    client = TestClient(
        create_app(get_runner=lambda scenario: runner, key_configured=lambda: False)
    )
    assert client.get("/api/estado").json()["key_configured"] is False
    session = _new(client)
    response = client.post(f"/api/sessoes/{session['id']}/mensagens", json={"text": "oi"})
    assert response.status_code == 503
    assert "OPENAI_API_KEY" in response.json()["detail"]
    assert runner.messages == []


def test_front_without_cache_to_avoid_running_old_js(client):
    for path in ("/", "/static/app.js"):
        assert client.get(path).headers["cache-control"] == "no-cache"


def test_message_brings_questions_and_gaps(client):
    session = _new(client)
    body = client.post(f"/api/sessoes/{session['id']}/mensagens", json={"text": "p"}).json()
    assert body["questions"] == [] and body["gaps"] == []
    assert "investigated" in body and body["investigated"] == ["logs da loja"]


def test_front_calls_only_defined_functions():
    """Regressão: uma edição apagou `verdictChip` e o cartão quebrava ao desenhar."""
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
        "icon",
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


def test_default_scenario_comes_from_scenario_variable(runner, monkeypatch):
    monkeypatch.setenv("CENARIO", "rate_limit")
    client = TestClient(create_app(get_runner=lambda scenario: runner, key_configured=lambda: True))
    assert client.get("/api/estado").json()["default_scenario"] == "rate_limit"
    monkeypatch.setenv("CENARIO", "nao_existe")
    client = TestClient(create_app(get_runner=lambda scenario: runner, key_configured=lambda: True))
    assert client.get("/api/estado").json()["default_scenario"] is None


# --- grafo multiagente de verdade (modelos falsos): pausa humana pela interface ---


@pytest.fixture
def graph_client(tmp_path):
    from agent.multiagent.adapters.langgraph.execution import TurnRunner
    from tests.stream_fakes import pool_graph

    runner = TurnRunner(pool_graph(tmp_path))
    return TestClient(create_app(get_runner=lambda scenario: runner, key_configured=lambda: True))


def _stream(client, session_id, text) -> list[tuple[str, dict]]:
    with client.stream(
        "POST", f"/api/sessoes/{session_id}/mensagens/stream", json={"text": text}
    ) as response:
        return _events(response.read().decode())


def test_pause_is_shown_as_a_message_with_its_options(graph_client):
    session = _new(graph_client)
    events = _stream(graph_client, session["id"], "erro na pedidos-api")
    names = [name for name, _ in events]
    assert "delegation" in names and "finding" in names and names[-2:] == ["pause", "response"]
    assert events[-2][1]["options"] == ["hint", "close"]
    message = events[-1][1]
    assert message["response"]["route"] == "pause"
    assert message["pause"]["options"] == ["hint", "close"]
    assert "encerrar" in message["text"] and "auditada" not in message["text"]
    assert message["findings"] and message["tester"]["verdict"] == "rejected"


def test_next_message_answers_the_pause_and_closes_the_analysis(graph_client):
    session = _new(graph_client)
    _stream(graph_client, session["id"], "erro na pedidos-api")
    events = _stream(graph_client, session["id"], "encerrar")
    assert "pause" not in [name for name, _ in events]
    message = events[-1][1]
    assert message["response"]["route"] == "investigation"
    assert message["cause_status"]["status"] == "inconclusive"
    assert message["gaps"]  # as lacunas da análise inconclusiva chegam ao front
    opened = graph_client.get(f"/api/sessoes/{session['id']}").json()
    assert [m["role"] for m in opened["messages"]] == ["engineer", "agent", "engineer", "agent"]
    assert opened["service"] == "pedidos-api"


def test_unrelated_text_repeats_the_pause_question(graph_client):
    session = _new(graph_client)
    graph_client.post(
        f"/api/sessoes/{session['id']}/mensagens", json={"text": "erro na pedidos-api"}
    )
    body = graph_client.post(
        f"/api/sessoes/{session['id']}/mensagens", json={"text": "talvez"}
    ).json()
    assert body["response"]["route"] == "pause"
    assert body["text"].startswith("Não entendi a resposta.")


def test_blocked_output_reaches_the_client_as_the_fixed_text(tmp_path):
    from agent.multiagent.adapters.langgraph.execution import TurnRunner
    from tests.entry_fakes import FakeOutputGuardrail
    from tests.stream_fakes import gateway_graph

    graph = gateway_graph(tmp_path, output_guardrail=FakeOutputGuardrail(is_safe=False))
    runner = TurnRunner(graph)
    client = TestClient(create_app(get_runner=lambda scenario: runner, key_configured=lambda: True))
    session = _new(client)
    streamed = _stream(client, session["id"], "erro na pagamentos-api")[-1][1]
    body = client.post(
        f"/api/sessoes/{session['id']}/mensagens", json={"text": "erro na pagamentos-api"}
    ).json()
    for message in (streamed, body):
        assert message["response"]["route"] == "fixed"
        assert message["response"]["fixed"]["category"] == "output_blocked"
        assert message["response"]["analysis"] is None and message["findings"] == []


class SlowRunner:
    """Turno lento: o cliente desiste depois do primeiro evento e o turno continua."""

    async def stream_turn(self, session_id, text):
        yield {"event": "stage", "data": {"stage": "mask", "node": "mask", "text": "Mascarando"}}
        await asyncio.sleep(0.2)
        fixed = FixedResponse(text="Oi!", layer=2, category="greeting")
        response = TurnResponse(route="fixed", moderation={"status": "ok"}, fixed=fixed)
        yield {"event": "response", "data": response.model_dump(mode="json")}


def test_client_disconnect_does_not_leave_the_turn_open(runner):
    client = TestClient(
        create_app(get_runner=lambda scenario: SlowRunner(), key_configured=lambda: True)
    )
    session = _new(client)
    body = json.dumps({"text": "oi"}).encode()
    scope = {
        "type": "http",
        "method": "POST",
        "path": f"/api/sessoes/{session['id']}/mensagens/stream",
        "headers": [(b"content-type", b"application/json")],
        "query_string": b"",
        "scheme": "http",
        "http_version": "1.1",
        "server": ("test", 80),
        "client": ("test", 1),
        "root_path": "",
    }

    async def drive() -> list[str]:
        first_event, requested = asyncio.Event(), False

        async def receive():
            nonlocal requested
            if not requested:
                requested = True
                return {"type": "http.request", "body": body, "more_body": False}
            await first_event.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body" and b"event: stage" in message["body"]:
                first_event.set()

        await client.app(scope, receive, send)
        for _ in range(50):  # o turno segue sem o cliente
            opened = (await asyncio.to_thread(client.get, f"/api/sessoes/{session['id']}")).json()
            if len(opened["messages"]) == 2:
                break
            await asyncio.sleep(0.05)
        return [m["role"] for m in opened["messages"]]

    assert asyncio.run(drive()) == ["engineer", "agent"]
    assert client.get(f"/api/sessoes/{session['id']}").json()["turns"] == 1


def test_front_pause_buttons_only_on_the_open_question_with_a_title_per_reason():
    js = (ROOT / "app" / "static" / "app.js").read_text()
    assert "button.disabled = !open;" in js and "function isOpenPause(message)" in js
    assert "messages[messages.length - 1] === message" in js
    assert 'record_cause: "Confirme a gravação."' in js
    assert 'PAUSE_TITLE[pause.reason] || "Preciso de uma decisão sua."' in js
    assert '"token"' not in js and '"progress"' in js
