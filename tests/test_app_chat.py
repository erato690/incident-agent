"""Funções puras de apoio à API do chat (sem chave)."""

from agent.schemas import (
    Audit,
    Hypothesis,
    IncidentAnalysis,
    NluAnalysis,
    TrajectoryStep,
    TurnResponse,
)
from app.formatting import (
    error_message,
    missing_data_items,
    queried_sources,
    tool_label,
)


def _response(**fields) -> TurnResponse:
    return TurnResponse.model_validate(
        {"route": "investigation", "moderation": {"status": "ok"}, **fields}
    )


def _analysis(missing: str | None = None) -> IncidentAnalysis:
    return IncidentAnalysis(
        severity="critica",
        category="banco",
        summary="r",
        hypotheses=[
            Hypothesis(cause="a", confidence=0.8, evidence="e"),
            Hypothesis(
                cause="b",
                confidence=0.2,
                evidence=None if missing else "e2",
                insufficient_evidence=missing is not None,
                missing_item=missing,
            ),
        ],
        next_steps=["p"],
    )


def test_missing_data_only_from_nlu_and_main():
    nlu = NluAnalysis.model_construct(missing_data="Nome do serviço afetado")
    response = _response(analysis=_analysis("métricas do pool"))
    response.nlu = nlu
    # o dado da hipótese secundária não vira pergunta; o do NLU sim
    assert missing_data_items(response) == ["Nome do serviço afetado"]
    assert missing_data_items(_response(analysis=_analysis("métricas do pool"))) == []


def test_sources_and_steps():
    steps = [
        TrajectoryStep(tool_name="search_logs", duration_ms=5, size=1),
        TrajectoryStep(tool_name="search_logs", duration_ms=6, size=1, fallback=True),
        TrajectoryStep(tool_name="x", duration_ms=1, size=1, error="falhou"),
    ]
    assert queried_sources(_response(trajectory=steps)) == ["logs da loja", "x"]
    assert tool_label("query_sql") == "histórico de incidentes (SQL)"


def test_error_message_first_line_only():
    text = error_message(RuntimeError("timeout\nlinha 2"))
    assert "RuntimeError: timeout" in text and "linha 2" not in text


def test_copied_text_seal_brings_verdict():
    from app.formatting import audit_badge

    response = _response(audit=Audit(approved=False, verdict="refutes"))
    assert audit_badge(response) == "auditada: reprovada (veredito: refuta)"


def _analysis_with_data(datum, insufficient=True):
    return IncidentAnalysis(
        severity="alta",
        category="c",
        summary="r",
        hypotheses=[
            Hypothesis(
                cause="a",
                confidence=0.5,
                evidence=None if insufficient else "e",
                insufficient_evidence=insufficient,
                missing_item=datum,
            ),
            Hypothesis(cause="b", confidence=0.1, evidence="e2"),
        ],
        next_steps=["p"],
    )


def test_questions_separate_data_from_wiki_fact_and_gaps():
    from app.formatting import gaps, questions

    wiki = TrajectoryStep(
        tool_name="query_wiki",
        duration_ms=1,
        size=1,
        observation="NÃO ENCONTRADO: pergunte ao engenheiro o limite do provedor de SMS",
    )
    response = _response(
        analysis=_analysis_with_data("limite contratado com o provedor de SMS"), trajectory=[wiki]
    )
    assert questions(response) == [
        {"text": "limite contratado com o provedor de SMS", "kind": "fact"}
    ]
    nlu = _response(analysis=_analysis_with_data(None, insufficient=False))
    nlu.nlu = NluAnalysis.model_construct(missing_data="qual serviço foi afetado")
    assert questions(nlu) == [{"text": "qual serviço foi afetado", "kind": "datum"}]
    gap = _response(analysis=_analysis_with_data("Lacuna: uso do disco (nenhuma ferramenta traz)"))
    assert questions(gap) == [] and gaps(gap) == ["uso do disco (nenhuma ferramenta traz)"]


def test_cause_to_confirm_only_on_postmortem_request_without_confirmation():
    from agent.multiagent.adapters.langgraph.writing import (
        CATEGORY_WITHOUT_CONFIRMATION,
        NO_CONFIRMATION_TEXT,
    )
    from agent.schemas import FixedResponse
    from app.formatting import cause_to_confirm

    text = NO_CONFIRMATION_TEXT.format(cause="pool_max de 20 para 10", confidence=0.9, evidence="e")
    request = _response(
        route="fixed",
        fixed=FixedResponse(text=text, layer=2, category=CATEGORY_WITHOUT_CONFIRMATION),
    )
    assert cause_to_confirm(request) == "pool_max de 20 para 10"
    other = _response(route="fixed", fixed=FixedResponse(text="Olá", layer=1, category="greeting"))
    assert cause_to_confirm(other) is None


def test_copied_text_and_api_bring_four_techniques():
    from agent.schemas import CoherenceVerdict, TrajectoryCheck
    from app.formatting import response_markdown, techniques

    audit = Audit(
        approved=True,
        verdict="supports",
        trajectory=TrajectoryCheck(items=[], approved=True),
        coherence=CoherenceVerdict(verdict="supports", is_coherent=True, justification="j"),
    )
    response = _response(analysis=_analysis(), audit=audit)
    assert [t["technique"] for t in techniques(response)][0] == "Auditoria de trajetória"
    text = response_markdown(response)
    assert "Auditoria de trajetória: ok" in text and "Inferência lógica (NLI): ok" in text
