"""Cliente do Testador no grafo: o nó `tester_a2a` (A2A) e o `local_tester` (chamada direta).

`build_tester_a2a` manda uma mensagem A2A por hipótese a testar: transporte em memória (app do
servidor na mesma execução, sem porta) quando não há `url`, HTTP quando há. `build_local_tester`
chama o adaptador LangGraph sem passar pelo protocolo.
"""

from __future__ import annotations

import asyncio
import contextvars
import threading
from collections.abc import Callable, Coroutine
from typing import Any, Literal, TypeVar

from agent.multiagent.adapters.a2a.client import MEMORY_URL, A2ATesterClient
from agent.multiagent.adapters.langgraph.tester.graph import build_tester_graph, verify_hypothesis
from agent.multiagent.contracts import FailureMode, TesterRequest, TesterResult
from agent.multiagent.domain.tester import DiffSource, no_hypothesis_result, pick_result
from agent.settings import Settings, get_settings
from agent.shop import ShopSource

T = TypeVar("T")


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


def run_sync(coroutine: Coroutine[Any, Any, T]) -> T:
    """Roda a corrotina até o fim, também quando a thread já tem um loop de eventos (`ainvoke`)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    box: dict[str, Any] = {}

    def target() -> None:
        try:
            box["value"] = asyncio.run(coroutine)
        except BaseException as error:  # noqa: BLE001 - repassa a exceção à thread chamadora
            box["error"] = error

    # Copia o contexto (ex.: o do rastreamento) para a thread auxiliar.
    context = contextvars.copy_context()
    worker = threading.Thread(target=lambda: context.run(target))
    worker.start()
    worker.join()
    if "error" in box:
        raise box["error"]
    return box["value"]


def _requests(state: dict[str, Any], source: ShopSource) -> list[TesterRequest]:
    """Uma mensagem por hipótese a testar (as empatadas, ou a vencedora)."""
    findings = [
        f.model_dump(mode="json") if hasattr(f, "model_dump") else dict(f)
        for f in state.get("findings") or []
    ]
    return [
        TesterRequest(
            hypothesis=name,
            service=state.get("service"),
            window=state.get("window"),
            findings=findings,
            scenario=source.scenario or None,
        )
        for name in hypotheses_to_test(state)
    ]


def _verdict_update(state: dict[str, Any], results: list[TesterResult]) -> dict[str, Any]:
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


def build_tester_a2a(
    llm: Any,
    source: ShopSource,
    diff_source: DiffSource | None = None,
    *,
    url: str | None = None,
    implementation: Literal["langgraph", "adk"] | None = None,
    adk_model: Any = None,
    settings: Settings | None = None,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Fábrica do nó `tester_a2a`: uma mensagem A2A por hipótese, o veredito vem do servidor.

    `url` e `implementation` vêm de `tester` nas configurações quando não são dados. Sem `url`,
    sobe a app do servidor em memória (`httpx.ASGITransport`) com `llm` (ou `adk_model`, no ADK)
    e `source`; com `url`, fala HTTP com o servidor já em pé (modo de demonstração). Servidor
    fora do ar dá `unverifiable` com a lacuna "Testador indisponível".
    """
    tester = (settings or get_settings()).tester
    address = url or tester.url
    implementation = implementation or tester.implementation
    if address:
        client = A2ATesterClient(url=address)
    else:
        from agent.multiagent.adapters.a2a.server import build_app

        app = build_app(
            implementation,
            llm=adk_model if implementation == "adk" else llm,
            source_factory=lambda _scenario: source,
            diff_source=diff_source,
            base_url=MEMORY_URL,
        )
        client = A2ATesterClient(app=app)

    async def ask(requests: list[TesterRequest]) -> list[TesterResult]:
        return list(await asyncio.gather(*(client.verify(r) for r in requests)))

    def tester_a2a(state: dict[str, Any]) -> dict[str, Any]:
        requests = _requests(state, source)
        if not requests:
            return _without_hypothesis(state)
        return _verdict_update(state, run_sync(ask(requests)))

    return tester_a2a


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
        return _verdict_update(state, results)

    return local_tester
