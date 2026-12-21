"""Investigação multiagente de ponta a ponta, com modelos falsos e cenários gravados."""

from types import SimpleNamespace

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver

from agent.multiagent.adapters.langgraph.investigation import (
    build_enrich_node,
    build_execute_node,
    build_query_memory_node,
)
from agent.multiagent.adapters.langgraph.specialists import _format_task_prompt
from agent.multiagent.contracts import FalsifiableCheck, ReviewedVote
from agent.multiagent.infra.topology import TopologyGraph
from tests.investigation_fakes import (
    FakeAuditor,
    FakeDebate,
    FakePlanner,
    FakeSpecialists,
    FakeSupervisor,
    FakeSynth,
    answer,
    build_graph,
    finding,
    initial_state,
    run_with_answers,
)

OBS, DATA, CODE = "call_observability", "call_data", "call_code"


def _call_message(name: str, id_: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": {"goal": "g"}, "id": id_}])


DB_CHECK = FalsifiableCheck(
    description_text="database anomaly", kind="anomalous_database", service="pedidos-api"
)
DEPLOY_CHECK = FalsifiableCheck(
    description_text="deploy before symptom", kind="deploy_before_symptom", service="pedidos-api"
)


def test_gateway_fora_ends_asserted_with_external_dependency() -> None:
    specialists = FakeSpecialists(
        {"observability": [finding("observability", "dependencia_externa", 0.9)]}
    )
    check = FalsifiableCheck(
        description_text="gateway 503", kind="log_contains", service="pagamentos-api", target="503"
    )
    planner = FakePlanner({"dependencia_externa": [check]})
    graph = build_graph("gateway_fora", specialists, FakeSupervisor(OBS, None), planner)
    result = graph.invoke(initial_state("pagamentos-api"))
    assert result["consensus"]["scoreboard"]["winner"] == "dependencia_externa"
    assert result["tester_verdict"]["verdict"] == "approved"
    assert result["tester_verdict"]["hypothesis"] == "dependencia_externa"
    assert result["analysis"]["cause_status"] == "asserted"


def test_pool_esgotado_records_scoreboard_with_debate() -> None:
    specialists = FakeSpecialists(
        {
            "observability": [finding("observability", "pool_conexoes", 0.7)],
            "data": [finding("data", "pool_conexoes", 0.8)],
            "code": [finding("code", "deploy_com_bug", 0.9)],
        }
    )
    vote = lambda w, c: ReviewedVote(  # noqa: E731
        worker=w, hypothesis="pool_conexoes", confidence=c, justification="revisado"
    )
    debate = FakeDebate(
        {
            "observability": vote("observability", 0.7),
            "data": vote("data", 0.8),
            "code": vote("code", 0.6),
        }
    )
    check = FalsifiableCheck(
        description_text="pool log",
        kind="log_contains",
        service="pedidos-api",
        target="Connection is not available",
    )
    planner = FakePlanner({"pool_conexoes": [check]})
    supervisor = FakeSupervisor(OBS, DATA, CODE, None)
    graph = build_graph("pool_esgotado", specialists, supervisor, planner, debate=debate)
    result = graph.invoke(initial_state("pedidos-api"))
    board = result["consensus"]["scoreboard"]
    assert len(board["rounds"]) == 2
    assert board["winner"] == "pool_conexoes"
    assert result["tester_verdict"]["verdict"] == "approved"


def test_banco_lento_rejects_deploy_and_final_analysis_blames_database() -> None:
    specialists = FakeSpecialists(
        {
            "observability": [finding("observability", "banco_lento", 0.3)],
            "data": [finding("data", "banco_lento", 0.4)],
            "code": [
                finding("code", "deploy_com_bug", 0.9),
                finding("code", "banco_lento", 0.2),
            ],
        }
    )
    planner = FakePlanner({"deploy_com_bug": [DEPLOY_CHECK], "banco_lento": [DB_CHECK]})
    supervisor = FakeSupervisor(OBS, DATA, CODE, None, CODE, None)
    synth = FakeSynth()
    graph = build_graph("banco_lento_com_deploy", specialists, supervisor, planner, synth=synth)
    result = graph.invoke(initial_state("pedidos-api"))
    tester_part = synth.prompts[-1].split("Tester verdict: ")[1].split("\nReviewer")[0]
    assert "deploy_com_bug" not in tester_part
    assert result["rejected_hypotheses"] == ["deploy_com_bug"]
    assert result["tester_rejections"] == 1
    assert result["tester_verdict"]["hypothesis"] == "banco_lento"
    assert result["tester_verdict"]["verdict"] == "approved"
    assert result["analysis"]["category"] == "banco_lento"
    assert "deploy" not in result["analysis"]["summary"].lower()
    second_code_task = specialists.tasks["code"][1]
    assert any("Lacuna do Testador" in line for line in second_code_task.current_hypotheses)
    assert "Hipótese reprovada pelo Testador: deploy_com_bug" in second_code_task.current_hypotheses


def test_failing_specialist_becomes_failure_finding_and_investigation_ends() -> None:
    specialists = FakeSpecialists(
        {
            "observability": [RuntimeError("logs fora do ar")],
            "data": [finding("data", "banco_lento", 0.8)],
        }
    )
    planner = FakePlanner({"banco_lento": [DB_CHECK]})
    graph = build_graph("banco_lento_com_deploy", specialists, FakeSupervisor(OBS, None), planner)
    result = graph.invoke(initial_state("pedidos-api"))
    failed = [f for f in result["findings"] if f["status"] == "failure"]
    assert [f["worker"] for f in failed] == ["observability"]
    assert "logs fora do ar" in failed[0]["error"]
    assert result["analysis"] is not None


def test_no_valid_vote_ends_inconclusive_without_crashing() -> None:
    boom = {name: [RuntimeError("fora")] for name in ("observability", "data", "code")}
    synth = FakeSynth()
    graph = build_graph(
        "gateway_fora",
        FakeSpecialists(boom),
        FakeSupervisor(OBS, None),
        FakePlanner({}),
        synth=synth,
        checkpointer=MemorySaver(),
    )
    result = run_with_answers(graph, initial_state("pagamentos-api"), answer("close"))
    assert result["tester_verdict"]["verdict"] == "unverifiable"
    assert "hypothesis" not in synth.prompts[-1].split("Tester verdict: ")[1].split("\nReviewer")[0]
    assert result["analysis"]["cause_status"] == "inconclusive"


def test_reviewer_rejecting_twice_leaves_reviewed_false() -> None:
    specialists = FakeSpecialists({"data": [finding("data", "banco_lento", 0.8)]})
    graph = build_graph(
        "banco_lento_com_deploy",
        specialists,
        FakeSupervisor(DATA, None),
        FakePlanner({"banco_lento": [DB_CHECK]}),
        auditor=FakeAuditor(False),
    )
    result = graph.invoke(initial_state("pedidos-api"))
    assert result["synthesis_attempts"] == 2
    assert result["analysis"]["reviewed"] is False


def test_collection_closing_with_two_specialists_calls_the_third_before_consensus() -> None:
    specialists = FakeSpecialists(
        {
            "observability": [finding("observability", "banco_lento", 0.5)],
            "data": [finding("data", "banco_lento", 0.8, new_fact=False)],
            "code": [finding("code", "banco_lento", 0.4)],
        }
    )
    graph = build_graph(
        "banco_lento_com_deploy",
        specialists,
        FakeSupervisor(OBS, DATA, None),
        FakePlanner({"banco_lento": [DB_CHECK]}),
    )
    result = graph.invoke(initial_state("pedidos-api"))
    assert len(specialists.tasks["code"]) == 1
    assert result["executed_specialists"] == ["observability", "data", "code"]
    voters = {v["worker"] for v in result["consensus"]["scoreboard"]["rounds"][0]["votes"]}
    assert voters == {"observability", "data", "code"}


def test_execute_task_carries_state_context_to_specialist_prompt() -> None:
    """T076: hipóteses, lacuna, pista, topologia e memória chegam ao prompt do especialista."""
    specialists = FakeSpecialists({"code": [finding("code", "banco_lento", 0.5)]})
    execute = build_execute_node(specialists.tools())
    state = {
        "service": "pedidos-api",
        "supervisor_messages": [_call_message("call_code", "c1")],
        "current_hypotheses": ["deploy_com_bug"],
        "tester_verdict": {"verdict": "rejected", "gap": "deploy depois do sintoma"},
        "human_hint": "olhe o banco antes",
        "topology_context": "Topologia de pedidos-api: depende de db-principal",
        "memory_context": "Incidente INC-7: reindexação travou o estoque",
    }
    execute(state)
    prompt = _format_task_prompt(specialists.tasks["code"][0])
    for expected in (
        "deploy_com_bug",
        "deploy depois do sintoma",
        "olhe o banco antes",
        "depende de db-principal",
        "INC-7",
    ):
        assert expected in prompt
    assert specialists.tasks["code"][0].service == "pedidos-api"


def test_execute_updates_state_and_answers_every_tool_call() -> None:
    specialists = FakeSpecialists({"data": [finding("data", "banco_lento", 0.5)]})
    execute = build_execute_node(specialists.tools())
    message = AIMessage(
        content="",
        tool_calls=[
            {"name": "call_data", "args": {"goal": "g"}, "id": "a"},
            {"name": "call_inexistente", "args": {}, "id": "b"},
        ],
    )
    update = execute({"supervisor_messages": [message], "round_number": 2})
    replies = update["supervisor_messages"]
    assert [m.tool_call_id for m in replies] == ["a", "b"]
    assert all(isinstance(m, ToolMessage) for m in replies)
    assert update["round_number"] == 3
    assert update["new_fact"] is True
    assert update["executed_specialists"] == ["data"]
    assert update["findings"][0]["worker"] == "data"
    request, reply = update["envelopes"]
    assert (request["sender"], request["recipient"], request["status"]) == (
        "supervisor",
        "data",
        "pending",
    )
    assert (reply["sender"], reply["recipient"]) == ("data", "supervisor")
    assert request["task_id"] == reply["task_id"]


def test_enrich_fills_topology_and_wiki_and_resets_counters() -> None:
    class Wiki:
        def invoke(self, args):
            return f"FATO DA WIKI sobre {args['subject']}"

    node = build_enrich_node(TopologyGraph(), Wiki())
    update = node({"service": "pedidos-api", "masked_message": "5xx", "round_number": 5})
    assert "pedidos-api" in update["topology_context"]
    assert update["wiki_context"] == "FATO DA WIKI sobre pedidos-api"
    assert update["round_number"] == 0
    assert update["executed_specialists"] == []


def test_query_memory_uses_observability_main_log_line() -> None:
    class Memory:
        def __init__(self):
            self.asked = None

        def query_episodes(self, service, text):
            self.asked = (service, text)
            episode = SimpleNamespace(
                incident_id="INC-7", service=service, summary="pool", cause="pool_max baixo"
            )
            return [SimpleNamespace(episode=episode)]

    memory = Memory()
    state = {
        "service": "pedidos-api",
        "findings": [{"worker": "observability", "main_log_line": "[ERROR] pool esgotado"}],
    }
    update = build_query_memory_node(memory)(state)
    assert memory.asked == ("pedidos-api", "[ERROR] pool esgotado")
    assert update["memory_queried"] is True
    assert "pool_max baixo" in update["memory_context"]
    assert build_query_memory_node(None)(state) == {"memory_context": "", "memory_queried": True}


def test_memory_queried_once_after_first_observability_finding() -> None:
    specialists = FakeSpecialists(
        {
            "observability": [
                finding("observability", "banco_lento", 0.5, main_log_line="[ERROR] lock wait")
            ],
            "data": [finding("data", "banco_lento", 0.8)],
        }
    )

    class Memory:
        calls = 0

        def query_episodes(self, service, text):
            Memory.calls += 1
            return []

    graph = build_graph(
        "banco_lento_com_deploy",
        specialists,
        FakeSupervisor(OBS, DATA, None),
        FakePlanner({"banco_lento": [DB_CHECK]}),
        memory=Memory(),
    )
    result = graph.invoke(initial_state("pedidos-api"))
    assert Memory.calls == 1
    assert result["memory_queried"] is True


def test_rejected_hypothesis_is_not_sent_to_the_tester_again() -> None:
    specialists = FakeSpecialists(
        {
            "observability": [finding("observability", "banco_lento", 0.3)],
            "data": [finding("data", "banco_lento", 0.4)],
            "code": [finding("code", "deploy_com_bug", 0.9)],
        }
    )
    planner = FakePlanner({"deploy_com_bug": [DEPLOY_CHECK], "banco_lento": [DB_CHECK]})
    supervisor = FakeSupervisor(OBS, DATA, CODE, None, CODE, None)
    graph = build_graph("banco_lento_com_deploy", specialists, supervisor, planner)
    result = graph.invoke(initial_state("pedidos-api"))
    # o código segue votando deploy_com_bug, mas a hipótese reprovada sai do placar
    assert result["consensus"]["scoreboard"]["winner"] == "banco_lento"
    assert result["tester_verdict"]["verdict"] == "approved"
    assert result["tester_rejections"] == 1


def test_only_rejected_votes_left_goes_inconclusive() -> None:
    specialists = FakeSpecialists({"code": [finding("code", "deploy_com_bug", 0.9)]})
    planner = FakePlanner({"deploy_com_bug": [DEPLOY_CHECK]})
    synth = FakeSynth()
    graph = build_graph(
        "banco_lento_com_deploy",
        specialists,
        FakeSupervisor(CODE, None, CODE, None),
        planner,
        synth=synth,
        checkpointer=MemorySaver(),
    )
    result = run_with_answers(graph, initial_state("pedidos-api"), answer("close"))
    assert result["tester_verdict"]["verdict"] == "rejected"
    assert result["analysis"]["cause_status"] == "inconclusive"


def test_wiki_context_reaches_specialist_prompt() -> None:
    specialists = FakeSpecialists({"data": [finding("data", "banco_lento", 0.5)]})
    execute = build_execute_node(specialists.tools())
    state = {
        "supervisor_messages": [_call_message("call_data", "c1")],
        "wiki_context": "FATO DA WIKI: limite de 100 conexões",
    }
    execute(state)
    assert "limite de 100 conexões" in _format_task_prompt(specialists.tasks["data"][0])


def test_execute_runs_only_the_first_tool_call() -> None:
    specialists = FakeSpecialists({})
    execute = build_execute_node(specialists.tools())
    message = AIMessage(
        content="",
        tool_calls=[
            {"name": "call_data", "args": {"goal": "g"}, "id": "a"},
            {"name": "call_code", "args": {"goal": "g"}, "id": "b"},
        ],
    )
    update = execute({"supervisor_messages": [message], "round_number": 2})
    assert [m.tool_call_id for m in update["supervisor_messages"]] == ["a", "b"]
    assert "ignorada" in update["supervisor_messages"][1].content
    assert update["round_number"] == 3
    assert update["executed_specialists"] == ["data"]
    assert specialists.tasks["code"] == []


def test_single_rejected_hypothesis_keeps_rejection_and_pauses() -> None:
    """Única hipótese reprovada: o veredito segue `rejected`, não vira "sem hipótese"."""
    specialists = FakeSpecialists(
        {name: [finding(name, "pool_conexoes", 0.8)] for name in ("observability", "data", "code")}
    )
    wrong = FalsifiableCheck(
        description_text="no such log",
        kind="log_contains",
        service="pedidos-api",
        target="texto que não existe",
    )
    planner = FakePlanner({"pool_conexoes": [wrong]})
    graph = build_graph(
        "pool_esgotado",
        specialists,
        FakeSupervisor(OBS, None, DATA, None),
        planner,
        checkpointer=MemorySaver(),
    )
    result = run_with_answers(graph, initial_state("pedidos-api"), answer("close"))
    verdict = result["tester_verdict"]
    assert verdict["verdict"] == "rejected"
    assert "pool_conexoes" in verdict["gap"]
    assert result["rejected_hypotheses"] == ["pool_conexoes"]
    assert result["tester_rejections"] == 2
    assert result["analysis"]["cause_status"] == "inconclusive"


def test_default_investigation_enriches_with_the_project_topology() -> None:
    """O subgrafo padrão usa a topologia montada dos dados do projeto, não um grafo vazio."""
    from unittest.mock import MagicMock

    from agent.multiagent.adapters.langgraph.graph import build_default_investigation

    investigation = build_default_investigation(MagicMock(), scenario="pool_esgotado")
    update = investigation.nodes["enrich"].invoke({"service": "pedidos-api", "messages": []})

    assert "não encontrado" not in update["topology_context"]
    assert "pedidos-api --dependsOn--> db-principal" in update["topology_context"]
