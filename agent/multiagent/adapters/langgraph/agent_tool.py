"""Padrão AgentTool (Aula 8 §4 / Rubrica 5.5): encapsula especialistas com isolamento de falhas.

Cada especialista (subgrafo compilado com estado privado) é embrulhado por `AgentTool`:
- `invoke_isolated(tarefa)`: executa em contexto privado, captura qualquer exceção e devolve
  `(envelope de ida, envelope de volta, Finding)` com o mesmo `task_id` nos dois envelopes; a falha
  vira `Finding(status="failure")`, sem derrubar o grafo do Supervisor;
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
        task_id: str | None = None,
    ) -> tuple[MessageEnvelope, MessageEnvelope, Finding]:
        """Executa o especialista isolado; devolve envelope de ida, de volta e o achado.

        Os dois envelopes compartilham o `task_id` (recebido ou gerado aqui). Qualquer exceção
        do executor vira `Finding(status='failure')`.
        """
        request = MessageEnvelope(
            sender=sender,
            recipient=self.worker,
            status="pending",
            payload=task.model_dump(mode="json"),
            **({"task_id": task_id} if task_id else {}),
        )
        finding = self._execute_isolated(task)
        reply = MessageEnvelope(
            sender=self.worker,
            recipient=sender,
            task_id=request.task_id,
            status="error" if finding.status == "failure" else "done",
            payload=finding.model_dump(mode="json"),
        )
        return request, reply, finding

    def _execute_isolated(self, task: Task) -> Finding:
        try:
            finding = self.executor(task)
            if not isinstance(finding, Finding):
                finding = Finding.model_validate(finding)
            return finding
        except Exception as error:  # noqa: BLE001 - isolamento explícito do padrão AgentTool
            return Finding(
                worker=self.worker,
                status="failure",
                facts=[],
                hypothesis=None,
                confidence=0.0,
                new_fact=False,
                summary=f"Especialista '{self.worker}' falhou durante a investigação.",
                error=f"{type(error).__name__}: {error}",
            )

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
            _, reply, _ = self.invoke_isolated(task)
            return reply.model_dump_json()

        return StructuredTool.from_function(
            func=_execute_tool,
            name=self.tool_name,
            description=self.description_text,
            args_schema=AgentToolInput,
        )
