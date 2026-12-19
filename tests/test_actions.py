"""suggest_action: ferramenta semântica (LLM dentro da ferramenta), nunca executa."""

from pathlib import Path

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.runnables import RunnableLambda

from agent.actions import SYSTEM_ACTION, build_action_tool
from agent.retrieval import build_index, load_index
from agent.schemas import ActionList, SuggestedAction, TurnContext
from agent.tools import CONTEXT_KEY, PREFIX

DIR = Path(__file__).resolve().parent.parent / "dados" / "documentos"


class FakeLlm:
    """Suporta `with_structured_output`; guarda as mensagens recebidas."""

    def __init__(self, actions: list[SuggestedAction] | None = None):
        self.actions = actions or [
            SuggestedAction(action="Reverter o deploy", reason="bug", risk="low")
        ]
        self.received_items = []

    def with_structured_output(self, schema, **kwargs):
        assert schema is ActionList

        def answers(value):
            self.received_items.append(value.to_messages())
            return ActionList(actions=self.actions)

        return RunnableLambda(answers)


@pytest.fixture
def index(tmp_path):
    embeddings = DeterministicFakeEmbedding(size=64)
    build_index(embeddings, tmp_path / "index", DIR)
    return load_index(tmp_path / "index", embeddings)


def _config():
    context = TurnContext()
    return {"configurable": {CONTEXT_KEY: context}}, context


def test_english_system_ends_with_language_rule():
    assert SYSTEM_ACTION.rstrip().endswith("Always answer in Brazilian Portuguese.")
    assert "never execute" in " ".join(SYSTEM_ACTION.lower().split())


def test_suggestion_not_executed_with_forced_status_and_context(index):
    llm = FakeLlm(
        [
            SuggestedAction(
                action="Reverter", reason="m", risk="low", status="sugerida (não executada)"
            )
        ]
    )
    tool_name = build_action_tool(llm, index)
    config, context = _config()
    output_value = tool_name.invoke(
        {"diagnosis": "NullPointerException após deploy", "service": "pedidos-api"}, config
    )
    assert output_value.startswith(PREFIX)
    assert "SUGESTÃO, NÃO EXECUTADA:" in output_value and "Reverter" in output_value
    assert [a.status for a in context.suggested_actions] == ["sugerida (não executada)"]
    assert context.suggested_actions[0].runbook  # preenchido com o título do runbook


def test_invented_runbook_becomes_retrieved_title_and_context_is_replaced(index):
    """Título que não veio da busca (ex.: corrompido pelo modelo) é trocado pelo recuperado."""
    llm = FakeLlm(
        [SuggestedAction(action="A", reason="m", risk="medium", runbook="db-principal},{")]
    )
    tool_name = build_action_tool(llm, index)
    config, context = _config()
    context.suggested_actions = [SuggestedAction(action="antiga", reason="m", risk="high")]
    tool_name.invoke({"diagnosis": "d", "service": "s"}, config)
    assert [a.action for a in context.suggested_actions] == ["A"]
    assert context.suggested_actions[0].runbook.startswith(("Runbook", "Limites", "Política"))


def test_retrieved_runbook_given_by_model_is_preserved(index):
    from agent.retrieval import search_with_score

    titles = [
        d.metadata["title"]
        for d, _ in search_with_score(index, "d", k=2, filter_spec={"kind": "runbook"})
    ]
    llm = FakeLlm([SuggestedAction(action="A", reason="m", risk="low", runbook=titles[-1])])
    config, context = _config()
    build_action_tool(llm, index).invoke({"diagnosis": "d", "service": "s"}, config)
    assert context.suggested_actions[0].runbook == titles[-1]


def test_runbook_enters_prompt_as_data_and_works_without_context(index):
    llm = FakeLlm()
    tool_name = build_action_tool(llm, index)
    output_value = tool_name.invoke({"diagnosis": "pool de conexões esgotado", "service": "s"})
    assert "SUGESTÃO, NÃO EXECUTADA:" in output_value
    system_text, human_content = llm.received_items[0]
    assert system_text.content.rstrip().endswith("Always answer in Brazilian Portuguese.")
    assert "pool de conexões esgotado" in human_content.content


def test_model_error_becomes_readable_text(index):
    class Broken:
        def with_structured_output(self, schema, **kwargs):
            return RunnableLambda(lambda _: (_ for _ in ()).throw(RuntimeError("falhou")))

    output_value = build_action_tool(Broken(), index).invoke({"diagnosis": "d", "service": "s"})
    assert "Tool error" in output_value and "falhou" in output_value


class SequentialLlm(FakeLlm):
    """Devolve uma lista de ações por chamada, na ordem."""

    def __init__(self, *lists):
        super().__init__()
        self.lists = list(lists)

    def with_structured_output(self, schema, **kwargs):
        def answers(value):
            self.received_items.append(value.to_messages())
            return ActionList(actions=self.lists.pop(0))

        return RunnableLambda(answers)


def _action(text):
    return SuggestedAction(action=text, reason="m", risk="low")


def test_query_action_is_rejected_and_model_retries(index):
    llm = SequentialLlm(
        [_action("Verifique os logs para identificar o volume"), _action("Consulte a wiki")],
        [
            SuggestedAction(
                action="Respeitar o Retry-After de 30 s com backoff exponencial",
                reason="mantém as chamadas abaixo de 100/min",
                risk="low",
            )
        ],
    )
    tool_name = build_action_tool(llm, index)
    config, context = _config()
    output_value = tool_name.invoke(
        {"diagnosis": "limite de 100/min excedido", "service": "pagamentos-api"}, config=config
    )
    assert [a.action for a in context.suggested_actions] == [
        "Respeitar o Retry-After de 30 s com backoff exponencial"
    ]
    assert "Verifique os logs" not in output_value and len(llm.received_items) == 2
    correction = llm.received_items[1][-1].content
    assert "Verifique os logs para identificar o volume" in correction


def test_without_concrete_action_after_retry_only_the_useful_stays(index):
    llm = SequentialLlm(
        [_action("Verifique os logs"), _action("Limitar as chamadas a 90 por minuto")],
        [_action("Checar as métricas")],
    )
    tool_name = build_action_tool(llm, index)
    config, context = _config()
    tool_name.invoke({"diagnosis": "d", "service": "s"}, config=config)
    assert [a.action for a in context.suggested_actions] == ["Limitar as chamadas a 90 por minuto"]


def test_action_system_forbids_query_action_and_asks_for_number():
    text = " ".join(SYSTEM_ACTION.split())
    assert "never an action that only checks" in text and "number" in text


def test_conditional_action_or_without_diagnosis_data_is_also_rejected(index):
    llm = SequentialLlm(
        [
            SuggestedAction(
                action="Escalar horizontalmente", reason="se o pico for legítimo", risk="high"
            ),
            SuggestedAction(
                action="Aumentar o pool para 15", reason="sem exceder o limite", risk="low"
            ),
        ],
        [
            SuggestedAction(
                action="Fazer rollback da v3.2.0",
                reason="a v3.2.0 cortou o pool",
                risk="medium",
            )
        ],
    )
    tool_name = build_action_tool(llm, index)
    config, context = _config()
    diagnosis = "a v3.2.0 reduziu pool_max de 20 para 10. Evidência: timeout de conexão (x284)"
    tool_name.invoke({"diagnosis": diagnosis, "service": "pedidos-api"}, config=config)
    actions = [a.action for a in context.suggested_actions]
    assert actions[0] in {
        "Restaurar pool_max para 20 (valor anterior à v3.2.0)",
        "Fazer rollback da v3.2.0",
    }
    assert "Fazer rollback da v3.2.0" in actions and "Aumentar o pool para 15" not in actions
    assert all("se o pico" not in a.reason for a in context.suggested_actions)


class FailingLlm(SequentialLlm):
    """Primeira chamada estoura (ex.: limite de tokens); a segunda devolve as ações."""

    def with_structured_output(self, schema, **kwargs):
        def answers(value):
            self.received_items.append(value.to_messages())
            current = self.lists.pop(0)
            if isinstance(current, Exception):
                raise current
            return ActionList(actions=current)

        return RunnableLambda(answers)


def test_invalid_model_response_retries(index):
    llm = FailingLlm(
        RuntimeError("length limit was reached"),
        [
            SuggestedAction(
                action="Fazer rollback da v3.2.0", reason="v3.2.0 cortou o pool", risk="medium"
            )
        ],
    )
    tool_name = build_action_tool(llm, index)
    config, context = _config()
    tool_name.invoke({"diagnosis": "a v3.2.0 cortou o pool", "service": "s"}, config=config)
    assert [a.action for a in context.suggested_actions] == ["Fazer rollback da v3.2.0"]


def test_two_failures_with_internal_cause_keep_undo_action(index):
    llm = FailingLlm(RuntimeError("length"), RuntimeError("length"))
    tool_name = build_action_tool(llm, index)
    config, context = _config()
    diagnosis = "a v3.2.0 reduziu pool_max de 20 para 10"
    tool_name.invoke({"diagnosis": diagnosis, "service": "s"}, config=config)
    assert [a.action for a in context.suggested_actions] == [
        "Restaurar pool_max para 20 (valor anterior à v3.2.0)"
    ]


def test_actions_output_has_token_limit():
    from langchain_openai import ChatOpenAI

    from agent.actions import _with_limit
    from agent.settings import get_settings

    llm = ChatOpenAI(model="gpt-4o-mini", api_key="sk-teste")
    assert (
        _with_limit(llm).max_tokens == get_settings().retrieval.action_token_limit
        and llm.max_tokens is None
    )
    fake = FakeLlm()
    assert _with_limit(fake) is fake
