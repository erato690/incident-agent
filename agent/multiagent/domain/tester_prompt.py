"""Texto que o Testador mostra ao LLM, sem framework: as duas implementações o reaproveitam.

O LLM só propõe as checagens (`ChecksPlan`); o catálogo dos dados disponíveis e os achados
enxutos entram no pedido para que ele não invente métrica, tabela ou deploy.
"""

import json
from typing import Any

from agent.multiagent.contracts import LogSource, SourceError

CHECK_KINDS = """Check kinds (use exactly these; each runs in Python over the recorded data):
- log_contains: target = a literal text; passes if any log line of the service contains it
  (case-insensitive). Copy the text from the findings' facts or main_log_line, never invent it.
- metric_above: target = one metric name from "Metrics available"; threshold = a number in the
  unit shown; passes if the highest value of the whole window exceeds it (no per-minute or
  average comparison). Pick the threshold from the min/mean/max listed: a value between the mean and
  the max, STRICTLY below the max (the check is max > threshold, so a threshold equal to or
  above the listed max always fails).
- deploy_before_symptom: passes if the service has a deploy before the first warning or error.
  ONLY for deploy_com_bug and configuracao. Never for other hypotheses: a deploy that merely
  exists (or not) neither confirms nor refutes an external, database, pool or memory cause.
- diff_contains: target = text expected in the diff of the latest deploy; ONLY for deploy_com_bug
  and configuracao. {diff_note}
- anomalous_database: passes if a table of the service has a running operation or more
  sequential than index scans. ONLY for banco_lento, and only for services listed under
  "Database tables". A healthy database is expected for pool_conexoes: never use it there.
- untestable: ONLY for deploy_com_bug and configuracao, whose causal link lives in a diff that
  the data cannot test. Never add it to a hypothesis that logs, metrics or database tables can
  confirm, and never invent a check just to fill the list: 1 to 3 real checks are enough.
Every check needs `target` filled when its kind uses one (metric name, log text, diff text);
the metric name goes in `target`, never only in the description."""

# `{kinds}` recebe `CHECK_KINDS` já formatado; o resto não tem chaves (o ADK trata `{x}` na
# instrução como variável de estado).
SYSTEM_TEMPLATE = (
    "You are the Tester of an incident investigation. Given ONE hypothesis (a failure "
    "mode) and the facts collected by the specialists, propose 1 to 5 falsifiable "
    "checks that can be run against the data listed below. A check must be able to FAIL "
    "if the hypothesis is wrong, and must only use data that exists: a check on a metric, "
    "table or deploy that is not listed is useless. Prefer checks that the data can "
    "answer over `untestable`. You only propose checks; you never decide the verdict. "
    "Set `service` of each check to a service name from the data.\n\n{kinds}\n\n"
    "Always answer in Brazilian Portuguese."
)

HUMAN_TEMPLATE = (
    "Hypothesis: {hypothesis}\nService: {service}\nWindow: {window}\n"
    "Available data:\n{catalog}\n"
    "Findings (JSON):\n{findings}"
)


def system_text(has_diff: bool) -> str:
    """Instrução do Testador; sem fonte de diff, `diff_contains` fica fora de uso."""
    note = (
        "Available."
        if has_diff
        else "NOT available in this run: do not use it (use untestable for the causal link)."
    )
    return SYSTEM_TEMPLATE.format(kinds=CHECK_KINDS.format(diff_note=note))


def describe_data(source: LogSource, service: str | None) -> str:
    """Texto com o que a fonte realmente tem: métricas e unidades, tabelas, deploys e logs."""
    metrics = "; ".join(_metric_line(item) for item in source.metrics(service)) or "none"
    tables = _tables(source, service)
    deploys = ", ".join(d["tag"] for d in source.deploys(service)) or "none"
    services = sorted({line["servico"] for line in source.logs(None)["logs"]})
    return (
        f"Metrics available for {service or 'all services'}: {metrics}\n"
        f"Database tables of {service}: {tables}\n"
        f"Deploys of {service} in the window: {deploys}\n"
        f"Services with logs: {', '.join(services)}"
    )


def _metric_line(item: dict[str, Any]) -> str:
    summary = item["resumo"]
    return (
        f"{item['metrica']} ({item['unidade']}: min {summary['min']}, mean {summary['media']}, "
        f"max {summary['max']})"
    )


def _tables(source: LogSource, service: str | None) -> str:
    if not service:
        return "unknown service"
    try:
        names = [t["tabela"] for t in source.database_stats(service)["tabelas"]]
    except SourceError:
        names = []
    return ", ".join(names) or "none (the service has no database)"


def lean_finding(finding: dict[str, Any]) -> dict[str, Any]:
    """Achado sem a trajetória das ferramentas (volumosa), só o que sustenta as checagens."""
    keys = ("worker", "hypothesis", "confidence", "summary", "main_log_line", "facts")
    return {key: finding[key] for key in keys if finding.get(key)}


def human_values(
    hypothesis: str,
    service: str | None,
    window: str | None,
    findings: list[dict[str, Any]],
    source: LogSource,
) -> dict[str, str]:
    """Valores de `HUMAN_TEMPLATE` para uma hipótese (iguais nas duas implementações)."""
    return {
        "hypothesis": hypothesis,
        "service": service or "unknown",
        "window": window or "unknown",
        "catalog": describe_data(source, service),
        "findings": json.dumps([lean_finding(f) for f in findings], ensure_ascii=False),
    }
