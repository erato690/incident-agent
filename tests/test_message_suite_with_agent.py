"""Bateria da Fase 2: cenário por mensagem/conversa, coluna de ferramentas, sem modelo real."""

import json
from pathlib import Path

from langchain_core.runnables import RunnableLambda

from agent.message_suite import (
    detail_html,
    message_suite_rows,
    run_conversation,
    run_message_suite,
    tool_names,
)
from agent.pipeline import build_pipeline
from agent.react_agent import build_investigator
from agent.schemas import ModerationResult, NluAnalysis, TrajectoryStep, TurnResponse
from agent.shop import ShopSource
from agent.tools import build_tools
from tests.fakes import call, script
from tests.test_react_agent import JSON_OK

DATA = Path(__file__).parent.parent / "dados_dummy"
ROOT = Path(__file__).parent / "dados"
MESSAGES = json.loads((DATA / "fase2_mensagens.json").read_text(encoding="utf-8"))
CONVERSATIONS = json.loads((DATA / "fase2_conversas.json").read_text(encoding="utf-8"))
NLU_BY_ROUTE = {"investigation": "investigate_error"}


def _nlu_by_expected(expected_items: dict):
    """NLU falso: devolve a intenção esperada da mensagem (a NLU real é testada na Fase 1)."""
    return RunnableLambda(
        lambda state_data: NluAnalysis(intent=expected_items[state_data["message"]])
    )


def _moderate(text):
    return ModerationResult(status="ok")


def _factory(models: dict, requested_scenarios: list, expected_items: dict):
    def factory(scenario: str):
        requested_scenarios.append(scenario)
        source = ShopSource.recorded("cenario_teste", root=ROOT)
        model_name = script(call("search_logs", {"service": "pagamentos-api"}), JSON_OK)
        models[scenario] = model_name
        investigation = build_investigator(model_name, build_tools(source))
        return build_pipeline(
            None, _moderate, nlu=_nlu_by_expected(expected_items), investigation=investigation
        )

    return factory


def test_phase2_data_well_formed():
    assert len(MESSAGES) >= 12
    assert (
        len({message["cenario"] for message in MESSAGES if message["grupo"] == "investigacao"}) == 8
    )
    for message in MESSAGES:
        assert {
            "cenario",
            "causa_esperada",
            "ferramentas_esperadas",
            "rota_esperada",
        } <= message.keys()
        assert message["cenario"] not in message["mensagem"]
    assert [conversation["id"] for conversation in CONVERSATIONS] == [
        "deploy_investigado",
        "deploy_distrator",
    ]
    assert all(4 <= len(conversation["turnos"]) <= 5 for conversation in CONVERSATIONS)


def test_message_suite_with_factory_routes_match_and_scenario_never_reaches_model():
    expected_items = {message["mensagem"]: message["intencao_esperada"] for message in MESSAGES}
    requests, models = [], {}
    responses_list = run_message_suite(_factory(models, requests, expected_items), MESSAGES)
    assert [response.route for response in responses_list] == [
        message["rota_esperada"] for message in MESSAGES
    ]
    assert requests == list(
        dict.fromkeys(message["cenario"] for message in MESSAGES)
    )  # uma vez por cenário
    sent_value = " ".join(
        str(msg.content)
        for model_name in models.values()
        for call in model_name.calls
        for msg in call
    )
    assert all(message["causa_esperada"] not in sent_value for message in MESSAGES)
    assert all(message["cenario"] not in sent_value for message in MESSAGES)


def test_message_suite_with_fixed_pipeline_still_works():
    pipeline = build_pipeline(
        None,
        _moderate,
        nlu=RunnableLambda(lambda state_data: NluAnalysis(intent="greeting")),
        investigation=RunnableLambda(lambda state_data: "nunca chamada"),
    )
    responses_list = run_message_suite(
        pipeline, [{"id": "a", "mensagem": "oi", "rota_esperada": "fixed"}]
    )
    assert responses_list[0].route == "fixed"


def test_tools_column_in_table_and_detail():
    steps = [
        TrajectoryStep(
            tool_name=name,
            arguments={"service": "x"},
            duration_ms=12,
            size=5,
            fallback=(name == "compare_versions"),
        )
        for name in ["search_logs", "search_logs", "compare_versions", "search_logs"]
    ]
    response = TurnResponse(
        route="error",
        error="x",
        moderation=ModerationResult(status="ok"),
        trajectory=steps,
    )
    message = {
        "id": "a",
        "grupo": "investigacao",
        "mensagem": "m",
        "rota_esperada": "error",
        "causa_esperada": "CAUSA-GABARITO",
    }
    assert tool_names(response) == ["search_logs", "compare_versions", "search_logs"]
    line = message_suite_rows([message], [response])[0]
    assert line["ferramentas"] == "search_logs → compare_versions → search_logs"
    html = detail_html(message, response)
    assert "12 ms" in html and "reserva" in html and "compare_versions" in html
    assert "CAUSA-GABARITO" in html and "informativo" in html.lower()


def test_without_trajectory_column_disappears_as_in_phase1():
    response = TurnResponse(route="fixed", moderation=ModerationResult(status="ok"))
    assert (
        "ferramentas"
        not in message_suite_rows(
            [{"id": "a", "mensagem": "m", "rota_esperada": "fixed"}], [response]
        )[0]
    )


def test_conversation_with_factory_uses_conversation_scenario():
    conversation = {**CONVERSATIONS[0], "turnos": CONVERSATIONS[0]["turnos"][:2]}
    expected_items = {
        turn["mensagem"]: turn["intencao_esperada"] for turn in conversation["turnos"]
    }
    requests, models = [], {}
    responses_list = run_conversation(_factory(models, requests, expected_items), conversation)
    assert requests == [conversation["cenario"]] and len(responses_list) == 2
    sent_value = " ".join(
        str(msg.content) for call in models[conversation["cenario"]].calls for msg in call
    )
    assert conversation["cenario"] not in sent_value
