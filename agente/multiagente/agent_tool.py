"""Padrão AgentTool (Aula 8 §4 / Rubrica 5.5): encapsula especialistas com isolamento de falhas.

Cada especialista (subgrafo compilado com estado privado) é embrulhado por `AgentTool`:
- `invoke_isolated(tarefa)`: executa em contexto privado, captura qualquer exceção e devolve
  `(EnvelopeMensagem, Achado)` com `status="falha"`, sem derrubar o grafo do Supervisor;
- `as_tool()`: expõe o especialista ao `llm.bind_tools(...)` do Supervisor com argumentos
  estritamente de domínio (metadados do envelope nunca vazam para o LLM).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from agente.multiagente.contratos import (
    Achado,
    EnvelopeMensagem,
    NomeEspecialista,
    Tarefa,
)


class EntradaAgentTool(BaseModel):
    """Argumentos expostos ao Supervisor via `bind_tools` (somente domínio, sem envelope)."""

    objetivo: str = Field(
        description="Pergunta ou hipótese específica que o especialista deve investigar."
    )
    servico: str | None = Field(
        default=None,
        description="Nome do serviço afetado, quando conhecido (ex.: pedidos-api).",
    )
    janela: str | None = Field(
        default=None,
        description="Janela temporal do incidente, quando conhecida.",
    )


@dataclass
class AgentTool:
    """Encapsula um especialista com estado privado e isolamento determinístico de falhas."""

    worker: NomeEspecialista
    nome_tool: str
    descricao: str
    executor: Callable[[Tarefa], Achado]

    def invoke_isolated(
        self,
        tarefa: Tarefa,
        *,
        sender: str = "supervisor",
    ) -> tuple[EnvelopeMensagem, Achado]:
        """Executa o especialista isolado; qualquer exceção vira `Achado(status='falha')`."""
        try:
            achado = self.executor(tarefa)
            if not isinstance(achado, Achado):
                achado = Achado.model_validate(achado)
            envelope = EnvelopeMensagem(
                sender=self.worker,
                recipient=sender,
                status="error" if achado.status == "falha" else "done",
                payload=achado.model_dump(mode="json"),
            )
            return envelope, achado
        except Exception as erro:  # noqa: BLE001 - isolamento explícito do padrão AgentTool
            achado_falha = Achado(
                worker=self.worker,
                status="falha",
                fatos=[],
                hipotese=None,
                confianca=0.0,
                fato_novo=False,
                resumo=f"Especialista '{self.worker}' falhou durante a investigação.",
                erro=f"{type(erro).__name__}: {erro}",
            )
            envelope = EnvelopeMensagem(
                sender=self.worker,
                recipient=sender,
                status="error",
                payload=achado_falha.model_dump(mode="json"),
            )
            return envelope, achado_falha

    def as_tool(self) -> StructuredTool:
        """Expõe o especialista como `StructuredTool` compatível com `llm.bind_tools(...)`."""

        def _executar_tool(
            objetivo: str,
            servico: str | None = None,
            janela: str | None = None,
        ) -> str:
            tarefa = Tarefa(
                worker=self.worker,
                objetivo=objetivo,
                servico=servico,
                janela=janela,
            )
            envelope, _ = self.invoke_isolated(tarefa)
            return envelope.model_dump_json()

        return StructuredTool.from_function(
            func=_executar_tool,
            name=self.nome_tool,
            description=self.descricao,
            args_schema=EntradaAgentTool,
        )
