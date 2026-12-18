"""Testes unitários offline da Fatia 1 (contratos, topologia, histórico, AgentTool)."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from agente.github import Arquivo, Commit, ComparacaoVersoes
from agente.loja import FonteLoja
from agente.multiagente import (
    REGISTRO_PAPEIS,
    Achado,
    AgentTool,
    DecisaoReplanejamento,
    EvidenciaFato,
    PlanoDados,
    ReflectionCritique,
    Tarefa,
    construir_grafo_topologia,
    montar_especialistas_agent_tools,
    montar_ferramentas_por_dominio,
    montar_grafo_codigo,
    montar_grafo_dados,
    montar_grafo_observabilidade,
    montar_no_gerenciar_historico,
    peso_autoridade,
    preparar_historico,
)
from agente.multiagente.topologia import CAMINHO_DB_PADRAO
from agente.sql import BancoSQL


class _RunnableFalso:
    """Runnable mínimo que devolve respostas programadas em sequência."""

    def __init__(self, respostas: list[Any]):
        self._respostas = list(respostas)
        self.chamadas: list[Any] = []

    def invoke(self, entrada: Any, config: Any = None) -> Any:  # noqa: ARG002
        self.chamadas.append(entrada)
        if not self._respostas:
            raise AssertionError("Sem mais respostas programadas no _RunnableFalso.")
        item = self._respostas.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _LLMFalso:
    """LLM determinístico para testes offline suportando bind_tools e with_structured_output."""

    def __init__(
        self,
        *,
        respostas_tools: list[Any] | None = None,
        respostas_estruturadas: dict[type, list[Any]] | None = None,
    ):
        self._tools_runner = _RunnableFalso(respostas_tools or [])
        self._estruturados = {
            schema: _RunnableFalso(lista)
            for schema, lista in (respostas_estruturadas or {}).items()
        }

    def bind_tools(self, tools: Any, **kwargs: Any) -> _RunnableFalso:  # noqa: ARG002
        return self._tools_runner

    def with_structured_output(self, schema: type, **kwargs: Any) -> _RunnableFalso:  # noqa: ARG002
        return self._estruturados.get(schema) or _RunnableFalso([])


def _github_falso(tag_base: str, tag_nova: str) -> ComparacaoVersoes:
    return ComparacaoVersoes(
        base=tag_base,
        nova=tag_nova,
        commits=[
            Commit(
                mensagem="fix: reduz pool_max de 20 para 10",
                autor="ana",
                data="2026-10-08T13:40:00Z",
            )
        ],
        arquivos=[
            Arquivo(
                nome="pedidos-api/config.yaml",
                status="modified",
                adicoes=1,
                remocoes=1,
                trecho="-pool_max: 20\n+pool_max: 10",
            )
        ],
    )


# --------------------------------------------------------------------------------------
# Contratos e REGISTRO_PAPEIS
# --------------------------------------------------------------------------------------


def test_peso_autoridade_e_role_registry():
    assert peso_autoridade("dados", "pool_conexoes") == 1.0
    assert peso_autoridade("observabilidade", "pool_conexoes") == 0.5
    assert peso_autoridade("codigo", "deploy_com_bug") == 1.0
    assert peso_autoridade("codigo", None) == 0.0

    for papel in ("router", "supervisor", "observabilidade", "dados", "codigo", "testador_a2a"):
        assert papel in REGISTRO_PAPEIS
        assert "capabilities" in REGISTRO_PAPEIS[papel]
        assert "memoria_compartilhada" in REGISTRO_PAPEIS[papel]


# --------------------------------------------------------------------------------------
# Grafo de topologia (sem LLM, sem data leakage de cenario IS NOT NULL)
# --------------------------------------------------------------------------------------


def test_grafo_topologia_carrega_relacoes_reais_e_filtra_cenario_null():
    grafo = construir_grafo_topologia()

    # Todos os 4 serviços estão catalogados como Component
    for svc in ("pedidos-api", "pagamentos-api", "estoque-worker", "auth-api"):
        assert svc in grafo.entidades
        assert grafo.entidades[svc].kind == "Component"

    # Zero data leakage: incidentes.db tem 16 históricos (cenario IS NULL) e 8 de cenário
    total_historico = sum(
        sum(grafo.entidades[svc].atributos["historico_incidentes"].values())
        for svc in ("pedidos-api", "pagamentos-api", "estoque-worker", "auth-api")
    )
    assert total_historico == 16

    # Relações extraídas dos logs (incluindo /v2/cobrancas, idp e fila estoque-reservas)
    rel_set = {(r.origem, r.tipo, r.destino) for r in grafo.relacoes}
    assert ("pedidos-api", "consumesApi", "pagamentos-api") in rel_set
    assert ("pedidos-api", "consumesApi", "auth-api") in rel_set
    assert ("pagamentos-api", "dependsOn", "PagaFácil") in rel_set
    assert ("auth-api", "dependsOn", "idp.loja.internal") in rel_set
    assert ("pedidos-api", "dependsOn", "fila estoque-reservas") in rel_set
    assert ("estoque-worker", "dependsOn", "fila estoque-reservas") in rel_set

    # Vizinhança em até 2 passos e resumo legível
    viz = grafo.vizinhanca("pedidos-api", max_passos=2)
    assert viz["encontrada"] is True
    nomes_viz = {e.nome for e in viz["entidades"]}
    assert {"pedidos-api", "db-principal", "pagamentos-api", "auth-api"} <= nomes_viz

    resumo = grafo.resumir_vizinhanca("pedidos-api")
    assert "Topologia de pedidos-api" in resumo
    assert "consumesApi" in resumo


# --------------------------------------------------------------------------------------
# Histórico: filtering + merging + trimming preservando observacoes (D2)
# --------------------------------------------------------------------------------------


def test_gerenciamento_historico_filtra_mescla_recorta_e_preserva_observacoes():
    mensagens = [
        SystemMessage(content="Instrução do sistema"),
        HumanMessage(content="msg interna", name="debug"),
        HumanMessage(content="Primeira pergunta antiga " * 20),
        HumanMessage(content="Complemento consecutivo " * 10),
        AIMessage(content="Resposta antiga " * 25),
        HumanMessage(content="Pergunta recente sobre pedidos-api"),
        AIMessage(content="Última resposta curta"),
    ]

    janela = preparar_historico(mensagens, max_tokens=60)
    assert any(isinstance(m, SystemMessage) for m in janela)
    assert all(getattr(m, "name", None) != "debug" for m in janela)
    assert any("Pergunta recente" in str(m.content) for m in janela)
    assert len(janela) < len(mensagens)

    no = montar_no_gerenciar_historico(max_tokens=60)
    estado = {"messages": mensagens, "observacoes": ["fato crítico fora do trimming"]}
    saida = no(estado)
    assert "mensagens_filtradas" in saida
    # Não modifica messages (preservado no checkpointer) nem observacoes (D2)
    assert "messages" not in saida
    assert "observacoes" not in saida
    assert estado["observacoes"] == ["fato crítico fora do trimming"]


# --------------------------------------------------------------------------------------
# AgentTool: isolamento de falhas e schema sem vazamento de envelope
# --------------------------------------------------------------------------------------


def test_agent_tool_isola_excecoes_e_expoe_schema_limpo():
    def _explode(tarefa: Tarefa) -> Achado:  # noqa: ARG001
        raise TimeoutError("LLM timeout simulado fora de _observacao")

    tool_falha = AgentTool(
        worker="observabilidade",
        nome_tool="chamar_observabilidade",
        descricao="Especialista de observabilidade",
        executor=_explode,
    )

    envelope, achado = tool_falha.invoke_isolated(
        Tarefa(worker="observabilidade", objetivo="Checar logs", servico="pedidos-api")
    )
    assert envelope.status == "error"
    assert achado.status == "falha"
    assert achado.fato_novo is False
    assert "TimeoutError" in (achado.erro or "")

    structured = tool_falha.as_tool()
    campos = set(structured.args_schema.model_fields.keys())
    assert campos == {"objetivo", "servico", "janela"}


# --------------------------------------------------------------------------------------
# Especialistas: fatiamento de ferramentas + 3 arquiteturas (ReAct+Reflexion, P&E, Chain)
# --------------------------------------------------------------------------------------


def test_ferramentas_estritamente_fatiadas_por_dominio():
    fonte = FonteLoja.gravada("pool_esgotado")
    banco = BancoSQL(CAMINHO_DB_PADRAO)
    por_dominio = montar_ferramentas_por_dominio(fonte, banco_sql=banco, github=_github_falso)

    assert {t.name for t in por_dominio["observabilidade"]} == {"buscar_logs", "buscar_metricas"}
    assert {t.name for t in por_dominio["dados"]} == {
        "consultar_estatisticas_banco",
        "consultar_sql",
    }
    assert {t.name for t in por_dominio["codigo"]} == {"listar_deploys", "comparar_versoes"}


def test_especialista_observabilidade_react_com_e_sem_reflexion():
    fonte = FonteLoja.gravada("pool_esgotado")
    ferramentas = montar_ferramentas_por_dominio(fonte)["observabilidade"]
    achado_ok = Achado(
        worker="observabilidade",
        fatos=[EvidenciaFato(fato="HikariPool esgotado em pedidos-api", fonte="buscar_logs")],
        hipotese="pool_conexoes",
        confianca=0.85,
        fato_novo=True,
        resumo="Erros de pool esgotado nos logs.",
    )

    # 1) Sem Reflexion: ReAct chama buscar_logs -> encerra -> estrutura achado
    llm_sem_ref = _LLMFalso(
        respostas_tools=[
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "tc1", "name": "buscar_logs", "args": {"servico": "pedidos-api"}}
                ],
            ),
            AIMessage(content="Coletei logs de pedidos-api."),
        ],
        respostas_estruturadas={Achado: [achado_ok]},
    )
    grafo_sem = montar_grafo_observabilidade(llm_sem_ref, ferramentas, usar_reflexion=False)
    res_sem = grafo_sem.invoke(
        {
            "tarefa": Tarefa(
                worker="observabilidade", objetivo="Investigar", servico="pedidos-api"
            ).model_dump()
        }
    )
    ach_sem = Achado.model_validate(res_sem["achado"])
    assert ach_sem.hipotese == "pool_conexoes"
    assert ach_sem.linha_log_principal is not None
    assert len(ach_sem.trajetoria) == 1
    assert ach_sem.trajetoria[0].ferramenta == "buscar_logs"
    assert res_sem["iteration"] == 1

    # 2) Com Reflexion: iteração 1 reprovada -> volta ao ReAct -> iteração 2 aprovada
    llm_com_ref = _LLMFalso(
        respostas_tools=[
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "tc1", "name": "buscar_logs", "args": {"servico": "pedidos-api"}}
                ],
            ),
            AIMessage(content="Primeira leitura."),
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "tc2", "name": "buscar_metricas", "args": {"servico": "pedidos-api"}}
                ],
            ),
            AIMessage(content="Segunda leitura com métricas."),
        ],
        respostas_estruturadas={
            Achado: [achado_ok, achado_ok],
            ReflectionCritique: [
                ReflectionCritique(
                    clarity_and_depth_score=2,
                    missing_elements=["métrica conexoes_db"],
                    actionable_feedback="Verifique buscar_metricas antes de concluir.",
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
    grafo_com = montar_grafo_observabilidade(
        llm_com_ref, ferramentas, usar_reflexion=True, max_iterations=3
    )
    res_com = grafo_com.invoke(
        {
            "tarefa": Tarefa(
                worker="observabilidade", objetivo="Investigar", servico="pedidos-api"
            ).model_dump()
        }
    )
    ach_com = Achado.model_validate(res_com["achado"])
    assert res_com["iteration"] == 2
    assert {p.ferramenta for p in ach_com.trajetoria} == {"buscar_logs", "buscar_metricas"}


def test_especialista_dados_plan_and_execute_encerra_em_1_passo_quando_saudavel():
    fonte = FonteLoja.gravada("gateway_fora")
    banco = BancoSQL(CAMINHO_DB_PADRAO)
    ferramentas = montar_ferramentas_por_dominio(fonte, banco_sql=banco)["dados"]

    achado_saudavel = Achado(
        worker="dados",
        fatos=[
            EvidenciaFato(fato="Sem locks ou bloat anômalo.", fonte="consultar_estatisticas_banco")
        ],
        hipotese=None,
        confianca=0.2,
        fato_novo=False,
        resumo="Banco saudável.",
    )
    llm = _LLMFalso(
        respostas_tools=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "tc_db",
                        "name": "consultar_estatisticas_banco",
                        "args": {"servico": "pagamentos-api"},
                    }
                ],
            ),
            AIMessage(content="Estatísticas do banco normais."),
        ],
        respostas_estruturadas={
            PlanoDados: [
                PlanoDados(
                    steps=[
                        "Consultar estatísticas do banco",
                        "Consultar histórico SQL de incidentes",
                    ]
                )
            ],
            DecisaoReplanejamento: [
                DecisaoReplanejamento(
                    is_complete=True,
                    updated_remaining_steps=[],
                    achado_final=achado_saudavel,
                )
            ],
        },
    )

    grafo = montar_grafo_dados(llm, ferramentas, max_steps=3)
    res = grafo.invoke(
        {
            "tarefa": Tarefa(
                worker="dados", objetivo="Checar banco", servico="pagamentos-api"
            ).model_dump()
        }
    )
    ach = Achado.model_validate(res["achado"])
    assert res["passo_atual"] == 1
    assert ach.hipotese is None
    assert len(ach.trajetoria) == 1
    assert ach.trajetoria[0].ferramenta == "consultar_estatisticas_banco"


def test_especialista_codigo_chain_sem_deploy_e_com_deploy():
    # 1) Cenário sem deploy: não chama o LLM
    fonte_sem = FonteLoja.gravada("gateway_fora")
    llm_nao_usado = _LLMFalso()
    grafo_sem = montar_grafo_codigo(llm_nao_usado, fonte_sem, github=_github_falso)
    res_sem = grafo_sem.invoke(
        {
            "tarefa": Tarefa(
                worker="codigo", objetivo="Checar deploys", servico="pagamentos-api"
            ).model_dump()
        }
    )
    ach_sem = Achado.model_validate(res_sem["achado"])
    assert ach_sem.hipotese is None
    assert ach_sem.fato_novo is False
    assert [p.ferramenta for p in ach_sem.trajetoria] == ["listar_deploys"]

    # 2) Cenário com deploy: listar_deploys -> comparar_versoes -> resumo LLM
    fonte_com = FonteLoja.gravada("pool_esgotado")
    achado_codigo = Achado(
        worker="codigo",
        fatos=[
            EvidenciaFato(
                fato="pool_max reduzido de 20 para 10 em v3.2.0", fonte="comparar_versoes"
            )
        ],
        hipotese="deploy_com_bug",
        confianca=0.85,
        fato_novo=True,
        resumo="Deploy v3.2.0 reduziu o tamanho do pool.",
    )
    llm_com = _LLMFalso(respostas_estruturadas={Achado: [achado_codigo]})
    grafo_com = montar_grafo_codigo(llm_com, fonte_com, github=_github_falso)
    res_com = grafo_com.invoke(
        {
            "tarefa": Tarefa(
                worker="codigo", objetivo="Checar deploys", servico="pedidos-api"
            ).model_dump()
        }
    )
    ach_com = Achado.model_validate(res_com["achado"])
    assert ach_com.hipotese == "deploy_com_bug"
    assert [p.ferramenta for p in ach_com.trajetoria] == ["listar_deploys", "comparar_versoes"]


def test_montar_especialistas_agent_tools_integra_os_tres():
    fonte = FonteLoja.gravada("gateway_fora")
    banco = BancoSQL(CAMINHO_DB_PADRAO)
    llm = _LLMFalso()
    tools = montar_especialistas_agent_tools(llm, fonte, banco_sql=banco, github=_github_falso)
    assert set(tools.keys()) == {"observabilidade", "dados", "codigo"}

    # Código roda sem LLM em gateway_fora
    env, ach = tools["codigo"].invoke_isolated(
        Tarefa(worker="codigo", objetivo="Checar deploys", servico="pagamentos-api")
    )
    assert env.status == "done"
    assert ach.status == "ok"
    assert ach.hipotese is None
