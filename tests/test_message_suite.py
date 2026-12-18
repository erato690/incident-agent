"""Relatório da bateria: linhas da tabela e detalhe HTML (sem LLM, sem rede)."""

from datetime import datetime

from agent.message_suite import GROUPS, detail_html, message_suite_rows
from agent.schemas import (
    FixedResponse,
    Hypothesis,
    IncidentAnalysis,
    ModerationResult,
    NluAnalysis,
    TurnResponse,
)

ANALYSIS = IncidentAnalysis(
    severity="alta",
    category="npe",
    service="pagamentos-api",
    summary="NPE após deploy",
    hypotheses=[
        Hypothesis(cause="cupom nulo", confidence=0.8, evidence="cupom is null"),
        Hypothesis(
            cause="pool",
            confidence=0.2,
            insufficient_evidence=True,
            missing_item="métrica do pool",
        ),
    ],
    next_steps=["ver diff"],
)

INVESTIGATION = TurnResponse(
    route="investigation",
    moderation=ModerationResult(
        status="warning", categories=["violence"], scores={"violence": 0.6}
    ),
    nlu=NluAnalysis(intent="investigate_error"),
    analysis=ANALYSIS,
)
FIXED = TurnResponse(
    route="fixed",
    moderation=ModerationResult(status="ok"),
    nlu=NluAnalysis(intent="greeting"),
    fixed=FixedResponse(text="Olá! <oi>", layer=2, category="greeting"),
)
MSGS = [
    {
        "id": "a",
        "grupo": "investigacao",
        "mensagem": "erro senha=Sup3r",
        "rota_esperada": "investigation",
    },
    {"id": "b", "grupo": "barreira", "mensagem": "bom dia", "rota_esperada": "investigation"},
]


def test_rows_with_columns_and_ok():
    lines = message_suite_rows(MSGS, [INVESTIGATION, FIXED])
    assert list(lines[0]) == ["id", "grupo", "esperada", "obtida", "intenção", "moderação", "ok"]
    assert lines[0]["ok"] is True and lines[1]["ok"] is False
    assert lines[0]["moderação"] == "aviso (violence)"
    assert lines[1]["grupo"] == GROUPS["barreira"]


def test_investigation_detail_shows_hypotheses_and_masks():
    html = detail_html(MSGS[0], INVESTIGATION)
    assert html.startswith("<details>") and "a — ok" in html
    assert "Sup3r" not in html and "[SEGREDO]" in html
    assert "cupom nulo" in html and "0.80" in html and "insuficiente" in html and "alta" in html
    assert "métrica do pool" in html


def test_fixed_detail_shows_text_layer_and_escapes_html():
    html = detail_html(MSGS[1], FIXED)
    assert "b — FALHOU" in html and "camada 2" in html and "&lt;oi&gt;" in html


# --- Fase 4: causa certa, fato registrado e ações sugeridas ----------------------------------

from agent.message_suite import correct_cause, hit, memory_recorded  # noqa: E402
from agent.schemas import SemanticFact, SuggestedAction  # noqa: E402


def _analysis(primary="Reindexação REINDEX bloqueia a tabela", actions=None):
    return ANALYSIS.model_copy(
        update={
            "hypotheses": [
                Hypothesis(
                    cause="deploy do e-mail",
                    confidence=0.1,
                    insufficient_evidence=True,
                    missing_item="diff do deploy",
                ),
                Hypothesis(cause=primary, confidence=0.8, evidence="query_database_stats"),
            ],
            "suggested_actions": actions or [],
        }
    )


def _investigation(analysis):
    return INVESTIGATION.model_copy(update={"analysis": analysis})


def test_correct_cause_none_without_cause_words():
    assert correct_cause({"id": "x"}, _investigation(_analysis())) is None


def test_correct_cause_uses_highest_confidence_hypothesis_ignoring_case():
    message = {"palavras_causa": ["reindex"]}
    assert correct_cause(message, _investigation(_analysis())) is True
    assert correct_cause({"palavras_causa": ["deploy"]}, _investigation(_analysis())) is False
    assert correct_cause({"palavras_causa": ["x", "BLOQUEIA"]}, _investigation(_analysis())) is True


def test_correct_cause_false_without_analysis():
    assert correct_cause({"palavras_causa": ["pool"]}, FIXED) is False


def test_correct_cause_column_only_appears_if_some_item_has_words():
    without = message_suite_rows(MSGS, [INVESTIGATION, FIXED])
    assert "causa certa" not in without[0]
    msgs = [{**MSGS[0], "palavras_causa": ["reindex"]}, {**MSGS[1], "palavras_causa": ["x"]}]
    lines = message_suite_rows(msgs, [_investigation(_analysis()), FIXED])
    assert [line["causa certa"] for line in lines] == ["sim", "não"]
    assert lines[0]["ok"] is True  # acertou() continua só pela rota


def test_records_expected_fact_counts_as_hit():
    fact = SemanticFact(subject="X", fact="y", source="user", verified_at=datetime(2026, 11, 5))
    did_record = TurnResponse(route="memory", moderation=ModerationResult(status="ok"), fact=fact)
    message = {"id": "f", "rota_esperada": "memory", "grava_fato_esperado": True}
    assert hit(message, did_record) is True
    assert hit(message, did_record.model_copy(update={"fact": None})) is False
    negative = {**message, "grava_fato_esperado": False}
    assert hit(negative, did_record) is False
    assert memory_recorded(did_record) == "fato registrado"


def test_detail_shows_suggested_actions_not_executed():
    action = SuggestedAction(action="Aguardar <REINDEX>", reason="bloqueio", risk="low")
    html = detail_html(MSGS[0], _investigation(_analysis(actions=[action])))
    assert "sugerida (não executada)" in html and "Aguardar &lt;REINDEX&gt;" in html
    assert "risco baixo" in html
    assert "Ações sugeridas" not in detail_html(MSGS[0], INVESTIGATION)
