"""Supervisor: só despacha, uma ferramenta por vez, e a parada roda depois do executor."""

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent.multiagent.adapters.langgraph.investigation import (
    SYSTEM_DISPATCH,
    build_dispatch_node,
    route_after_dispatch,
    route_after_execute,
)
from agent.multiagent.contracts import FalsifiableCheck
from agent.multiagent.domain.stopping import MAX_ROUNDS
from tests.investigation_fakes import (
    FakePlanner,
    FakeSpecialists,
    FakeSupervisor,
    build_graph,
    finding,
    initial_state,
)

OBS = "call_observability"
PLANNER = FakePlanner(
    {
        "banco_lento": [
            FalsifiableCheck(
                description_text="database anomaly",
                kind="anomalous_database",
                service="pedidos-api",
            )
        ]
    }
)


def test_dispatch_binds_only_the_three_agent_tools_without_parallel_calls() -> None:
    supervisor = FakeSupervisor(OBS)
    build_dispatch_node(supervisor, FakeSpecialists({}).tools())
    tools, kwargs = supervisor.bound[0]
    assert sorted(tool.name for tool in tools) == ["call_code", "call_data", "call_observability"]
    assert kwargs == {"parallel_tool_calls": False}


def test_prompt_is_english_only_dispatches_and_ends_with_language_rule() -> None:
    assert "only dispatch" in SYSTEM_DISPATCH
    assert SYSTEM_DISPATCH.rstrip().endswith("Always answer in Brazilian Portuguese.")


def test_dispatch_prompt_shows_hypotheses_gap_and_hint() -> None:
    supervisor = FakeSupervisor(OBS)
    node = build_dispatch_node(supervisor, FakeSpecialists({}).tools())
    node(
        {
            "masked_message": "5xx na pedidos-api",
            "current_hypotheses": ["deploy_com_bug"],
            "tester_verdict": {"verdict": "rejected", "gap": "deploy depois do sintoma"},
            "human_hint": "olhe o banco",
        }
    )
    text = supervisor.prompts[0][1].content
    assert "deploy_com_bug" in text
    assert "deploy depois do sintoma" in text
    assert "olhe o banco" in text


def test_stopping_rule_is_not_evaluated_before_the_executor() -> None:
    call = AIMessage(content="", tool_calls=[{"name": OBS, "args": {"goal": "g"}, "id": "x"}])
    state = {"supervisor_messages": [call], "new_fact": False, "round_number": MAX_ROUNDS}
    assert route_after_dispatch(state) == "execute"
    assert route_after_execute({**state, "memory_queried": True}) == "complete_votes"


def test_every_tool_call_gets_a_tool_message() -> None:
    specialists = FakeSpecialists({"observability": [finding("observability", "banco_lento")]})
    supervisor = FakeSupervisor(OBS, "call_data", None)
    graph = build_graph("banco_lento_com_deploy", specialists, supervisor, PLANNER)
    state = graph.invoke(initial_state("pedidos-api"))
    messages = state["supervisor_messages"]
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    asked = {c["id"] for m in messages if isinstance(m, AIMessage) for c in m.tool_calls}
    assert asked and asked == answered


def test_round_number_never_exceeds_the_limit() -> None:
    specialists = FakeSpecialists({"observability": [finding("observability", "banco_lento")]})
    supervisor = FakeSupervisor(OBS, repeat_last=True)
    graph = build_graph("banco_lento_com_deploy", specialists, supervisor, PLANNER)
    result = graph.invoke(initial_state("pedidos-api"))
    assert result["round_number"] == MAX_ROUNDS
    assert len(specialists.tasks["observability"]) == MAX_ROUNDS


def test_redispatch_always_ends_with_a_human_message() -> None:
    supervisor = FakeSupervisor(OBS)
    node = build_dispatch_node(supervisor, FakeSpecialists({}).tools())
    call = AIMessage(content="", tool_calls=[{"name": OBS, "args": {"goal": "g"}, "id": "x"}])
    reply = ToolMessage(content="{}", tool_call_id="x", name=OBS)
    stray = AIMessage(content="coleta suficiente")
    node({"supervisor_messages": [call, reply, stray], "tester_verdict": {"gap": "falta deploy"}})
    assert isinstance(supervisor.prompts[0][-1], HumanMessage)
    assert "falta deploy" in supervisor.prompts[0][-1].content


def test_dispatch_prompt_shows_wiki_and_brief_findings() -> None:
    supervisor = FakeSupervisor(OBS)
    node = build_dispatch_node(supervisor, FakeSpecialists({}).tools())
    long_fact = {"fact": "x" * 500, "source": "search_logs"}
    findings = [{"worker": "data", "hypothesis": "banco_lento", "facts": [long_fact]}]
    node({"wiki_context": "FATO DA WIKI: limite", "findings": findings})
    text = supervisor.prompts[0][-1].content
    assert "FATO DA WIKI: limite" in text
    assert "x" * 50 not in text
