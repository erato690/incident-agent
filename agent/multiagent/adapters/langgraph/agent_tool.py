"""Padrão AgentTool (Aula 8 §4 / Rubrica 5.5): encapsula especialistas com isolamento de falhas.

Cada especialista (subgrafo compilado com estado privado) é embrulhado por `AgentTool`:
- `invoke_isolated(tarefa)`: executa em contexto privado, captura qualquer exceção e devolve
  `(MessageEnvelope, Finding)` com `status="failure"`, sem derrubar o grafo do Supervisor;
- `as_tool()`: expõe o especialista ao `llm.bind_tools(...)` do Supervisor com argumentos
  estritamente de domínio (metadados do envelope nunca vazam para o LLM).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from agent.multiagent.contracts import (
    Finding,
    MessageEnvelope,
    SpecialistName,
    Task,
)


class AgentToolInput(BaseModel):
    """Argumentos expostos ao Supervisor via `bind_tools` (somente domínio, sem envelope)."""

    goal: str = Field(
        description="Pergunta ou hipótese específica que o especialista deve investigar."
    )
    service: str | None = Field(
        default=None,
        description="Nome do serviço afetado, quando conhecido (ex.: pedidos-api).",
    )
    window: str | None = Field(
        default=None,
        description="Janela temporal do incidente, quando conhecida.",
    )


@dataclass
class AgentTool:
    """Encapsula um especialista com estado privado e isolamento determinístico de falhas."""

    worker: SpecialistName
    tool_name: str
    description_text: str
    executor: Callable[[Task], Finding]

    def invoke_isolated(
        self,
        task: Task,
        *,
        sender: str = "supervisor",
    ) -> tuple[MessageEnvelope, Finding]:
        """Executa o especialista isolado; qualquer exceção vira `Finding(status='failure')`."""
        try:
            finding = self.executor(task)
            if not isinstance(finding, Finding):
                finding = Finding.model_validate(finding)
            envelope = MessageEnvelope(
                sender=self.worker,
                recipient=sender,
                status="error" if finding.status == "failure" else "done",
                payload=finding.model_dump(mode="json"),
            )
            return envelope, finding
        except Exception as error:  # noqa: BLE001 - isolamento explícito do padrão AgentTool
            failure_finding = Finding(
                worker=self.worker,
                status="failure",
                facts=[],
                hypothesis=None,
                confidence=0.0,
                new_fact=False,
                summary=f"Especialista '{self.worker}' falhou durante a investigação.",
                error=f"{type(error).__name__}: {error}",
            )
            envelope = MessageEnvelope(
                sender=self.worker,
                recipient=sender,
                status="error",
                payload=failure_finding.model_dump(mode="json"),
            )
            return envelope, failure_finding

    def build_task(
        self,
        args: Mapping[str, Any],
        *,
        current_hypotheses: Sequence[str] = (),
        topology_context: str | None = None,
        wiki_context: str | None = None,
        memory_context: str | None = None,
    ) -> Task:
        """Monta a `Task` com os argumentos do Supervisor e o contexto vindo do estado."""
        data = AgentToolInput.model_validate(dict(args))
        return Task(
            worker=self.worker,
            goal=data.goal,
            service=data.service,
            window=data.window,
            current_hypotheses=list(current_hypotheses),
            topology_context=topology_context or None,
            wiki_context=wiki_context or None,
            memory_context=memory_context or None,
        )

    def as_tool(self) -> StructuredTool:
        """Expõe o especialista como `StructuredTool` compatível com `llm.bind_tools(...)`."""

        def _execute_tool(
            goal: str,
            service: str | None = None,
            window: str | None = None,
        ) -> str:
            task = self.build_task({"goal": goal, "service": service, "window": window})
            envelope, _ = self.invoke_isolated(task)
            return envelope.model_dump_json()

        return StructuredTool.from_function(
            func=_execute_tool,
            name=self.tool_name,
            description=self.description_text,
            args_schema=AgentToolInput,
        )
