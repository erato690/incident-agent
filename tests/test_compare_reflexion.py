"""Testes offline do `scripts/compare_reflexion.py` (modelo falso roteirizado, sem rede)."""

import json

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent.evaluation_multiagent import SCENARIO_MODES, multiagent_examples
from scripts import compare_reflexion as cmp

VARIANT_KEYS = {"with_reflexion", "without_reflexion"}
ROW_KEYS = {
    "scenario", "variant", "expected_mode", "hypothesis", "correct", "steps", "tool_calls",
    "react_steps", "reflexion_iterations", "input_tokens", "output_tokens", "tokens", "latency_s",
}  # fmt: skip


def _example(scenario: str) -> dict:
    return next(e for e in multiagent_examples() if e["inputs"]["scenario"] == scenario)


def test_main_writes_json_and_prints_table(tmp_path, capsys):
    out = tmp_path / "reflexion.json"
    code = cmp.main(["--scenarios", "pool_esgotado,rate_limit", "--output", str(out)])
    assert code == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert set(report) == {"meta", "summary", "runs"}
    assert report["meta"]["mode"] == "falso"
    assert report["meta"]["model"] == cmp.FAKE_MODEL_NAME
    assert report["meta"]["timestamp"]
    assert set(report["summary"]) == VARIANT_KEYS
    assert len(report["runs"]) == 4
    assert set(report["runs"][0]) >= ROW_KEYS
    shown = capsys.readouterr().out
    assert "with_reflexion" in shown and "rate_limit" in shown and "acerto" in shown


def test_reflexion_recovers_scripted_first_pass_error(tmp_path):
    out = tmp_path / "r.json"
    cmp.main(["--scenarios", "rate_limit", "--output", str(out)])
    by_variant = {r["variant"]: r for r in json.loads(out.read_text())["runs"]}
    assert by_variant["with_reflexion"]["correct"] is True
    assert by_variant["without_reflexion"]["correct"] is False
    assert by_variant["with_reflexion"]["tokens"] > by_variant["without_reflexion"]["tokens"]


def test_ground_truth_never_reaches_the_prompt():
    for scenario in ("pool_esgotado", "banco_lento_com_deploy"):
        example = _example(scenario)
        llm = cmp.fake_model_for(scenario)
        cmp.run_variant(llm, example, True)
        prompts = "\n".join(llm.seen)
        assert llm.seen
        assert example["outputs"]["expected_cause"] not in prompts
        assert example["inputs"]["message"] in prompts


def test_without_reflexion_skips_reflect_node():
    llm_off = cmp.fake_model_for("pool_esgotado")
    row_off = cmp.run_variant(llm_off, _example("pool_esgotado"), False)
    llm_on = cmp.fake_model_for("pool_esgotado")
    row_on = cmp.run_variant(llm_on, _example("pool_esgotado"), True)
    assert "critique" not in llm_off.counters
    assert llm_on.counters["critique"] >= 1
    assert row_off["reflexion_iterations"] == 0
    assert row_on["reflexion_iterations"] >= 1


def test_count_steps_from_state_messages():
    state = {
        "messages": [
            HumanMessage(content="x"),
            AIMessage(content=""),
            ToolMessage(content="a", tool_call_id="1"),
            ToolMessage(content="b", tool_call_id="2"),
        ],
        "react_steps": 3,
        "iteration": 2,
    }
    assert cmp.count_steps(state, True) == {
        "tool_calls": 2, "react_steps": 3, "reflexion_iterations": 2, "steps": 7,
    }  # fmt: skip
    assert cmp.count_steps(state, False)["steps"] == 5


def test_usage_counter_sums_usage_metadata():
    from langchain_core.outputs import ChatGeneration, LLMResult

    def gen(i: int, o: int) -> ChatGeneration:
        usage = {"input_tokens": i, "output_tokens": o, "total_tokens": i + o}
        return ChatGeneration(message=AIMessage(content="x", usage_metadata=usage))

    counter = cmp.UsageCounter()
    counter.on_llm_end(LLMResult(generations=[[gen(10, 3)], [gen(5, 2)]]))
    assert (counter.input_tokens, counter.output_tokens) == (15, 5)


def test_run_tokens_match_model_usage():
    llm = cmp.fake_model_for("pool_esgotado")
    row = cmp.run_variant(llm, _example("pool_esgotado"), False)
    expected_in = sum(cmp._estimate_tokens(text) for text in llm.seen)
    assert row["input_tokens"] == expected_in
    assert row["tokens"] == row["input_tokens"] + row["output_tokens"] > 0
    assert row["correct"] is (row["hypothesis"] == SCENARIO_MODES["pool_esgotado"])


def test_render_table_from_saved_json(tmp_path):
    out = tmp_path / "r.json"
    cmp.main(["--scenarios", "gateway_fora", "--output", str(out)])
    text = cmp.show_report(out)
    assert "without_reflexion" in text and "gateway_fora" in text


def test_real_estimate_and_injected_llm(tmp_path, capsys, monkeypatch):
    out = tmp_path / "r.json"
    llm = cmp.fake_model_for("pool_esgotado")
    monkeypatch.setattr(cmp, "run_all", lambda examples, real_llm=None: [])
    code = cmp.main(["--real", "--scenarios", "pool_esgotado", "--output", str(out)], llm=llm)
    assert code == 0
    assert "2 execuções" in capsys.readouterr().out
    assert json.loads(out.read_text())["meta"]["mode"] == "real"


def test_tracing_off_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    cmp.main(["--scenarios", "gateway_fora", "--output", str(tmp_path / "r.json")])
    import os

    assert os.environ["LANGSMITH_TRACING"] == "false"
