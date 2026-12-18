"""Regras de revisão da análise, sem framework."""

from typing import Literal

from agent.multiagent.contracts import TesterVerdict

CauseStatus = Literal["asserted", "probable", "inconclusive"]


def derive_cause_status(verdict: TesterVerdict, human_option: str | None) -> CauseStatus:
    """Deriva o status da causa a partir do veredito do Testador e da opção humana.

    Aprovado afirma a causa (a opção humana é ignorada). Não verificável com
    ``confirm`` vira causa provável. Qualquer outro encerramento é inconclusivo.
    """
    if verdict == "approved":
        return "asserted"
    if verdict == "unverifiable" and human_option == "confirm":
        return "probable"
    return "inconclusive"


def presentable_cause(status: CauseStatus, cause: str | None) -> str | None:
    """Devolve a causa que pode ser apresentada; com ``inconclusive``, nenhuma."""
    return None if status == "inconclusive" else cause


def require_no_cause(status: CauseStatus, cause: str | None) -> None:
    """Levanta ``ValueError`` se uma análise inconclusiva traz uma causa."""
    if status == "inconclusive" and cause:
        raise ValueError("análise inconclusiva não pode afirmar causa")
