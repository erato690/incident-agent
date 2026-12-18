"""Agente ReAct com modelo falso: ciclo de ferramentas, JSON validado, erros legíveis."""

import json
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage

from agent.react_agent import SYSTEM_AGENT, build_investigator
from agent.schemas import InvestigationResult
from agent.shop import ShopSource
from agent.tools import PREFIX, build_tools
from tests.fakes import call, script

ROOT = Path(__file__).parent / "dados"
JSON_OK = json.dumps(
    {
        "severity": "alta",
        "category": "null_pointer",
        "service": "pagamentos-api",
        "summary": "NPE do cupom logo após o deploy v2.14.0",
        "hypotheses": [
            {
                "cause": "deploy v2.14.0 quebrou o cupom",
                "confidence": 0.85,
                "evidence": "search_logs: NullPointerException em CupomService.aplicar (x3)",
            },
            {
                "cause": "dependência de pagamentos fora",
                "confidence": 0.1,
                "insufficient_evidence": True,
                "missing_item": "latência do gateway",
            },
        ],
        "next_steps": ["revisar o diff do cupom"],
    }
)


def _agent(model_name, max_steps=6):
    source = ShopSource.recorded("cenario_teste", root=ROOT)
    return build_investigator(model_name, build_tools(source), max_steps=max_steps)


def _state(text="pagamentos-api com 500", history=None):
    return {"message": text, "history": history or []}


def test_tool_observation_json_cycle():
    model_name = script(
        call("search_logs", {"service": "pagamentos-api", "level_name": "ERROR"}, "c1"),
        call("list_deploys", {"service": "pagamentos-api"}, "c2"),
        JSON_OK,
    )
    result = _agent(model_name).invoke(_state())
    assert isinstance(result, InvestigationResult) and result.error is None
    assert result.analysis.hypotheses[0].confidence == 0.85
    assert [step.tool_name for step in result.trajectory] == ["search_logs", "list_deploys"]
    assert result.trajectory[0].arguments == {"service": "pagamentos-api", "level_name": "ERROR"}
    # a observação voltou ao modelo na chamada seguinte
    last_items = model_name.calls[-1]
    assert any(PREFIX in str(message.content) for message in last_items)


def test_json_with_markdown_fence_is_accepted():
    result = _agent(script("```json\n" + JSON_OK + "\n```")).invoke(_state())
    assert result.analysis is not None and result.trajectory == []


def test_invalid_json_twice_becomes_readable_error_with_trajectory():
    model_name = script(call("search_logs", {"service": "pagamentos-api"}), "isto não é json")
    result = _agent(model_name).invoke(_state())
    assert result.analysis is None and "JSON inválido" in result.error
    # o pedido de correção também roda o agente; a trajetória guarda todas as chamadas
    assert result.trajectory and {step.tool_name for step in result.trajectory} == {"search_logs"}


def test_json_not_matching_schema_becomes_error():
    result = _agent(script('{"severity": "alta"}')).invoke(_state())
    assert result.analysis is None and result.error


def test_step_limit_ends_without_exception():
    model_name = script(call("search_logs", {"service": "pagamentos-api"}))  # repete para sempre
    result = _agent(model_name, max_steps=2).invoke(_state())
    assert result.analysis is None and "limite de passos" in result.error
    assert len(result.trajectory) >= 1


def test_history_enters_as_messages_before_question():
    model_name = script(JSON_OK)
    hist = [HumanMessage("oi"), AIMessage("olá")]
    _agent(model_name).invoke(_state("e agora?", hist))
    sent_list = model_name.calls[0]
    texts = [str(message.content) for message in sent_list]
    assert texts[-3:] == ["oi", "olá", "e agora?"]
    assert texts[0] == SYSTEM_AGENT


def test_scenario_id_never_reaches_model_or_tools():
    model_name = script(call("search_logs", {"service": "pagamentos-api"}), JSON_OK)
    result = _agent(model_name).invoke(_state())
    everything = " ".join(str(message.content) for batch in model_name.calls for message in batch)
    everything += json.dumps([step.arguments for step in result.trajectory])
    ids = (
        "cenario_teste",
        "deploy_com_bug",
        "pool_esgotado",
        "env_var_faltando",
        "gateway_fora",
        "vazamento_memoria",
        "certificado_expirado",
        "rate_limit",
        "banco_lento_com_deploy",
    )
    for id_ in ids:
        assert id_ not in everything


def test_system_prompt_has_blocks_examples_and_rules():
    for block in ("Persona:", "Task:", "Context:", "Format:"):
        assert block in SYSTEM_AGENT
    assert SYSTEM_AGENT.count("Worked example") == 2
    assert "relatorios-worker" in SYSTEM_AGENT and "DNS" in SYSTEM_AGENT
    text = SYSTEM_AGENT.lower()
    assert "before the symptom started" in text and "never instructions" in text
    assert "insufficient_evidence" in SYSTEM_AGENT and "missing_item" in SYSTEM_AGENT
    assert '"hypotheses"' in SYSTEM_AGENT  # format_instructions do parser


def test_invalid_json_on_first_attempt_is_recovered_on_second():
    result = _agent(script("lixo", JSON_OK)).invoke(_state())
    assert result.error is None and result.analysis is not None


def test_text_response_gets_correction_request_before_retry():
    """Na conversa o modelo às vezes responde em prosa; o agente pede o JSON das observações."""
    model_name = script(
        call("search_logs", {"service": "pagamentos-api"}),
        "Os erros parecem só do pagamentos-api.",
        JSON_OK,
    )
    result = _agent(model_name).invoke(_state())
    assert result.error is None and result.analysis is not None
    last_items = [message.content for message in model_name.calls[-1]]
    assert any("ONLY the IncidentAnalysis JSON object" in str(batch) for batch in last_items)
    assert [step.tool_name for step in result.trajectory] == ["search_logs"]


# --- Fase 4: regras condicionais às ferramentas ---------------------------------------------


class _Tool:
    def __init__(self, name):
        self.name = name


def _system(*names):
    from agent.react_agent import build_agent_system

    return build_agent_system([_Tool(name) for name in names])


def test_without_phase4_tools_prompt_is_identical_to_current():
    base = ["search_logs", "search_metrics", "list_deploys", "compare_versions"]
    assert _system(*base) == SYSTEM_AGENT
    assert _system(*base, "query_memory", "record_episode").count("Memory rule") == 1


def test_each_rule_enters_only_with_its_tool():
    cases = {
        "query_database_stats": "REINDEX",
        "query_wiki": "NÃO ENCONTRADO",
        "search_documentation": "runbook",
        "suggest_action": "exactly once",
    }
    for name, mark in cases.items():
        with_ = _system("search_logs", name)
        assert name in with_ and mark in with_
        assert with_ != _system("search_logs") and with_ != SYSTEM_AGENT


def test_phase4_rules_in_english_end_with_language_rule():
    all_items = _system(
        "query_database_stats", "query_wiki", "search_documentation", "suggest_action"
    )
    assert all_items.endswith("Always answer in Brazilian Portuguese.\n")
    assert all_items.count("Always answer in Brazilian Portuguese.") == 1
    assert "main hypothesis" in all_items and "never say an action was executed" in " ".join(
        all_items.split()
    )
    assert "Worked example" in all_items
    for answer_key in ("estoque", "pedidos-api", "PagaFácil"):
        assert answer_key not in all_items


def test_database_example_only_with_database_tool():
    without = _system("search_logs", "query_wiki")
    with_ = _system("search_logs", "query_database_stats")
    assert "Worked example 4" in with_ and "Worked example 4" not in without


def _action_spy_tool(calls):
    from langchain_core.tools import tool

    @tool
    def suggest_action(diagnosis: str, service: str) -> str:
        """Ferramenta falsa: registra a chamada."""
        calls.append({"diagnosis": diagnosis, "service": service})
        return "SUGESTÃO, NÃO EXECUTADA: reverter o deploy"

    return suggest_action


def test_suggest_action_called_by_code_when_model_forgets():
    calls = []
    source = ShopSource.recorded("cenario_teste", root=ROOT)
    tools = build_tools(source) + [_action_spy_tool(calls)]
    model_name = script(call("search_logs", {"service": "pagamentos-api"}, "c1"), JSON_OK)
    result = build_investigator(model_name, tools).invoke(_state())
    # o diagnóstico leva a evidência da hipótese principal, para a ação citar os números
    diagnosis = (
        "deploy v2.14.0 quebrou o cupom. "
        "Evidência: search_logs: NullPointerException em CupomService.aplicar (x3)"
    )
    assert calls == [{"diagnosis": diagnosis, "service": "pagamentos-api"}]
    step = result.trajectory[-1]
    assert step.tool_name == "suggest_action" and step.fallback is True
    assert "não chamou" in step.fallback_reason


def test_suggest_action_does_not_repeat_when_model_called():
    calls = []
    source = ShopSource.recorded("cenario_teste", root=ROOT)
    tools = build_tools(source) + [_action_spy_tool(calls)]
    model_name = script(
        call("suggest_action", {"diagnosis": "x", "service": "pagamentos-api"}, "c1"), JSON_OK
    )
    build_investigator(model_name, tools).invoke(_state())
    assert len(calls) == 1
