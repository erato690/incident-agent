from datetime import datetime

import pytest
from pydantic import ValidationError

from agent.schemas import (
    ActionList,
    Hypothesis,
    IncidentAnalysis,
    InvestigationResult,
    ModerationResult,
    NluAnalysis,
    SemanticFact,
    SuggestedAction,
    TrajectoryStep,
    TurnContext,
    TurnResponse,
)


def _hyp(cause="a", confidence=0.5, **options):
    return Hypothesis(cause=cause, confidence=confidence, evidence="snippet", **options)


def _three(**options):
    if options.get("insufficient_evidence"):
        options.setdefault("missing_item", "log do pool")
    return [_hyp("a", 0.2, **options), _hyp("b", 0.9, **options), _hyp("c", 0.5, **options)]


def _analysis(**options):
    base = dict(
        severity="alta",
        category="null_pointer",
        service="pagamentos-api",
        summary="r",
        hypotheses=_three(),
        next_steps=["ver logs"],
    )
    base.update(options)
    return IncidentAnalysis(**base)


def test_nlu_rejects_invalid_intent():
    with pytest.raises(ValidationError):
        NluAnalysis(intent="dancar")


def test_nlu_accepts_valid_intent():
    assert NluAnalysis(intent="investigate_error").service is None


def test_hypothesis_rejects_empty_evidence():
    with pytest.raises(ValidationError):
        Hypothesis(cause="x", confidence=0.5, evidence="  ")


@pytest.mark.parametrize("confidence", [-0.1, 1.1])
def test_hypothesis_rejects_confidence_out_of_range(confidence):
    with pytest.raises(ValidationError):
        Hypothesis(cause="x", confidence=confidence, evidence="snippet")


def test_analysis_requires_next_steps():
    with pytest.raises(ValidationError):
        _analysis(next_steps=[])


@pytest.mark.parametrize("quantity", [0, 4])
def test_analysis_rejects_none_or_more_than_three_hypotheses(quantity):
    hypotheses = [_hyp(str(index), 0.1 * (index + 1)) for index in range(quantity)]
    with pytest.raises(ValidationError):
        _analysis(hypotheses=hypotheses)


@pytest.mark.parametrize("quantity", [1, 2, 3])
def test_analysis_accepts_one_to_three_hypotheses(quantity):
    # 1 é aceita na validação (pergunta aberta sem causa), mas o modelo é instruído a dar 2 ou 3
    hypotheses = [_hyp(str(index), 0.1 * (index + 1)) for index in range(quantity)]
    assert len(_analysis(hypotheses=hypotheses).hypotheses) == quantity


def test_hypotheses_sorted_by_confidence():
    assert [hypothesis.cause for hypothesis in _analysis().hypotheses] == ["b", "c", "a"]


def test_insufficient_evidence_per_hypothesis_defaults_false():
    assert _hyp().insufficient_evidence is False


def test_insufficient_evidence_of_analysis_only_if_all_marked():
    assert _analysis().insufficient_evidence is False
    hypotheses = _three()
    hypotheses[0] = _hyp("a", 0.2, insufficient_evidence=True, missing_item="métrica do pool")
    assert _analysis(hypotheses=hypotheses).insufficient_evidence is False
    assert _analysis(hypotheses=_three(insufficient_evidence=True)).insufficient_evidence is True


def test_insufficient_evidence_outside_validation_schema():
    assert "insufficient_evidence" not in IncidentAnalysis.model_json_schema()["properties"]


# Saída real do modelo (execução com a OpenAI): a 3ª hipótese veio com
# evidencia_insuficiente=true e SEM o campo "evidencia", o que quebrava a validação.
REAL_JSON_WITHOUT_EVIDENCE = {
    "severity": "alta",
    "category": "dependencia_externa",
    "service": "pagamentos-api",
    "summary": "Timeouts ao chamar o gateway PagaFácil, que está com falha geral.",
    "hypotheses": [
        {
            "cause": "Gateway de pagamento PagaFácil fora do ar",
            "confidence": 0.9,
            "evidence": "A status page da PagaFácil mostra 'Major outage' desde 09:05",
            "insufficient_evidence": False,
        },
        {
            "cause": "Timeout de leitura curto demais no cliente HTTP",
            "confidence": 0.3,
            "evidence": "java.net.SocketTimeoutException: Read timed out",
            "insufficient_evidence": False,
        },
        {
            "cause": "Possível aumento de carga no pagamentos-api",
            "confidence": 0.1,
            "insufficient_evidence": True,
            "missing_item": "taxa de requisições por minuto",
        },
    ],
    "next_steps": ["Acompanhar a status page da PagaFácil"],
}


def test_insufficient_hypothesis_without_evidence_accepted_with_missing_data():
    analysis = IncidentAnalysis.model_validate(REAL_JSON_WITHOUT_EVIDENCE)
    hypothesis = analysis.hypotheses[-1]
    assert (
        hypothesis.evidence is None and hypothesis.missing_item == "taxa de requisições por minuto"
    )


def test_insufficient_hypothesis_requires_missing_data():
    with pytest.raises(ValidationError):
        Hypothesis(cause="x", confidence=0.1, insufficient_evidence=True)


def test_sufficient_hypothesis_requires_evidence():
    with pytest.raises(ValidationError):
        Hypothesis(cause="x", confidence=0.5)


# ---- Trajetória e resultado da investigação com agente ----


def _step(**options):
    base = dict(tool_name="search_logs", arguments={"service": "x"}, duration_ms=3, size=10)
    base.update(options)
    return TrajectoryStep(**base)


def test_trajectory_step_defaults():
    step = _step()
    assert step.error is None and step.fallback is False


def test_step_rejects_negative_duration():
    with pytest.raises(ValidationError):
        _step(duration_ms=-1)


def test_result_requires_exactly_one_of_analysis_and_error():
    with pytest.raises(ValidationError):
        InvestigationResult()
    with pytest.raises(ValidationError):
        InvestigationResult(analysis=_analysis(), error="falhou")
    assert InvestigationResult(error="falhou").trajectory == []
    assert InvestigationResult(analysis=_analysis(), trajectory=[_step()]).error is None


def test_turn_response_trajectory_defaults_empty():
    response = TurnResponse(route="error", moderation=ModerationResult(status="ok"), error="x")
    assert response.trajectory == []


def test_suggested_action_fixed_status():
    action = SuggestedAction(action="reagendar", reason="m", risk="low")
    assert action.status == "sugerida (não executada)" and action.runbook is None
    with pytest.raises(ValidationError):
        SuggestedAction(action="a", reason="m", risk="low", status="executada")
    with pytest.raises(ValidationError):
        SuggestedAction(action="a", reason="m", risk="extremo")


def test_lists_one_to_three_actions():
    item = {"action": "a", "reason": "m", "risk": "high"}
    assert len(ActionList(actions=[item] * 3).actions) == 3
    for quantity in (0, 4):
        with pytest.raises(ValidationError):
            ActionList(actions=[item] * quantity)


def test_suggested_actions_outside_model_schema_but_in_dump():
    from langchain_core.output_parsers import JsonOutputParser

    instructions = JsonOutputParser(pydantic_object=IncidentAnalysis).get_format_instructions()
    assert "suggested_actions" not in instructions
    analysis = _analysis()
    assert analysis.suggested_actions == []
    assert analysis.model_dump()["suggested_actions"] == []


def test_intent_confirm_fact_and_new_fields():
    assert NluAnalysis(intent="confirm_fact").intent == "confirm_fact"
    fact = SemanticFact(
        subject="PagaFácil", fact="100 req/min", source="user", verified_at=datetime.now()
    )
    context = TurnContext()
    assert context.suggested_actions == [] and context.recorded_fact is None
    response = TurnResponse(route="memory", moderation={"status": "ok"}, fact=fact)
    assert response.fact == fact
    assert TurnResponse(route="fixed", moderation={"status": "ok"}).fact is None


def test_analysis_cause_defaults_keep_stage1_behavior():
    analysis = _analysis()
    assert analysis.cause_status == "asserted"
    assert analysis.reviewed is True
    assert analysis.verified == [] and analysis.unverified == [] and analysis.gaps == []


def test_probable_requires_verified_and_unverified():
    with pytest.raises(ValidationError):
        _analysis(cause_status="probable")
    with pytest.raises(ValidationError):
        _analysis(cause_status="probable", verified=["a"])
    with pytest.raises(ValidationError):
        _analysis(cause_status="probable", unverified=["b"])
    ok = _analysis(cause_status="probable", verified=["a"], unverified=["b"])
    assert ok.cause_status == "probable"


def test_inconclusive_requires_gaps():
    with pytest.raises(ValidationError):
        _analysis(cause_status="inconclusive", hypotheses=_three(insufficient_evidence=True))


def test_inconclusive_must_not_present_cause():
    with pytest.raises(ValidationError):
        _analysis(cause_status="inconclusive", gaps=["g"])
    ok = _analysis(
        cause_status="inconclusive", gaps=["g"], hypotheses=_three(insufficient_evidence=True)
    )
    assert ok.insufficient_evidence is True


def test_invalid_cause_status_rejected():
    with pytest.raises(ValidationError):
        _analysis(cause_status="maybe")


def test_turn_response_optional_multiagent_fields():
    response = TurnResponse(route="fixed", moderation=ModerationResult(status="ok"))
    assert response.pause is None and response.consensus is None
    assert response.tester_verdict is None and response.findings == []
    full = TurnResponse(
        route="investigation",
        moderation=ModerationResult(status="ok"),
        pause={"reason": "round_limit", "proposal": {}, "options": ["hint", "close"]},
        consensus={"winner": "banco_lento"},
        tester_verdict={"verdict": "approved"},
        findings=[{"worker": "data"}],
    )
    assert full.pause["reason"] == "round_limit" and len(full.findings) == 1
