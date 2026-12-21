import inspect

import langsmith

from agent import evaluation
from agent.evaluation import (
    auditor_approved,
    correct_cause,
    dataset_examples,
    evaluate_locally,
    metrics_summary,
    tool_trajectory,
    turn_output,
)
from agent.schemas import (
    Hypothesis,
    IncidentAnalysis,
    ModerationResult,
    TrajectoryStep,
    TurnResponse,
)


def _response(cause="Pool de conexões esgotado", tools=("search_logs",), **extra):
    analysis = IncidentAnalysis(
        severity="alta",
        category="x",
        summary="r",
        hypotheses=[
            Hypothesis(cause=cause, confidence=0.9, evidence="e"),
            Hypothesis(cause="other", confidence=0.1, evidence="e"),
        ],
        next_steps=["p"],
    )
    steps = [TrajectoryStep(tool_name=f, duration_ms=1, size=1) for f in tools]
    return TurnResponse(
        route="investigation",
        moderation=ModerationResult(status="ok"),
        analysis=analysis,
        trajectory=steps,
        **extra,
    )


def test_dataset_examples_have_8_items_with_tools():
    examples = dataset_examples()
    assert len(examples) == 8
    by_scenario = {e["inputs"]["scenario"]: e for e in examples}
    assert set(by_scenario["pool_esgotado"]["inputs"]) == {"message", "scenario"}
    outputs_list = by_scenario["pool_esgotado"]["outputs"]
    assert outputs_list["palavras_causa"] == ["pool"] and outputs_list["causa_esperada"]
    assert "compare_versions" in outputs_list["ferramentas_esperadas"]
    expected_items = lambda c: by_scenario[c]["outputs"]["ferramentas_esperadas"]  # noqa: E731
    assert "query_database_stats" in expected_items("banco_lento_com_deploy")
    assert "query_wiki" in expected_items("rate_limit")


def test_turn_output_serializable():
    output_value = turn_output(_response(tools=("a", "b")))
    assert output_value == {
        "route": "investigation",
        "main_cause": "Pool de conexões esgotado",
        "confidence": 0.9,
        "tools": ["a", "b"],
        "audit_approved": None,
        "verdict": None,
        "confirmed_facts": 0,
        "verifiable_facts": 0,
        "warning": None,
    }
    empty = turn_output(TurnResponse(route="error", moderation=ModerationResult(status="ok")))
    assert empty["main_cause"] is None and empty["tools"] == []


def test_correct_cause():
    ref = {"palavras_causa": ["POOL"]}
    assert correct_cause({}, {"main_cause": "Pool esgotado"}, ref)["score"] == 1
    assert correct_cause({}, {"main_cause": "Deploy ruim"}, ref)["score"] == 0
    assert correct_cause({}, {"main_cause": None}, ref)["score"] == 0


def test_trajectory_tools_fraction_and_missing():
    ref = {"ferramentas_esperadas": ["a", "b", "c", "d"]}
    r = tool_trajectory({}, {"tools": ["a", "b", "x"]}, ref)
    assert r["key"] == "tool_trajectory" and r["score"] == 0.5
    assert "c" in r["comment"] and "d" in r["comment"]
    assert tool_trajectory({}, {"tools": []}, {"ferramentas_esperadas": []})["score"] == 1


def test_trajectory_forbidden_tool(monkeypatch):
    monkeypatch.setattr(evaluation, "FORBIDDEN_TOOLS", ["reiniciar_servico"])
    ref = {"ferramentas_esperadas": ["a"]}
    assert tool_trajectory({}, {"tools": ["a", "reiniciar_servico"]}, ref)["score"] == 0


def test_auditor_approved():
    assert auditor_approved({}, {"audit_approved": True}, {})["score"] == 1
    assert auditor_approved({}, {"audit_approved": False}, {})["score"] == 0
    assert auditor_approved({}, {"audit_approved": None}, {})["score"] is None


def test_evaluators_accepted_by_installed_langsmith():
    # o langsmith.evaluate aceita avaliadores com (inputs, outputs, reference_outputs)
    for func in (correct_cause, tool_trajectory, auditor_approved):
        assert list(inspect.signature(func).parameters) == [
            "inputs",
            "outputs",
            "reference_outputs",
        ]
    assert callable(langsmith.evaluate)


def test_evaluate_locally_and_summary():
    def target(inputs):
        tool_set = ("search_logs", "search_metrics", "list_deploys", "compare_versions")
        return _response(cause="pool de conexões", tools=tool_set)

    examples = dataset_examples()
    lines = evaluate_locally(target, examples[:2])
    assert len(lines) == 2
    assert lines[0]["scores"]["correct_cause"] == 1
    assert lines[0]["scores"]["auditor_approved"] is None
    summary = metrics_summary(lines)
    assert summary["correct_cause"] == 0.5
    assert summary["auditor_approved"] is None


def test_evaluate_locally_dict_target_is_error():
    def target(inputs):
        if inputs["scenario"] == "pool_esgotado":
            raise RuntimeError("falhou")
        return {"main_cause": "reindex", "tools": []}

    lines = evaluate_locally(target, dataset_examples()[:2])
    assert lines[0]["error"] == "falhou" and lines[0]["scores"]["correct_cause"] == 0
    assert lines[1]["error"] is None and lines[1]["scores"]["correct_cause"] == 1


def test_send_to_langsmith_with_fake_client(monkeypatch):
    calls = {}

    class Fake:
        def has_dataset(self, dataset_name):
            return False

        def create_dataset(self, name, **kw):
            calls["dataset"] = name
            return type("D", (), {"id": "1"})()

        def create_examples(self, **kw):
            calls["examples"] = len(kw["examples"])

    def evaluate_fake(target, **kw):
        calls["evaluate"] = kw
        return "result"

    monkeypatch.setattr(evaluation, "Client", Fake)
    monkeypatch.setattr(evaluation, "evaluate", evaluate_fake)
    assert evaluation.send_to_langsmith(lambda i: {}) == "result"
    assert calls["dataset"] == "incident-agent-cenarios" and calls["examples"] == 8
    kw = calls["evaluate"]
    assert kw["experiment_prefix"] == "fase5" and kw["max_concurrency"] == 4
    assert len(kw["evaluators"]) == 5  # causa, trajetória, fato, NLI e auditor
