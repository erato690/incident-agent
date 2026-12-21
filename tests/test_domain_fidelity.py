"""Regras de fidelidade do registro à confirmação humana e à evidência (domínio puro)."""

from datetime import UTC, datetime

from agent.multiagent.contracts import FactEvidence, FidelityAuditorVerdict
from agent.multiagent.domain.fidelity import audit_fidelity
from agent.schemas import Episode, SemanticFact

CONFIRMED = {
    "service": "checkout",
    "cause": "Pool de conexões esgotado",
    "text": "Checkout falhou por pool esgotado",
}
EVIDENCE = [
    FactEvidence(fact="Pool de conexões em 100% de uso", source="query_metrics"),
    FactEvidence(fact="Timeout de 5s ao obter conexão", source="search_logs"),
]


def _episode(**changes):
    values = {
        "incident_id": "INC-1",
        "session_id": "s1",
        "service": "checkout",
        "summary": "Checkout falhou por pool esgotado",
        "cause": "Pool de conexões esgotado",
        "origin": "engineer",
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
    }
    return Episode(**{**values, **changes})


def _fact(text="Pool de conexões em 100% de uso"):
    return SemanticFact(
        subject="checkout",
        fact=text,
        source="incident",
        verified_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_pass_when_episode_matches_confirmation():
    verdict = audit_fidelity(_episode(), CONFIRMED, EVIDENCE)
    assert isinstance(verdict, FidelityAuditorVerdict)
    assert verdict.audit_status == "PASS"
    assert verdict.violated_constraint is None


def test_pass_ignores_case_and_spacing():
    verdict = audit_fidelity(_episode(cause="  pool de conexões ESGOTADO "), CONFIRMED, EVIDENCE)
    assert verdict.audit_status == "PASS"


def test_pass_when_fact_has_evidence():
    confirmed = {"text": "Pool de conexões em 100% de uso"}
    assert audit_fidelity(_fact(), confirmed, EVIDENCE).audit_status == "PASS"


def test_pass_accepts_mapping_proposal():
    proposal = {"service": "checkout", "cause": "Pool de conexões esgotado"}
    assert audit_fidelity(proposal, {"cause": CONFIRMED["cause"]}, []).audit_status == "PASS"


def test_fail_when_service_diverges():
    verdict = audit_fidelity(_episode(service="payments"), CONFIRMED, EVIDENCE)
    assert verdict.audit_status == "FAIL"
    assert verdict.violated_constraint == "service"
    assert "payments" in verdict.reason


def test_fail_when_cause_diverges():
    verdict = audit_fidelity(_episode(cause="Deploy com bug"), CONFIRMED, EVIDENCE)
    assert verdict.audit_status == "FAIL"
    assert verdict.violated_constraint == "cause"


def test_fail_when_text_diverges():
    verdict = audit_fidelity(_episode(summary="Outro resumo"), CONFIRMED, EVIDENCE)
    assert verdict.audit_status == "FAIL"
    assert verdict.violated_constraint == "text"


def test_fail_when_fact_has_no_evidence():
    confirmed = {"text": "Disco cheio no nó 3"}
    verdict = audit_fidelity(_fact("Disco cheio no nó 3"), confirmed, EVIDENCE)
    assert verdict.audit_status == "FAIL"
    assert verdict.violated_constraint == "evidence"


def test_fail_when_fact_and_evidence_list_empty():
    verdict = audit_fidelity(_fact(), {"text": _fact().fact}, [])
    assert verdict.violated_constraint == "evidence"


def test_fail_when_fact_text_diverges_before_evidence():
    verdict = audit_fidelity(_fact(), {"text": "Outro fato"}, EVIDENCE)
    assert verdict.violated_constraint == "text"


def test_unconfirmed_fields_are_not_checked():
    assert (
        audit_fidelity(
            _episode(service="payments"), {"cause": CONFIRMED["cause"]}, EVIDENCE
        ).audit_status
        == "PASS"
    )
