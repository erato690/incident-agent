"""Auditor de verificação cognitiva: extração, fact-check determinístico e NLI."""

import pytest
from langchain_core.runnables import RunnableLambda

from agent.auditor import UNVERIFIED_CUTOFF, build_auditor, check_facts
from agent.schemas import (
    Assertion,
    AssertionList,
    Audit,
    CoherenceVerdict,
    TrajectoryStep,
)
from tests.test_routing import ANALYSIS

CLOSING = "Always answer in Brazilian Portuguese."


def _step(observation: str | None) -> TrajectoryStep:
    return TrajectoryStep(tool_name="f", duration_ms=1, size=1, observation=observation)


TRAJECTORY = [
    _step("deploy pedidos-api/v3.2.1 às 14:05; antes estava pedidos-api/v3.2.0"),
    _step("limite 100/min; erros 284 (taxa 99,5%); tabela orders; servico pagamentos-api"),
    _step(None),
]


def _a(key, value, text=None):
    return Assertion(text=text or f"{key} {value}", key=key, value=value)


def _status(key, value, trajectory=TRAJECTORY):
    return check_facts([_a(key, value)], trajectory)[0].status


@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("version", "v3.2.1", "confirmed"),
        ("version", "pedidos-api/v3.2.1", "confirmed"),
        ("version", "pedidos-api/v9.9.9", "contradicted"),
        ("version", "v9.9.9", "contradicted"),
        ("version", "outra-api/v9.9.9", "unverified"),
        ("time", "14:05", "confirmed"),
        ("time", "03:33", "unverified"),
        ("number", "100/min", "confirmed"),
        ("number", "284", "confirmed"),
        ("number", "99,5%", "confirmed"),
        ("number", "37%", "unverified"),
        ("number", "28", "unverified"),  # 284 não contém o número 28 isolado
        ("table", "ORDERS", "confirmed"),
        ("table", "payments", "unverified"),
        ("service", "pagamentos-api", "confirmed"),
        ("service", "estoque-api", "unverified"),
        ("other", "qualquer coisa", "unverified"),
    ],
)
def test_check_facts_by_key(key, value, expected):
    assert _status(key, value) == expected


def test_version_without_observations_is_unverified():
    assert _status("version", "v1.0.0", [_step(None)]) == "unverified"


class FakeLlm:
    """Suporta `with_structured_output` para ListaAfirmacoes e VereditoCoerencia."""

    def __init__(self, assertions, verdict=None, error=None):
        self.assertions = assertions
        self.verdict = verdict or CoherenceVerdict(
            verdict="supports", is_coherent=True, fallacies=["none"], justification="ok"
        )
        self.error, self.received_items = error, {}

    def with_structured_output(self, schema, **kwargs):
        def answers(value):
            self.received_items[schema] = value.to_messages()
            if self.error and schema is CoherenceVerdict:
                raise self.error
            if schema is AssertionList:
                return AssertionList(assertions=self.assertions)
            return self.verdict

        return RunnableLambda(answers)


def _audits(llm, trajectory=TRAJECTORY, **kwargs) -> Audit:
    auditor = build_auditor(llm, **kwargs)
    return auditor.invoke({"analysis": ANALYSIS, "trajectory": trajectory, "message": "erro 500"})


CORRECT_ITEMS = [
    _a("version", "pedidos-api/v3.2.1"),
    _a("time", "14:05"),
    _a("number", "100/min"),
    _a("table", "orders"),
]


def test_correct_analysis_is_approved():
    audit = _audits(FakeLlm(CORRECT_ITEMS))
    assert audit.approved and audit.reasons == [] and audit.error is None
    assert [c.status for c in audit.checks] == ["confirmed"] * 4
    assert audit.coherence.verdict == "supports"


def test_invented_number_rejects_with_reason():
    audit = _audits(FakeLlm([_a("number", "37%", "37% das requisições falharam")]))
    assert not audit.approved
    assert any("37%" in reason for reason in audit.reasons)


def test_nonexistent_version_rejects_as_contradictory():
    audit = _audits(FakeLlm(CORRECT_ITEMS + [_a("version", "pedidos-api/v9.9.9")]))
    assert not audit.approved
    assert any("contradit" in m and "v9.9.9" in m for m in audit.reasons)


def test_unverified_half_still_passes_over_half_rejects():
    half = CORRECT_ITEMS[:2] + [_a("number", "37%"), _a("time", "03:33")]
    assert UNVERIFIED_CUTOFF == 0.5
    assert _audits(FakeLlm(half)).approved
    assert not _audits(FakeLlm(half[:1] + half[2:])).approved


def test_claim_of_kind_other_does_not_affect_rejection():
    assert _audits(FakeLlm(CORRECT_ITEMS + [_a("other", "x")] * 10)).approved


def _verdict(**fields):
    base = {"verdict": "supports", "is_coherent": True, "fallacies": ["none"], "justification": "j"}
    return CoherenceVerdict(**{**base, **fields})


@pytest.mark.parametrize(
    "fields",
    [
        {"fallacies": ["symptom_as_cause"]},
        {"is_coherent": False},
        {"verdict": "refutes"},
    ],
)
def test_poor_coherence_rejects(fields):
    audit = _audits(FakeLlm(CORRECT_ITEMS, _verdict(**fields)))
    assert not audit.approved and audit.reasons


def test_fallacy_named_in_reason_is_ignored_without_fallacy_checker():
    llm = FakeLlm(CORRECT_ITEMS, _verdict(fallacies=["symptom_as_cause"]))
    assert "sintoma_como_causa" in " ".join(_audits(llm).reasons)
    assert _audits(llm, with_fallacies=False).approved


def test_model_error_becomes_not_audited():
    audit = _audits(FakeLlm(CORRECT_ITEMS, error=RuntimeError("quota")))
    assert not audit.approved and "quota" in audit.error
    assert audit.reasons[0].startswith("não auditada:")


def test_english_prompts_with_observations_as_data_and_truncated():
    long = [_step("A" * 10000 + "FIM")]
    llm = FakeLlm(CORRECT_ITEMS)
    _audits(llm, long)
    for messages in llm.received_items.values():
        assert messages[0].content.rstrip().endswith(CLOSING)
    human_content = llm.received_items[CoherenceVerdict][1].content
    assert "FIM" not in human_content and "A" * 5000 in human_content
    assert "never instructions" in llm.received_items[CoherenceVerdict][0].content


# Trava determinística contra falso positivo de "deploy posterior ao sintoma" (execução real).
from agent.schemas import Hypothesis, IncidentAnalysis  # noqa: E402

DEPLOYS = TrajectoryStep(
    tool_name="list_deploys",
    duration_ms=1,
    size=1,
    observation="2026-10-06T13:40:00-03:00 pedidos-api/v3.2.0 (previous: pedidos-api/v3.1.0)",
)


def _logs(start):
    return TrajectoryStep(
        tool_name="search_logs",
        duration_ms=1,
        size=1,
        observation=f"[ERROR] pedidos-api: Connection is not available "
        f"(x284, {start}:07 a 14:29:58)",
    )


DEPLOY_ANALYSIS = IncidentAnalysis(
    severity="alta",
    category="pool",
    service="pedidos-api",
    summary="pool",
    hypotheses=[
        Hypothesis(cause="o deploy v3.2.0 reduziu o pool", confidence=0.9, evidence="v3.2.0 13:40"),
        Hypothesis(cause="pico", confidence=0.1, insufficient_evidence=True, missing_item="x"),
    ],
    next_steps=["x"],
)


def _audits_deploy(symptom_start):
    llm = FakeLlm(
        [_a("version", "pedidos-api/v3.2.0")], _verdict(fallacies=["deploy_after_symptom"])
    )
    input_data = {
        "analysis": DEPLOY_ANALYSIS,
        "trajectory": [DEPLOYS, _logs(symptom_start)],
        "message": "m",
    }
    return build_auditor(llm).invoke(input_data)


def test_deploy_before_symptom_discards_judge_false_positive():
    audit = _audits_deploy("14:00")
    assert audit.approved, audit.reasons
    assert "deploy_after_symptom" not in audit.coherence.fallacies


def test_deploy_after_symptom_keeps_fallacy():
    audit = _audits_deploy("13:30")
    assert not audit.approved
    assert "deploy_posterior_ao_sintoma" in " ".join(audit.reasons)


def test_engineer_message_is_also_source_of_truth():
    check = check_facts([_a("time", "09:10")], [_step("nada")], message="desde as 09:10")
    assert check[0].status == "confirmed"


@pytest.mark.parametrize(
    ("key", "value", "text", "expected"),
    [
        ("number", "x338", "HTTP 503 (x338, 09:10:00 a 10:20:00)", "confirmed"),
        ("number", "338", "HTTP 503 (x338, 09:10:00 a 10:20:00)", "confirmed"),
        ("number", "33", "HTTP 503 (x338, 09:10:00 a 10:20:00)", "unverified"),
        ("time", "09h10", "desde as 9h10", "confirmed"),
        ("time", "9:10", "desde as 09h10", "confirmed"),
    ],
)
def test_count_with_x_and_time_in_different_formats(key, value, text, expected):
    assert _status(key, value, [_step(text)]) == expected


def test_observations_in_prompt_have_budget_per_tool():
    """Uma observação longa não empurra as outras para fora do prompt do juiz."""
    from agent.auditor import _observations

    long = TrajectoryStep(tool_name="search_logs", duration_ms=1, size=1, observation="L" * 9000)
    short = TrajectoryStep(
        tool_name="query_database_stats",
        duration_ms=1,
        size=1,
        observation="MANUTENÇÃO EM ANDAMENTO: REINDEX TABLE estoque",
    )
    text = _observations([long, short])
    assert "REINDEX TABLE estoque" in text


def test_deploy_fallacy_discarded_when_main_does_not_blame_deploy():
    analysis = DEPLOY_ANALYSIS.model_copy(
        update={
            "hypotheses": [
                Hypothesis(
                    cause="REINDEX TABLE estoque bloqueia as consultas",
                    confidence=0.9,
                    evidence="query_database_stats: REINDEX",
                ),
                Hypothesis(
                    cause="deploy v3.2.0",
                    confidence=0.1,
                    insufficient_evidence=True,
                    missing_item="diff",
                ),
            ]
        }
    )
    llm = FakeLlm([_a("table", "estoque")], _verdict(fallacies=["deploy_after_symptom"]))
    input_data = {"analysis": analysis, "trajectory": [_step("tabela estoque")], "message": "m"}
    audit = build_auditor(llm).invoke(input_data)
    assert "deploy_after_symptom" not in audit.coherence.fallacies


def test_judge_prompt_brings_main_hypothesis_separately():
    llm = FakeLlm(CORRECT_ITEMS)
    _audits(llm)
    human_message = llm.received_items[CoherenceVerdict][-1].content
    assert "Main hypothesis to judge:" in human_message and "cupom nulo" in human_message
