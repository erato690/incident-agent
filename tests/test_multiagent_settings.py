"""Os valores de `Settings` chegam ao grafo, às arestas, à pausa e ao domínio."""

from unittest.mock import MagicMock

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent.multiagent.adapters.langgraph import investigation as inv
from agent.multiagent.adapters.langgraph.consensus import build_evaluate_node
from agent.multiagent.adapters.langgraph.graph import build_default_investigation
from agent.multiagent.adapters.langgraph.pause import render_pause
from agent.multiagent.adapters.langgraph.specialists import extract_trajectory
from agent.multiagent.adapters.langgraph.synthesis import route_after_review
from agent.multiagent.adapters.langgraph.writing import _history_text
from agent.multiagent.contracts import HumanPause, ReviewedVote
from agent.multiagent.domain.consensus import (
    ConsensusScoreboard,
    calculate_scoreboard,
    decide_consensus,
)
from agent.multiagent.domain.stopping import (
    can_accept_hint,
    can_redo_synthesis,
    continue_collection,
    next_after_tester,
)
from agent.multiagent.infra.topology import build_topology_graph
from agent.settings import load_settings
from tests.entry_fakes import config, make_graph


def _settings(**groups):
    return load_settings(yaml_file=None, env_file=None, **groups)


# --- (a) a raiz de composição usa os valores da configuração ----------------------------


def test_history_max_tokens_from_settings_reaches_manage_history() -> None:
    long = "x" * 400
    messages = [HumanMessage(long), AIMessage(long), HumanMessage("erro na pedidos-api")]

    def window(settings):
        graph = make_graph(settings=settings)
        return graph.invoke({"messages": messages}, config("t"))["filtered_messages"]

    assert len(window(_settings())) == 3
    assert len(window(_settings(history={"max_tokens": 30}))) == 1


def test_explicit_history_argument_wins_over_settings() -> None:
    messages = [HumanMessage("x" * 400), AIMessage("y" * 400), HumanMessage("erro")]
    graph = make_graph(settings=_settings(history={"max_tokens": 30}), history_max_tokens=6000)
    assert len(graph.invoke({"messages": messages}, config("t"))["filtered_messages"]) == 3


def test_checkpoint_file_comes_from_settings(tmp_path) -> None:
    target = tmp_path / "pasta" / "pontos.sqlite"
    make_graph(use_checkpointer=True, settings=_settings(paths={"checkpoint_file": target}))
    assert target.exists()


def test_default_investigation_enrich_carries_the_configured_limits() -> None:
    settings = _settings(
        investigation={
            "max_rounds": 3,
            "max_tester_rejections": 1,
            "max_hints": 0,
            "max_syntheses": 4,
            "neighborhood_steps": 1,
        }
    )
    graph = build_default_investigation(MagicMock(), settings=settings)
    update = graph.nodes["enrich"].invoke({"service": "pedidos-api", "messages": []})

    assert (update["max_rounds"], update["max_tester_rejections"]) == (3, 1)
    assert (update["max_hints"], update["max_syntheses"]) == (0, 4)


def test_edges_read_the_limits_from_the_state() -> None:
    state = {"new_fact": True, "round_number": 3, "max_rounds": 3}
    assert inv.route_after_collection(state) == "complete_votes"
    assert inv.route_after_collection({**state, "max_rounds": 8}) == "dispatch"

    rejected = {"tester_verdict": {"verdict": "rejected"}, "tester_rejections": 1}
    assert inv.route_after_tester(rejected) == "dispatch"
    assert inv.route_after_tester({**rejected, "max_tester_rejections": 1}) == "escalation_pause"

    review = {"audit_review": {"approved": False}, "synthesis_attempts": 1}
    assert route_after_review(review) == "synthesize"
    assert route_after_review({**review, "max_syntheses": 1}) == "end"


def test_evaluate_node_uses_the_configured_tolerance() -> None:
    votes = [
        ReviewedVote(worker="data", hypothesis="pool_conexoes", confidence=0.8, justification=""),
        ReviewedVote(worker="code", hypothesis="deploy_com_bug", confidence=0.7, justification=""),
    ]
    board = calculate_scoreboard(votes).model_dump(mode="json")
    state = {"debate_votes": [v.model_dump(mode="json") for v in votes]}
    assert board["margin"] < 0.15
    assert build_evaluate_node(tolerance=0.01)(state)["consensus"]["outcome"] == "winner"
    assert build_evaluate_node()(state)["consensus"]["outcome"] == "debate"


def test_topology_paths_come_from_settings(tmp_path, monkeypatch) -> None:
    settings = _settings(
        paths={
            "database": tmp_path / "nada.db",
            "scenarios_dir": tmp_path / "cenarios",
            "documents_dir": tmp_path / "docs",
        }
    )
    monkeypatch.setattr("agent.multiagent.infra.topology.get_settings", lambda: settings)
    default = build_topology_graph()
    assert "não encontrado" in default.summarize_neighborhood("pedidos-api", 1)


# --- (b) texto da pausa -----------------------------------------------------------------


def _round_limit(proposal):
    return HumanPause(reason="round_limit", proposal=proposal, options=["hint", "close"])


def test_pause_text_shows_the_configured_max_rounds() -> None:
    assert "limite de 3 rodadas" in render_pause(_round_limit({"max_rounds": 3}))
    assert "limite de 8 rodadas" in render_pause(_round_limit({}))


def test_escalation_proposal_carries_max_rounds() -> None:
    assert inv._escalation_proposal({"max_rounds": 5}, None)["max_rounds"] == 5
    assert inv._escalation_proposal({}, None)["max_rounds"] == 8
    state = {"round_number": 5, "max_rounds": 5, "tester_verdict": {"verdict": "rejected"}}
    assert inv._escalation_reason(state) == "round_limit"


# --- (c) o domínio aceita os parâmetros -------------------------------------------------


def test_stopping_functions_honor_keyword_limits() -> None:
    assert continue_collection(True, 3, max_rounds=3) is False
    assert continue_collection(True, 3, max_rounds=4) is True
    assert next_after_tester("rejected", 1, 3, max_rounds=3) == "pause"
    assert next_after_tester("rejected", 1, 3, max_tester_rejections=1) == "pause"
    assert next_after_tester("rejected", 2, 3, max_tester_rejections=3) == "dispatch"
    assert can_accept_hint(False, max_hints=0) is False
    assert can_redo_synthesis(2, max_syntheses=3) is True


def test_consensus_decision_honors_keyword_limits() -> None:
    votes = [
        ReviewedVote(worker="data", hypothesis="pool_conexoes", confidence=0.8, justification=""),
        ReviewedVote(worker="code", hypothesis="deploy_com_bug", confidence=0.7, justification=""),
    ]
    board: ConsensusScoreboard = calculate_scoreboard(votes)
    assert decide_consensus(board, 1).outcome == "debate"
    assert decide_consensus(board, 1, tolerance=0.01).outcome == "winner"
    assert decide_consensus(board, 2, max_debate_rounds=2).outcome == "tied"


# --- cortes e histórico dos adaptadores -------------------------------------------------


def test_trajectory_cuts_follow_the_configured_sizes() -> None:
    call = AIMessage(content="", tool_calls=[{"name": "search_logs", "args": {}, "id": "1"}])
    reply = ToolMessage(content="Tool error: " + "z" * 50, tool_call_id="1", name="search_logs")
    step = extract_trajectory([call, reply], observation_chars=20, error_chars=10)[0]
    assert (len(step.observation or ""), len(step.error or "")) == (20, 10)


def test_record_history_window_follows_the_configured_turns() -> None:
    messages = [HumanMessage(f"m{i}") for i in range(5)]
    assert _history_text({"messages": messages}, 2).splitlines() == [
        "Engineer: m3",
        "Engineer: m4",
    ]


def test_default_investigation_gives_the_data_specialist_query_sql(monkeypatch) -> None:
    # desenho aprovado: o especialista de Dados tem query_database_stats e query_sql
    from agent.multiagent.adapters.langgraph import graph as graph_module

    seen: dict = {}
    original = graph_module.build_specialists_agent_tools

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(graph_module, "build_specialists_agent_tools", spy)
    build_default_investigation(MagicMock(), settings=_settings())
    database = seen.get("sql_database")
    assert database is not None
    assert "erro" not in database.execute("SELECT COUNT(*) FROM incidentes").casefold()


def test_passed_source_reaches_the_specialists_and_the_tester(monkeypatch) -> None:
    from agent.multiagent.adapters.langgraph import graph as graph_module
    from agent.shop import ShopSource

    seen: dict = {}
    for name in ("build_specialists_agent_tools", "build_tester_a2a"):
        original = getattr(graph_module, name)

        def spy(*args, _original=original, _name=name, **kwargs):
            seen[_name] = args[1]
            return _original(*args, **kwargs)

        monkeypatch.setattr(graph_module, name, spy)
    source = ShopSource.recorded("rate_limit")
    build_default_investigation(MagicMock(), "pool_esgotado", source=source, settings=_settings())
    assert seen["build_specialists_agent_tools"] is source
    assert seen["build_tester_a2a"] is source
