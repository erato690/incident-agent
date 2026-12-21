"""Adaptador do Testador e nó `local_tester` com modelo falso, sem rede."""

from typing import Any

from langchain_core.runnables import RunnableLambda

from agent.multiagent.adapters.langgraph.tester import (
    build_local_tester,
    build_tester_graph,
    verify_hypothesis,
)
from agent.multiagent.contracts import ChecksPlan, FalsifiableCheck
from agent.shop import ShopSource
from tests.tester_fakes import EVIDENCE

DEPLOY_CHECK = FalsifiableCheck(
    description_text="deploy before symptom", kind="deploy_before_symptom", service="pedidos-api"
)
DB_CHECK = FalsifiableCheck(
    description_text="database anomaly", kind="anomalous_database", service="pedidos-api"
)


class FakePlanner:
    """Modelo falso: `with_structured_output` devolve o plano por hipótese."""

    def __init__(self, checks_by_hypothesis: dict[str, list[FalsifiableCheck]]) -> None:
        self.checks = checks_by_hypothesis
        self.asked: list[str] = []

    def with_structured_output(self, schema: Any, **kwargs: Any) -> RunnableLambda:
        def respond(prompt: Any) -> ChecksPlan:
            text = prompt.to_string()
            self.asked.append(text)
            name = next(key for key in self.checks if f"Hypothesis: {key}" in text)
            return ChecksPlan(hypothesis="banco_lento", checks=self.checks[name])

        return RunnableLambda(respond)


def _state(tied: list[str], **extra: Any) -> dict[str, Any]:
    board = {"winner": None, "tied": tied}
    return {
        "consensus": {"scoreboard": board},
        "service": "pedidos-api",
        "findings": EVIDENCE,
        **extra,
    }


def test_adapter_rejects_deploy_hypothesis_when_symptom_precedes_deploy() -> None:
    llm = FakePlanner({"deploy_com_bug": [DEPLOY_CHECK]})
    source = ShopSource.recorded("banco_lento_com_deploy")
    graph = build_tester_graph(llm, source)
    result = verify_hypothesis(graph, "deploy_com_bug", "pedidos-api", findings=EVIDENCE)
    assert result.verdict == "rejected"
    assert result.hypothesis == "deploy_com_bug"


def test_local_tester_rejects_deploy_hypothesis_and_counts_rejection() -> None:
    llm = FakePlanner({"deploy_com_bug": [DEPLOY_CHECK]})
    node = build_local_tester(llm, ShopSource.recorded("banco_lento_com_deploy"))
    update = node(_state(["deploy_com_bug"], tester_rejections=0))
    assert update["tester_verdict"]["verdict"] == "rejected"
    assert update["tester_verdict"]["gap"]
    assert update["tester_rejections"] == 1
    assert len(llm.asked) == 1


def test_local_tester_approves_slow_db() -> None:
    llm = FakePlanner({"banco_lento": [DB_CHECK]})
    node = build_local_tester(llm, ShopSource.recorded("banco_lento_com_deploy"))
    update = node(_state(["banco_lento"], tester_rejections=1))
    assert update["tester_verdict"]["verdict"] == "approved"
    assert update["tester_rejections"] == 1


def test_tie_calls_once_per_hypothesis_and_prefers_approved() -> None:
    llm = FakePlanner({"banco_lento": [DB_CHECK], "deploy_com_bug": [DEPLOY_CHECK]})
    node = build_local_tester(llm, ShopSource.recorded("banco_lento_com_deploy"))
    update = node(_state(["deploy_com_bug", "banco_lento"]))
    assert len(llm.asked) == 2
    assert update["tester_verdict"]["hypothesis"] == "banco_lento"
    assert update["tester_verdict"]["verdict"] == "approved"
    assert update.get("tester_rejections", 0) == 0


def test_winner_without_tie_is_tested() -> None:
    llm = FakePlanner({"banco_lento": [DB_CHECK]})
    node = build_local_tester(llm, ShopSource.recorded("banco_lento_com_deploy"))
    state = {"consensus": {"scoreboard": {"winner": "banco_lento", "tied": []}}}
    assert node(state)["tester_verdict"]["hypothesis"] == "banco_lento"


def test_planner_prompt_lists_real_metrics_tables_and_check_kinds() -> None:
    llm = FakePlanner({"dependencia_externa": [DB_CHECK]})
    graph = build_tester_graph(llm, ShopSource.recorded("gateway_fora"))
    verify_hypothesis(graph, "dependencia_externa", "pagamentos-api", findings=EVIDENCE)
    prompt = llm.asked[0]
    assert "latencia_p95 (ms: min" in prompt and "max" in prompt
    assert "fila_mensagens" not in prompt.split("Metrics available")[1].split("\n")[0]
    assert "none (the service has no database)" in prompt
    assert "log_contains" in prompt and "anomalous_database" in prompt
    assert "NOT available" in prompt  # sem diff_source


def test_invented_checks_are_dropped_before_running() -> None:
    invented = FalsifiableCheck(
        description_text="mean latency",
        kind="metric_above",
        service="pedidos-api",
        target="latencia_media",
        threshold=1,
    )
    llm = FakePlanner({"banco_lento": [invented, DB_CHECK]})
    graph = build_tester_graph(llm, ShopSource.recorded("banco_lento_com_deploy"))
    result = verify_hypothesis(graph, "banco_lento", "pedidos-api", findings=EVIDENCE)
    assert result.verdict == "approved"
    assert [c.kind for c in result.checks] == ["anomalous_database"]
