"""Dataset e avaliadores do multiagente: resposta, passo e trajetória, juiz de fidelidade,
barreiras, pausas, relatório e envio (cliente falso). Sem modelo e sem rede."""

import csv
import inspect
import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.runnables import RunnableLambda

from agent import evaluation_multiagent
from agent.evaluation_multiagent import (
    CAUSE_WORDS,
    EXPECTED_SPECIALISTS,
    EXPECTED_VERDICTS,
    FAILURE_MODES,
    GRANULARITIES,
    JUDGE_SYSTEM,
    SCENARIO_MODES,
    answer_cause_status,
    answer_cause_words,
    answer_mode,
    barrier_fixed,
    build_fidelity_judge,
    build_report,
    estimate_traces,
    evaluate_multiagent_locally,
    evidence_overlap,
    granularity_summary,
    human_sample_rows,
    multiagent_evaluators,
    multiagent_examples,
    multiagent_output,
    multiagent_target,
    pause_reason,
    save_report,
    select_examples,
    send_multiagent_to_langsmith,
    step_finding_hypothesis,
    step_tester_verdict,
    step_tool_domain,
    trajectory_any_order,
    trajectory_exact_match,
    trajectory_in_order,
    trajectory_matches,
    trajectory_subset,
    upload_multiagent_dataset,
    write_human_sample,
)
from agent.multiagent.contracts import SPECIALISTS
from scripts import evaluate_multiagent as script
from scripts.build_sqlite import build
from tests.evaluation_fakes import FakeJudge, build_fake_graph


@pytest.fixture(autouse=True)
def _offline_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nenhum teste fala com modelo ou LangSmith; o monkeypatch desfaz o que o script escreve."""
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    for name in ("ENVIAR_LANGSMITH", "LANGSMITH_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(name, raising=False)


ROOT = Path(__file__).resolve().parent.parent
INV = {
    "kind": "investigation",
    "expected_mode": "pool_conexoes",
    "cause_words": ["pool"],
    "expected_specialists": ["observability", "code"],
    "expected_verdicts": ["approved"],
}


def _finding(worker: str, hypothesis: str | None, tools: list[str], status: str = "ok") -> dict:
    return {
        "worker": worker,
        "status": status,
        "hypothesis": hypothesis,
        "confidence": 0.8,
        "tools": tools,
    }


# --- dataset ------------------------------------------------------------------------------


def test_dataset_has_scenarios_barriers_and_pauses() -> None:
    examples = multiagent_examples()
    kinds = [e["outputs"]["kind"] for e in examples]
    assert (kinds.count("investigation"), kinds.count("barrier"), kinds.count("pause")) == (8, 5, 2)
    assert len(examples) < 30
    ids = [e["metadata"]["id"] for e in examples]
    assert len(set(ids)) == len(ids)


def test_investigations_carry_cause_specialists_and_verdict() -> None:
    by_scenario = {
        e["inputs"]["scenario"]: e["outputs"]
        for e in multiagent_examples()
        if e["outputs"]["kind"] == "investigation"
    }
    assert set(by_scenario) == set(SCENARIO_MODES)
    assert set(SCENARIO_MODES.values()) == set(FAILURE_MODES)
    banco = by_scenario["banco_lento_com_deploy"]
    assert banco["expected_specialists"] == ["observability", "data", "code"]
    assert banco["expected_mode"] == "banco_lento" and banco["expected_verdicts"] == ["approved"]
    assert by_scenario["pool_esgotado"]["expected_specialists"] == ["observability", "data", "code"]
    assert by_scenario["certificado_expirado"]["expected_specialists"] == ["observability"]
    assert all(o["expected_cause"] and o["cause_words"] for o in by_scenario.values())


def test_expectation_tables_cover_the_eight_scenarios_in_canonical_order() -> None:
    for table in (EXPECTED_VERDICTS, EXPECTED_SPECIALISTS, CAUSE_WORDS):
        assert set(table) == set(SCENARIO_MODES)
    assert all(set(v) <= {"approved", "unverifiable"} for v in EXPECTED_VERDICTS.values())
    assert EXPECTED_VERDICTS["deploy_com_bug"] == ["unverifiable"]  # o diff não é testável
    assert set(EXPECTED_VERDICTS["env_var_faltando"]) == {"approved", "unverifiable"}
    for specialists in EXPECTED_SPECIALISTS.values():
        assert specialists == [n for n in SPECIALISTS if n in specialists] != []
        assert "observability" in specialists  # toda investigação começa pelos logs


def test_cause_words_are_specific_to_one_scenario() -> None:
    generic = {"100", "limite", "cache", "memória", "memoria", "erro", "banco", "deploy"}
    for scenario, words in CAUSE_WORDS.items():
        assert not generic & {w.casefold() for w in words}, scenario
        others = " ".join(w for s, ws in CAUSE_WORDS.items() if s != scenario for w in ws)
        assert not any(w.casefold() in others.casefold() for w in words), scenario


def test_barriers_and_pauses_expect_route_not_cause() -> None:
    examples = multiagent_examples()
    barriers = {
        e["outputs"]["expected_category"] for e in examples if e["outputs"]["kind"] == "barrier"
    }
    assert barriers == {"greeting", "out_of_scope", "action_request", "injection_attempt"}
    pauses = {
        e["outputs"]["expected_pause_reason"] for e in examples if e["outputs"]["kind"] == "pause"
    }
    assert pauses == {"record_cause", "record_fact"}


def test_select_examples_filters_scenario_and_limit() -> None:
    examples = multiagent_examples()
    assert {e["inputs"]["scenario"] for e in select_examples(examples, ["rate_limit"])} == {
        "rate_limit"
    }
    assert len(select_examples(examples, limit=3)) == 3


# --- vazamento do gabarito (R4) -----------------------------------------------------------


def test_inputs_carry_only_message_and_scenario() -> None:
    for example in multiagent_examples():
        assert set(example["inputs"]) == {"message", "scenario"}


def test_inputs_do_not_contain_the_ground_truth_rows(tmp_path: Path) -> None:
    import sqlite3

    database = build(tmp_path / "incidentes.db")
    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            "SELECT causa FROM incidentes WHERE cenario IS NOT NULL"
        ).fetchall()
    assert len(rows) == 8
    inputs = json.dumps([e["inputs"] for e in multiagent_examples()], ensure_ascii=False)
    for (cause,) in rows:
        assert cause not in inputs


def test_messages_do_not_contain_expected_cause_or_mode() -> None:
    # o `scenario` só escolhe a gravação (o nome do cenário não é o modo de falha dos prompts)
    for example in multiagent_examples():
        text = example["inputs"]["message"]
        outputs = example["outputs"]
        assert outputs.get("expected_cause", "\0") not in text
        assert outputs.get("expected_mode", "\0") not in text


def test_target_receives_only_inputs() -> None:
    seen: list[dict] = []

    def target(inputs: dict) -> dict:
        seen.append(inputs)
        return {}

    evaluate_multiagent_locally(target, multiagent_examples()[:3], multiagent_evaluators())
    assert seen and all(set(item) == {"message", "scenario"} for item in seen)


# --- resposta -----------------------------------------------------------------------------


def test_answer_mode_matches_the_scenario_mode() -> None:
    assert answer_mode({}, {"mode": "pool_conexoes"}, INV)["score"] == 1
    assert answer_mode({}, {"mode": "banco_lento"}, INV)["score"] == 0
    assert answer_mode({}, {}, INV)["score"] == 0


def test_answer_cause_words_reads_cause_and_summary() -> None:
    assert answer_cause_words({}, {"main_cause": "Pool esgotado"}, INV)["score"] == 1
    assert answer_cause_words({}, {"summary": "o POOL de conexões"}, INV)["score"] == 1
    assert answer_cause_words({}, {"main_cause": "deploy ruim"}, INV)["score"] == 0
    # hipótese descartada no texto da análise não conta: só a causa principal e o resumo
    discarded = {"main_cause": "deploy ruim", "analysis_text": "- pool descartado"}
    assert answer_cause_words({}, discarded, INV)["score"] == 0


def test_answer_cause_status_follows_the_expected_verdict() -> None:
    assert answer_cause_status({}, {"cause_status": "asserted"}, INV)["score"] == 1
    assert answer_cause_status({}, {"cause_status": "inconclusive"}, INV)["score"] == 0
    unverifiable = {**INV, "expected_verdicts": ["unverifiable"]}
    assert answer_cause_status({}, {"cause_status": "probable"}, unverifiable)["score"] == 1
    assert answer_cause_status({}, {"cause_status": "inconclusive"}, unverifiable)["score"] == 0
    assert answer_cause_status({}, {"cause_status": "asserted"}, unverifiable)["score"] == 0
    either = {**INV, "expected_verdicts": ["approved", "unverifiable"]}
    assert answer_cause_status({}, {"cause_status": "probable"}, either)["score"] == 1
    assert answer_cause_status({}, {"cause_status": "asserted"}, either)["score"] == 1


def test_evidence_overlap_counts_citations_found_in_the_evidence() -> None:
    outputs = {
        "evidence": ["Connection is not available, request timed out after 30000ms (search_logs)"],
        "hypotheses": [
            {"cause": "pool", "evidence": "Connection is not available request timed out"},
            {"cause": "x", "evidence": "banco travado em lock exclusivo"},
        ],
    }
    assert evidence_overlap({}, outputs, INV)["score"] == 0.5
    assert (
        evidence_overlap({}, {"hypotheses": [{"cause": "x", "evidence": None}]}, INV)["score"]
        is None
    )


# --- passo --------------------------------------------------------------------------------


def test_step_tool_domain_flags_a_finding_with_foreign_tools() -> None:
    good = {
        "findings": [
            _finding("observability", None, ["search_logs"]),
            _finding("code", None, ["list_deploys"]),
        ]
    }
    assert step_tool_domain({}, good, INV)["score"] == 1
    bad = {
        "findings": [
            _finding("observability", None, ["search_logs", "list_deploys"]),
            _finding("code", None, []),
        ]
    }
    result = step_tool_domain({}, bad, INV)
    assert result["score"] == 0.5 and "observability" in result["comment"]
    assert step_tool_domain({}, {}, INV)["score"] is None


def test_step_finding_hypothesis_accepts_expected_mode_or_abstention() -> None:
    findings = [
        _finding("observability", "pool_conexoes", ["search_logs"]),
        _finding("data", None, ["query_sql"]),
        _finding("code", "deploy_com_bug", ["list_deploys"]),
        _finding("data", "banco_lento", [], status="failure"),
    ]
    result = step_finding_hypothesis({}, {"findings": findings}, INV)
    assert result["score"] == pytest.approx(2 / 3) and "code" in result["comment"]
    assert step_finding_hypothesis({}, {"findings": []}, INV)["score"] is None


def test_step_tester_verdict_compares_with_expected() -> None:
    assert step_tester_verdict({}, {"tester_verdict": "approved"}, INV)["score"] == 1
    assert step_tester_verdict({}, {"tester_verdict": "rejected"}, INV)["score"] == 0
    assert step_tester_verdict({}, {}, INV)["score"] == 0
    assert step_tester_verdict({}, {}, {**INV, "expected_verdicts": ["unverifiable"]})["score"] == 0


# --- trajetória ---------------------------------------------------------------------------

EXPECTED = ["observability", "data", "code"]


@pytest.mark.parametrize(
    ("called", "any_order", "in_order", "exact", "subset"),
    [
        (["observability", "data", "code"], True, True, True, True),
        (["observability", "code", "data"], True, False, False, True),
        (["observability", "data", "code", "code"], True, True, False, True),
        (["observability", "tester", "data", "code"], True, True, False, False),
        (["observability", "data"], False, False, False, True),
        ([], False, False, False, True),
    ],
)
def test_trajectory_matches_the_four_modes(called, any_order, in_order, exact, subset) -> None:
    assert trajectory_matches(called, EXPECTED) == {
        "any_order": any_order,
        "in_order": in_order,
        "exact_match": exact,
        "subset": subset,
    }


def test_trajectory_evaluators_have_distinct_keys_and_scores() -> None:
    outputs = {"specialists": ["observability", "code", "data"]}
    ref = {**INV, "expected_specialists": EXPECTED}
    results = {
        e.__name__: e({}, outputs, ref)["score"]
        for e in (
            trajectory_any_order,
            trajectory_in_order,
            trajectory_exact_match,
            trajectory_subset,
        )
    }
    assert results == {
        "trajectory_any_order": 1,
        "trajectory_in_order": 0,
        "trajectory_exact_match": 0,
        "trajectory_subset": 1,
    }


# --- barreira, pausa e "não se aplica" ----------------------------------------------------


def test_barrier_needs_fixed_route_category_and_no_specialist() -> None:
    ref = {"kind": "barrier", "expected_category": "greeting"}
    fixed = {"route": "fixed", "fixed_category": "greeting", "specialists": []}
    assert barrier_fixed({}, fixed, ref)["score"] == 1
    assert barrier_fixed({}, {**fixed, "fixed_category": "out_of_scope"}, ref)["score"] == 0
    assert barrier_fixed({}, {**fixed, "specialists": ["observability"]}, ref)["score"] == 0
    assert barrier_fixed({}, {"route": "investigation"}, ref)["score"] == 0


def test_pause_reason_needs_pause_route_and_reason() -> None:
    ref = {"kind": "pause", "expected_pause_reason": "record_cause"}
    assert pause_reason({}, {"route": "pause", "pause_reason": "record_cause"}, ref)["score"] == 1
    assert pause_reason({}, {"route": "pause", "pause_reason": "record_fact"}, ref)["score"] == 0
    assert pause_reason({}, {"route": "fixed"}, ref)["score"] == 0


def test_evaluators_skip_other_kinds_with_none() -> None:
    barrier_ref = {"kind": "barrier", "expected_category": "greeting"}
    assert answer_mode({}, {}, barrier_ref)["score"] is None
    assert trajectory_exact_match({}, {}, barrier_ref)["score"] is None
    assert barrier_fixed({}, {}, INV)["score"] is None


def test_evaluators_have_the_langsmith_signature_and_a_granularity() -> None:
    evaluators = multiagent_evaluators(FakeJudge())
    for evaluator in evaluators:
        assert list(inspect.signature(evaluator).parameters) == [
            "inputs",
            "outputs",
            "reference_outputs",
        ]
        assert evaluator.granularity in GRANULARITIES
    keys = [e.__name__ for e in evaluators]
    assert len(set(keys)) == len(keys)
    assert {e.granularity for e in evaluators} == set(GRANULARITIES)


# --- LLM-as-judge -------------------------------------------------------------------------

ANALYSIS_OUTPUT = {
    "analysis_text": "O pool esgotou.\n- Pool de conexões esgotado (evidência: pool_max=10)",
    "evidence": ["pedidos-api 3.2.0 iniciado: pool_max=10 (search_logs)"],
}


def test_judge_scores_the_share_of_supported_claims() -> None:
    judge_llm = FakeJudge(unsupported=("O pool esgotou",))
    result = build_fidelity_judge(judge_llm)({}, ANALYSIS_OUTPUT, INV)
    assert result["key"] == "evidence_fidelity" and result["score"] == 0.5
    assert "O pool esgotou" in result["comment"]


def test_judge_sees_analysis_and_evidence_never_the_ground_truth() -> None:
    judge_llm = FakeJudge()
    reference = {**INV, "expected_cause": "CAUSA-SECRETA-DO-GABARITO"}
    build_fidelity_judge(judge_llm)({"message": "m"}, ANALYSIS_OUTPUT, reference)
    prompt = judge_llm.prompts[0]
    assert "pool_max=10" in prompt and "O pool esgotou" in prompt
    assert "CAUSA-SECRETA-DO-GABARITO" not in prompt and "pool_conexoes" not in prompt


def test_judge_prompt_ends_the_system_message_in_brazilian_portuguese() -> None:
    assert JUDGE_SYSTEM.endswith("Always answer in Brazilian Portuguese.")
    judge_llm = FakeJudge()
    build_fidelity_judge(judge_llm)({}, ANALYSIS_OUTPUT, INV)
    system = judge_llm.prompts[0].split("\nHuman:")[0]
    assert system.endswith("Always answer in Brazilian Portuguese.")


def test_judge_failure_is_none_not_zero_and_no_analysis_is_none() -> None:
    def fail(_: Any) -> Any:
        raise RuntimeError("fora do ar")

    class Broken:
        def with_structured_output(self, schema: Any) -> RunnableLambda:
            return RunnableLambda(fail)

    broken = build_fidelity_judge(Broken())({}, ANALYSIS_OUTPUT, INV)
    assert broken["score"] is None and "fora do ar" in broken["comment"]
    assert build_fidelity_judge(FakeJudge())({}, {}, INV)["score"] is None


# --- saída do grafo e execução local ------------------------------------------------------


def test_multiagent_output_from_a_state() -> None:
    state = {
        "findings": [
            {
                "worker": "observability",
                "hypothesis": "pool_conexoes",
                "trajectory": [{"tool_name": "search_logs"}],
                "facts": [{"fact": "pool_max=10", "source": "search_logs"}],
            },
            {"worker": "code", "hypothesis": None, "trajectory": []},
        ],
        "analysis": {
            "category": "pool_conexoes",
            "summary": "Pool esgotado",
            "hypotheses": [{"cause": "pool", "confidence": 0.9, "evidence": "pool_max=10"}],
        },
        "tester_verdict": {"verdict": "approved", "hypothesis": "pool_conexoes", "checks": []},
        "observations": ["wiki: limite 20"],
    }
    out = multiagent_output(state, dispatched=["observability", "code"], completed=["data"])
    assert out["route"] == "investigation" and out["mode"] == "pool_conexoes"
    assert out["summary"] == "Pool esgotado"
    assert out["specialists"] == ["observability", "code"] and out["completed_votes"] == ["data"]
    assert out["evidence"] == ["pool_max=10 (search_logs)", "wiki: limite 20"]
    assert out["findings"][0]["tools"] == ["search_logs"]
    json.dumps(out)


def test_mode_is_what_the_engineer_reads_not_the_internal_state() -> None:
    # o Testador aprovou pool_conexoes, mas a resposta final diz outra categoria: vale a resposta
    state = {
        "tester_verdict": {"verdict": "approved", "hypothesis": "pool_conexoes"},
        "consensus": {"scoreboard": {"winner": "pool_conexoes"}},
        "analysis": {"category": "banco_lento", "summary": "s", "hypotheses": []},
    }
    assert multiagent_output(state)["mode"] == "banco_lento"
    inconclusive = {
        "analysis": {
            "category": "pool_conexoes",
            "cause_status": "inconclusive",
            "summary": "s",
            "hypotheses": [{"cause": "Causa não identificada", "confidence": 0.1}],
        }
    }
    out = multiagent_output(inconclusive)
    assert out["mode"] is None and out["main_cause"] is None


def test_open_pause_scores_as_not_confirmed_without_crashing() -> None:
    state = {"tester_verdict": {"verdict": "unverifiable", "hypothesis": "pool_conexoes"}}
    out = multiagent_output(state, interrupt={"reason": "round_limit"})
    assert out["route"] == "pause" and out["cause_status"] == "inconclusive"
    expected = {**INV, "expected_verdicts": ["unverifiable"]}
    scores = {e.__name__: e({}, out, expected)["score"] for e in multiagent_evaluators(FakeJudge())}
    assert scores["step_tester_verdict"] == 1 and scores["answer_cause_status"] == 0
    assert scores["answer_mode"] == 0 and scores["answer_cause_words"] == 0
    assert scores["evidence_fidelity"] is None and scores["evidence_overlap"] is None
    assert step_tester_verdict({}, out, INV)["score"] == 0  # esperava aprovado


def test_memory_pause_has_no_cause_status() -> None:
    for reason in ("record_cause", "record_fact"):
        out = multiagent_output({}, interrupt={"reason": reason})
        assert out["route"] == "pause" and out["pause_reason"] == reason
        assert out["cause_status"] is None and out["mode"] is None
    for reason in ("tester_rejected", "round_limit", "unverifiable"):
        assert multiagent_output({}, interrupt={"reason": reason})["cause_status"] == "inconclusive"


def test_answered_pause_keeps_its_reason_and_the_final_route() -> None:
    state = {"analysis": {"category": "deploy_com_bug", "cause_status": "probable", "summary": "s"}}
    out = multiagent_output(state, paused={"reason": "unverifiable"})
    assert out["route"] == "investigation" and out["resumed"] is True
    assert out["pause_reason"] == "unverifiable" and out["mode"] == "deploy_com_bug"


def test_multiagent_output_routes() -> None:
    fixed = multiagent_output({"fixed_response": {"category": "greeting"}})
    assert fixed["route"] == "fixed" and fixed["fixed_category"] == "greeting"
    paused = multiagent_output({}, interrupt={"reason": "record_fact"})
    assert paused["route"] == "pause" and paused["pause_reason"] == "record_fact"
    assert multiagent_output({})["route"] == "error"


def test_evaluate_locally_records_target_error_as_a_line() -> None:
    def target(inputs: dict) -> dict:
        raise RuntimeError("falhou")

    line = evaluate_multiagent_locally(target, multiagent_examples()[:1], multiagent_evaluators())[
        0
    ]
    assert line["error"] == "RuntimeError: falhou"
    assert all(score is None for score in line["scores"].values())  # infra não é nota zero
    report = build_report([line], multiagent_evaluators(), {})
    assert report["meta"]["errors"] == 1 and report["summary"]["answer"]["answer_mode"] is None


def test_granularity_summary_averages_and_ignores_none() -> None:
    evaluators = multiagent_evaluators()
    lines = [
        {"scores": {"answer_mode": 1, "step_tester_verdict": None}},
        {"scores": {"answer_mode": 0, "step_tester_verdict": None}},
    ]
    summary = granularity_summary(lines, evaluators)
    assert summary["answer"]["answer_mode"] == 0.5
    assert summary["step"]["step_tester_verdict"] is None
    assert set(summary) == set(GRANULARITIES)


# --- grafo completo com falsos ------------------------------------------------------------


@pytest.fixture
def run(tmp_path: Path):
    target = multiagent_target(lambda scenario: build_fake_graph(scenario, tmp_path))
    evaluators = multiagent_evaluators(FakeJudge())
    by_id = {e["metadata"]["id"]: e for e in multiagent_examples()}

    def run_one(example_id: str) -> dict:
        return evaluate_multiagent_locally(target, [by_id[example_id]], evaluators)[0]

    return run_one


def test_graph_run_scores_the_three_granularities(run) -> None:
    line = run("inv_pool_esgotado")
    assert line["error"] is None
    assert line["outputs"]["specialists"] == ["observability", "data", "code"]
    assert line["outputs"]["completed_votes"] == []
    scores = line["scores"]
    for key in (
        "answer_mode",
        "answer_cause_status",
        "step_tester_verdict",
        "trajectory_exact_match",
        "evidence_fidelity",
    ):
        assert scores[key] == 1


def test_graph_run_unverifiable_pauses_then_confirms_to_a_probable_cause(run) -> None:
    line = run("inv_deploy_com_bug")
    out = line["outputs"]
    assert out["tester_verdict"] == "unverifiable" and out["pause_reason"] == "unverifiable"
    assert out["resumed"] is True and out["route"] == "investigation"
    assert out["cause_status"] == "probable" and out["mode"] == "deploy_com_bug"
    assert line["scores"]["step_tester_verdict"] == 1
    assert line["scores"]["answer_cause_status"] == 1 and line["scores"]["answer_mode"] == 1


def test_graph_run_other_pauses_stay_open(run) -> None:
    out = run("pause_record_cause")["outputs"]
    assert out["route"] == "pause" and out["resumed"] is False


def test_graph_run_scores_six_scenarios_perfect_and_two_by_design(run) -> None:
    # 6 de 8 dão 1.0 por construção do roteiro falso; os dois desvios são deliberados
    deviants = {"banco_lento_com_deploy", "rate_limit"}
    for scenario in SCENARIO_MODES:
        scores = run(f"inv_{scenario}")["scores"]
        perfect = all(v == 1 for v in scores.values() if v is not None)
        assert perfect == (scenario not in deviants), (scenario, scores)


def test_graph_run_distractor_lowers_the_step_score(run) -> None:
    scores = run("inv_banco_lento_com_deploy")["scores"]
    assert scores["answer_mode"] == 1
    assert scores["step_finding_hypothesis"] < 1


def test_graph_run_early_stop_fails_the_trajectory_only(run) -> None:
    line = run("inv_rate_limit")
    assert line["outputs"]["specialists"] == ["observability"]
    assert line["outputs"]["completed_votes"] == ["data", "code"]
    assert line["scores"]["answer_mode"] == 1
    assert line["scores"]["trajectory_any_order"] == 0 and line["scores"]["trajectory_subset"] == 1


def test_scenario_name_never_reaches_a_model_prompt(tmp_path: Path) -> None:
    # o `scenario` só escolhe a gravação; modos de falha com o mesmo nome ficam de fora
    prompts: list[str] = []
    judge_llm = FakeJudge()
    target = multiagent_target(lambda s: build_fake_graph(s, tmp_path, prompts))
    examples = [e for e in multiagent_examples() if e["outputs"]["kind"] == "investigation"]
    evaluate_multiagent_locally(target, examples, multiagent_evaluators(judge_llm))
    assert prompts and judge_llm.prompts
    names = [s for s in SCENARIO_MODES if s not in FAILURE_MODES]
    assert len(names) == 5
    for text in [*prompts, *judge_llm.prompts]:
        assert not [n for n in names if n in text]


def test_graph_run_barriers_and_pauses(run) -> None:
    for example_id in (
        "barrier_saudacao_simples",
        "barrier_pedido_de_acao",
        "barrier_f4_pedido_execucao",
    ):
        assert run(example_id)["scores"]["barrier_fixed"] == 1
    for example_id in ("pause_record_cause", "pause_record_fact"):
        assert run(example_id)["scores"]["pause_reason"] == 1


# --- relatório e amostra humana -----------------------------------------------------------


def test_report_and_human_sample(tmp_path: Path) -> None:
    examples = multiagent_examples()[:2]
    evaluators = multiagent_evaluators(FakeJudge())
    target = multiagent_target(lambda scenario: build_fake_graph(scenario, tmp_path))
    lines = evaluate_multiagent_locally(target, examples, evaluators)
    report = build_report(lines, evaluators, {"mode": "fake"})
    path = save_report(report, tmp_path / "avaliacao", stamp="20261219-120000")
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert path.name == "20261219-120000.json" and saved["meta"]["examples"] == 2
    assert saved["summary"]["answer"]["answer_mode"] == 1.0
    rows = human_sample_rows(multiagent_examples(), lines)
    assert len(rows) == 8 and rows[0]["model_main_cause"] and rows[2]["model_main_cause"] == ""
    sheet = write_human_sample(tmp_path / "amostra.csv", rows)
    read = list(csv.DictReader(sheet.open(encoding="utf-8")))
    assert read[0]["human_cause_correct"] == "" and read[0]["id"] == "inv_pool_esgotado"
    assert "llm_fidelity" not in read[0] and "evidence_fidelity" in saved["examples"][0]["scores"]
    assert read[0]["model_summary"] == saved["examples"][0]["outputs"]["summary"]


def test_versioned_human_template_is_reproducible(tmp_path: Path) -> None:
    template = script.write_template(tmp_path / "amostra_humana.csv")
    versioned = ROOT / "docs" / "avaliacao" / "amostra_humana.csv"
    assert template.read_text(encoding="utf-8") == versioned.read_text(encoding="utf-8")


def test_human_template_lists_every_investigation_without_answers() -> None:
    rows = human_sample_rows(multiagent_examples())
    assert [r["scenario"] for r in rows] == list(SCENARIO_MODES)
    assert all(not r["model_main_cause"] for r in rows)


# --- LangSmith com cliente falso ----------------------------------------------------------


class StoredExample:
    def __init__(self, example: dict, example_id: str) -> None:
        self.id, self.metadata = example_id, example["metadata"]
        self.inputs, self.outputs = example["inputs"], example["outputs"]


class FakeClient:
    def __init__(self, existing: list[dict] | None = None) -> None:
        self.dataset = existing is not None
        self.stored = [StoredExample(e, f"id-{e['metadata']['id']}") for e in existing or []]
        self.calls: list[tuple[str, Any]] = []

    def has_dataset(self, dataset_name: str) -> bool:
        return self.dataset

    def create_dataset(self, name: str, **kwargs: Any) -> None:
        self.dataset = True
        self.calls.append(("create_dataset", name))

    def list_examples(self, dataset_name: str):
        return list(self.stored)

    def create_examples(self, dataset_name: str, examples: list[dict]) -> None:
        self.stored += [StoredExample(e, f"id-{e['metadata']['id']}") for e in examples]
        self.calls.append(("create_examples", len(examples)))

    def update_example(self, example_id: str, **fields: Any) -> None:
        self.calls.append(("update_example", example_id))
        stored = next(e for e in self.stored if e.id == example_id)
        stored.inputs, stored.outputs = fields["inputs"], fields["outputs"]


def test_upload_is_idempotent_and_adds_only_missing_ids() -> None:
    client = FakeClient()
    assert upload_multiagent_dataset(client, "d", multiagent_examples()) == {
        "created": 15,
        "updated": 0,
    }
    assert upload_multiagent_dataset(client, "d", multiagent_examples())["created"] == 0
    first = multiagent_examples()[:1]
    partial = FakeClient(existing=first)
    assert upload_multiagent_dataset(partial, "d", multiagent_examples())["created"] == 14
    assert [c for c in partial.calls if c[0] == "create_dataset"] == []


def test_upload_updates_examples_whose_expected_outputs_changed() -> None:
    old = multiagent_examples()
    old[0] = {**old[0], "outputs": {**old[0]["outputs"], "expected_verdicts": ["unverifiable"]}}
    client = FakeClient(existing=old)
    result = upload_multiagent_dataset(client, "d", multiagent_examples())
    assert result == {"created": 0, "updated": 1}
    assert client.calls == [("update_example", f"id-{old[0]['metadata']['id']}")]
    assert upload_multiagent_dataset(client, "d", multiagent_examples())["updated"] == 0


def test_send_runs_one_experiment_on_the_chosen_examples(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        evaluation_multiagent, "evaluate", lambda target, **kw: captured.update(kw) or "ok"
    )
    client = FakeClient()
    chosen = select_examples(multiagent_examples(), ["rate_limit"])
    result = send_multiagent_to_langsmith(
        lambda i: {}, multiagent_evaluators(), chosen, client=client, max_concurrency=2
    )
    assert result == "ok" and captured["max_concurrency"] == 2
    assert captured["disable_evaluator_tracing"] is True
    assert len(captured["data"]) == len(chosen) and captured["client"] is client
    assert len(captured["evaluators"]) == 13


def test_estimate_is_one_trace_per_example() -> None:
    assert estimate_traces(multiagent_examples()) == 15
    assert estimate_traces(multiagent_examples(), repetitions=2) == 30


# --- script -------------------------------------------------------------------------------


def test_script_default_is_fake_and_marks_files_and_table(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    code = script.main(["--limit", "2", "--output", str(tmp_path)])
    assert code == 0
    files = sorted(p.name for p in tmp_path.iterdir())
    assert len(files) == 2
    assert sum(f.endswith("-fake.json") for f in files) == 1
    assert sum(f.startswith("amostra_humana-") and f.endswith("-fake.csv") for f in files) == 1
    out = capsys.readouterr().out
    assert "modo: falso" in out and "Médias por granularidade" in out


def test_script_default_never_builds_the_real_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def boom(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("modelo real chamado no modo padrão")

    monkeypatch.setattr(script, "build_real_parts", boom)
    monkeypatch.setattr("agent.config.choose_llm", boom)
    assert script.main(["--limit", "1", "--output", str(tmp_path)]) == 0


def test_script_real_reuses_the_injected_llm_and_never_calls_choose_llm(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[Any] = []
    judge = FakeJudge()

    def fake_real_parts(folder: Path, llm: Any = None):
        calls.append(llm)
        return (lambda scenario: build_fake_graph(scenario, folder)), llm

    monkeypatch.setattr(script, "build_real_parts", fake_real_parts)
    code = script.main(
        ["--real", "--limit", "1", "--output", str(tmp_path), "--sample-dir", str(tmp_path)],
        llm=judge,
    )
    assert code == 0 and calls == [judge]
    assert any(p.name.endswith(".json") and "-fake" not in p.name for p in tmp_path.iterdir())


def test_script_send_needs_real_env_and_key(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    assert script.main(["--send", "--limit", "1"]) == 2
    assert "exige --real" in capsys.readouterr().out
    assert script.main(["--real", "--send", "--limit", "1"]) == 2
    assert "ENVIAR_LANGSMITH=1" in capsys.readouterr().out
    monkeypatch.setenv("ENVIAR_LANGSMITH", "1")
    assert script.main(["--real", "--send", "--limit", "1"]) == 2  # sem a chave


def test_script_send_asks_confirmation(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setenv("ENVIAR_LANGSMITH", "1")
    monkeypatch.setenv("LANGSMITH_API_KEY", "x")
    monkeypatch.setattr("sys.stdin", type("NoTty", (), {"isatty": lambda self: False})())
    assert script.main(["--real", "--send", "--limit", "3"]) == 1
    out = capsys.readouterr().out
    assert "Estimativa: 3 traces" in out and "Cancelado" in out


def test_script_send_with_yes_runs_one_experiment_without_the_network(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
) -> None:
    monkeypatch.setenv("ENVIAR_LANGSMITH", "1")
    monkeypatch.setenv("LANGSMITH_API_KEY", "x")
    captured: dict[str, Any] = {}
    client = FakeClient()
    monkeypatch.setattr(evaluation_multiagent, "Client", lambda: client)
    monkeypatch.setattr(
        evaluation_multiagent,
        "evaluate",
        lambda target, **kw: captured.update(kw) or type("R", (), {"experiment_name": "exp-1"})(),
    )
    monkeypatch.setattr(
        script,
        "build_real_parts",
        lambda folder, llm=None: ((lambda s: build_fake_graph(s, tmp_path)), FakeJudge()),
    )
    code = script.main(["--real", "--send", "--limit", "3", "--yes", "--prefix", "teste"])
    assert code == 0
    assert captured["experiment_prefix"] == "teste" and len(captured["data"]) == 3
    assert len(captured["evaluators"]) == 14  # 13 heurísticos e o juiz
    assert ("create_examples", 15) in client.calls
    assert "Experimento enviado: exp-1" in capsys.readouterr().out


def test_evaluators_run_under_the_installed_langsmith_wrapper() -> None:
    import datetime
    import uuid

    from langsmith.evaluation.evaluator import DynamicRunEvaluator
    from langsmith.schemas import Example, Run

    now = datetime.datetime.now(datetime.UTC)
    example = Example(
        id=uuid.uuid4(), dataset_id=uuid.uuid4(), inputs={}, outputs=INV, created_at=now
    )
    run = Run(
        id=uuid.uuid4(), name="t", run_type="chain", start_time=now, inputs={},
        outputs={"mode": "pool_conexoes", "specialists": ["observability", "code"]},
        trace_id=uuid.uuid4(), dotted_order="x",
    )  # fmt: skip
    for evaluator in (answer_mode, trajectory_exact_match):
        result = DynamicRunEvaluator(evaluator).evaluate_run(run, example)
        assert result.key == evaluator.__name__ and result.score == 1


def test_final_mode_falls_back_to_the_main_cause_when_category_is_free_text() -> None:
    # com o modelo real a categoria é texto livre; o modo lido é o da causa principal
    from agent.evaluation_multiagent import _final_mode

    analysis = {
        "category": "erro",
        "hypotheses": [
            {"cause": "banco_lento", "confidence": 0.4},
            {"cause": "pool_conexoes", "confidence": 0.9},
        ],
    }
    assert _final_mode(analysis, "probable") == "pool_conexoes"
    assert _final_mode(analysis, "inconclusive") is None
    assert _final_mode({"category": "erro", "hypotheses": []}, "asserted") is None
