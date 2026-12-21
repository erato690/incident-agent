"""Persistência entre processos (SqliteSaver), corte do histórico e zeragem por investigação."""

from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage

from agent.multiagent.adapters.langgraph.execution import state_to_response
from agent.multiagent.adapters.langgraph.graph import RESET, accumulate, append_unique
from agent.multiagent.contracts import FalsifiableCheck
from tests.entry_fakes import FakeRouter, config, make_graph, stub_investigation
from tests.investigation_fakes import (
    FakePlanner,
    FakeSpecialists,
    FakeSupervisor,
    finding,
)
from tests.investigation_fakes import build_graph as build_investigation

OBS = "call_observability"


def _graph(path: Path, **options):
    return make_graph(use_checkpointer=True, checkpoint_path=path, **options)


def _turn(graph, text: str, thread: str = "t1") -> dict:
    return graph.invoke({"messages": [HumanMessage(text)]}, config(thread))


def test_second_turn_in_a_new_graph_uses_the_service_of_the_first(tmp_path: Path) -> None:
    file = tmp_path / "checkpoints.sqlite"
    first = _graph(file)
    state = _turn(first, "o pedidos-api está com erro")
    first.checkpointer.conn.close()
    assert state["service"] == "pedidos-api"

    router = FakeRouter()
    second = _graph(file, router=router)  # grafo montado do zero, outro "processo"
    result = _turn(second, "e agora, o que mais olho?")
    assert router.calls[0]["history"], "o histórico da primeira conversa foi restaurado"
    assert result["service"] == "pedidos-api"
    assert router.calls[0]["service"] == "pedidos-api"
    assert len(result["messages"]) == 4  # duas perguntas e duas respostas


def test_other_thread_does_not_see_the_first_session(tmp_path: Path) -> None:
    graph = _graph(tmp_path / "c.sqlite")
    _turn(graph, "o pedidos-api está com erro", "a")
    other = _turn(graph, "e agora?", "b")
    assert other.get("service") is None


def test_long_history_is_trimmed_but_observations_stay_whole(tmp_path: Path) -> None:
    graph = _graph(tmp_path / "c.sqlite", history_max_tokens=60)
    observations = ["log: Connection is not available", "metrica: pool 20/20"]
    past = [
        m
        for i in range(30)
        for m in (HumanMessage(f"pergunta longa número {i} " * 3), AIMessage(f"resposta {i} " * 3))
    ]
    result = graph.invoke(
        {"messages": [*past, HumanMessage("erro na pedidos-api")], "observations": observations},
        config("t"),
    )
    assert len(result["filtered_messages"]) < len(result["messages"])
    assert len(result["messages"]) >= 62  # o checkpointer guarda a conversa inteira
    assert result["observations"] == observations


def test_accumulate_reducer_appends_and_resets_on_the_sentinel() -> None:
    assert accumulate([{"a": 1}], [{"b": 2}]) == [{"a": 1}, {"b": 2}]
    assert accumulate([{"a": 1}], [RESET, {"c": 3}]) == [{"c": 3}]
    assert accumulate([{"a": 1}], [RESET]) == []
    assert accumulate(None, [{"a": 1}]) == [{"a": 1}]


def test_append_unique_reducer_never_drops_or_duplicates() -> None:
    assert append_unique(["a", "b"], ["b", "c"]) == ["a", "b", "c"]
    assert append_unique(None, ["a"]) == ["a"]
    assert append_unique(["a"], None) == ["a"]


def test_second_investigation_in_the_thread_does_not_pile_up_findings(tmp_path: Path) -> None:
    graph = _graph(tmp_path / "c.sqlite", investigation=stub_investigation())
    first = _turn(graph, "erro na pedidos-api")
    second = _turn(graph, "outro erro na pedidos-api")
    assert len(first["findings"]) == len(second["findings"]) == 1
    assert len(second["trajectory"]) == 1


def test_real_investigation_twice_in_one_thread_starts_clean(tmp_path: Path) -> None:
    specialists = FakeSpecialists(
        {"observability": [finding("observability", "dependencia_externa", 0.9)]}
    )
    check = FalsifiableCheck(
        description_text="gateway 503", kind="log_contains", service="pagamentos-api", target="503"
    )
    planner = FakePlanner({"dependencia_externa": [check]})
    supervisor = FakeSupervisor(OBS, None, OBS, None)
    investigation = build_investigation("gateway_fora", specialists, supervisor, planner)
    graph = _graph(tmp_path / "c.sqlite", investigation=investigation)
    first = _turn(graph, "erro na pagamentos-api")
    second = _turn(graph, "ainda erro na pagamentos-api")
    assert len(second["findings"]) == len(first["findings"])
    assert len(second["envelopes"]) == len(first["envelopes"])
    assert len(second["trajectory"]) == len(first["trajectory"])
    assert len(second["supervisor_messages"]) == len(first["supervisor_messages"])
    assert second["analysis"]["cause_status"] == "asserted"


def test_turns_that_do_not_investigate_keep_the_last_analysis(tmp_path: Path) -> None:
    graph = _graph(tmp_path / "c.sqlite")
    _turn(graph, "erro na pedidos-api")
    greeting = _turn(graph, "bom dia")
    assert greeting["analysis"]["summary"] == "Análise a"
    assert state_to_response(greeting).analysis is None  # não é desta rodada


def test_turn_without_synthesis_does_not_return_the_previous_analysis(tmp_path: Path) -> None:
    from langgraph.graph import END, START, StateGraph

    from agent.multiagent.adapters.langgraph.graph import MultiagentState

    empty = StateGraph(MultiagentState)
    empty.add_node("nothing", lambda state: {})
    empty.add_edge(START, "nothing")
    empty.add_edge("nothing", END)
    graph = _graph(tmp_path / "c.sqlite", investigation=stub_investigation())
    _turn(graph, "erro na pedidos-api")
    graph = _graph(tmp_path / "c.sqlite", investigation=empty.compile())
    state = _turn(graph, "outro erro na pedidos-api")
    assert state["analysis"] is None
    assert state_to_response(state).route == "error"
