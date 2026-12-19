"""Fila por sessão: mensagens da mesma sessão em série, sessões diferentes em paralelo."""

import asyncio
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from agent.multiagent.adapters.langgraph.execution import TurnRunner
from tests.entry_fakes import FakeRouter, make_graph

DELAY = 0.15


class SlowGraph:
    """Grafo falso: `invoke` bloqueia por um tempo e registra início e fim de cada chamada."""

    def __init__(self) -> None:
        self.events: list[tuple[str, str]] = []
        self.lock = threading.Lock()

    def get_state(self, config: dict[str, Any]) -> Any:
        return SimpleNamespace(next=(), interrupts=(), values={})

    def invoke(self, value: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
        thread = config["configurable"]["thread_id"]
        text = value["messages"][0].content
        with self.lock:
            self.events.append(("start", f"{thread}:{text}"))
        time.sleep(DELAY)
        with self.lock:
            self.events.append(("end", f"{thread}:{text}"))
        return {
            "route": "fixed_response",
            "fixed_response": {"text": text, "layer": 2, "category": "x"},
        }


def test_same_session_messages_run_one_after_the_other() -> None:
    graph = SlowGraph()
    runner = TurnRunner(graph)

    async def go() -> None:
        await asyncio.gather(runner.execute_turn("s1", "um"), runner.execute_turn("s1", "dois"))

    asyncio.run(go())
    assert graph.events == [
        ("start", "s1:um"),
        ("end", "s1:um"),
        ("start", "s1:dois"),
        ("end", "s1:dois"),
    ]


def test_different_sessions_run_in_parallel() -> None:
    graph = SlowGraph()
    runner = TurnRunner(graph)

    async def go() -> float:
        start = time.perf_counter()
        await asyncio.gather(runner.execute_turn("a", "x"), runner.execute_turn("b", "y"))
        return time.perf_counter() - start

    elapsed = asyncio.run(go())
    kinds = [kind for kind, _ in graph.events]
    assert kinds[:2] == ["start", "start"]
    assert elapsed < DELAY * 1.8


def test_states_of_queued_messages_do_not_mix(tmp_path: Path) -> None:
    router = FakeRouter()
    graph = make_graph(router=router, use_checkpointer=True, checkpoint_path=tmp_path / "c.sqlite")
    runner = TurnRunner(graph)

    async def go() -> list:
        return await asyncio.gather(
            runner.execute_turn("s", "erro na pedidos-api"),
            runner.execute_turn("s", "e agora, o que mais?"),
            runner.execute_turn("outra", "erro na pagamentos-api"),
        )

    asyncio.run(go())
    services = {c["message"]: c["service"] for c in router.calls}
    assert services["erro na pedidos-api"] is None
    # o Router recebe o serviço do turno anterior da fila e o histórico dele
    assert services["e agora, o que mais?"] == "pedidos-api"
    assert services["erro na pagamentos-api"] is None
    history_of_second = [c for c in router.calls if c["message"].startswith("e agora")][0][
        "history"
    ]
    assert any("pedidos-api" in str(m.content) for m in history_of_second)
    assert all("pagamentos-api" not in str(m.content) for m in history_of_second)


def test_runner_converts_the_final_state_into_a_turn_response() -> None:
    runner = TurnRunner(make_graph())
    response = asyncio.run(runner.execute_turn("s", "bom dia"))
    assert response.route == "fixed"
    assert response.fixed.category == "greeting"


def test_idle_locks_are_dropped_and_work_across_event_loops() -> None:
    runner = TurnRunner(make_graph())
    for _ in range(2):  # dois loops diferentes, mesma sessão
        asyncio.run(runner.execute_turn("s", "bom dia"))
        assert runner._locks == {}

    async def many() -> None:
        await asyncio.gather(*(runner.execute_turn(f"s{i}", "bom dia") for i in range(5)))

    asyncio.run(many())
    assert runner._locks == {}
