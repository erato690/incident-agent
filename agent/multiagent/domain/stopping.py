"""Regras de parada e rodadas da investigação, sem framework.

Funções puras sobre valores simples; as arestas do grafo só as chamam (princípio XI).
Os valores vêm dos campos de `MultiagentState`: `new_fact`, `round_number`,
`executed_specialists`, `tester_rejections`, `used_hint` e `synthesis_attempts`.
"""

from collections.abc import Iterable
from typing import Literal

from agent.multiagent.contracts import SPECIALISTS, SpecialistName, TesterVerdict

MAX_ROUNDS = 8
MAX_TESTER_REJECTIONS = 2
MAX_HINTS = 1
MAX_SYNTHESES = 2

AfterTester = Literal["synthesize", "dispatch", "pause"]


def continue_collection(new_fact: bool, round_number: int) -> bool:
    """Continua despachando só com fato novo e abaixo do teto de rodadas."""
    return new_fact and round_number < MAX_ROUNDS


def missing_votes(executed_specialists: Iterable[str]) -> list[SpecialistName]:
    """Devolve, na ordem canônica, os especialistas que ainda não rodaram."""
    done = set(executed_specialists)
    return [name for name in SPECIALISTS if name not in done]


def next_after_tester(
    verdict: TesterVerdict, tester_rejections: int, round_number: int
) -> AfterTester:
    """Decide o destino depois do Testador.

    `tester_rejections` conta as reprovações já registradas, incluindo a atual
    (1 = primeira reprovação). Aprovado vai sempre para `synthesize`, mesmo no
    teto de rodadas: o contrato de arestas só lista `round_number >= 8` entre os
    casos de pausa de quem não foi aprovado. Reprovada pela 1a vez volta ao
    `dispatch`; 2a reprovação, `unverifiable` ou rodada >= 8 pausam.
    """
    if verdict == "approved":
        return "synthesize"
    if verdict == "unverifiable" or round_number >= MAX_ROUNDS:
        return "pause"
    if tester_rejections >= MAX_TESTER_REJECTIONS:
        return "pause"
    return "dispatch"


def can_accept_hint(used_hint: bool) -> bool:
    """A pista do humano é aceita uma única vez."""
    return not used_hint


def can_redo_synthesis(synthesis_attempts: int) -> bool:
    """O Sintetizador é refeito no máximo uma vez após o Revisor (2 tentativas)."""
    return synthesis_attempts < MAX_SYNTHESES
