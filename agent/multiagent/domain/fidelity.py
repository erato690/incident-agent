"""Regras de fidelidade das afirmações às evidências, sem framework."""

from collections.abc import Mapping, Sequence
from typing import Any

from agent.multiagent.contracts import FactEvidence, FidelityAuditorVerdict
from agent.multiagent.domain.text import normalize, present

_TEXT_FIELDS = ("summary", "fact", "text")


def _get(obj: Any, name: str) -> str | None:
    """Lê um campo de um modelo ou de um Mapping; devolve None se ausente."""
    value = obj.get(name) if isinstance(obj, Mapping) else getattr(obj, name, None)
    return value if isinstance(value, str) else None


def _proposal_text(proposal: Any) -> str | None:
    """Texto que será gravado: resumo do episódio ou o próprio fato."""
    return next((t for f in _TEXT_FIELDS if (t := _get(proposal, f))), None)


def _same(a: str, b: str) -> bool:
    return " ".join(normalize(a).split()) == " ".join(normalize(b).split())


def _fail(constraint: str, reason: str) -> FidelityAuditorVerdict:
    return FidelityAuditorVerdict(
        audit_status="FAIL", violated_constraint=constraint, reason=reason
    )


def _divergence(proposal: Any, confirmed: Mapping[str, Any]) -> FidelityAuditorVerdict | None:
    """Primeiro campo gravado que difere do que o humano confirmou."""
    pairs = (
        ("service", _get(proposal, "service"), confirmed.get("service")),
        ("cause", _get(proposal, "cause"), confirmed.get("cause")),
        ("text", _proposal_text(proposal), confirmed.get("text")),
    )
    for name, recorded, approved in pairs:
        if approved and recorded is not None and not _same(recorded, approved):
            return _fail(name, f"{name} gravado '{recorded}' difere do confirmado '{approved}'")
    return None


def _has_evidence(fact: str, evidence: Sequence[FactEvidence]) -> bool:
    wanted = " ".join(normalize(fact).split())
    for item in evidence:
        seen = " ".join(normalize(item.fact).split())
        if present(wanted, seen) or present(seen, wanted):
            return True
    return False


def audit_fidelity(
    proposal: Any, confirmed: Mapping[str, Any], evidence: Sequence[FactEvidence]
) -> FidelityAuditorVerdict:
    """Confere se o registro é o que o humano confirmou e o que a evidência sustenta.

    `proposal` é um `Episode`, um `SemanticFact` ou um Mapping com `service`, `cause`
    e `summary`/`fact`. `confirmed` traz `service`, `cause` e `text` aprovados (campos
    ausentes não são conferidos). Um fato sem apoio em `evidence` reprova (`evidence`).
    Determinístico, sem LLM.
    """
    if (verdict := _divergence(proposal, confirmed)) is not None:
        return verdict
    fact = _get(proposal, "fact")
    if fact and not _has_evidence(fact, evidence):
        return _fail("evidence", f"fato sem evidência nos achados: '{fact}'")
    return FidelityAuditorVerdict(audit_status="PASS", reason="registro fiel ao confirmado")
