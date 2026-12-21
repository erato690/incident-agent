"""Mesmo Testador em dois frameworks: LangGraph e Google ADK dão o mesmo veredito (modelo falso)."""

import asyncio
import inspect

import pytest

from agent.multiagent import contracts
from agent.multiagent.adapters.a2a.client import A2ATesterClient
from agent.multiagent.adapters.a2a.server import build_app
from agent.multiagent.adapters.adk.tester import AdkTester
from agent.multiagent.adapters.langgraph.tester import LangGraphTester
from agent.multiagent.domain.tester_prompt import system_text
from agent.settings import get_settings
from agent.shop import ShopSource, scenario_service
from tests.tester_fakes import (
    EVIDENCE,
    SCENARIO_HYPOTHESIS,
    ForbiddenAdkModel,
    ForbiddenPlanner,
    adk_model,
    planner,
)

FAILURE_MODES = contracts.FAILURE_MODES


def _request(scenario: str, hypothesis: str) -> contracts.TesterRequest:
    return contracts.TesterRequest(
        hypothesis=hypothesis,
        service=scenario_service(scenario),
        findings=EVIDENCE,
        scenario=scenario,
    )


def _both(scenario: str) -> tuple[contracts.Tester, contracts.Tester]:
    service = scenario_service(scenario) or ""
    source = ShopSource.recorded(scenario)
    return LangGraphTester(planner(service), source), AdkTester(adk_model(service), source)


def _verify(tester: contracts.Tester, request: contracts.TesterRequest) -> contracts.TesterResult:
    return asyncio.run(tester.verify(request))


@pytest.mark.parametrize("scenario", sorted(SCENARIO_HYPOTHESIS))
def test_both_implementations_give_the_same_result_for_every_hypothesis(scenario: str) -> None:
    langgraph, adk = _both(scenario)
    for hypothesis in FAILURE_MODES:
        request = _request(scenario, hypothesis)
        assert _verify(langgraph, request) == _verify(adk, request), (scenario, hypothesis)


def test_verdicts_are_not_all_the_same() -> None:
    """Sanidade: o veredito varia com os dados (senão a igualdade não provaria nada)."""
    langgraph, _ = _both("banco_lento_com_deploy")
    verdicts = {
        _verify(langgraph, _request("banco_lento_com_deploy", h)).verdict for h in FAILURE_MODES
    }
    assert {"approved", "rejected"} <= verdicts


@pytest.mark.parametrize(
    ("scenario", "hypothesis", "verdict"),
    [
        ("banco_lento_com_deploy", "banco_lento", "approved"),
        ("banco_lento_com_deploy", "deploy_com_bug", "rejected"),
    ],
)
def test_pinned_verdicts_on_both_implementations(
    scenario: str, hypothesis: str, verdict: str
) -> None:
    for tester in _both(scenario):
        assert _verify(tester, _request(scenario, hypothesis)).verdict == verdict


def test_adk_receives_the_findings_and_the_data_catalog() -> None:
    model = adk_model("pedidos-api")
    tester = AdkTester(model, ShopSource.recorded("banco_lento_com_deploy"))
    _verify(tester, _request("banco_lento_com_deploy", "banco_lento"))
    (text,) = model.asked
    assert "Hypothesis: banco_lento" in text
    assert "Metrics available for pedidos-api" in text
    assert "erros no serviço" in text


def test_adk_instruction_reaches_the_model() -> None:
    model = adk_model("pedidos-api")
    tester = AdkTester(model, ShopSource.recorded("banco_lento_com_deploy"))
    _verify(tester, _request("banco_lento_com_deploy", "banco_lento"))
    (instruction,) = model.instructions
    # O ADK acrescenta uma linha com o nome do agente depois da instrução.
    assert system_text(False) in instruction
    assert system_text(False).endswith("Always answer in Brazilian Portuguese.")


def test_adk_passes_the_configured_temperature_to_the_model() -> None:
    model = adk_model("pedidos-api")
    tester = AdkTester(model, ShopSource.recorded("banco_lento_com_deploy"))
    _verify(tester, _request("banco_lento_com_deploy", "banco_lento"))
    assert model.temperatures == [get_settings().llm.temperature]


def test_adk_deletes_the_session_after_each_request() -> None:
    tester = AdkTester(adk_model("pedidos-api"), ShopSource.recorded("banco_lento_com_deploy"))
    request = _request("banco_lento_com_deploy", "banco_lento")
    _verify(tester, request)
    listed = asyncio.run(
        tester._sessions.list_sessions(app_name="incident-tester", user_id="supervisor")
    )
    assert listed.sessions == []


def test_adk_deletes_the_session_when_the_model_fails() -> None:
    model = adk_model("pedidos-api")
    model.plans.clear()  # o modelo falso levanta StopIteration
    tester = AdkTester(model, ShopSource.recorded("banco_lento_com_deploy"))
    with pytest.raises(Exception):  # noqa: B017 - o ADK embrulha o erro do gerador
        _verify(tester, _request("banco_lento_com_deploy", "banco_lento"))
    listed = asyncio.run(
        tester._sessions.list_sessions(app_name="incident-tester", user_id="supervisor")
    )
    assert listed.sessions == []


@pytest.mark.parametrize("findings", [[], [{"worker": "data", "confidence": 0.5}]])
def test_both_implementations_skip_the_llm_without_evidence(findings: list) -> None:
    source = ShopSource.recorded("banco_lento_com_deploy")
    request = _request("banco_lento_com_deploy", "banco_lento").model_copy(
        update={"findings": findings}
    )
    langgraph = LangGraphTester(ForbiddenPlanner(), source)
    adk = AdkTester(ForbiddenAdkModel(), source)
    results = [_verify(langgraph, request), _verify(adk, request)]
    assert results[0] == results[1]
    assert results[0].verdict == "unverifiable"
    assert results[0].hypothesis == "banco_lento"
    assert results[0].gap and "fato" in results[0].gap


def test_adk_without_source_is_rejected() -> None:
    with pytest.raises(ValueError, match="fonte de dados"):
        AdkTester(adk_model("pedidos-api"))


def test_the_three_implementations_share_the_tester_interface() -> None:
    langgraph, adk = _both("banco_lento_com_deploy")
    client = A2ATesterClient(app=build_app("langgraph", llm=planner("x")))
    for tester in (langgraph, adk, client):
        assert inspect.iscoroutinefunction(tester.verify)


@pytest.mark.parametrize("implementation", ["langgraph", "adk"])
def test_a2a_server_gives_the_same_result_with_either_implementation(implementation: str) -> None:
    scenario = "banco_lento_com_deploy"
    llm = planner("pedidos-api") if implementation == "langgraph" else adk_model("pedidos-api")
    app = build_app(implementation, llm=llm, source_factory=ShopSource.recorded)
    request = _request(scenario, "banco_lento")
    direct = _verify(_both(scenario)[0], request)
    assert asyncio.run(A2ATesterClient(app=app).verify(request)) == direct


def test_unknown_implementation_fails_when_the_app_is_built() -> None:
    with pytest.raises(ValueError, match="crewai"):
        build_app("crewai", llm=None)  # type: ignore[arg-type]


def test_default_adk_model_uses_the_configured_provider() -> None:
    from agent.multiagent.adapters.adk.tester import default_adk_model

    llm = get_settings().llm
    assert default_adk_model().model == f"{llm.provider}/{llm.models[llm.provider]}"
