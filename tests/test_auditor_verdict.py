"""Veredito explícito de inferência lógica (NLI): apoia, refuta ou neutra, com rebaixamento por
código quando o veredito do juiz não bate com o fact-check determinístico."""

import pytest

from agent.auditor import SYSTEM_COHERENCE
from agent.evaluation import deterministic_fact, nli_verdict, turn_output
from agent.schemas import Audit, CoherenceVerdict, TurnResponse
from tests.test_auditor import CORRECT_ITEMS, FakeLlm, _a, _audits, _verdict


def test_supports_with_confirmed_facts_approves_and_exposes_verdict():
    audit = _audits(FakeLlm(CORRECT_ITEMS))
    assert audit.approved and audit.verdict == "supports"
    assert audit.downgraded_verdict is False


def test_neutral_rejects_with_reason():
    audit = _audits(FakeLlm(CORRECT_ITEMS, _verdict(verdict="neutral")))
    assert not audit.approved and audit.verdict == "neutral"
    assert any("não bastam" in m for m in audit.reasons)


def test_refutes_rejects():
    audit = _audits(FakeLlm(CORRECT_ITEMS, _verdict(verdict="refutes")))
    assert not audit.approved and audit.verdict == "refutes"


def test_supports_with_divergent_version_is_downgraded_to_refutes():
    wrong = CORRECT_ITEMS + [_a("version", "pedidos-api/v9.9.9")]
    audit = _audits(FakeLlm(wrong))
    assert audit.coherence.verdict == "supports"  # o juiz disse apoia
    assert audit.verdict == "refutes" and audit.downgraded_verdict
    assert not audit.approved


def test_supports_with_over_half_unproven_is_downgraded_to_neutral():
    without_proof = [_a("number", "37%"), _a("time", "03:33"), _a("version", "x/v9.9.9")]
    audit = _audits(FakeLlm(without_proof[:2] + CORRECT_ITEMS[:1]))
    assert audit.verdict == "neutral" and audit.downgraded_verdict
    assert not audit.approved


def test_confirmed_fallacy_rejects_even_with_supports():
    audit = _audits(FakeLlm(CORRECT_ITEMS, _verdict(fallacies=["symptom_as_cause"])))
    assert audit.verdict == "supports" and not audit.approved


def test_old_neutral_becomes_neutral():
    v = CoherenceVerdict(verdict="neutral", is_coherent=True, justification="j")
    assert v.verdict == "neutral"


def test_prompt_defines_three_verdicts():
    text = " ".join(SYSTEM_COHERENCE.split())
    assert "supports" in text and "refutes" in text and "neutral" in text
    assert "neutro" not in text


def _response(audit):
    return TurnResponse(route="investigation", moderation={"status": "ok"}, audit=audit)


def test_turn_output_and_fact_and_nli_evaluators():
    audit = _audits(
        FakeLlm(CORRECT_ITEMS + [_a("version", "pedidos-api/v9.9.9"), _a("other", "x")])
    )
    output_value = turn_output(_response(audit))
    assert output_value["verdict"] == "refutes"
    assert output_value["confirmed_facts"] == 4 and output_value["verifiable_facts"] == 5
    fact = deterministic_fact({}, output_value, {})
    assert fact["key"] == "deterministic_fact" and fact["score"] == pytest.approx(0.8)
    assert nli_verdict({}, output_value, {"expected_verdict": "refutes"})["score"] == 1
    assert nli_verdict({}, output_value, {})["score"] == 0  # padrão: espera "supports"


def test_evaluators_without_audit_return_none():
    output_value = turn_output(_response(None))
    assert deterministic_fact({}, output_value, {})["score"] is None
    assert nli_verdict({}, output_value, {})["score"] is None


def test_audit_without_verdict_defaults_to_none():
    assert Audit(approved=False).verdict is None
