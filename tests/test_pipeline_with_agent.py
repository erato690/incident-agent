"""Pipeline com a investigação do agente: trajetória na resposta, Fase 1 intacta."""

from pathlib import Path

from langchain_core.runnables import RunnableLambda

from agent.pipeline import build_pipeline
from agent.react_agent import build_investigator
from agent.schemas import InvestigationResult, ModerationResult, NluAnalysis
from agent.shop import ShopSource
from agent.tools import build_tools
from tests.fakes import call, script
from tests.test_react_agent import JSON_OK
from tests.test_routing import ANALYSIS

ROOT = Path(__file__).parent / "dados"


def _nlu(intent="investigate_error"):
    return RunnableLambda(lambda state_data: NluAnalysis(intent=intent, service="pagamentos-api"))


def _moderate(text):
    return ModerationResult(status="ok")


def _pipe(model_name, intent="investigate_error"):
    tool_set = build_tools(ShopSource.recorded("cenario_teste", root=ROOT))
    return build_pipeline(
        None, _moderate, nlu=_nlu(intent), investigation=build_investigator(model_name, tool_set)
    )


def test_agent_fills_trajectory_and_analysis():
    model_name = script(call("search_logs", {"service": "pagamentos-api"}), JSON_OK)
    response = _pipe(model_name).invoke({"message": "pagamentos-api com 500"})
    assert response.route == "investigation" and response.analysis is not None
    assert [step.tool_name for step in response.trajectory] == ["search_logs"]


def test_agent_error_becomes_error_route_with_trajectory():
    model_name = script(call("search_logs", {"service": "pagamentos-api"}), "não é json")
    response = _pipe(model_name).invoke({"message": "pagamentos-api com 500"})
    assert (
        response.route == "error"
        and "JSON inválido" in response.error
        and len(response.trajectory) >= 1
    )


def test_fixed_response_has_empty_trajectory_and_calls_no_tools():
    model_name = script(JSON_OK)
    response = _pipe(model_name, intent="greeting").invoke({"message": "bom dia"})
    assert response.route == "fixed" and response.trajectory == [] and model_name.calls == []


def test_masked_text_reaches_tools():
    source = ShopSource.recorded("cenario_teste", root=ROOT)
    seen = []

    def spy(base, new):
        seen.append((base, new))
        raise RuntimeError("não importa")

    tool_set = build_tools(source, spy)
    model_name = script(call("compare_versions", {"base_tag": "a", "new_tag": "b"}), JSON_OK)
    pipeline = build_pipeline(
        None, _moderate, nlu=_nlu(), investigation=build_investigator(model_name, tool_set)
    )
    pipeline.invoke({"message": "erro com token=abc123segredo no pagamentos-api"})
    sent_value = " ".join(str(message.content) for message in model_name.calls[0])
    assert "abc123segredo" not in sent_value and "[SEGREDO]" in sent_value


def test_phase1_str_and_analysis_still_accepted():
    for result in ("falhou", ANALYSIS):
        pipeline = build_pipeline(
            None,
            _moderate,
            nlu=_nlu(),
            investigation=RunnableLambda(lambda state_data, response=result: response),
        )
        response = pipeline.invoke({"message": "error"})
        assert response.route == ("error" if isinstance(result, str) else "investigation")
        assert response.trajectory == []


def test_investigation_result_direct():
    pipeline = build_pipeline(
        None,
        _moderate,
        nlu=_nlu(),
        investigation=RunnableLambda(lambda state_data: InvestigationResult(error="x")),
    )
    response = pipeline.invoke({"message": "error"})
    assert response.route == "error" and response.error == "x"
