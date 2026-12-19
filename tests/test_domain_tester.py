"""Testador: `run_checks` e `derive_verdict` sobre cenários gravados, sem rede."""

import pytest

from agent.multiagent.contracts import CheckResult, ChecksPlan, FalsifiableCheck, TesterResult
from agent.multiagent.domain.tester import (
    derive_verdict,
    no_hypothesis_result,
    pick_result,
    prune_plan,
    run_checks,
    run_pruned_checks,
)
from agent.shop import ShopSource


def _check(kind: str, **fields) -> FalsifiableCheck:
    return FalsifiableCheck(description_text=f"check {kind}", kind=kind, **fields)


def _plan(*checks: FalsifiableCheck, hypothesis: str = "banco_lento") -> ChecksPlan:
    return ChecksPlan(hypothesis=hypothesis, checks=list(checks))


def _result(status: str) -> CheckResult:
    return CheckResult(
        description_text=f"c-{status}", kind="log_contains", status=status, evidence="e"
    )


@pytest.fixture(scope="module")
def gateway() -> ShopSource:
    return ShopSource.recorded("gateway_fora")


@pytest.fixture(scope="module")
def slow_db() -> ShopSource:
    return ShopSource.recorded("banco_lento_com_deploy")


# --- derive_verdict -------------------------------------------------------------------------


def test_verdict_any_failed_is_rejected() -> None:
    results = [_result("passed"), _result("failed"), _result("untestable")]
    assert derive_verdict(results) == "rejected"


def test_verdict_all_passed_is_approved() -> None:
    assert derive_verdict([_result("passed"), _result("passed")]) == "approved"


def test_verdict_untestable_without_failure_is_unverifiable() -> None:
    assert derive_verdict([_result("passed"), _result("untestable")]) == "unverifiable"


def test_verdict_without_results_is_unverifiable() -> None:
    assert derive_verdict([]) == "unverifiable"


# --- run_checks por tipo --------------------------------------------------------------------


def test_log_contains_passes_when_text_in_logs(gateway: ShopSource) -> None:
    check = _check("log_contains", service="pagamentos-api", target="HTTP 503")
    result = run_checks(_plan(check, hypothesis="dependencia_externa"), gateway)
    assert result.checks[0].status == "passed"
    assert result.checks[0].evidence


def test_log_contains_is_case_insensitive(gateway: ShopSource) -> None:
    check = _check("log_contains", service="pagamentos-api", target="http 503")
    assert run_checks(_plan(check), gateway).checks[0].status == "passed"


def test_log_contains_fails_when_text_absent(gateway: ShopSource) -> None:
    check = _check("log_contains", service="pagamentos-api", target="lock wait")
    assert run_checks(_plan(check), gateway).checks[0].status == "failed"


def test_log_contains_without_target_is_untestable(gateway: ShopSource) -> None:
    check = _check("log_contains", service="pagamentos-api")
    assert run_checks(_plan(check), gateway).checks[0].status == "untestable"


def test_metric_above_passes_when_max_exceeds_threshold(gateway: ShopSource) -> None:
    check = _check("metric_above", service="pagamentos-api", target="latencia_p95", threshold=1000)
    assert run_checks(_plan(check), gateway).checks[0].status == "passed"


def test_metric_above_fails_when_below_threshold(gateway: ShopSource) -> None:
    check = _check("metric_above", service="pedidos-api", target="latencia_p95", threshold=1000)
    assert run_checks(_plan(check), gateway).checks[0].status == "failed"


def test_metric_above_unknown_metric_is_untestable(gateway: ShopSource) -> None:
    check = _check("metric_above", service="pagamentos-api", target="inexistente", threshold=1)
    assert run_checks(_plan(check), gateway).checks[0].status == "untestable"


def test_deploy_before_symptom_fails_when_lock_precedes_deploy(slow_db: ShopSource) -> None:
    check = _check("deploy_before_symptom", service="pedidos-api")
    result = run_checks(_plan(check, hypothesis="deploy_com_bug"), slow_db)
    assert result.checks[0].status == "failed"
    assert "15:40:30" in result.checks[0].evidence
    assert "15:45" in result.checks[0].evidence


def test_deploy_before_symptom_fails_without_deploys(gateway: ShopSource) -> None:
    check = _check("deploy_before_symptom", service="pagamentos-api")
    assert run_checks(_plan(check), gateway).checks[0].status == "failed"


def test_diff_contains_passes_with_injected_diff(slow_db: ShopSource) -> None:
    check = _check("diff_contains", service="pedidos-api", target="timeout")
    result = run_checks(_plan(check), slow_db, diff_source=lambda service: "set timeout = 0")
    assert result.checks[0].status == "passed"


def test_diff_contains_fails_when_text_absent(slow_db: ShopSource) -> None:
    check = _check("diff_contains", service="pedidos-api", target="timeout")
    result = run_checks(_plan(check), slow_db, diff_source=lambda service: "fix email text")
    assert result.checks[0].status == "failed"


def test_diff_contains_without_diff_source_is_untestable(slow_db: ShopSource) -> None:
    check = _check("diff_contains", service="pedidos-api", target="timeout")
    assert run_checks(_plan(check), slow_db).checks[0].status == "untestable"


def test_diff_contains_service_without_diff_is_untestable(slow_db: ShopSource) -> None:
    check = _check("diff_contains", service="pedidos-api", target="timeout")
    result = run_checks(_plan(check), slow_db, diff_source=lambda service: None)
    assert result.checks[0].status == "untestable"


def test_anomalous_database_passes_with_reindex_running(slow_db: ShopSource) -> None:
    check = _check("anomalous_database", service="pedidos-api")
    result = run_checks(_plan(check), slow_db)
    assert result.checks[0].status == "passed"
    assert "estoque" in result.checks[0].evidence


def test_anomalous_database_fails_when_tables_are_normal(gateway: ShopSource) -> None:
    check = _check("anomalous_database", service="pedidos-api")
    assert run_checks(_plan(check), gateway).checks[0].status == "failed"


def test_anomalous_database_service_without_tables_is_untestable(gateway: ShopSource) -> None:
    check = _check("anomalous_database", service="pagamentos-api")
    assert run_checks(_plan(check), gateway).checks[0].status == "untestable"


def test_untestable_kind_is_untestable(gateway: ShopSource) -> None:
    result = run_checks(_plan(_check("untestable")), gateway)
    assert result.checks[0].status == "untestable"


# --- resultado consolidado ------------------------------------------------------------------


def test_result_approved_has_no_gap(gateway: ShopSource) -> None:
    check = _check("log_contains", service="pagamentos-api", target="HTTP 503")
    result = run_checks(_plan(check, hypothesis="dependencia_externa"), gateway)
    assert (result.hypothesis, result.verdict, result.gap) == (
        "dependencia_externa",
        "approved",
        None,
    )


def test_result_rejected_gap_names_failed_check(slow_db: ShopSource) -> None:
    ok = _check("anomalous_database", service="pedidos-api")
    bad = FalsifiableCheck(
        description_text="deploy anterior ao sintoma",
        kind="deploy_before_symptom",
        service="pedidos-api",
    )
    result = run_checks(_plan(ok, bad, hypothesis="deploy_com_bug"), slow_db)
    assert result.verdict == "rejected"
    assert "deploy anterior ao sintoma" in (result.gap or "")


def test_result_unverifiable_gap_names_untestable_check(gateway: ShopSource) -> None:
    ok = _check("log_contains", service="pagamentos-api", target="HTTP 503")
    result = run_checks(_plan(ok, _check("untestable")), gateway)
    assert result.verdict == "unverifiable"
    assert "check untestable" in (result.gap or "")


def _verdict(verdict: str, hypothesis: str = "banco_lento") -> TesterResult:
    return TesterResult(hypothesis=hypothesis, verdict=verdict)


def test_pick_result_prefers_approved_over_unverifiable_and_rejected():
    results = [
        _verdict("rejected", "rate_limit"),
        _verdict("unverifiable", "certificado"),
        _verdict("approved", "configuracao"),
    ]
    assert pick_result(results).hypothesis == "configuracao"


def test_pick_result_prefers_unverifiable_over_rejected():
    results = [_verdict("rejected", "rate_limit"), _verdict("unverifiable", "certificado")]
    assert pick_result(results).hypothesis == "certificado"


def test_pick_result_all_rejected_takes_first():
    results = [_verdict("rejected", "rate_limit"), _verdict("rejected", "certificado")]
    assert pick_result(results).hypothesis == "rate_limit"


# --- prune_plan e resultado sem hipótese ----------------------------------------------------


def test_prune_drops_unknown_metric_and_database_check_of_service_without_tables(
    gateway: ShopSource,
) -> None:
    invented = _check("metric_above", service="pagamentos-api", target="latencia_media")
    no_db = _check("anomalous_database", service="pagamentos-api")
    real = _check("log_contains", service="pagamentos-api", target="HTTP 503")
    kept, dropped = prune_plan(_plan(invented, no_db, real), gateway)
    assert kept == [real]
    assert dropped == [invented.description_text, no_db.description_text]


def test_prune_keeps_real_metric_untestable_and_code_checks(slow_db: ShopSource) -> None:
    checks = [
        _check("metric_above", service="pedidos-api", target="latencia_p95", threshold=1),
        _check("deploy_before_symptom", service="pedidos-api"),
        _check("diff_contains", service="pedidos-api", target="x"),
        _check("untestable"),
    ]
    kept, dropped = prune_plan(_plan(*checks, hypothesis="deploy_com_bug"), slow_db)
    assert kept == checks
    assert dropped == []


def test_database_anomaly_check_only_judges_banco_lento(slow_db: ShopSource) -> None:
    check = _check("anomalous_database", service="pedidos-api")
    assert prune_plan(_plan(check, hypothesis="banco_lento"), slow_db)[0] == [check]
    assert prune_plan(_plan(check, hypothesis="pool_conexoes"), slow_db)[0] == []


def test_prune_drops_metric_check_without_target(gateway: ShopSource) -> None:
    nameless = _check("metric_above", service="pagamentos-api", threshold=5000)
    kept, dropped = prune_plan(_plan(nameless, hypothesis="dependencia_externa"), gateway)
    assert kept == [] and dropped == [nameless.description_text]


def test_deploy_and_diff_checks_do_not_judge_non_code_hypotheses(slow_db: ShopSource) -> None:
    deploy = _check("deploy_before_symptom", service="pedidos-api")
    diff = _check("diff_contains", service="pedidos-api", target="x")
    real = _check("anomalous_database", service="pedidos-api")
    result = run_pruned_checks(_plan(deploy, diff, real, hypothesis="banco_lento"), slow_db)
    assert [c.kind for c in result.checks] == ["anomalous_database"]
    assert result.verdict == "approved"


def test_pruned_run_ignores_invented_checks_and_approves(gateway: ShopSource) -> None:
    invented = _check("metric_above", service="pagamentos-api", target="latencia_media")
    real = _check("log_contains", service="pagamentos-api", target="HTTP 503")
    result = run_pruned_checks(_plan(invented, real, hypothesis="dependencia_externa"), gateway)
    assert result.verdict == "approved"
    assert len(result.checks) == 1


def test_pruned_run_with_nothing_left_is_unverifiable_with_gap(gateway: ShopSource) -> None:
    invented = _check("anomalous_database", service="pagamentos-api")
    result = run_pruned_checks(_plan(invented), gateway)
    assert result.verdict == "unverifiable"
    assert result.checks == []
    assert invented.description_text in (result.gap or "")


def test_no_hypothesis_without_rejections_is_unverifiable() -> None:
    result = no_hypothesis_result([])
    assert result.verdict == "unverifiable"
    assert result.hypothesis is None


def test_no_hypothesis_after_rejections_stays_rejected() -> None:
    result = no_hypothesis_result(["pool_conexoes"])
    assert result.verdict == "rejected"
    assert "pool_conexoes" in (result.gap or "")


def test_no_hypothesis_keeps_checks_and_gap_of_previous_rejection() -> None:
    previous = TesterResult(
        hypothesis="pool_conexoes", verdict="rejected", checks=[_result("failed")], gap="falhou x"
    )
    result = no_hypothesis_result(["pool_conexoes"], previous)
    assert result.verdict == "rejected"
    assert result.checks == previous.checks
    assert "falhou x" in (result.gap or "") and "pool_conexoes" in (result.gap or "")
