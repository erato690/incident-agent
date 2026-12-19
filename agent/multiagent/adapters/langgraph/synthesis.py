"""Nós `synthesize` e `review` do subgrafo de investigação.

`synthesize` é um LLM sem ferramentas com saída estruturada `IncidentAnalysis`; o código
decide `cause_status` (domain/review.py) e `suggested_actions` (agent/actions.py). `review`
roda o Auditor da Etapa 1 como está e, reprovada a análise, devolve ao `synthesize` uma vez.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Literal

from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool

from agent.auditor import build_auditor
from agent.multiagent.domain.review import CauseStatus, derive_cause_status
from agent.multiagent.domain.stopping import MAX_SYNTHESES, can_redo_synthesis
from agent.schemas import IncidentAnalysis, TrajectoryStep, TurnContext
from agent.tools import CONTEXT_KEY

Node = Callable[[dict[str, Any]], dict[str, Any]]

SYSTEM_SYNTHESIS = """Persona:
You are the incident synthesizer of a multi-agent investigation team.

Task:
Write the final incident analysis from the specialists' findings, the weighted consensus, the
tester verdict and the cause status given by the system. Use only facts present in the findings;
never invent versions, times, counts or tables.

Rules:
- The cause status is decided by the system, never by you:
  - asserted: the tester approved the cause; state it as the main hypothesis.
  - probable: the tester could not verify it but the engineer confirmed it; list what was
    verified and what was not.
  - inconclusive: no cause may be stated; every hypothesis is marked as insufficient evidence
    with the missing item, and the gaps explain what is missing.
- Order the hypotheses from the most to the least likely. Cite literal evidence for each one.
- When the reviewer's reasons are given, fix exactly those problems.

Format:
Return the structured analysis: severity, category, service, summary, hypotheses, next steps,
verified, unverified and gaps.

Always answer in Brazilian Portuguese."""

HUMAN_SYNTHESIS = """Message: {message}
Service: {service}
Cause status (decided by the system): {status}
Engineer hint: {hint}
Findings: {findings}
Consensus: {consensus}
Tester verdict: {tester}
Reviewer reasons to fix: {reasons}"""

DEFAULT_MISSING = "dado que confirmaria a causa"
DEFAULT_GAP = "causa não confirmada pelo Testador"
_EXCLUDED = {"insufficient_evidence"}


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _without_none(data: dict[str, Any] | None) -> dict[str, Any] | None:
    return None if data is None else {k: v for k, v in data.items() if v is not None}


def _status(state: dict[str, Any]) -> CauseStatus:
    verdict = (state.get("tester_verdict") or {}).get("verdict", "rejected")
    return derive_cause_status(verdict, state.get("human_option"))


def _reasons(state: dict[str, Any]) -> list[str]:
    review = state.get("audit_review") or {}
    return [] if review.get("approved", True) else list(review.get("reasons", []))


def _message(state: dict[str, Any]) -> str:
    return state.get("masked_message") or state.get("original_message") or ""


def _prompt_input(state: dict[str, Any], status: CauseStatus) -> dict[str, str]:
    return {
        "message": _message(state),
        "service": state.get("service") or "unknown",
        "status": status,
        "hint": state.get("human_hint") or "none",
        "findings": _dump(state.get("findings", [])),
        "consensus": _dump(state.get("consensus")),
        "tester": _dump(_without_none(state.get("tester_verdict"))),
        "reasons": "; ".join(_reasons(state)) or "none",
    }


def _checks(state: dict[str, Any], status: str) -> list[str]:
    checks = (state.get("tester_verdict") or {}).get("checks", [])
    return [c["description_text"] for c in checks if c.get("status") == status]


def _as_inconclusive(data: dict[str, Any], state: dict[str, Any]) -> None:
    for hypothesis in data["hypotheses"]:
        hypothesis["insufficient_evidence"] = True
        hypothesis["missing_item"] = hypothesis.get("missing_item") or DEFAULT_MISSING
    gap = (state.get("tester_verdict") or {}).get("gap")
    data["gaps"] = data["gaps"] or [gap or DEFAULT_GAP]


def _as_probable(data: dict[str, Any], state: dict[str, Any]) -> None:
    data["verified"] = data["verified"] or _checks(state, "passed") or ["confirmação humana"]
    data["unverified"] = data["unverified"] or _checks(state, "untestable") or [DEFAULT_GAP]


def _draft(output: IncidentAnalysis | dict[str, Any]) -> IncidentAnalysis:
    """Rascunho do modelo validado sem as regras de status: o status é do código, não do LLM."""
    if isinstance(output, IncidentAnalysis):
        return output
    return IncidentAnalysis.model_validate({**output, "cause_status": "asserted"})


def _enforce(
    output: IncidentAnalysis | dict[str, Any], status: CauseStatus, state: dict[str, Any]
) -> dict:
    """Aplica o status decidido pelo código e o que o schema exige dele."""
    data = _draft(output).model_dump(exclude=_EXCLUDED)
    data.update(cause_status=status, reviewed=True, suggested_actions=[])
    if status == "inconclusive":
        _as_inconclusive(data, state)
    elif status == "probable":
        _as_probable(data, state)
    return IncidentAnalysis.model_validate(data).model_dump(exclude=_EXCLUDED)


def _suggest_actions(tool: BaseTool, analysis: dict[str, Any]) -> list[dict[str, Any]]:
    """Ações da ferramenta `suggest_action` (runbook + LLM), lidas do contexto do turno."""
    context = TurnContext()
    diagnosis = f"{analysis['hypotheses'][0]['cause']}. {analysis['summary']}"
    payload = {"diagnosis": diagnosis, "service": analysis.get("service") or ""}
    tool.invoke(payload, config={"configurable": {CONTEXT_KEY: context}})
    return [action.model_dump() for action in context.suggested_actions]


def build_synthesize_node(llm: Any, action_tool: BaseTool | None = None) -> Node:
    """Nó `synthesize`: `analysis` e `synthesis_attempts` (+1) a partir do estado."""
    prompt = ChatPromptTemplate.from_messages(
        [("system", SYSTEM_SYNTHESIS), ("human", HUMAN_SYNTHESIS)]
    )
    # Schema em JSON (sem validar no parse): o validador de status do IncidentAnalysis recusaria
    # o rascunho antes de o código aplicar o status decidido.
    draft_schema = IncidentAnalysis.model_json_schema()
    chain = prompt | llm.with_structured_output(draft_schema, method="function_calling")

    def synthesize(state: dict[str, Any]) -> dict[str, Any]:
        status = _status(state)
        analysis = _enforce(chain.invoke(_prompt_input(state, status)), status, state)
        if action_tool is not None and status != "inconclusive":
            analysis["suggested_actions"] = _suggest_actions(action_tool, analysis)
        return {
            "analysis": analysis,
            "synthesis_attempts": state.get("synthesis_attempts", 0) + 1,
        }

    return synthesize


def _max_syntheses(state: dict[str, Any]) -> int:
    """Teto de sínteses da investigação, gravado no estado pelo `enrich`."""
    return state.get("max_syntheses", MAX_SYNTHESES)


def build_review_node(llm: Any = None, auditor: Runnable | None = None) -> Node:
    """Nó `review`: Auditor como está; grava `audit_review`, `unreviewed` e `analysis.reviewed`."""
    audit_chain = auditor or build_auditor(llm)

    def review(state: dict[str, Any]) -> dict[str, Any]:
        analysis = IncidentAnalysis.model_validate(state["analysis"])
        trajectory = [TrajectoryStep.model_validate(s) for s in state.get("trajectory", [])]
        audit = audit_chain.invoke(
            {"analysis": analysis, "trajectory": trajectory, "message": _message(state)}
        )
        attempts = state.get("synthesis_attempts", 0)
        final_rejection = not audit.approved and not can_redo_synthesis(
            attempts, max_syntheses=_max_syntheses(state)
        )
        result: dict[str, Any] = {"audit_review": audit.model_dump(), "unreviewed": final_rejection}
        if final_rejection:
            result["analysis"] = {**state["analysis"], "reviewed": False}
        return result

    return review


def route_after_review(state: dict[str, Any]) -> Literal["synthesize", "end"]:
    """Aresta depois do `review`: reprovada volta ao `synthesize` enquanto houver tentativa."""
    approved = (state.get("audit_review") or {}).get("approved", False)
    if approved or not can_redo_synthesis(
        state.get("synthesis_attempts", 0), max_syntheses=_max_syntheses(state)
    ):
        return "end"
    return "synthesize"
