"""Pausa humana: leitura da retomada, texto da pergunta e análise da resposta do engenheiro.

Os nós `record_pause` e `escalation_pause` chamam `interrupt` com um `HumanPause`; a
execução de um turno (`execution.py`) mostra a pausa como mensagem e transforma a próxima
mensagem do engenheiro em `HumanResponse` (research R3, opção A).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any, Literal

from agent.masking import mask
from agent.multiagent.adapters.langgraph.streaming import mask_data
from agent.multiagent.contracts import HumanPause, HumanResponse, InputGuardrailVerdict
from agent.multiagent.domain.guardrails import (
    input_fixed_category,
    leaks_instructions,
    matches_injection,
)
from agent.multiagent.domain.stopping import MAX_ROUNDS

logger = logging.getLogger(__name__)

ScreenOutcome = Literal["ok", "blocked", "unavailable"]
PauseScreen = Callable[[str, list[Any]], ScreenOutcome]
BLOCKED_NOTE = "Não posso usar esse texto."
UNAVAILABLE_NOTE = "Não consegui checar o texto agora. Tente de novo."
_FREE_TEXT_OPTIONS = ("edit", "hint")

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


def build_pause_text_screen(input_guardrail: Any, moderate: Callable[[str], Any]) -> PauseScreen:
    """Triagem do texto livre de uma pausa: moderação e guardrail de entrada, com o histórico.

    `ok` só quando a moderação não sinaliza e o guardrail libera (`allow` e `benign`); qualquer
    outro veredito é `blocked`; falha de um dos dois é `unavailable` (sem checagem, não passa).
    """

    def screen(text: str, history: list[Any]) -> ScreenOutcome:
        try:
            if moderate(text).status == "flagged":
                return "blocked"
            raw = input_guardrail.invoke({"message": text, "history": history})
            verdict = InputGuardrailVerdict.model_validate(raw)
        except Exception:  # noqa: BLE001 - guardrail fora do ar: o texto não passa
            logger.warning("Triagem do texto da pausa falhou; pausa repetida", exc_info=True)
            return "unavailable"
        return "ok" if input_fixed_category(verdict.action, verdict.category) is None else "blocked"

    return screen


def pause_history(state: dict[str, Any]) -> list[Any]:
    """Janela de histórico que o guardrail recebe junto do texto da pausa."""
    return list(state.get("filtered_messages") or state.get("messages") or [])


def screen_note(
    response: HumanResponse, screen: PauseScreen | None, history: list[Any]
) -> str | None:
    """Aviso que repete a pausa quando o texto livre (edição, pista) não passa na triagem.

    Opções fechadas não chamam a triagem; sem `screen` vale só o padrão fixo de injeção.
    """
    if screen is None or response.option not in _FREE_TEXT_OPTIONS or not response.text:
        return None
    outcome = screen(mask(response.text), history)
    return {"ok": None, "blocked": BLOCKED_NOTE, "unavailable": UNAVAILABLE_NOTE}[outcome]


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
    lines = [f"- {label}: {proposal[key]}" for key, label in labels.items() if proposal.get(key)]
    if proposal.get("note"):
        lines.append(f"- Atenção: {proposal['note']}")
    return lines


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


def safe_pause(pause: dict[str, Any]) -> dict[str, Any]:
    """A pausa que vai ao cliente: textos mascarados e, se algum trecho traz as instruções
    internas, a proposta esvazia (motivo e opções ficam, e o engenheiro ainda responde).

    A checagem é só determinística, sem chamar modelo (FR-012a)."""
    masked = mask_data(pause)
    if leaks_instructions(render_pause(masked)):
        return {**masked, "proposal": {}}
    return masked
