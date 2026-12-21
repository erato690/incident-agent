"""Regras do Testador (checagens falsificáveis), sem framework.

`run_checks` executa cada checagem do plano sobre os dados da loja e `derive_verdict` decide o
veredito em código: o LLM só propõe as checagens, nunca o resultado.
"""

from collections.abc import Callable
from datetime import datetime
from typing import Any

from agent.multiagent.contracts import (
    METRICS,
    CheckResult,
    ChecksPlan,
    FailureMode,
    FalsifiableCheck,
    LogSource,
    SourceError,
    TesterResult,
    TesterVerdict,
)
from agent.multiagent.domain.consensus import DOMAIN_AUTHORITY

# Devolve o diff do serviço (texto) ou None quando não há diff disponível.
DiffSource = Callable[[str | None], str | None]


def _result(check: FalsifiableCheck, status: str, evidence: str) -> CheckResult:
    return CheckResult(
        description_text=check.description_text, kind=check.kind, status=status, evidence=evidence
    )


def _log_contains(check: FalsifiableCheck, source: LogSource) -> CheckResult:
    """Passa se alguma linha de log do serviço contém o trecho esperado."""
    if not check.target:
        return _result(check, "untestable", "Check without text to search for.")
    needle = check.target.lower()
    for line in source.logs(check.service)["logs"]:
        if needle in line["mensagem"].lower():
            return _result(
                check, "passed", f"{line['horario']} {line['servico']}: {line['mensagem']}"
            )
    return _result(check, "failed", f"No log line contains '{check.target}'.")


def _metric_peak(source: LogSource, service: str | None, metric: str) -> float | None:
    """Máximo da série da métrica na janela; None quando a série está vazia."""
    series = source.metrics(service, metric)
    return max(item["resumo"]["max"] for item in series) if series else None


def _metric_above(check: FalsifiableCheck, source: LogSource) -> CheckResult:
    """Passa se o máximo da série da métrica ultrapassa o limiar."""
    if not check.target or check.threshold is None:
        return _result(check, "untestable", "Check without metric or threshold.")
    peak = _metric_peak(source, check.service, check.target)
    if peak is None:
        return _result(check, "untestable", f"No series for metric '{check.target}'.")
    status = "passed" if peak > check.threshold else "failed"
    return _result(check, status, f"{check.target} max {peak} (threshold {check.threshold}).")


def _symptom_start(source: LogSource) -> str | None:
    """Horário do primeiro log de aviso ou erro de qualquer serviço."""
    times = [item["horario"] for item in source.logs(None)["logs"] if item["nivel"] != "INFO"]
    return min(times, key=datetime.fromisoformat) if times else None


def _deploy_before_symptom(check: FalsifiableCheck, source: LogSource) -> CheckResult:
    """Passa se existe deploy do serviço anterior ao primeiro sinal de problema."""
    symptom = _symptom_start(source)
    if symptom is None:
        return _result(check, "untestable", "No warning or error in the logs.")
    start = datetime.fromisoformat(symptom)
    before = [
        d for d in source.deploys(check.service) if datetime.fromisoformat(d["horario"]) < start
    ]
    hour = symptom[11:19]
    if before:
        return _result(check, "passed", f"Deploy {before[-1]['tag']} before the symptom at {hour}.")
    deploys = ", ".join(d["horario"][11:16] for d in source.deploys(check.service)) or "none"
    return _result(check, "failed", f"No deploy before the symptom at {hour} (deploys: {deploys}).")


def _diff_contains(check: FalsifiableCheck, diff_source: DiffSource | None) -> CheckResult:
    """Passa se o diff do serviço contém o trecho esperado."""
    if not check.target:
        return _result(check, "untestable", "Check without text to search for.")
    diff = diff_source(check.service) if diff_source else None
    if diff is None:
        return _result(check, "untestable", "Diff not available.")
    found = check.target.lower() in diff.lower()
    detail = "found in" if found else "not found in"
    return _result(check, "passed" if found else "failed", f"'{check.target}' {detail} the diff.")


def _table_anomaly(table: dict) -> str | None:
    """Descreve a anomalia da tabela (operação em andamento ou varredura sequencial), se houver."""
    if table["reindexacao_em_andamento"] or table["operacao_em_andamento"]:
        return f"{table['tabela']}: {table['operacao_em_andamento'] or 'reindex in progress'}"
    if table["varreduras_sequenciais"] > table["varreduras_por_indice"]:
        return f"{table['tabela']}: more sequential scans than index scans"
    return None


def _anomalous_database(check: FalsifiableCheck, source: LogSource) -> CheckResult:
    """Passa se alguma tabela do serviço está com operação em andamento ou varredura anômala."""
    if not check.service:
        return _result(check, "untestable", "Check without service.")
    tables = source.database_stats(check.service)["tabelas"]
    if not tables:
        return _result(check, "untestable", f"{check.service} has no database tables.")
    found = [text for text in map(_table_anomaly, tables) if text]
    if found:
        return _result(check, "passed", "; ".join(found))
    return _result(check, "failed", "No table with an anomaly.")


def _run_one(
    check: FalsifiableCheck, source: LogSource, diff_source: DiffSource | None
) -> CheckResult:
    if check.kind == "log_contains":
        return _log_contains(check, source)
    if check.kind == "metric_above":
        return _metric_above(check, source)
    if check.kind == "deploy_before_symptom":
        return _deploy_before_symptom(check, source)
    if check.kind == "diff_contains":
        return _diff_contains(check, diff_source)
    if check.kind == "anomalous_database":
        return _anomalous_database(check, source)
    return _result(check, "untestable", "Hypothesis cannot be tested with the available data.")


def derive_verdict(results: list[CheckResult]) -> TesterVerdict:
    """Alguma falhou: reprovado; todas passaram: aprovado; senão, não verificável."""
    if any(item.status == "failed" for item in results):
        return "rejected"
    if results and all(item.status == "passed" for item in results):
        return "approved"
    return "unverifiable"


def _gap(results: list[CheckResult]) -> str | None:
    """Texto com as checagens que falharam ou não puderam ser testadas."""
    parts = [
        f"{'failed' if item.status == 'failed' else 'untestable'}: "
        f"{item.description_text} ({item.evidence})"
        for item in results
        if item.status != "passed"
    ]
    return "; ".join(parts) or None


def run_checks(
    plan: ChecksPlan, source: LogSource, diff_source: DiffSource | None = None
) -> TesterResult:
    """Executa as checagens do plano sobre `source` e devolve o resultado com o veredito.

    `diff_source(service)` fornece o diff para `diff_contains`; sem ele, a checagem fica
    não testável. Falha da fonte de dados também deixa a checagem não testável.
    """
    results: list[CheckResult] = []
    for check in plan.checks:
        try:
            results.append(_run_one(check, source, diff_source))
        except SourceError as error:
            results.append(_result(check, "untestable", f"Data source failed: {error}"))
    return TesterResult(
        hypothesis=plan.hypothesis,
        verdict=derive_verdict(results),
        checks=results,
        gap=_gap(results),
    )


def pick_result(results: list[TesterResult]) -> TesterResult:
    """Aprovada primeiro, depois não verificável; só reprovadas: a primeira."""
    for verdict in ("approved", "unverifiable"):
        for item in results:
            if item.verdict == verdict:
                return item
    return results[0]


def no_hypothesis_result(rejected: list[str], previous: TesterResult | None = None) -> TesterResult:
    """Resultado quando não sobrou hipótese para testar.

    Com hipóteses já reprovadas, a reprovação continua valendo (`rejected`), com as checagens e a
    lacuna do veredito anterior; sem nenhuma, não há o que verificar (`unverifiable`).
    """
    if not rejected:
        return TesterResult(verdict="unverifiable", gap="Testador sem hipótese para verificar.")
    gap = f"Todas as hipóteses votadas foram reprovadas pelo Testador: {', '.join(rejected)}."
    if previous is not None and previous.verdict == "rejected":
        return TesterResult(
            verdict="rejected", checks=previous.checks, gap=f"{gap} {previous.gap or ''}".strip()
        )
    return TesterResult(verdict="rejected", gap=gap)


def has_evidence(findings: list[dict[str, Any]]) -> bool:
    """Há ao menos um fato, resumo ou linha de log que permita gerar uma checagem."""
    keys = ("facts", "summary", "main_log_line")
    return any(finding.get(key) for finding in findings for key in keys)


def no_evidence_result(hypothesis: FailureMode | None) -> TesterResult:
    """Pedido sem evidência: nada a checar, então `unverifiable` com a lacuna explicada."""
    return TesterResult(
        hypothesis=hypothesis,
        verdict="unverifiable",
        gap="Hipótese sem nenhum fato dos achados para gerar checagens.",
    )


def evidence_gate(
    hypothesis: FailureMode | None, findings: list[dict[str, Any]]
) -> TesterResult | None:
    """Porta única do Testador: sem evidência, o resultado pronto (sem chamar o LLM); senão None.

    Vale nos dois caminhos (servidor A2A e chamada direta), com o mesmo resultado.
    """
    return None if has_evidence(findings) else no_evidence_result(hypothesis)


CODE_HYPOTHESES = DOMAIN_AUTHORITY["code"]


def _threshold_not_at_peak(check: FalsifiableCheck, source: LogSource) -> bool:
    """Falso só se o limiar é igual ao máximo observado; sem série ou com erro, True."""
    if check.threshold is None:
        return True
    try:
        peak = _metric_peak(source, check.service, check.target or "")
    except SourceError:
        return True
    return peak is None or check.threshold != peak


def _answerable(check: FalsifiableCheck, source: LogSource, hypothesis: str) -> bool:
    """Falso só para erro do plano: métrica que não existe, `metric_above` com limiar igual ao
    máximo observado da métrica no serviço (o plano copiou o pico, e a checagem, que exige máximo
    estritamente acima, nunca passaria), serviço sem banco, ou checagem de deploy/diff para uma
    hipótese que não é de código (um deploy não a confirma nem a refuta). Série vazia ou
    `SourceError` mantém a checagem, para a execução reportar a lacuna. Limiar acima do pico
    também fica: é previsão que os dados refutam."""
    if check.kind in ("deploy_before_symptom", "diff_contains"):
        return hypothesis in CODE_HYPOTHESES
    if check.kind == "metric_above":
        return check.target in METRICS and _threshold_not_at_peak(check, source)
    if check.kind == "anomalous_database":
        if hypothesis != "banco_lento":
            return False
        try:
            return bool(check.service and source.database_stats(check.service)["tabelas"])
        except SourceError:
            return True
    return True


def prune_plan(plan: ChecksPlan, source: LogSource) -> tuple[list[FalsifiableCheck], list[str]]:
    """Separa as checagens que os dados podem responder das que o Testador inventou.

    Métrica fora do catálogo, `metric_above` com limiar igual ao máximo observado (nunca
    passaria), `anomalous_database` (só vale para `banco_lento`, e para serviço com
    tabelas) e checagem de deploy ou diff para hipótese que não é de código não dizem nada sobre
    a hipótese: um banco saudável é o esperado quando o pool da aplicação esgota; descartá-las evita
    reprovar ou deixar não verificável só por erro do plano (um deploy que apenas coincide com o
    sintoma não refuta `banco_lento`). Devolve as mantidas e as descrições das descartadas.
    `untestable` fica: é a lacuna real.
    """
    answerable = [_answerable(check, source, plan.hypothesis) for check in plan.checks]
    kept = [check for check, ok in zip(plan.checks, answerable, strict=True) if ok]
    dropped = [
        check.description_text for check, ok in zip(plan.checks, answerable, strict=True) if not ok
    ]
    return kept, dropped


def run_pruned_checks(
    plan: ChecksPlan, source: LogSource, diff_source: DiffSource | None = None
) -> TesterResult:
    """`run_checks` depois de `prune_plan`; sem checagem restante, não verificável com a lacuna."""
    kept, dropped = prune_plan(plan, source)
    if not kept:
        gap = "Nenhuma checagem do plano pôde ser respondida com os dados: " + "; ".join(dropped)
        return TesterResult(hypothesis=plan.hypothesis, verdict="unverifiable", gap=gap)
    return run_checks(plan.model_copy(update={"checks": kept}), source, diff_source)
