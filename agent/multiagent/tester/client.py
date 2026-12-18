"""Cliente do Testador: nó `local_tester` que chama o adaptador direto (A2A entra na US4)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agent.multiagent.contracts import FailureMode, TesterResult
from agent.multiagent.domain.tester import DiffSource
from agent.multiagent.tester.graph import build_tester_graph, verify_hypothesis
from agent.shop import ShopSource


def hypotheses_to_test(state: dict[str, Any]) -> list[FailureMode]:
    """Hipóteses empatadas do placar, ou a vencedora quando não há empate."""
    consensus = state.get("consensus") or {}
    board = consensus.get("scoreboard", consensus)
    tied = board.get("tied") or []
    names = list(tied) if tied else ([board["winner"]] if board.get("winner") else [])
    return [name for name in names if name not in state.get("rejected_hypotheses", [])]


def pick_result(results: list[TesterResult]) -> TesterResult:
    """Aprovada primeiro, depois não verificável; só reprovadas: a primeira."""
    for verdict in ("approved", "unverifiable"):
        for item in results:
            if item.verdict == verdict:
                return item
    return results[0]


def _merge_rejected(state: dict[str, Any], rejected: list[str]) -> list[str]:
    return list(dict.fromkeys([*state.get("rejected_hypotheses", []), *rejected]))


def build_local_tester(
    llm: Any, source: ShopSource, diff_source: DiffSource | None = None
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Fábrica do nó `local_tester`: uma chamada ao adaptador por hipótese a testar."""
    graph = build_tester_graph(llm, source, diff_source)

    def local_tester(state: dict[str, Any]) -> dict[str, Any]:
        hypotheses = hypotheses_to_test(state)
        if not hypotheses:
            gap = "Testador sem hipótese para verificar."
            chosen = TesterResult(verdict="unverifiable", checks=[], gap=gap)
            return {"tester_verdict": chosen.model_dump()}
        results = [
            verify_hypothesis(
                graph, name, state.get("service"), state.get("window"), state.get("findings")
            )
            for name in hypotheses
        ]
        chosen = pick_result(results)
        rejections = state.get("tester_rejections", 0)
        if chosen.verdict == "rejected":
            rejections += 1
        rejected = [r.hypothesis for r in results if r.verdict == "rejected" and r.hypothesis]
        return {
            "tester_verdict": chosen.model_dump(),
            "tester_rejections": rejections,
            "rejected_hypotheses": _merge_rejected(state, rejected),
        }

    return local_tester
