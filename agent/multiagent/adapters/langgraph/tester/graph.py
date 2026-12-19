"""Adaptador LangGraph do Testador: o LLM propõe as checagens, o núcleo do domínio decide."""

from __future__ import annotations

import json
from typing import Any, TypedDict

from langchain_core.prompts import ChatPromptTemplate
from langgraph.graph import END, START, StateGraph

from agent.multiagent.contracts import ChecksPlan, FailureMode, TesterResult
from agent.multiagent.domain.tester import DiffSource, run_pruned_checks
from agent.shop import ShopError, ShopSource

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

CHECKS_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are the Tester of an incident investigation. Given ONE hypothesis (a failure "
            "mode) and the facts collected by the specialists, propose 1 to 5 falsifiable "
            "checks that can be run against the data listed below. A check must be able to FAIL "
            "if the hypothesis is wrong, and must only use data that exists: a check on a metric, "
            "table or deploy that is not listed is useless. Prefer checks that the data can "
            "answer over `untestable`. You only propose checks; you never decide the verdict. "
            "Set `service` of each check to a service name from the data. "
            "Always answer in Brazilian Portuguese.\n\n{kinds}",
        ),
        (
            "human",
            "Hypothesis: {hypothesis}\nService: {service}\nWindow: {window}\n"
            "Available data:\n{catalog}\n"
            "Findings (JSON):\n{findings}",
        ),
    ]
)


def describe_data(source: ShopSource, service: str | None) -> str:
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


def _tables(source: ShopSource, service: str | None) -> str:
    if not service:
        return "unknown service"
    try:
        names = [t["tabela"] for t in source.database_stats(service)["tabelas"]]
    except ShopError:
        names = []
    return ", ".join(names) or "none (the service has no database)"


def _lean(finding: dict[str, Any]) -> dict[str, Any]:
    """Achado sem a trajetória das ferramentas (volumosa), só o que sustenta as checagens."""
    keys = ("worker", "hypothesis", "confidence", "summary", "main_log_line", "facts")
    return {key: finding[key] for key in keys if finding.get(key)}


class TesterState(TypedDict, total=False):
    """Estado do adaptador: entrada da hipótese, plano gerado e resultado."""

    hypothesis: FailureMode
    service: str | None
    window: str | None
    findings: list[dict[str, Any]]
    plan: ChecksPlan
    result: TesterResult


def build_tester_graph(llm: Any, source: ShopSource, diff_source: DiffSource | None = None):
    """Compila `plan_checks` (LLM, saída `ChecksPlan`) seguido de `execute_checks` (domínio)."""
    diff_note = (
        "Available."
        if diff_source
        else "NOT available in this run: do not use it (use untestable for the causal link)."
    )
    prompt = CHECKS_PROMPT.partial(kinds=CHECK_KINDS.format(diff_note=diff_note))
    chain = prompt | llm.with_structured_output(ChecksPlan, method="function_calling")

    def plan_checks(state: TesterState) -> dict[str, Any]:
        plan = chain.invoke(
            {
                "hypothesis": state["hypothesis"],
                "service": state.get("service") or "unknown",
                "window": state.get("window") or "unknown",
                "catalog": describe_data(source, state.get("service")),
                "findings": json.dumps(
                    [_lean(f) for f in state.get("findings", [])], ensure_ascii=False
                ),
            }
        )
        return {"plan": plan.model_copy(update={"hypothesis": state["hypothesis"]})}

    def execute_checks(state: TesterState) -> dict[str, Any]:
        return {"result": run_pruned_checks(state["plan"], source, diff_source)}

    graph = StateGraph(TesterState)
    graph.add_node("plan_checks", plan_checks)
    graph.add_node("execute_checks", execute_checks)
    graph.add_edge(START, "plan_checks")
    graph.add_edge("plan_checks", "execute_checks")
    graph.add_edge("execute_checks", END)
    return graph.compile()


def verify_hypothesis(
    graph: Any,
    hypothesis: FailureMode,
    service: str | None = None,
    window: str | None = None,
    findings: list[dict[str, Any]] | None = None,
) -> TesterResult:
    """Roda o grafo do Testador para uma hipótese e devolve o `TesterResult`."""
    state = graph.invoke(
        {
            "hypothesis": hypothesis,
            "service": service,
            "window": window,
            "findings": findings or [],
        }
    )
    return state["result"]
