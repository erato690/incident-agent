"""Pergunta aberta sem serviço ("tem alguma coisa com problema?"): visão geral com as
ferramentas, serviço da sessão, nada de "sistema normal" sem observação e 1 hipótese sem erro."""

import json
from pathlib import Path

from langchain_core.runnables import RunnableLambda

from agent.conversation import build_conversation, open_session
from agent.pipeline import build_pipeline
from agent.react_agent import SYSTEM_AGENT, build_investigator
from agent.schemas import IncidentAnalysis, InvestigationResult, ModerationResult, NluAnalysis
from agent.shop import ShopSource, scenario_service
from agent.tools import build_tools
from tests.fakes import call, script

ROOT = Path(__file__).parent / "dados"
ONE_HYPOTHESIS = {
    "severity": "media",
    "category": "desconhecida",
    "summary": "Sintoma sem serviço definido",
    "hypotheses": [
        {
            "cause": "sintoma desconhecido",
            "confidence": 0.2,
            "insufficient_evidence": True,
            "missing_item": "erros nos serviços",
        }
    ],
    "next_steps": ["corrigir a causa quando identificada"],
}
SYSTEM_NORMAL = {
    "severity": "baixa",
    "category": "nenhuma",
    "summary": "Sistema funcionando normalmente",
    "hypotheses": [
        {
            "cause": "Sistema funcionando normalmente",
            "confidence": 0.9,
            "evidence": "Nenhuma evidência de erro nos logs",
        },
        {
            "cause": "falha intermitente",
            "confidence": 0.1,
            "insufficient_evidence": True,
            "missing_item": "horário do sintoma",
        },
    ],
    "next_steps": ["manter o monitoramento"],
}


def _tools():
    return build_tools(ShopSource.recorded("cenario_teste", root=ROOT))


def _nlu(service=None, datum=None):
    return NluAnalysis(intent="investigate_error", service=service, missing_data=datum)


# --- Visão geral: logs e métricas sem serviço ------------------------------------------------


def test_logs_without_service_bring_all_services():
    source = ShopSource.recorded("cenario_teste", root=ROOT)
    services = {entry["servico"] for entry in source.logs(None)["logs"]}
    assert len(services) >= 2
    assert source.logs(None)["total"] >= source.logs("pagamentos-api")["total"]
    assert source.metrics(None)


def test_logs_and_metrics_tools_accept_overview():
    tools = {f.name: f for f in _tools()}
    for name in ("search_logs", "search_metrics"):
        assert "service" not in tools[name].tool_call_schema.model_json_schema().get("required", [])
    assert "pagamentos-api" in tools["search_logs"].invoke({})


def test_scenario_service_comes_from_recorded_file():
    assert scenario_service("pool_esgotado") == "pedidos-api"
    assert scenario_service("rate_limit") == "pagamentos-api"
    assert scenario_service("nao_existe") is None


# --- Schema: 1 hipótese não vira erro --------------------------------------------------------


def test_one_valid_hypothesis_but_model_still_sees_2_or_3():
    analysis = IncidentAnalysis.model_validate(ONE_HYPOTHESIS)
    assert len(analysis.hypotheses) == 1
    schema = IncidentAnalysis.model_json_schema()
    assert schema["properties"]["hypotheses"]["minItems"] == 2


def test_investigator_with_one_hypothesis_does_not_become_error():
    model_name = script(call("search_logs", {}), json.dumps(ONE_HYPOTHESIS))
    result = build_investigator(model_name, _tools()).invoke(
        {"message": "o que está errado no sistema?", "history": []}
    )
    assert result.error is None and len(result.analysis.hypotheses) == 1


def test_json_correction_brings_validation_error():
    model_name = script(call("search_logs", {}), '{"severity": "alta"}', json.dumps(ONE_HYPOTHESIS))
    build_investigator(model_name, _tools()).invoke({"message": "x", "history": []})
    request = str(model_name.calls[-1][-1].content)
    assert "ONLY the IncidentAnalysis JSON object" in request and "hypotheses" in request


# --- Investigador: sem ferramenta não conclui ------------------------------------------------


def test_response_without_tool_gets_request_to_investigate():
    model_name = script(
        json.dumps(SYSTEM_NORMAL),  # 1ª: conclui sem chamar nada
        call("search_logs", {}),  # depois do pedido: visão geral
        json.dumps(ONE_HYPOTHESIS),
    )
    result = build_investigator(model_name, _tools()).invoke(
        {"message": "tem alguma coisa com problema?", "history": []}
    )
    assert [step.tool_name for step in result.trajectory] == ["search_logs"]
    requests = [str(m.content) for batch in model_name.calls for m in batch]
    assert any("without calling any tool" in text for text in requests)


def test_without_any_tool_does_not_claim_absence_of_error():
    model_name = script(json.dumps(SYSTEM_NORMAL))  # nunca chama ferramenta
    result = build_investigator(model_name, _tools()).invoke(
        {"message": "tem alguma coisa com problema?", "history": []}
    )
    analysis = result.analysis
    assert result.trajectory == []
    assert all(h.insufficient_evidence for h in analysis.hypotheses)
    assert all(h.confidence <= 0.3 for h in analysis.hypotheses)
    assert all(not h.evidence for h in analysis.hypotheses)
    assert analysis.insufficient_evidence


def test_message_without_service_gets_session_service():
    model_name = script(call("search_logs", {}), json.dumps(ONE_HYPOTHESIS))
    build_investigator(model_name, _tools()).invoke(
        {
            "message": "tem alguma coisa com problema?",
            "history": [],
            "nlu": _nlu("pagamentos-api"),
        }
    )
    question = str(model_name.calls[0][-1].content)
    assert question.startswith("tem alguma coisa com problema?")
    assert "pagamentos-api" in question


def test_prompt_has_overview_rule():
    text = " ".join(SYSTEM_AGENT.split())
    assert "names no service" in text
    assert "without service" in text
    assert "never conclude that nothing is wrong" in text.lower()


# --- Pipeline e conversa: o serviço da sessão --------------------------------------------------


def _moderate(text):
    return ModerationResult(status="ok")


def test_pipeline_inherits_session_service_and_does_not_ask_service():
    seen = []

    def investigate(state_data):
        seen.append(state_data["nlu"])
        return InvestigationResult(
            analysis=IncidentAnalysis.model_validate(ONE_HYPOTHESIS), trajectory=[]
        )

    pipe = build_pipeline(
        None,
        _moderate,
        nlu=RunnableLambda(lambda e: _nlu(None, "qual serviço está com erro e desde quando")),
        investigation=RunnableLambda(investigate),
    )
    response = pipe.invoke(
        {"message": "tem alguma coisa com problema?", "history": [], "session_service": "x-api"}
    )
    assert response.route == "investigation"
    assert seen[0].service == "x-api" and seen[0].missing_data is None


def test_without_known_service_investigates_instead_of_asking_service():
    """Achar o serviço com problema é trabalho do agente: a visão geral vem antes da pergunta."""
    seen = []

    def investigate(state_data):
        seen.append(state_data["nlu"])
        return InvestigationResult(
            analysis=IncidentAnalysis.model_validate(ONE_HYPOTHESIS), trajectory=[]
        )

    pipe = build_pipeline(
        None,
        _moderate,
        nlu=RunnableLambda(lambda e: _nlu(None, "qual serviço está com erro")),
        investigation=RunnableLambda(investigate),
    )
    response = pipe.invoke({"message": "tem alguma coisa com problema?", "history": []})
    assert response.route == "investigation"
    assert seen[0].service is None and seen[0].missing_data is None


def test_conversation_passes_session_service():
    inputs = []

    def pipeline(input_data):
        inputs.append(input_data)
        from agent.schemas import FixedResponse, TurnResponse

        return TurnResponse(
            route="fixed",
            moderation=ModerationResult(status="ok"),
            fixed=FixedResponse(text="ok", layer=2, category="greeting"),
        )

    conversation = build_conversation(RunnableLambda(pipeline), script("summary"))
    session = open_session("pool_esgotado", service="pedidos-api")
    conversation.turn(session, "tem alguma coisa com problema?")
    assert inputs[0]["session_service"] == "pedidos-api"


def _integrated_agent(tmp_path, model_name):
    from langchain_core.embeddings import DeterministicFakeEmbedding

    from agent.integrated_agent import IntegratedAgent
    from agent.memory import LongTermMemory

    embeddings = DeterministicFakeEmbedding(size=8)
    return IntegratedAgent(
        model_name,
        embeddings=embeddings,
        index=object(),
        memory=LongTermMemory(embeddings, tmp_path / "m.json"),
        auditor=False,
        evaluate_relevance=False,
    )


def test_integrated_agent_session_does_not_receive_scenario_service(tmp_path):
    """Em incidente real ninguém entrega o serviço ao agente: a sessão nasce sem ele."""
    agent = _integrated_agent(tmp_path, script("ok"))
    assert agent.open_session("rate_limit").service is None
    assert agent.open_session("pool_esgotado").service is None


def test_service_discovered_by_investigation_stays_in_session():
    from agent.conversation import _updated_session
    from agent.schemas import TurnResponse

    analysis = IncidentAnalysis.model_validate({**ONE_HYPOTHESIS, "service": "pedidos-api"})
    response = TurnResponse(
        route="investigation",
        moderation=ModerationResult(status="ok"),
        nlu=_nlu(None),
        analysis=analysis,
    )
    session = _updated_session(open_session("pool_esgotado"), response)
    assert session.service == "pedidos-api"


def test_prompt_says_discover_service_and_only_ask_without_findings():
    text = " ".join(SYSTEM_AGENT.split())
    assert "session service" not in text
    assert "identify the affected service" in text
    assert "only when the overview shows no errors" in text.lower()
