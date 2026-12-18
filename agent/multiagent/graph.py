"""Estado do grafo do topo; montar_grafo vem depois."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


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
