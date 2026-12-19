"""Cliente do Testador: nó `local_tester` que chama o adaptador direto (A2A entra na US4)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agent.multiagent.adapters.langgraph.tester.graph import build_tester_graph, verify_hypothesis
from agent.multiagent.contracts import FailureMode, TesterResult
from agent.multiagent.domain.tester import DiffSource, no_hypothesis_result, pick_result
from agent.shop import ShopSource


def hypotheses_to_test(state: dict[str, Any]) -> list[FailureMode]:
    """Hipóteses empatadas do placar, ou a vencedora quando não há empate."""
    consensus = state.get("consensus") or {}
    board = consensus.get("scoreboard", consensus)
    tied = board.get("tied") or []
    names = list(tied) if tied else ([board["winner"]] if board.get("winner") else [])
    return [name for name in names if name not in state.get("rejected_hypotheses", [])]


def _merge_rejected(state: dict[str, Any], rejected: list[str]) -> list[str]:
    return list(dict.fromkeys([*state.get("rejected_hypotheses", []), *rejected]))


def _without_hypothesis(state: dict[str, Any]) -> dict[str, Any]:
    """Nada a testar: mantém a reprovação anterior (e a conta) em vez de fingir `unverifiable`."""
    rejected = list(state.get("rejected_hypotheses", []))
    previous = state.get("tester_verdict")
    chosen = no_hypothesis_result(rejected, TesterResult(**previous) if previous else None)
    update: dict[str, Any] = {"tester_verdict": chosen.model_dump()}
    if chosen.verdict == "rejected":
        update["tester_rejections"] = state.get("tester_rejections", 0) + 1
    return update


def build_local_tester(
    llm: Any, source: ShopSource, diff_source: DiffSource | None = None
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Fábrica do nó `local_tester`: uma chamada ao adaptador por hipótese a testar."""
    graph = build_tester_graph(llm, source, diff_source)

    def local_tester(state: dict[str, Any]) -> dict[str, Any]:
        hypotheses = hypotheses_to_test(state)
        if not hypotheses:
            return _without_hypothesis(state)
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
