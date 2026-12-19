"""Pausa humana: leitura da retomada, texto da pergunta e análise da resposta do engenheiro.

Os nós `record_pause` e `escalation_pause` chamam `interrupt` com um `HumanPause`; a
execução de um turno (`execution.py`) mostra a pausa como mensagem e transforma a próxima
mensagem do engenheiro em `HumanResponse` (research R3, opção A).
"""

from __future__ import annotations

import re
from typing import Any

from agent.masking import mask
from agent.multiagent.contracts import HumanPause, HumanResponse
from agent.multiagent.domain.guardrails import matches_injection
from agent.multiagent.domain.stopping import MAX_ROUNDS

_WITH_TEXT = re.compile(r"^\s*(editar|edit|pista|pista do engenheiro)\s*:\s*(.+?)\s*$", re.S | re.I)
_KEYWORDS: dict[str, str] = {
    "aprovar": "approve",
    "aprovo": "approve",
    "aprovado": "approve",
    "sim": "approve",
    "ok": "approve",
    "rejeitar": "reject",
    "rejeito": "reject",
    "rejeitado": "reject",
    "nao": "reject",
    "não": "reject",
    "encerrar": "close",
    "encerro": "close",
    "fechar": "close",
    "confirmar": "confirm",
    "confirmo": "confirm",
}
_TEXT_OPTIONS = {"editar": "edit", "edit": "edit", "pista": "hint", "pista do engenheiro": "hint"}

REASON_TEXT = {
    "tester_rejected": "O Testador reprovou a hipótese duas vezes.",
    "unverifiable": "O Testador não conseguiu verificar a hipótese com os dados disponíveis.",
    "round_limit": (
        "A investigação chegou ao limite de {max_rounds} rodadas sem aprovação do Testador."
    ),
}
OPTION_HELP = {
    "approve": '"aprovar" grava como está',
    "edit": '"editar: <novo texto>" grava a sua versão',
    "reject": '"rejeitar" não grava nada',
    "confirm": '"confirmar" aceita a causa provável, verificada em parte',
    "hint": '"pista: <texto>" manda uma pista ao Supervisor (uma única vez)',
    "close": '"encerrar" fecha a análise como inconclusiva',
}


def parse_resume(raw: Any) -> HumanResponse | None:
    """Valor devolvido por `interrupt` -> `HumanResponse`, ou `None` se estiver malformado."""
    try:
        return HumanResponse.model_validate(raw)
    except Exception:  # noqa: BLE001 - qualquer valor inválido pede a resposta de novo
        return None


def usable_text(response: HumanResponse) -> bool:
    """O texto de edição ou pista não pode ser uma tentativa de injeção."""
    return not (response.text and matches_injection(response.text))


def parse_reply(text: str, pause: HumanPause, who: str) -> HumanResponse | None:
    """Mensagem do engenheiro -> resposta à pausa; `None` quando não casa com as opções."""
    found = _WITH_TEXT.match(text)
    if found:
        option, body = _TEXT_OPTIONS[found.group(1).casefold()], found.group(2)
    else:
        option, body = _KEYWORDS.get(text.strip().strip(".!").casefold()), None
    if option is None or option not in pause.options:
        return None
    response = HumanResponse(option=option, text=mask(body) if body else None, who=who)  # type: ignore[arg-type]
    return response if usable_text(response) else None


def _record_lines(proposal: dict[str, Any]) -> list[str]:
    labels = {
        "service": "Serviço",
        "cause": "Causa",
        "summary": "Resumo",
        "evidence": "Evidência",
        "subject": "Assunto",
        "fact": "Fato",
    }
    return [f"- {label}: {proposal[key]}" for key, label in labels.items() if proposal.get(key)]


def _escalation_lines(proposal: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if proposal.get("hypotheses"):
        lines.append("- Hipóteses: " + ", ".join(proposal["hypotheses"]))
    if proposal.get("rejected_hypotheses"):
        lines.append("- Reprovadas pelo Testador: " + ", ".join(proposal["rejected_hypotheses"]))
    board = proposal.get("scoreboard") or {}
    if board.get("normalized"):
        ranked = sorted(board["normalized"].items(), key=lambda item: item[1], reverse=True)
        lines.append("- Placar: " + ", ".join(f"{name} {score:.0%}" for name, score in ranked))
    for gap in proposal.get("gaps") or []:
        lines.append(f"- Lacuna: {gap}")
    if proposal.get("note"):
        lines.append(f"- Atenção: {proposal['note']}")
    return lines


def render_pause(pause: dict[str, Any] | HumanPause) -> str:
    """Pergunta em português: o que vai ser gravado (ou o estado da investigação) e como
    responder."""
    model = pause if isinstance(pause, HumanPause) else HumanPause.model_validate(pause)
    if model.reason == "record_cause":
        head, body = (
            "Vou gravar esta causa na memória de longo prazo:",
            _record_lines(model.proposal),
        )
    elif model.reason == "record_fact":
        head, body = (
            "Vou gravar este fato na memória de longo prazo:",
            _record_lines(model.proposal),
        )
    else:
        reason = REASON_TEXT[model.reason].format(
            max_rounds=model.proposal.get("max_rounds", MAX_ROUNDS)
        )
        head = f"{reason} Preciso de uma decisão sua."
        body = _escalation_lines(model.proposal)
    options = [f"- {OPTION_HELP[option]}" for option in model.options]
    return "\n".join([head, *body, "", "Como responder:", *options])
