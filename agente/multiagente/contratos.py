"""Contratos Pydantic, protocolo de cooperação (Aula 3 §4.1) e estado do grafo multiagente."""

from __future__ import annotations

import operator
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, TypedDict
from uuid import uuid4

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field

from agente.schemas import PassoTrajetoria

ModoDeFalha = Literal[
    "pool_conexoes",
    "banco_lento",
    "deploy_com_bug",
    "configuracao",
    "certificado",
    "vazamento_memoria",
    "dependencia_externa",
    "rate_limit",
]

MODOS_DE_FALHA: tuple[ModoDeFalha, ...] = (
    "pool_conexoes",
    "banco_lento",
    "deploy_com_bug",
    "configuracao",
    "certificado",
    "vazamento_memoria",
    "dependencia_externa",
    "rate_limit",
)

NomeEspecialista = Literal["observabilidade", "dados", "codigo"]
ESPECIALISTAS: tuple[NomeEspecialista, ...] = ("observabilidade", "dados", "codigo")

StatusEnvelope = Literal["pending", "running", "done", "error"]
VereditoTestador = Literal["aprovado", "reprovado", "nao_verificavel"]

# Matriz de autoridade no domínio (Parte 5.3 / Aula 7 §6):
# peso 1.0 no próprio domínio e 0.5 fora dele.
AUTORIDADE_DOMINIO: dict[NomeEspecialista, frozenset[str]] = {
    "dados": frozenset({"banco_lento", "pool_conexoes"}),
    "codigo": frozenset({"deploy_com_bug", "configuracao"}),
    "observabilidade": frozenset(
        {"dependencia_externa", "rate_limit", "certificado", "vazamento_memoria"}
    ),
}


def peso_autoridade(worker: NomeEspecialista, hipotese: str | None) -> float:
    """Peso de autoridade do especialista sobre um modo de falha (1.0 no domínio, 0.5 fora)."""
    if hipotese is None:
        return 0.0
    return 1.0 if hipotese in AUTORIDADE_DOMINIO[worker] else 0.5


def _agora_iso() -> str:
    return datetime.now(UTC).isoformat()


class EvidenciaFato(BaseModel):
    """Fato individual coletado por um especialista, sempre ligado a uma fonte verificável."""

    fato: str = Field(description="Descrição objetiva do fato observado nos dados.")
    fonte: str = Field(description="Ferramenta ou fonte de origem (ex.: buscar_logs, diff v3.2.0).")
    horario: str | None = Field(default=None, description="Horário do evento, quando disponível.")


class Tarefa(BaseModel):
    """Contrato estruturado enviado pelo Supervisor (ou nó em código) a um especialista."""

    worker: NomeEspecialista
    objetivo: str = Field(
        description="Pergunta ou hipótese específica que o especialista investiga."
    )
    servico: str | None = Field(default=None, description="Serviço foco, quando conhecido.")
    janela: str | None = Field(default=None, description="Janela temporal do incidente.")
    hipoteses_atuais: list[str] = Field(
        default_factory=list,
        description="Hipóteses acumuladas de rodadas anteriores para orientar a investigação.",
    )
    contexto_topologia: str | None = Field(
        default=None,
        description="Vizinhança do serviço no grafo de topologia (entregue pelo Enriquecimento).",
    )
    contexto_memoria: str | None = Field(
        default=None,
        description="Contexto histórico (episódios/wiki), marcado como histórico.",
    )


class Achado(BaseModel):
    """Retorno estruturado de um especialista para o estado compartilhado do Supervisor."""

    worker: NomeEspecialista
    status: Literal["ok", "falha"] = "ok"
    fatos: list[EvidenciaFato] = Field(default_factory=list)
    hipotese: ModoDeFalha | None = Field(
        default=None,
        description="Modo de falha mais provável segundo a evidência deste domínio, ou None.",
    )
    confianca: float = Field(default=0.0, ge=0.0, le=1.0)
    fato_novo: bool = Field(
        default=False,
        description="True quando o especialista trouxe evidência ainda não presente nas hipóteses.",
    )
    sugere_proximo: NomeEspecialista | None = Field(
        default=None,
        description="Sugestão opcional do próximo especialista para o Supervisor considerar.",
    )
    linha_log_principal: str | None = Field(
        default=None,
        description="Linha principal de erro observada nos logs (alimenta consulta à memória D8).",
    )
    resumo: str = Field(default="", description="Resumo curto das evidências deste domínio.")
    erro: str | None = Field(default=None, description="Mensagem de erro quando status='falha'.")
    trajetoria: list[PassoTrajetoria] = Field(
        default_factory=list,
        description="Passos de ferramentas internas preservados para auditoria e post-mortem.",
    )


class EnvelopeMensagem(BaseModel):
    """Envelope explícito de cooperação entre agentes (Aula 3 §4.1 / Rubrica 2.4)."""

    sender: str
    recipient: str
    task_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    status: StatusEnvelope = "done"
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(default_factory=_agora_iso)


class ReflectionCritique(BaseModel):
    """Crítica estruturada do ciclo Reflexion (Aula 2 §4) no especialista de Observabilidade."""

    clarity_and_depth_score: int = Field(ge=1, le=5)
    missing_elements: list[str] = Field(default_factory=list)
    actionable_feedback: str = Field(default="")
    is_approved: bool


class PlanoDados(BaseModel):
    """Plano de consultas gerado pelo planejador do especialista de Dados (Aula 2 §5)."""

    steps: list[str] = Field(min_length=1, max_length=4)


class DecisaoReplanejamento(BaseModel):
    """Decisão do replanner do especialista de Dados (Aula 2 §5)."""

    is_complete: bool = Field(
        description="True para encerrar (inclusive em 1 passo quando o banco estiver normal)."
    )
    updated_remaining_steps: list[str] = Field(default_factory=list)
    achado_final: Achado | None = None


class VotoRevisado(BaseModel):
    """Revisão de voto de um especialista durante o debate do Consenso Ponderado (Aula 7 §6)."""

    worker: NomeEspecialista
    hipotese: ModoDeFalha
    confianca: float = Field(ge=0.0, le=1.0)
    justificativa: str


class ChecagemFalsificavel(BaseModel):
    """Uma asserção executável contra os dados gerada pelo Testador TDG (Aula 3 §5)."""

    descricao: str
    tipo: Literal[
        "log_contem",
        "metrica_acima",
        "deploy_antes_sintoma",
        "diff_contem",
        "banco_anomalo",
        "nao_testavel",
    ]
    servico: str | None = None
    alvo: str | None = Field(
        default=None,
        description="Trecho de log/diff, nome de métrica ou tabela esperada.",
    )
    limiar: float | None = Field(default=None, description="Limiar numérico quando tipo=metrica.")


class PlanoChecagens(BaseModel):
    """Lista de checagens falsificáveis produzida pelo LLM do Testador TDG."""

    hipotese: ModoDeFalha
    checagens: list[ChecagemFalsificavel] = Field(min_length=1, max_length=5)


class ResultadoChecagem(BaseModel):
    """Resultado determinístico da execução de uma checagem pelo runner Python."""

    descricao: str
    tipo: str
    status: Literal["passou", "falhou", "nao_testavel"]
    evidencia: str


class ResultadoTestador(BaseModel):
    """Veredito consolidado do Testador TDG (retornado via A2A)."""

    hipotese: ModoDeFalha
    veredito: VereditoTestador
    checagens: list[ResultadoChecagem] = Field(default_factory=list)
    lacuna: str | None = Field(
        default=None,
        description="O que falhou ou faltou verificar (orienta o Supervisor se reprovado).",
    )


class VereditoAuditorFidelidade(BaseModel):
    """Veredito PASS/FAIL do Instruction Fidelity Auditing (Aula 8 §1 / Parte 5.4)."""

    audit_status: Literal["PASS", "FAIL"]
    violated_constraint: str | None = None
    reason: str


# Registro explícito de papéis, capacidades e fronteiras de memória (Aula 3 §4.1 / Rubrica 2.4).
REGISTRO_PAPEIS: dict[str, dict[str, Any]] = {
    "router": {
        "padrao": "Agent Router (Aula 7 §1)",
        "capabilities": ["classificar_intencao", "aplicar_whitelist_rotas", "fallback_seguro"],
        "tools": [],
        "output_keys": ["nlu", "rota", "servico", "resposta_fixa"],
        "memoria_privada": [],
        "memoria_compartilhada": ["messages", "nlu", "rota", "servico"],
    },
    "enriquecimento": {
        "padrao": "Nó determinístico de contexto",
        "capabilities": ["vizinhanca_topologia", "consultar_wiki"],
        "tools": ["consultar_wiki"],
        "output_keys": ["contexto_topologia", "contexto_wiki", "observacoes"],
        "memoria_privada": [],
        "memoria_compartilhada": ["contexto_topologia", "contexto_wiki", "observacoes"],
    },
    "supervisor": {
        "padrao": "Supervisor hierárquico (Aula 7 §2 / Aula 8 §4)",
        "capabilities": ["despachar_especialistas", "tratar_falha_especialista"],
        "tools": ["chamar_observabilidade", "chamar_dados", "chamar_codigo"],
        "output_keys": ["envelopes", "achados", "rodada", "fato_novo", "hipoteses_atuais"],
        "memoria_privada": ["mensagens_supervisor"],
        "memoria_compartilhada": [
            "observacoes",
            "achados",
            "envelopes",
            "trajetoria",
            "hipoteses_atuais",
        ],
    },
    "observabilidade": {
        "padrao": "Subgrafo ReAct + Reflexion (Aula 2 §1 e §4) em AgentTool",
        "capabilities": ["analisar_logs", "analisar_metricas", "autocritica_reflexion"],
        "tools": ["buscar_logs", "buscar_metricas"],
        "output_keys": ["achado"],
        "memoria_privada": ["messages_react", "reflection_critique", "iteration"],
        "memoria_compartilhada": ["achados", "trajetoria"],
    },
    "dados": {
        "padrao": "Subgrafo Plan-and-Execute (Aula 2 §5) em AgentTool",
        "capabilities": ["diagnosticar_banco", "consultar_historico_sql", "replanejar"],
        "tools": ["consultar_estatisticas_banco", "consultar_sql"],
        "output_keys": ["achado"],
        "memoria_privada": ["plan", "past_steps", "messages_executor"],
        "memoria_compartilhada": ["achados", "trajetoria"],
    },
    "codigo": {
        "padrao": "Subgrafo Chain determinístico + resumo LLM (Aula 1 §4.1) em AgentTool",
        "capabilities": ["listar_deploys", "comparar_diff_versoes"],
        "tools": ["listar_deploys", "comparar_versoes"],
        "output_keys": ["achado"],
        "memoria_privada": ["deploys_janela", "diff_comparado"],
        "memoria_compartilhada": ["achados", "trajetoria"],
    },
    "consenso": {
        "padrao": "Consenso Ponderado (Aula 7 §6)",
        "capabilities": ["calcular_placar_ponderado", "conduzir_debate_revisao"],
        "tools": [],
        "output_keys": ["consenso"],
        "memoria_privada": [],
        "memoria_compartilhada": ["achados", "consenso"],
    },
    "testador_a2a": {
        "padrao": "Loop TDG (Aula 3 §5) atrás de servidor A2A (Aula 4 §1.4)",
        "capabilities": ["verificar_hipotese", "executar_checagens_falsificaveis"],
        "tools": ["runner_checagens_leitura"],
        "output_keys": ["veredito_testador", "reprovacoes_testador"],
        "memoria_privada": ["plano_checagens", "a2a_task_store"],
        "memoria_compartilhada": ["veredito_testador", "envelopes"],
    },
    "sintetizador": {
        "padrao": "Nó de síntese estruturada",
        "capabilities": ["compor_analise_incidente", "anexar_acoes_sugeridas"],
        "tools": [],
        "output_keys": ["analise", "tentativas_sintese"],
        "memoria_privada": [],
        "memoria_compartilhada": ["achados", "consenso", "veredito_testador", "analise"],
    },
    "revisor": {
        "padrao": "Auditor de verificação cognitiva (agente/auditor.py)",
        "capabilities": ["checar_coerencia", "checar_fatos", "checar_trajetoria"],
        "tools": [],
        "output_keys": ["auditoria_revisao"],
        "memoria_privada": [],
        "memoria_compartilhada": ["analise", "trajetoria", "auditoria_revisao"],
    },
    "auditor_fidelidade": {
        "padrao": "Instruction Fidelity Auditing (Aula 8 §1)",
        "capabilities": [
            "auditar_fidelidade_gravacao_episodio",
            "auditar_fidelidade_gravacao_fato",
        ],
        "tools": [],
        "output_keys": ["veredito_auditor_escrita"],
        "memoria_privada": [],
        "memoria_compartilhada": ["aprovacao_humana", "veredito_auditor_escrita"],
    },
    "registrador": {
        "padrao": "Nó de escrita protegida por HITL + Auditor",
        "capabilities": ["gravar_episodio", "gravar_fato"],
        "tools": ["gravar_episodio", "gravar_fato"],
        "output_keys": ["resposta_final"],
        "memoria_privada": [],
        "memoria_compartilhada": ["aprovacao_humana", "human_owner", "resposta_final"],
    },
    "redator": {
        "padrao": "Template determinístico em código (agente/postmortem.py)",
        "capabilities": ["gerar_postmortem_markdown"],
        "tools": [],
        "output_keys": ["resposta_final"],
        "memoria_privada": [],
        "memoria_compartilhada": ["analise", "trajetoria", "resposta_final"],
    },
}


class EstadoMultiagente(TypedDict, total=False):
    """Estado compartilhado do StateGraph do topo (serializável para checkpointer e HITL)."""

    # Memória de curto prazo (checkpointer) + janela gerenciada por trimming/filtering
    messages: Annotated[list[BaseMessage], add_messages]
    mensagens_filtradas: list[BaseMessage]
    # Decisão D2: observações essenciais ficam fora do corte de trimming
    observacoes: Annotated[list[str], operator.add]

    # Entrada e barreiras / roteamento
    mensagem_original: str
    mensagem_mascarada: str
    nlu: dict[str, Any] | None
    rota: str
    servico: str | None
    janela: str | None
    resposta_fixa: dict[str, Any] | None

    # Contexto (Enriquecimento + Memória após 1º achado da Observabilidade)
    contexto_topologia: str
    contexto_wiki: str
    contexto_memoria: str
    memoria_consultada: bool

    # Coordenação da investigação (Supervisor + Especialistas + Consenso + Testador)
    mensagens_supervisor: Annotated[list[BaseMessage], add_messages]
    envelopes: Annotated[list[dict[str, Any]], operator.add]
    achados: Annotated[list[dict[str, Any]], operator.add]
    trajetoria: Annotated[list[dict[str, Any]], operator.add]
    rodada: int
    max_rodadas: int
    especialistas_executados: list[str]
    fato_novo: bool
    hipoteses_atuais: list[str]

    consenso: dict[str, Any] | None
    veredito_testador: dict[str, Any] | None
    reprovacoes_testador: int
    pista_humana: str | None
    pista_usada: bool
    inconclusivo: bool

    # Síntese e revisão
    analise: dict[str, Any] | None
    auditoria_revisao: dict[str, Any] | None
    tentativas_sintese: int
    nao_revisada: bool

    # Escrita protegida (HITL + Auditor PASS/FAIL) e saída final
    human_owner: str
    aprovacao_humana: dict[str, Any] | None
    veredito_auditor_escrita: dict[str, Any] | None
    resposta_final: str
