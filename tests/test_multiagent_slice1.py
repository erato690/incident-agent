"""Testes unitários offline da Fatia 1 (contratos, topologia, histórico, AgentTool)."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from agent.github import Commit, File, VersionComparison
from agent.multiagent import (
    ROLE_REGISTRY,
    AgentTool,
    DataPlan,
    FactEvidence,
    Finding,
    ReflectionCritique,
    ReplanDecision,
    Task,
    authority_weight,
    build_code_graph,
    build_data_graph,
    build_manage_history_node,
    build_observability_graph,
    build_specialists_agent_tools,
    build_tools_by_domain,
    build_topology_graph,
    prepare_history,
)
from agent.multiagent.adapters.langgraph.graph import MultiagentState
from agent.multiagent.infra.topology import DEFAULT_DB_PATH
from agent.shop import ShopSource
from agent.sql import SqlDatabase


class _FakeRunnable:
    """Runnable mínimo que devolve respostas programadas em sequência."""

    def __init__(self, responses_list: list[Any]):
        self._responses = list(responses_list)
        self.calls: list[Any] = []

    def invoke(self, input_data: Any, config: Any = None) -> Any:  # noqa: ARG002
        self.calls.append(input_data)
        if not self._responses:
            raise AssertionError("Sem mais respostas programadas no _RunnableFalso.")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _FakeLLM:
    """LLM determinístico para testes offline suportando bind_tools e with_structured_output."""

    def __init__(
        self,
        *,
        tool_responses: list[Any] | None = None,
        structured_responses: dict[type, list[Any]] | None = None,
    ):
        self._tools_runner = _FakeRunnable(tool_responses or [])
        self._structured = {
            schema: _FakeRunnable(entries)
            for schema, entries in (structured_responses or {}).items()
        }

    def bind_tools(self, tools: Any, **kwargs: Any) -> _FakeRunnable:  # noqa: ARG002
        return self._tools_runner

    def with_structured_output(self, schema: type, **kwargs: Any) -> _FakeRunnable:  # noqa: ARG002
        return self._structured.get(schema) or _FakeRunnable([])


def _fake_github(base_tag: str, new_tag: str) -> VersionComparison:
    return VersionComparison(
        base=base_tag,
        new=new_tag,
        commits=[
            Commit(
                message="fix: reduz pool_max de 20 para 10",
                author="ana",
                data="2026-10-08T13:40:00Z",
            )
        ],
        files=[
            File(
                name="pedidos-api/config.yaml",
                status="modified",
                additions=1,
                removals=1,
                snippet="-pool_max: 20\n+pool_max: 10",
            )
        ],
    )


# --------------------------------------------------------------------------------------
# Contratos e REGISTRO_PAPEIS
# --------------------------------------------------------------------------------------


def test_authority_weight_and_role_registry():
    assert authority_weight("data", "pool_conexoes") == 1.0
    assert authority_weight("observability", "pool_conexoes") == 0.5
    assert authority_weight("code", "deploy_com_bug") == 1.0
    assert authority_weight("code", None) == 0.0

    for role in ("router", "supervisor", "observability", "data", "code", "tester_a2a"):
        assert role in ROLE_REGISTRY
        assert "capabilities" in ROLE_REGISTRY[role]
        assert "shared_memory" in ROLE_REGISTRY[role]


def test_role_registry_keys_exist_in_multiagent_state():
    state_keys = set(MultiagentState.__annotations__)
    for role, spec in ROLE_REGISTRY.items():
        for field in ("output_keys", "shared_memory"):
            assert set(spec[field]) <= state_keys, (role, field)
    assert {"unreviewed", "inconclusive"}.isdisjoint(state_keys)
    assert "pause" not in state_keys  # a pausa vai no payload do `interrupt`


# --------------------------------------------------------------------------------------
# Grafo de topologia (sem LLM, sem data leakage de cenario IS NOT NULL)
# --------------------------------------------------------------------------------------


def test_topology_graph_loads_real_relations_and_filters_null_scenario():
    graph = build_topology_graph()

    # Todos os 4 serviços estão catalogados como Component
    for svc in ("pedidos-api", "pagamentos-api", "estoque-worker", "auth-api"):
        assert svc in graph.entities
        assert graph.entities[svc].kind == "Component"

    # Zero data leakage: incidentes.db tem 16 históricos (cenario IS NULL) e 8 de cenário
    history_total = sum(
        sum(graph.entities[svc].attributes["incident_history"].values())
        for svc in ("pedidos-api", "pagamentos-api", "estoque-worker", "auth-api")
    )
    assert history_total == 16

    # Relações extraídas dos logs (incluindo /v2/cobrancas, idp e fila estoque-reservas)
    rel_set = {(r.origin, r.kind, r.destination) for r in graph.relations}
    assert ("pedidos-api", "consumesApi", "pagamentos-api") in rel_set
    assert ("pedidos-api", "consumesApi", "auth-api") in rel_set
    assert ("pagamentos-api", "dependsOn", "PagaFácil") in rel_set
    assert ("auth-api", "dependsOn", "idp.loja.internal") in rel_set
    assert ("pedidos-api", "dependsOn", "fila estoque-reservas") in rel_set
    assert ("estoque-worker", "dependsOn", "fila estoque-reservas") in rel_set

    # Vizinhança em até 2 passos e resumo legível
    neighborhood_info = graph.neighborhood("pedidos-api", max_steps=2)
    assert neighborhood_info["found"] is True
    neighbor_names = {e.name for e in neighborhood_info["entities"]}
    assert {"pedidos-api", "db-principal", "pagamentos-api", "auth-api"} <= neighbor_names

    summary = graph.summarize_neighborhood("pedidos-api")
    assert "Topologia de pedidos-api" in summary
    assert "consumesApi" in summary


# --------------------------------------------------------------------------------------
# Histórico: filtering + merging + trimming preservando observacoes (D2)
# --------------------------------------------------------------------------------------


def test_history_management_filters_merges_trims_and_preserves_observations():
    messages = [
        SystemMessage(content="Instrução do sistema"),
        HumanMessage(content="msg interna", name="debug"),
        HumanMessage(content="Primeira pergunta antiga " * 20),
        HumanMessage(content="Complemento consecutivo " * 10),
        AIMessage(content="Resposta antiga " * 25),
        HumanMessage(content="Pergunta recente sobre pedidos-api"),
        AIMessage(content="Última resposta curta"),
    ]

    window = prepare_history(messages, max_tokens=60)
    assert any(isinstance(m, SystemMessage) for m in window)
    assert all(getattr(m, "name", None) != "debug" for m in window)
    assert any("Pergunta recente" in str(m.content) for m in window)
    assert len(window) < len(messages)

    no = build_manage_history_node(max_tokens=60)
    state_data = {"messages": messages, "observations": ["fato crítico fora do trimming"]}
    output_value = no(state_data)
    assert "filtered_messages" in output_value
    # Não modifica messages (preservado no checkpointer) nem observacoes (D2)
    assert "messages" not in output_value
    assert "observations" not in output_value
    assert state_data["observations"] == ["fato crítico fora do trimming"]


# --------------------------------------------------------------------------------------
# AgentTool: isolamento de falhas e schema sem vazamento de envelope
# --------------------------------------------------------------------------------------


def test_agent_tool_links_request_and_reply_by_task_id():
    tool = AgentTool(
        worker="data",
        tool_name="call_data",
        description_text="d",
        executor=lambda task: Finding(worker="data", summary="ok"),
    )
    task = Task(worker="data", goal="g")
    request, reply, _ = tool.invoke_isolated(task, task_id="abc123")
    assert (request.sender, request.recipient, request.status) == ("supervisor", "data", "pending")
    assert request.payload["goal"] == "g"
    assert (reply.sender, reply.recipient, reply.status) == ("data", "supervisor", "done")
    assert request.task_id == reply.task_id == "abc123"
    generated, again, _ = tool.invoke_isolated(task)
    assert generated.task_id == again.task_id != "abc123"


def test_agent_tool_isolates_exceptions_and_exposes_clean_schema():
    def _explodes(task: Task) -> Finding:  # noqa: ARG001
        raise TimeoutError("LLM timeout simulado fora de _observacao")

    failing_tool = AgentTool(
        worker="observability",
        tool_name="call_observability",
        description_text="Especialista de observabilidade",
        executor=_explodes,
    )

    request, envelope, finding = failing_tool.invoke_isolated(
        Task(worker="observability", goal="Checar logs", service="pedidos-api")
    )
    assert request.status == "pending"
    assert request.task_id == envelope.task_id
    assert envelope.status == "error"
    assert finding.status == "failure"
    assert finding.new_fact is False
    assert "TimeoutError" in (finding.error or "")

    structured = failing_tool.as_tool()
    fields = set(structured.args_schema.model_fields.keys())
    assert fields == {"goal", "service", "window"}


# --------------------------------------------------------------------------------------
# Especialistas: fatiamento de ferramentas + 3 arquiteturas (ReAct+Reflexion, P&E, Chain)
# --------------------------------------------------------------------------------------


def test_tools_strictly_sliced_by_domain():
    source = ShopSource.recorded("pool_esgotado")
    database = SqlDatabase(DEFAULT_DB_PATH)
    by_domain = build_tools_by_domain(source, sql_database=database, github=_fake_github)

    assert {t.name for t in by_domain["observability"]} == {"search_logs", "search_metrics"}
    assert {t.name for t in by_domain["data"]} == {
        "query_database_stats",
        "query_sql",
    }
    assert {t.name for t in by_domain["code"]} == {"list_deploys", "compare_versions"}


def test_observability_specialist_react_with_and_without_reflexion():
    source = ShopSource.recorded("pool_esgotado")
    tools = build_tools_by_domain(source)["observability"]
    ok_finding = Finding(
        worker="observability",
        facts=[FactEvidence(fact="HikariPool esgotado em pedidos-api", source="search_logs")],
        hypothesis="pool_conexoes",
        confidence=0.85,
        new_fact=True,
        summary="Erros de pool esgotado nos logs.",
    )

    # 1) Sem Reflexion: ReAct chama search_logs -> encerra -> estrutura achado
    llm_without_ref = _FakeLLM(
        tool_responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "tc1", "name": "search_logs", "args": {"service": "pedidos-api"}}
                ],
            ),
            AIMessage(content="Coletei logs de pedidos-api."),
        ],
        structured_responses={Finding: [ok_finding]},
    )
    graph_without = build_observability_graph(llm_without_ref, tools, use_reflexion=False)
    res_without = graph_without.invoke(
        {
            "task": Task(
                worker="observability", goal="Investigar", service="pedidos-api"
            ).model_dump()
        }
    )
    finding_without = Finding.model_validate(res_without["finding"])
    assert finding_without.hypothesis == "pool_conexoes"
    assert finding_without.main_log_line is not None
    assert len(finding_without.trajectory) == 1
    assert finding_without.trajectory[0].tool_name == "search_logs"
    assert res_without["iteration"] == 1

    # 2) Com Reflexion: iteração 1 reprovada -> volta ao ReAct -> iteração 2 aprovada
    llm_with_ref = _FakeLLM(
        tool_responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "tc1", "name": "search_logs", "args": {"service": "pedidos-api"}}
                ],
            ),
            AIMessage(content="Primeira leitura."),
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "tc2", "name": "search_metrics", "args": {"service": "pedidos-api"}}
                ],
            ),
            AIMessage(content="Segunda leitura com métricas."),
        ],
        structured_responses={
            Finding: [ok_finding, ok_finding],
            ReflectionCritique: [
                ReflectionCritique(
                    clarity_and_depth_score=2,
                    missing_elements=["métrica conexoes_db"],
                    actionable_feedback="Verifique search_metrics antes de concluir.",
                    is_approved=False,
                ),
                ReflectionCritique(
                    clarity_and_depth_score=5,
                    missing_elements=[],
                    actionable_feedback="Completo.",
                    is_approved=True,
                ),
            ],
        },
    )
    graph_with = build_observability_graph(
        llm_with_ref, tools, use_reflexion=True, max_iterations=3
    )
    res_with = graph_with.invoke(
        {
            "task": Task(
                worker="observability", goal="Investigar", service="pedidos-api"
            ).model_dump()
        }
    )
    finding_with = Finding.model_validate(res_with["finding"])
    assert res_with["iteration"] == 2
    assert {p.tool_name for p in finding_with.trajectory} == {"search_logs", "search_metrics"}
    critique_msg = next(
        m.content for m in res_with["messages"] if "Crítica Reflexion" in str(m.content)
    )
    assert "Corrija o achado com as observações que você já tem" in critique_msg


def test_data_specialist_plan_and_execute_closes_in_1_step_when_healthy():
    source = ShopSource.recorded("gateway_fora")
    database = SqlDatabase(DEFAULT_DB_PATH)
    tools = build_tools_by_domain(source, sql_database=database)["data"]

    healthy_finding = Finding(
        worker="data",
        facts=[FactEvidence(fact="Sem locks ou bloat anômalo.", source="query_database_stats")],
        hypothesis=None,
        confidence=0.2,
        new_fact=False,
        summary="Banco saudável.",
    )
    llm = _FakeLLM(
        tool_responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "tc_db",
                        "name": "query_database_stats",
                        "args": {"service": "pagamentos-api"},
                    }
                ],
            ),
            AIMessage(content="Estatísticas do banco normais."),
        ],
        structured_responses={
            DataPlan: [
                DataPlan(
                    steps=[
                        "Consultar estatísticas do banco",
                        "Consultar histórico SQL de incidentes",
                    ]
                )
            ],
            ReplanDecision: [ReplanDecision(is_complete=True, updated_remaining_steps=[])],
            Finding: [healthy_finding],
        },
    )

    graph = build_data_graph(llm, tools, max_steps=3)
    res = graph.invoke(
        {"task": Task(worker="data", goal="Checar banco", service="pagamentos-api").model_dump()}
    )
    found_finding = Finding.model_validate(res["finding"])
    assert res["current_step"] == 1
    assert found_finding.hypothesis is None
    assert len(found_finding.trajectory) == 1
    assert found_finding.trajectory[0].tool_name == "query_database_stats"


def test_code_specialist_chain_without_deploy_and_with_deploy():
    # 1) Cenário sem deploy: não chama o LLM
    source_without = ShopSource.recorded("gateway_fora")
    unused_llm = _FakeLLM()
    graph_without = build_code_graph(unused_llm, source_without, github=_fake_github)
    res_without = graph_without.invoke(
        {"task": Task(worker="code", goal="Checar deploys", service="pagamentos-api").model_dump()}
    )
    finding_without = Finding.model_validate(res_without["finding"])
    assert finding_without.hypothesis is None
    assert finding_without.new_fact is False
    assert [p.tool_name for p in finding_without.trajectory] == ["list_deploys"]

    # 2) Cenário com deploy: listar_deploys -> comparar_versoes -> resumo LLM
    source_with = ShopSource.recorded("pool_esgotado")
    code_finding = Finding(
        worker="code",
        facts=[
            FactEvidence(
                fact="pool_max reduzido de 20 para 10 em v3.2.0", source="compare_versions"
            )
        ],
        hypothesis="deploy_com_bug",
        confidence=0.85,
        new_fact=True,
        summary="Deploy v3.2.0 reduziu o tamanho do pool.",
    )
    llm_with = _FakeLLM(structured_responses={Finding: [code_finding]})
    graph_with = build_code_graph(llm_with, source_with, github=_fake_github)
    res_with = graph_with.invoke(
        {"task": Task(worker="code", goal="Checar deploys", service="pedidos-api").model_dump()}
    )
    finding_with = Finding.model_validate(res_with["finding"])
    assert finding_with.hypothesis == "deploy_com_bug"
    assert [p.tool_name for p in finding_with.trajectory] == ["list_deploys", "compare_versions"]


def test_build_specialists_agent_tools_integrates_all_three():
    source = ShopSource.recorded("gateway_fora")
    database = SqlDatabase(DEFAULT_DB_PATH)
    llm = _FakeLLM()
    tools = build_specialists_agent_tools(llm, source, sql_database=database, github=_fake_github)
    assert set(tools.keys()) == {"observability", "data", "code"}

    # Código roda sem LLM em gateway_fora
    _, env, found_finding = tools["code"].invoke_isolated(
        Task(worker="code", goal="Checar deploys", service="pagamentos-api")
    )
    assert env.status == "done"
    assert found_finding.status == "ok"
    assert found_finding.hypothesis is None


def test_finding_text_none_hypothesis_is_abstention():
    for text in ("None", "none", "null", ""):
        assert Finding(worker="data", hypothesis=text).hypothesis is None


def test_data_specialist_extracts_vote_with_justification_after_plan():
    source = ShopSource.recorded("pool_esgotado")
    tools = build_tools_by_domain(source, sql_database=SqlDatabase(DEFAULT_DB_PATH))["data"]
    voted = Finding(
        worker="data",
        facts=[FactEvidence(fact="conexoes_db no limite", source="query_database_stats")],
        hypothesis="pool_conexoes",
        confidence=0.7,
        new_fact=True,
        summary="Conexões do banco no teto.",
    )
    llm = _FakeLLM(
        tool_responses=[AIMessage(content="Conexões no teto.")],
        structured_responses={
            DataPlan: [DataPlan(steps=["Consultar estatísticas do banco"])],
            ReplanDecision: [ReplanDecision(is_complete=True)],
            Finding: [voted],
        },
    )
    graph = build_data_graph(llm, tools, max_steps=3)
    res = graph.invoke(
        {"task": Task(worker="data", goal="Checar banco", service="pedidos-api").model_dump()}
    )
    found = Finding.model_validate(res["finding"])
    assert (found.hypothesis, found.confidence) == ("pool_conexoes", 0.7)
    assert found.summary
    prompt = llm._structured[Finding].calls[0][-1].content
    assert "Conexões no teto." in prompt


def test_specialist_finding_prompts_demand_confidence_and_justification():
    from agent.multiagent.adapters.langgraph import specialists

    for text in (
        specialists._SYS_OBS_FINDING,
        specialists._SYS_DATA_FINDING,
        specialists._SYS_CODE_SUMMARY,
    ):
        assert "MAIOR que 0.0" in text and "`summary`" in text and "'None'" in text
        assert "`time_of_day`" in text


def test_reflexion_critic_only_asks_for_what_the_tools_deliver():
    from agent.multiagent.adapters.langgraph import specialists

    assert "nunca peça comparação histórica" in specialists._SYS_OBS_REFLEXION
