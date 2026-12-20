"""Testes da interface: formatação pura (sem chave) e compilação do app web."""

import json
import py_compile
from pathlib import Path

from agent.schemas import (
    Audit,
    FixedResponse,
    Hypothesis,
    IncidentAnalysis,
    SuggestedAction,
    TrajectoryStep,
    TurnResponse,
)
from agent.turn_log import TurnLogEntry
from app.formatting import available_scenarios, response_markdown, turn_log_rows

ROOT = Path(__file__).resolve().parent.parent


def _analysis() -> IncidentAnalysis:
    return IncidentAnalysis(
        severity="alta",
        category="banco",
        summary="Timeouts no pedidos-api.",
        hypotheses=[
            Hypothesis(cause="Deploy v3.2.1", confidence=0.8, evidence="deploy às 15:40"),
            Hypothesis(cause="Pool esgotado", confidence=0.3, evidence="pool=0"),
        ],
        next_steps=["Verificar deploy"],
        suggested_actions=[
            SuggestedAction(
                action="Reverter o deploy", reason="Coincide com o início", risk="medium"
            )
        ],
    )


def _response(**fields) -> TurnResponse:
    base = {"route": "investigation", "moderation": {"status": "ok"}}
    return TurnResponse.model_validate({**base, **fields})


def test_markdown_approved_analysis():
    text = response_markdown(_response(analysis=_analysis(), audit=Audit(approved=True)))
    assert "alta" in text and "Deploy v3.2.1" in text and "80%" in text
    assert "deploy às 15:40" in text
    assert "Reverter o deploy (sugerida, não executada)" in text
    assert "auditada: aprovada" in text


def test_markdown_warning_and_rejected():
    text = response_markdown(
        _response(
            analysis=_analysis(),
            warning="Hora divergente",
            audit=Audit(approved=False, reasons=["hora"]),
        )
    )
    assert text.startswith("> **ATENÇÃO:** Hora divergente")
    assert "auditada: reprovada" in text


def test_markdown_fixed_and_error():
    fixed = response_markdown(
        _response(route="fixed", fixed=FixedResponse(text="Olá!", layer=1, category="greeting"))
    )
    assert "Olá!" in fixed and "não auditada" in fixed
    error = response_markdown(_response(route="error", error="falhou"))
    assert "**Erro:** falhou" in error


def test_turn_log_rows():
    log_entry = TurnLogEntry(
        session_id="abcdef123456",
        question="p",
        route="investigation",
        response="r",
        tools=["search_logs", "query_database_stats"],
        audit_approved=False,
        duration_ms=1200,
        trajectory=[TrajectoryStep(tool_name="search_logs", duration_ms=5, size=10)],
    )
    line = turn_log_rows([log_entry])[0]
    assert line["sessão"] == "abcdef12"
    assert line["ferramentas"] == "search_logs, query_database_stats"
    assert line["auditoria"] == "reprovada" and line["duração (ms)"] == 1200
    assert len(line["hora"]) == 8


def test_available_scenarios(tmp_path):
    (tmp_path / "a.json").write_text(
        json.dumps({"cenario": {"id": "a", "titulo": "Zeta", "servico": "s"}}), encoding="utf-8"
    )
    (tmp_path / "b.json").write_text(
        json.dumps({"cenario": {"id": "b", "titulo": "Alfa", "servico": "s"}}), encoding="utf-8"
    )
    assert [c["id"] for c in available_scenarios(tmp_path)] == ["b", "a"]


def test_real_scenarios():
    ids = {c["id"] for c in available_scenarios(ROOT / "dados_dummy" / "cenarios")}
    assert "banco_lento_com_deploy" in ids


def test_web_app_compiles():
    py_compile.compile(str(ROOT / "app" / "main.py"), doraise=True)


def test_app_without_key_shows_warning():
    from fastapi.testclient import TestClient

    from app.main import create_app

    client = TestClient(create_app(get_runner=lambda scenario: None, key_configured=lambda: False))
    session = client.post("/api/sessoes", json={"scenario": "rate_limit"}).json()
    response = client.post(f"/api/sessoes/{session['id']}/mensagens", json={"text": "oi"})
    assert response.status_code == 503 and "OPENAI_API_KEY" in response.json()["detail"]
