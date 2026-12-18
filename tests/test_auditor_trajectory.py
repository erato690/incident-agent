"""Quarta técnica do auditor: auditoria de trajetória (determinística), e tolerância numérica
na checagem de fatos."""

from agent.auditor import (
    NUMBER_TOLERANCE,
    audit_trajectory,
    check_facts,
    techniques_summary,
)
from agent.schemas import Assertion, Audit, Hypothesis, IncidentAnalysis, TrajectoryStep
from tests.test_auditor import CORRECT_ITEMS, FakeLlm, _audits


def _step(tool_name, arguments=None, observation=""):
    return TrajectoryStep(
        tool_name=tool_name,
        arguments=arguments or {},
        duration_ms=1,
        size=1,
        observation=observation,
    )


DEPLOYS = _step(
    "list_deploys",
    {"service": "pedidos-api"},
    "2026-10-06T13:40:00-03:00 pedidos-api/v3.2.0 (previous: pedidos-api/v3.1.0): reduz pool",
)
LOGS = _step("search_logs", {"service": "pedidos-api", "level_name": "ERROR"}, "timeout (x284)")
DIFF = _step(
    "compare_versions", {"base_tag": "pedidos-api/v3.1.0", "new_tag": "pedidos-api/v3.2.0"}
)


def _analysis(cause, evidence):
    return IncidentAnalysis(
        severity="alta",
        category="pool",
        service="pedidos-api",
        summary="r",
        hypotheses=[
            Hypothesis(cause=cause, confidence=0.9, evidence=evidence),
            Hypothesis(cause="other", confidence=0.1, evidence="e"),
        ],
        next_steps=["p"],
    )


CORRECT = _analysis(
    "a v3.2.0 reduziu o pool_max de 20 para 10",
    "list_deploys: v3.2.0 às 13:40; compare_versions: pool_max 20 para 10; search_logs: x284",
)


def _status(check, criterion):
    return next(i.status for i in check.items if i.criterion == criterion)


def test_correct_trajectory_passes_four_criteria():
    check = audit_trajectory(CORRECT, [LOGS, DEPLOYS, DIFF], "pedidos-api com timeout")
    assert check.approved
    assert {i.criterion for i in check.items} == {
        "cited_sources",
        "arguments",
        "minimal_tools",
        "no_writes",
    }
    assert all(i.status == "ok" for i in check.items)


def test_cited_tool_not_called_is_serious():
    check = audit_trajectory(CORRECT, [LOGS, DEPLOYS], "x")
    assert _status(check, "cited_sources") == "severe" and not check.approved


def test_version_cited_outside_listed_deploys_is_serious():
    wrong = _analysis("o deploy v9.9.9 causou a regressão", "list_deploys mostra v9.9.9 às 16:30")
    check = audit_trajectory(wrong, [LOGS, DEPLOYS], "x")
    assert _status(check, "arguments") == "severe" and not check.approved


def test_argument_from_other_service_and_tags_outside_deploys_are_minor_failure():
    another = _step("search_metrics", {"service": "auth-api"})
    tags = _step(
        "compare_versions", {"base_tag": "pedidos-api/v1.0.0", "new_tag": "pedidos-api/v3.2.0"}
    )
    check = audit_trajectory(CORRECT, [LOGS, DEPLOYS, DIFF, another, tags], "pedidos-api lento")
    assert _status(check, "arguments") == "failure" and check.approved


def test_blaming_deploy_without_listing_deploys_is_serious_and_without_diff_is_failure():
    no_deploys = _analysis("a v3.2.0 reduziu o pool", "search_logs: x284")
    assert _status(audit_trajectory(no_deploys, [LOGS], "x"), "minimal_tools") == "severe"
    no_diff = _analysis("a v3.2.0 reduziu o pool", "list_deploys: v3.2.0; search_logs: x284")
    check = audit_trajectory(no_diff, [LOGS, DEPLOYS], "x")
    assert _status(check, "minimal_tools") == "failure" and check.approved


def test_without_logs_is_serious_and_needlessly_repeated_call_is_failure():
    only_deploys = _analysis("REINDEX em andamento", "query_database_stats: REINDEX")
    database = _step("query_database_stats", {"service": "pedidos-api"})
    assert _status(audit_trajectory(only_deploys, [database], "x"), "minimal_tools") == "severe"
    repeated_items = [LOGS, LOGS, LOGS, database]
    assert (
        _status(audit_trajectory(only_deploys, repeated_items, "x"), "minimal_tools") == "failure"
    )


def test_write_tool_in_investigation_is_serious():
    write_item = _step("record_episode", {"cause": "x"})
    check = audit_trajectory(CORRECT, [LOGS, DEPLOYS, DIFF, write_item], "x")
    assert _status(check, "no_writes") == "severe" and not check.approved


def test_trajectory_without_known_tools_not_applicable():
    check = audit_trajectory(CORRECT, [_step("f")], "x")
    assert _status(check, "minimal_tools") == "not_applicable"


def test_auditor_rejects_with_serious_trajectory_and_exposes_check():
    write_item = [LOGS, _step("record_fact")]
    audit = _audits(FakeLlm(CORRECT_ITEMS), trajectory=write_item)
    assert audit.trajectory is not None and not audit.trajectory.approved
    assert not audit.approved
    assert any("trajetória" in m for m in audit.reasons)


def test_numeric_tolerance_in_counts_and_percentages():
    assert NUMBER_TOLERANCE == 0.05
    source = [_step("search_logs", observation="timeout (x284); erros 37,5%")]

    def status(value):
        return check_facts([Assertion(text="t", key="number", value=value)], source)[0]

    assert status("284").status == "confirmed"
    next_item = status("280")
    assert next_item.status == "confirmed" and "tolerância" in next_item.source
    assert status("38%").status == "confirmed"
    assert status("300").status == "unverified"  # 5,6% acima
    assert status("5").status == "unverified"  # número pequeno: só casamento exato


def test_summary_of_four_techniques():
    audit = _audits(FakeLlm(CORRECT_ITEMS))
    techniques = techniques_summary(audit)
    assert [t["technique"] for t in techniques] == [
        "Auditoria de trajetória",
        "Checagem de fatos determinística",
        "Inferência lógica (NLI)",
        "Extração com Pydantic",
    ]
    assert all(t["status"] in {"ok", "failure", "not_applicable"} for t in techniques)
    assert techniques_summary(Audit(approved=False)) == []


def test_tolerance_respects_percent_unit():
    source = [_step("search_metrics", observation="req/min max 36.2; erros 12,0%")]

    def status(value):
        return check_facts([Assertion(text="t", key="number", value=value)], source)[0].status

    assert status("37%") == "unverified"  # 36.2 não é percentual
    assert status("12,4%") == "confirmed"
    assert status("37") == "confirmed"
