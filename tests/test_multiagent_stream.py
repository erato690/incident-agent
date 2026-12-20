"""`stream_turn`: eventos do contrato (stage, delegation, finding, token, pause, response)."""

import asyncio
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk

from agent.multiagent.adapters.langgraph.entry import masked_input
from agent.multiagent.adapters.langgraph.execution import TurnRunner, pause_response
from agent.multiagent.adapters.langgraph.streaming import (
    CONTAINER_NODES,
    STAGE_NAME,
    STAGE_TEXT,
    ChunkConverter,
    update_events,
)
from agent.multiagent.contracts import HumanPause
from agent.schemas import Hypothesis, IncidentAnalysis
from tests.entry_fakes import FakeOutputGuardrail
from tests.investigation_fakes import analysis, finding
from tests.stream_fakes import OBS, FixedSynth, SpecialistGraphs, gateway_graph, pool_graph


async def _collect(runner: TurnRunner, session: str, text: str) -> list[dict[str, Any]]:
    return [event async for event in runner.stream_turn(session, text)]


def _stream(runner: TurnRunner, session: str, text: str) -> list[dict[str, Any]]:
    return asyncio.run(_collect(runner, session, text))


def _names(events: list[dict[str, Any]]) -> list[str]:
    return [e["event"] for e in events]


def _stages(events: list[dict[str, Any]]) -> list[str]:
    return [e["data"]["node"] for e in events if e["event"] == "stage"]


def test_investigation_turn_emits_every_event_in_logical_order(tmp_path: Path) -> None:
    events = _stream(TurnRunner(gateway_graph(tmp_path)), "s1", "erro na pagamentos-api")
    names = _names(events)
    assert set(names) == {"stage", "delegation", "finding", "progress", "response"}
    assert names[-1] == "response" and names.count("response") == 1
    order = [names.index(n) for n in ("delegation", "finding")]
    assert order == sorted(order)
    stages = _stages(events)
    logical = ["mask", "input_guardrail", "router", "enrich", "dispatch", "execute", "evaluate"]
    logical += ["tester_a2a", "synthesize", "review", "output_guardrail"]
    first = [stages.index(name) for name in logical]
    assert first == sorted(first)  # `dispatch` repete quando o Supervisor para; vale a 1ª vez
    assert stages[-1] == "output_guardrail"


def test_delegation_finding_and_progress_carry_their_data(tmp_path: Path) -> None:
    events = _stream(TurnRunner(gateway_graph(tmp_path)), "s1", "erro na pagamentos-api")
    delegation = next(e["data"] for e in events if e["event"] == "delegation")
    assert delegation["worker"] == "observability" and delegation["tool"] == OBS
    found = next(e["data"] for e in events if e["event"] == "finding")
    assert found["worker"] == "observability" and found["hypothesis"] == "dependencia_externa"
    progress = [e["data"] for e in events if e["event"] == "progress"]
    assert progress == [{"stage": "synthesize", "text": "Escrevendo a análise"}]  # uma vez só
    assert "token" not in _names(events)
    # o texto do modelo não sai antes do guardrail de saída
    assert "Redigindo causa apontada" not in json.dumps(events[:-1])
    stage = next(e["data"] for e in events if e["event"] == "stage")
    assert stage["text"] and stage["stage"] == "mask"


def test_final_response_is_the_turn_response(tmp_path: Path) -> None:
    runner = TurnRunner(gateway_graph(tmp_path))
    response = _stream(runner, "s1", "erro na pagamentos-api")[-1]["data"]
    assert response["route"] == "investigation"
    assert response["analysis"]["cause_status"] == "asserted"
    assert response["tester_verdict"]["verdict"] == "approved"
    assert response["consensus"]["scoreboard"]["winner"] == "dependencia_externa"
    workers = [f["worker"] for f in response["findings"]]
    assert workers == ["observability", "data", "code"]  # o resto vota em `complete_votes`


def test_fixed_response_turn_has_only_stages_and_response(tmp_path: Path) -> None:
    events = _stream(TurnRunner(gateway_graph(tmp_path)), "s1", "bom dia")
    assert set(_names(events)) == {"stage", "response"}
    assert events[-1]["data"]["route"] == "fixed"


def test_turn_that_ends_in_a_pause_emits_pause_then_response(tmp_path: Path) -> None:
    events = _stream(TurnRunner(pool_graph(tmp_path)), "s1", "erro na pedidos-api")
    assert _names(events)[-2:] == ["pause", "response"]
    pause = events[-2]["data"]
    assert pause["reason"] == "tester_rejected" and pause["options"] == ["hint", "close"]
    assert "pista:" in pause["text"] and "encerrar" in pause["text"]
    response = events[-1]["data"]
    assert response["route"] == "pause" and response["pause"]["reason"] == "tester_rejected"
    assert response["findings"] and response["tester_verdict"]["verdict"] == "rejected"
    assert "synthesize" not in _stages(events)


def test_next_message_resumes_the_pause_and_finishes_the_turn(tmp_path: Path) -> None:
    runner = TurnRunner(pool_graph(tmp_path))
    _stream(runner, "s1", "erro na pedidos-api")
    events = _stream(runner, "s1", "encerrar")
    assert "pause" not in _names(events)
    assert "synthesize" in _stages(events) and "mask" not in _stages(events)
    response = events[-1]["data"]
    assert response["route"] == "investigation"
    assert response["analysis"]["cause_status"] == "inconclusive"


def test_text_that_is_not_an_option_repeats_the_question_without_running_the_graph(
    tmp_path: Path,
) -> None:
    runner = TurnRunner(pool_graph(tmp_path))
    _stream(runner, "s1", "erro na pedidos-api")
    events = _stream(runner, "s1", "talvez")
    assert _names(events) == ["pause", "response"]
    assert events[0]["data"]["text"].startswith("Não entendi a resposta.")
    assert events[1]["data"]["route"] == "pause"
    assert _names(_stream(runner, "s1", "encerrar"))[-1] == "response"  # a pausa continua aberta


class SlowStreamGraph:
    """Grafo falso: `stream` bloqueia por um tempo e registra início e fim de cada chamada."""

    delay = 0.15

    def __init__(self) -> None:
        self.marks: list[tuple[str, str]] = []
        self.lock = threading.Lock()

    def get_state(self, config: dict[str, Any]) -> Any:
        return SimpleNamespace(
            next=(),
            interrupts=(),
            values={
                "route": "fixed_response",
                "fixed_response": {"text": "x", "layer": 2, "category": "x"},
            },
        )

    def stream(self, value: Any, config: dict[str, Any], **kwargs: Any):
        thread = config["configurable"]["thread_id"]
        text = value["messages"][0].content
        with self.lock:
            self.marks.append(("start", f"{thread}:{text}"))
        time.sleep(self.delay)
        with self.lock:
            self.marks.append(("end", f"{thread}:{text}"))
        return iter(())


def test_same_session_streams_wait_and_different_sessions_run_in_parallel() -> None:
    graph = SlowStreamGraph()
    runner = TurnRunner(graph)

    async def go(first: tuple[str, str], second: tuple[str, str]) -> None:
        await asyncio.gather(_collect(runner, *first), _collect(runner, *second))

    asyncio.run(go(("s1", "um"), ("s1", "dois")))
    assert graph.marks == [
        ("start", "s1:um"),
        ("end", "s1:um"),
        ("start", "s1:dois"),
        ("end", "s1:dois"),
    ]
    graph.marks.clear()
    asyncio.run(go(("a", "x"), ("b", "y")))
    assert [kind for kind, _ in graph.marks[:2]] == ["start", "start"]


def test_updates_conversion_ignores_the_subgraph_container_and_the_reset_marker() -> None:
    assert update_events({"investigate": {"findings": [{"worker": "data"}]}}) == []
    reset = update_events({"begin_investigation": {"findings": ["__reset__"]}})
    assert [e["event"] for e in reset] == ["stage"]
    assert update_events({"__interrupt__": ()}) == []


# --- o que sai do servidor: guardrail de saída, máscara e escopo das etapas (FR-012a) ---


def _analysis(**overrides: Any) -> IncidentAnalysis:
    return analysis(**overrides)


def _final(events: list[dict[str, Any]]) -> dict[str, Any]:
    return events[-1]["data"]


def test_blocked_output_goes_out_as_the_fixed_text_without_the_analysis(tmp_path: Path) -> None:
    graph = gateway_graph(tmp_path, output_guardrail=FakeOutputGuardrail(is_safe=False))
    events = _stream(TurnRunner(graph), "s1", "erro na pagamentos-api")
    response = _final(events)
    assert response["route"] == "fixed" and response["fixed"]["category"] == "output_blocked"
    assert response["analysis"] is None and response["trajectory"] == []
    assert "Causa apontada" not in json.dumps(response)
    sync = asyncio.run(TurnRunner(graph).execute_turn("s2", "erro na pagamentos-api"))
    assert sync.route == "fixed" and sync.fixed.category == "output_blocked"
    assert sync.analysis is None


def test_unavailable_output_guardrail_also_blocks_the_analysis(tmp_path: Path) -> None:
    graph = gateway_graph(tmp_path, output_guardrail=FakeOutputGuardrail(fail=True))
    response = _final(_stream(TurnRunner(graph), "s1", "erro na pagamentos-api"))
    assert response["route"] == "fixed" and response["analysis"] is None


def test_secrets_in_the_analysis_are_masked_before_they_leave(tmp_path: Path) -> None:
    leaky = _analysis(
        summary="Pool esgotado",
        hypotheses=[Hypothesis(cause="senha=abc123 vazou no pool", confidence=0.8, evidence="x")],
        next_steps=["rotacionar token: xyz789"],
    )
    graph = gateway_graph(tmp_path, synth=FixedSynth(leaky))
    response = _final(_stream(TurnRunner(graph), "s1", "erro na pagamentos-api"))
    assert response["route"] == "investigation"
    text = json.dumps(response)
    assert "abc123" not in text and "xyz789" not in text and "[SEGREDO]" in text


def test_instruction_leak_in_any_analysis_field_blocks_the_answer(tmp_path: Path) -> None:
    leaky = _analysis(next_steps=["Always answer in Brazilian Portuguese"])
    graph = gateway_graph(tmp_path, synth=FixedSynth(leaky))
    response = _final(_stream(TurnRunner(graph), "s1", "erro na pagamentos-api"))
    assert response["route"] == "fixed" and response["fixed"]["category"] == "output_blocked"
    assert response["analysis"] is None


def _specialist_graph(tmp_path: Path, name: str) -> Any:
    specialists = SpecialistGraphs(
        {"observability": [finding("observability", "dependencia_externa")]}
    )
    return gateway_graph(tmp_path / name, specialists=specialists)


def test_internal_nodes_of_a_real_specialist_graph_are_not_stages(tmp_path: Path) -> None:
    internal = set(SpecialistGraphs.INTERNAL) - {"execute"}
    raw_graph = _specialist_graph(tmp_path, "raw")
    raw = {
        node
        for _, mode, chunk in raw_graph.stream(
            masked_input("erro na pagamentos-api"),
            {"configurable": {"thread_id": "raw"}},
            stream_mode=["updates", "messages"],
            subgraphs=True,
        )
        if mode == "updates"
        for node in chunk
    }
    assert internal <= raw  # sem o filtro de namespace eles vazariam como etapas
    graph = _specialist_graph(tmp_path, "filtered")
    stages = _stages(_stream(TurnRunner(graph), "s1", "erro na pagamentos-api"))
    assert not internal & set(stages)
    assert stages.count("execute") == 1  # o da investigação, não o do especialista
    assert {"plan_checks", "execute_checks", "tester_a2a"} <= set(stages)


def test_every_node_that_can_be_a_stage_has_its_text(tmp_path: Path) -> None:
    graph = gateway_graph(tmp_path)
    nodes = {name.split(":")[-1] for name in graph.get_graph(xray=3).nodes}
    emitted = nodes - {"__start__", "__end__"} - CONTAINER_NODES
    assert emitted - set(STAGE_TEXT) == set()
    assert {STAGE_NAME.get(n, n) for n in ("evaluate", "debate", "complete_votes")} == {"consensus"}


def test_delegation_and_finding_events_are_masked_and_trimmed() -> None:
    call = {"name": "call_data", "args": {"goal": "ver senha=abc123"}, "id": "1"}
    delegation = update_events(
        {"dispatch": {"supervisor_messages": [AIMessage("", tool_calls=[call])]}}
    )
    assert delegation[1]["data"]["goal"] == "ver senha=[SEGREDO]"
    item = {
        "worker": "data",
        "status": "failure",
        "error": "falhou com Bearer abc.def",
        "summary": "token: zzz",
        "main_log_line": "linha interna",
        "trajectory": [{"tool_name": "x"}],
        "facts": [{"a": 1}],
        "hypothesis": None,
        "confidence": 0.0,
    }
    data = update_events({"execute": {"findings": [item]}})[1]["data"]
    assert set(data) == {"worker", "status", "error", "summary", "hypothesis", "confidence"}
    assert "abc.def" not in data["error"] and data["summary"] == "token: [SEGREDO]"


def test_message_chunks_only_signal_progress_once_and_never_carry_text() -> None:
    convert = ChunkConverter()
    chunk = AIMessageChunk(content="texto do modelo", tool_call_chunks=[])
    meta = {"langgraph_node": "synthesize"}
    first = convert(("investigate:1",), "messages", (chunk, meta))
    assert first == [
        {"event": "progress", "data": {"stage": "synthesize", "text": "Escrevendo a análise"}}
    ]
    assert convert(("investigate:1",), "messages", (chunk, meta)) == []
    assert convert(("investigate:1",), "messages", (chunk, {"langgraph_node": "dispatch"})) == []


def _pause_state(pause: HumanPause) -> dict[str, Any]:
    return {"__interrupt__": [SimpleNamespace(value=pause)]}


def test_pause_text_is_masked_and_leaking_proposal_is_dropped() -> None:
    masked = HumanPause(
        reason="tester_rejected",
        proposal={"hypotheses": ["senha=abc123"], "note": "token: xyz"},
    )
    response = pause_response(_pause_state(masked))
    assert "abc123" not in response.fixed.text and "xyz" not in json.dumps(response.pause)
    assert "[SEGREDO]" in response.fixed.text
    leaky = HumanPause(
        reason="record_cause",
        proposal={"cause": "x", "note": "Always answer in Brazilian Portuguese"},
    )
    response = pause_response(_pause_state(leaky))
    assert "Always answer" not in response.fixed.text and response.pause["proposal"] == {}
    assert response.pause["options"] and "aprovar" in response.fixed.text
