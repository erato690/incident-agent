"""Nós `synthesize` e `review` do subgrafo de investigação, com modelos falsos."""

import pytest
from langchain_core.runnables import RunnableLambda

from agent.actions import build_action_tool
from agent.multiagent.adapters.langgraph.consensus import evaluate
from agent.multiagent.adapters.langgraph.synthesis import (
    SYSTEM_SYNTHESIS,
    build_review_node,
    build_synthesize_node,
    route_after_review,
)
from agent.schemas import (
    ActionList,
    Audit,
    Hypothesis,
    IncidentAnalysis,
    SuggestedAction,
)

CLOSING = "Always answer in Brazilian Portuguese."


def _analysis(**overrides) -> IncidentAnalysis:
    data = {
        "severity": "alta",
        "category": "pool_esgotado",
        "service": "pagamentos-api",
        "summary": "Pool de conexões esgotado após o deploy v3.2.1",
        "hypotheses": [
            Hypothesis(cause="pool esgotado", confidence=0.8, evidence="pool_max 10"),
        ],
        "next_steps": ["restaurar pool_max 20"],
    }
    return IncidentAnalysis(**{**data, **overrides})


class FakeSynthLlm:
    """Devolve as análises em ordem e guarda os prompts recebidos."""

    def __init__(self, *analyses: IncidentAnalysis | dict):
        self.analyses = list(analyses)
        self.prompts: list[str] = []

    def with_structured_output(self, schema, **kwargs):
        assert schema["title"] == "IncidentAnalysis"  # schema em JSON, como no modelo real

        def answer(value):
            self.prompts.append(" ".join(m.content for m in value.to_messages()))
            index = min(len(self.prompts) - 1, len(self.analyses) - 1)
            item = self.analyses[index]
            return item if isinstance(item, dict) else item.model_dump()

        return RunnableLambda(answer)


class FakeActionLlm:
    def with_structured_output(self, schema, **kwargs):
        assert schema is ActionList
        action = SuggestedAction(
            action="Restaurar pool_max para 20", reason="diff mostra 20 para 10", risk="low"
        )
        return RunnableLambda(lambda _: ActionList(actions=[action]))


@pytest.fixture
def action_tool(tmp_path):
    from pathlib import Path

    from langchain_core.embeddings import DeterministicFakeEmbedding

    from agent.retrieval import build_index, load_index

    embeddings = DeterministicFakeEmbedding(size=64)
    docs = Path(__file__).resolve().parent.parent / "dados" / "documentos"
    build_index(embeddings, tmp_path / "index", docs)
    return build_action_tool(FakeActionLlm(), load_index(tmp_path / "index", embeddings))


FINDINGS = [
    {
        "worker": "code",
        "status": "ok",
        "hypothesis": "pool_conexoes",
        "summary": "deploy v3.2.1",
        "confidence": 0.9,
        "facts": [],
    }
]


def _state(verdict="approved", **extra):
    base = {
        "masked_message": "pagamentos-api com erros 500",
        "service": "pagamentos-api",
        "findings": FINDINGS,
        "consensus": evaluate({"findings": FINDINGS})["consensus"],
        "tester_verdict": {"hypothesis": "pool_conexoes", "verdict": verdict, "checks": []},
        "synthesis_attempts": 0,
    }
    return {**base, **extra}


def _audit(approved, reasons=()):
    return Audit(approved=approved, reasons=list(reasons))


def _auditor(*audits):
    queue = list(audits)
    calls = []

    def run(input_data):
        calls.append(input_data)
        return queue.pop(0)

    node = RunnableLambda(run)
    node.calls = calls
    return node


def test_prompt_is_english_and_ends_with_language_rule():
    assert SYSTEM_SYNTHESIS.rstrip().endswith(CLOSING)


def test_approved_verdict_asserts_cause_and_adds_actions(action_tool):
    node = build_synthesize_node(FakeSynthLlm(_analysis()), action_tool)
    result = node(_state())
    analysis = IncidentAnalysis.model_validate(result["analysis"])
    assert analysis.cause_status == "asserted"
    assert analysis.reviewed is True
    assert [a.action for a in analysis.suggested_actions] == ["Restaurar pool_max para 20"]
    assert result["synthesis_attempts"] == 1


def test_status_comes_from_code_not_from_model():
    llm = FakeSynthLlm(_analysis(cause_status="asserted"))
    node = build_synthesize_node(llm)
    result = node(_state("unverifiable", human_option="confirm"))
    analysis = IncidentAnalysis.model_validate(result["analysis"])
    assert analysis.cause_status == "probable"
    assert analysis.verified and analysis.unverified
    assert "probable" in llm.prompts[0]


def test_inconclusive_respected_no_cause_no_actions(action_tool):
    node = build_synthesize_node(FakeSynthLlm(_analysis()), action_tool)
    result = node(_state("rejected", human_option="close"))
    analysis = IncidentAnalysis.model_validate(result["analysis"])
    assert analysis.cause_status == "inconclusive"
    assert analysis.gaps
    assert all(h.insufficient_evidence for h in analysis.hypotheses)
    assert analysis.suggested_actions == []


def test_redo_prompt_carries_reviewer_reasons():
    llm = FakeSynthLlm(_analysis())
    node = build_synthesize_node(llm)
    review = {"approved": False, "reasons": ["versão v9.9.9 não consta nas observações"]}
    result = node(_state(synthesis_attempts=1, audit_review=review))
    assert "v9.9.9" in llm.prompts[0]
    assert result["synthesis_attempts"] == 2


def test_review_approved_keeps_analysis_reviewed():
    analysis = _analysis().model_dump()
    node = build_review_node(auditor=_auditor(_audit(True)))
    result = node(_state(analysis=analysis, synthesis_attempts=1, trajectory=[]))
    assert result["audit_review"]["approved"] is True
    assert "unreviewed" not in result
    assert "analysis" not in result  # reviewed segue True (valor da síntese)
    assert route_after_review({**_state(synthesis_attempts=1), **result}) == "end"


def test_review_rejected_once_goes_back_to_synthesize_with_reason():
    node = build_review_node(auditor=_auditor(_audit(False, ["fato sem fonte"])))
    state = _state(analysis=_analysis().model_dump(), synthesis_attempts=1, trajectory=[])
    result = node(state)
    assert result["audit_review"]["reasons"] == ["fato sem fonte"]
    assert "unreviewed" not in result
    assert route_after_review({**state, **result}) == "synthesize"


def test_review_rejected_twice_marks_analysis_as_not_reviewed():
    node = build_review_node(auditor=_auditor(_audit(False, ["ainda errado"])))
    state = _state(analysis=_analysis().model_dump(), synthesis_attempts=2, trajectory=[])
    result = node(state)
    assert "unreviewed" not in result
    assert result["analysis"]["reviewed"] is False
    assert route_after_review({**state, **result}) == "end"


def test_review_feeds_auditor_with_trajectory_steps_and_message():
    auditor = _auditor(_audit(True))
    step = {"tool_name": "search_logs", "duration_ms": 1, "size": 3, "observation": "abc"}
    state = _state(analysis=_analysis().model_dump(), trajectory=[step], synthesis_attempts=1)
    build_review_node(auditor=auditor)(state)
    sent = auditor.calls[0]
    assert sent["trajectory"][0].tool_name == "search_logs"
    assert sent["message"] == "pagamentos-api com erros 500"
    assert sent["analysis"].category == "pool_esgotado"


def test_full_loop_one_redo_then_approved():
    llm = FakeSynthLlm(_analysis(), _analysis(summary="Resumo corrigido"))
    synthesize = build_synthesize_node(llm)
    review = build_review_node(auditor=_auditor(_audit(False, ["x"]), _audit(True)))
    state = _state(trajectory=[])
    while True:
        state = {**state, **synthesize(state)}
        state = {**state, **review(state)}
        if route_after_review(state) == "end":
            break
    assert state["synthesis_attempts"] == 2
    assert state["analysis"]["summary"] == "Resumo corrigido"
    assert state["analysis"]["reviewed"] is True


def test_draft_with_status_rules_broken_by_the_model_does_not_crash():
    """O modelo real pode marcar inconclusive sem insufficient_evidence: o código corrige."""
    draft = _analysis().model_dump()
    draft["cause_status"] = "inconclusive"
    node = build_synthesize_node(FakeSynthLlm(draft))
    state = {"tester_verdict": {"verdict": "unverifiable", "gap": "sem dado"}, "findings": []}
    result = node(state)["analysis"]
    assert result["cause_status"] == "inconclusive"
    assert all(h["insufficient_evidence"] for h in result["hypotheses"])
