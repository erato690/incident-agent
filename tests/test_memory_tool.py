"""Ferramentas de memória: query_memory, record_episode com trava e regras no prompt."""

import re
from datetime import datetime
from pathlib import Path

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding, Embeddings
from langchain_core.runnables import RunnableLambda

from agent.memory import LongTermMemory
from agent.react_agent import (
    build_agent_system,
    build_investigator,
    build_recorder,
)
from agent.schemas import Episode, MemoryResolution, TurnContext
from agent.shop import ShopSource
from agent.tools import PREFIX, build_memory_tools, build_tools
from tests.fakes import call, script
from tests.test_react_agent import JSON_OK

ROOT = Path(__file__).parent / "dados"
NOW = datetime(2026, 11, 2, 12, 0)
REFUSAL = "Só gravo causa confirmada explicitamente pelo engenheiro; nada foi gravado."
ARGUMENTS = {
    "summary": "500 no checkout; a investigação viu o pool no teto",
    "cause": "pool de conexões esgotado",
    "evidence": "HikariPool no log",
    "raised_by_agent": True,
}


def _memory():
    return LongTermMemory(DeterministicFakeEmbedding(size=64), now=lambda: NOW)


def _resolver(action="insert_new"):
    def decider(input_data):
        old = re.search(r"ID: (\S+)", input_data["existing"]).group(1)
        return MemoryResolution(action=action, old_memory_id=old, reason="decisão do teste")

    return RunnableLambda(decider)


def _tools(memory=None, resolver_fn=None):
    source = ShopSource.recorded("cenario_teste", root=ROOT)
    return {f.name: f for f in build_tools(source, memory=memory, resolver=resolver_fn)}


def _config(**fields):
    context = TurnContext(**fields)
    return {"configurable": {"contexto_turno": context}}, context


def _confirmation(**extra):
    base = {
        "intent": "confirm_cause",
        "service": "pedidos-api",
        "incident_id": "inc-1",
        "session_id": "t-1",
    }
    return _config(**{**base, **extra})


def _record(tools, config, arguments=ARGUMENTS):
    return tools["record_episode"].invoke(arguments, config=config)


# --- query_memory -------------------------------------------------------------------------


def test_with_memory_includes_both_memory_tools():
    tools = _tools(_memory(), _resolver())
    assert set(tools["query_memory"].args) == {"service", "description_text"}
    assert set(tools["record_episode"].args) == set(ARGUMENTS)


def test_without_memory_includes_none():
    tools = _tools()
    assert "query_memory" not in tools and "record_episode" not in tools


def test_without_resolver_only_queries():
    tools = _tools(_memory())
    assert "query_memory" in tools and "record_episode" not in tools


def test_observation_marks_history_and_prefix():
    memory = _memory()
    memory.record_episode(
        Episode(
            incident_id="inc-7",
            session_id="t",
            service="pedidos-api",
            summary="500 no checkout",
            cause="pool de conexões esgotado",
            origin="engineer",
            created_at=NOW,
        ),
        _resolver(),
    )
    output_value = _tools(memory)["query_memory"].invoke(
        {"service": "pedidos-api", "description_text": "pool de conexões esgotado"}
    )
    assert output_value.startswith(PREFIX)
    assert "HISTÓRICO (não é observação atual): incidente inc-7 em 2026-11-02" in output_value
    assert "pool de conexões esgotado (pontuação" in output_value


def test_empty_memory_answers_no_incident():
    output_value = _tools(_memory())["query_memory"].invoke(
        {"service": "pedidos-api", "description_text": "pool"}
    )
    assert "Nenhum incidente confirmado parecido o bastante" in output_value
    assert "0.55" in output_value and "pedidos-api" in output_value


def test_memory_rules_in_prompt_only_when_tool_exists():
    with_ = build_agent_system(list(_tools(_memory(), _resolver()).values()))
    without = build_agent_system(list(_tools().values()))
    assert "query_memory" in with_ and "query_memory" not in without
    assert "record_episode" in with_ and "record_episode" not in without
    assert with_.rstrip().endswith("Always answer in Brazilian Portuguese.")


def test_memory_rule_requires_citing_episode_as_history():
    with_ = build_agent_system(list(_tools(_memory()).values()))
    without = build_agent_system(list(_tools().values()))
    assert "(histórico, não é observação atual)" in with_
    assert "query_memory: incidente <id> em <data>: <causa>" in with_
    assert "no confirmed incident" in with_
    assert "(histórico, não é observação atual)" not in without


# --- record_episode: a trava ------------------------------------------------------------------


def test_records_on_confirmation_with_service_and_incident_from_context():
    memory = _memory()
    config, context = _confirmation()
    output_value = _record(_tools(memory, _resolver()), config)
    assert output_value.startswith(PREFIX) and "insert_new" in output_value
    episode = context.turn_log.episode
    assert (episode.service, episode.incident_id, episode.session_id) == (
        "pedidos-api",
        "inc-1",
        "t-1",
    )
    assert episode.origin == "agent" and episode.summary == ARGUMENTS["summary"]
    assert memory.list_episodes("pedidos-api") == [episode]


def test_refuses_when_intent_is_not_confirm_cause():
    memory = _memory()
    config, context = _confirmation(intent="investigate_error")
    output_value = _record(_tools(memory, _resolver()), config)
    assert REFUSAL in output_value and context.turn_log is None
    assert memory.list_episodes("pedidos-api") == []


def test_refuses_without_service_without_incident_or_without_context():
    memory = _memory()
    tools = _tools(memory, _resolver())
    for config in (_confirmation(service=None)[0], _confirmation(incident_id=None)[0], {}):
        assert REFUSAL in _record(tools, config)
    assert memory.list_episodes("pedidos-api") == []


def test_model_does_not_choose_service_or_incident():
    fields = _tools(_memory(), _resolver())["record_episode"].args
    assert "service" not in fields and "incident_id" not in fields and "session_id" not in fields


def test_second_recording_in_same_turn_is_ignored():
    memory = _memory()
    config, _ = _confirmation()
    tools = _tools(memory, _resolver())
    _record(tools, config)
    assert "já" in _record(tools, config)
    assert len(memory.list_episodes("pedidos-api")) == 1


def test_resolver_error_becomes_observation_and_nothing_is_recorded():
    def crash(input_data):
        raise RuntimeError("modelo fora do ar")

    memory = _memory()
    config, context = _confirmation()
    tools = _tools(memory, RunnableLambda(crash))
    memory.record_episode(
        Episode(
            incident_id="inc-0",
            session_id="t",
            service="pedidos-api",
            summary="r",
            cause="c",
            origin="engineer",
            created_at=NOW,
        ),
        _resolver(),
    )
    output_value = _record(tools, config)
    assert "modelo fora do ar" in output_value and context.turn_log is None
    assert len(memory.list_episodes("pedidos-api")) == 1


def test_secret_in_argument_is_masked_when_recording():
    memory = _memory()
    config, context = _confirmation()
    _record(_tools(memory, _resolver()), config, {**ARGUMENTS, "cause": "senha=abc123"})
    assert "abc123" not in context.turn_log.episode.cause


# --- a trava vale para o Investigador ------------------------------------------------


def test_investigation_agent_trying_to_record_hypothesis_is_refused():
    memory = _memory()
    tools = list(_tools(memory, _resolver()).values())
    model_name = script(call("record_episode", ARGUMENTS), JSON_OK)
    agent = build_investigator(model_name, tools)
    config, context = _confirmation(intent="investigate_error")
    result = agent.invoke({"message": "acho que é o pool", "history": []}, config=config)
    assert result.error is None and result.trajectory[0].tool_name == "record_episode"
    observation = [m for m in model_name.calls[-1] if getattr(m, "type", "") == "tool"][-1]
    assert REFUSAL in observation.content
    assert context.turn_log is None and memory.list_episodes("pedidos-api") == []


def test_turn_log_agent_records_when_turn_is_confirmation():
    memory = _memory()
    tools = list(_tools(memory, _resolver()).values())
    model_name = script(call("record_episode", ARGUMENTS), "Registrei a causa.")
    agent = build_recorder(model_name, tools)
    config, context = _confirmation()
    text = agent.invoke({"message": "confirmado: foi o pool", "history": []}, config=config)
    assert text == "Registrei a causa." and context.turn_log.episode.cause == ARGUMENTS["cause"]
    assert len(memory.list_episodes("pedidos-api")) == 1


def test_recorder_agent_prompt_is_in_english_and_tells_to_call_the_tool():
    model_name = script("ok")
    build_recorder(model_name, list(_tools(_memory(), _resolver()).values())).invoke(
        {"message": "confirmado", "history": []}, config=_confirmation()[0]
    )
    system_text = model_name.calls[0][0].content
    assert "record_episode" in system_text and "confirmed" in system_text
    assert system_text.rstrip().endswith("Always answer in Brazilian Portuguese.")


# --- limiar de similaridade (D8) e regras do prompt ---------------------------------------------


class ChosenEmbedding(Embeddings):
    """Vetor 2D escolhido por texto: 'perto' tem cosseno 1 com a consulta; 'longe', cerca de 0,3."""

    VECTORS = {"consulta": [1.0, 0.0], "perto": [1.0, 0.0], "longe": [0.3, 0.954]}

    def embed_query(self, text):
        key = next((k for k in self.VECTORS if k in text), None)
        return self.VECTORS.get(key, [0.0, 1.0])

    def embed_documents(self, texts):
        return [self.embed_query(t) for t in texts]


def _memory_with_two():
    memory = LongTermMemory(ChosenEmbedding(), now=lambda: NOW)
    for name in ("perto", "longe"):
        memory._record_episode(
            Episode(
                memory_id=name,
                incident_id=f"inc-{name}",
                session_id="t-x",
                service="pedidos-api",
                summary=name,
                cause=f"causa {name}",
                origin="engineer",
                created_at=NOW,
            )
        )
    return memory


@pytest.mark.real_threshold
def test_threshold_discards_below_and_does_not_add_access():
    memory = _memory_with_two()
    findings = memory.query_episodes("pedidos-api", "consulta")
    assert [a.episode.memory_id for a in findings] == ["perto"]
    assert memory.get_episode("pedidos-api", "perto").accesses == 1
    assert memory.get_episode("pedidos-api", "longe").accesses == 0


@pytest.mark.real_threshold
def test_threshold_can_be_adjusted():
    memory = _memory_with_two()
    findings = memory.query_episodes("pedidos-api", "consulta", min_similarity=0.2)
    assert {a.episode.memory_id for a in findings} == {"perto", "longe"}


@pytest.mark.real_threshold
def test_tool_with_everything_below_says_nothing_is_similar():
    memory = _memory_with_two()
    memory._store.delete(["perto"])
    output_value = _tools(memory)["query_memory"].invoke(
        {"service": "pedidos-api", "description_text": "consulta"}
    )
    assert (
        "Nenhum incidente confirmado parecido o bastante" in output_value and "0.55" in output_value
    )
    assert memory.get_episode("pedidos-api", "longe").accesses == 0


def test_confidence_rules_and_example_only_with_memory_tool():
    with_ = build_agent_system(list(_tools(_memory(), _resolver()).values()))
    without = build_agent_system(list(_tools().values()))
    with_, without = " ".join(with_.split()), " ".join(without.split())
    for snippet in ("main error message from the logs", "is only context", "statement timeout"):
        assert snippet in with_ and snippet not in without
    assert with_.rstrip().endswith("Always answer in Brazilian Portuguese.")


# --- reforço para o modelo chamar a memória depois dos logs, com a mensagem de erro -----------


def test_tool_description_requires_logs_first_and_main_error():
    tool_name = _tools(_memory())["query_memory"]
    assert "Call ONLY after search_logs" in tool_name.description
    assert "MUST contain the symptom AND the main error message" in tool_name.description
    assert "never a vague text" in tool_name.description
    argument = tool_name.args["description_text"]["description"]
    assert "main error message" in argument and "search_logs" in argument


def test_memory_rule_says_investigate_before_querying():
    prompt = build_agent_system(list(_tools(_memory()).values()))
    assert "first investigate with the store tools (at least search_logs)" in prompt
    assert "never answer with the memory alone" in prompt
    assert prompt.rstrip().endswith("Always answer in Brazilian Portuguese.")


# --- limiar configurável na fábrica -------------------------------------------------------------


def _memory_with_episode():
    memory = _memory()
    memory.record_episode(
        Episode(
            incident_id="inc-7",
            session_id="t-1",
            service="pedidos-api",
            summary="500 no checkout",
            cause="pool de conexões esgotado",
            origin="engineer",
            created_at=NOW,
        ),
        _resolver(),
    )
    return memory


def _query(**factory):
    source = ShopSource.recorded("cenario_teste", root=ROOT)
    tools = build_tools(source, memory=_memory_with_episode(), **factory)
    run_query = next(f for f in tools if f.name == "query_memory")
    return run_query.invoke(
        {"service": "pedidos-api", "description_text": "texto sem relação nenhuma"}
    )


@pytest.mark.real_threshold
def test_default_threshold_discards_text_without_semantics():
    assert "Nenhum incidente confirmado parecido o bastante" in _query()


@pytest.mark.real_threshold
def test_zero_threshold_in_factory_returns_episode():
    output_value = _query(min_similarity=0.0)
    assert "incidente inc-7" in output_value


def test_memory_factory_accepts_threshold_and_message_shows_value():
    run_query = build_memory_tools(_memory(), min_similarity=0.9)[0]
    output_value = run_query.invoke({"service": "pedidos-api", "description_text": "x"})
    assert "0.90" in output_value
