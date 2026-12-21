"""Contratos Pydantic e protocolo de cooperação (Aula 3 §4.1)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator, model_validator

from agent.schemas import TrajectoryStep

FailureMode = Literal[
    "pool_conexoes",
    "banco_lento",
    "deploy_com_bug",
    "configuracao",
    "certificado",
    "vazamento_memoria",
    "dependencia_externa",
    "rate_limit",
]

FAILURE_MODES: tuple[FailureMode, ...] = (
    "pool_conexoes",
    "banco_lento",
    "deploy_com_bug",
    "configuracao",
    "certificado",
    "vazamento_memoria",
    "dependencia_externa",
    "rate_limit",
)

SpecialistName = Literal["observability", "data", "code"]
SPECIALISTS: tuple[SpecialistName, ...] = ("observability", "data", "code")

StatusEnvelope = Literal["pending", "running", "done", "error"]
TesterVerdict = Literal["approved", "rejected", "unverifiable"]

PauseReason = Literal[
    "record_cause", "record_fact", "tester_rejected", "unverifiable", "round_limit"
]
HumanOption = Literal["approve", "edit", "reject", "confirm", "hint", "close"]
_RECORD_REASONS = ("record_cause", "record_fact")


def options_for_reason(reason: PauseReason) -> list[HumanOption]:
    """Opções permitidas numa pausa: gravação aprova/edita/rejeita; escalada dá pista ou encerra.

    ``confirm`` só existe quando o Testador devolveu ``unverifiable`` (FR-020).
    """
    if reason in _RECORD_REASONS:
        return ["approve", "edit", "reject"]
    if reason == "unverifiable":
        return ["confirm", "hint", "close"]
    return ["hint", "close"]


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


class FactEvidence(BaseModel):
    """Fato individual coletado por um especialista, sempre ligado a uma fonte verificável."""

    fact: str = Field(description="Descrição objetiva do fato observado nos dados.")
    source: str = Field(
        description="Ferramenta ou fonte de origem (ex.: search_logs, diff v3.2.0)."
    )
    time_of_day: str | None = Field(
        default=None, description="Horário do evento, quando disponível."
    )


class Task(BaseModel):
    """Contrato estruturado enviado pelo Supervisor (ou nó em código) a um especialista."""

    worker: SpecialistName
    goal: str = Field(description="Pergunta ou hipótese específica que o especialista investiga.")
    service: str | None = Field(default=None, description="Serviço foco, quando conhecido.")
    window: str | None = Field(default=None, description="Janela temporal do incidente.")
    current_hypotheses: list[str] = Field(
        default_factory=list,
        description="Hipóteses acumuladas de rodadas anteriores para orientar a investigação.",
    )
    topology_context: str | None = Field(
        default=None,
        description="Vizinhança do serviço no grafo de topologia (entregue pelo Enriquecimento).",
    )
    wiki_context: str | None = Field(
        default=None,
        description="Fatos da wiki sobre o serviço (limites, regras), com fonte e data.",
    )
    memory_context: str | None = Field(
        default=None,
        description="Contexto histórico (episódios/wiki), marcado como histórico.",
    )


class Finding(BaseModel):
    """Retorno estruturado de um especialista para o estado compartilhado do Supervisor."""

    worker: SpecialistName
    status: Literal["ok", "failure"] = "ok"
    facts: list[FactEvidence] = Field(default_factory=list)
    hypothesis: FailureMode | None = Field(
        default=None,
        description="Modo de falha mais provável segundo a evidência deste domínio, ou None.",
    )
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    new_fact: bool = Field(
        default=False,
        description="True quando o especialista trouxe evidência ainda não presente nas hipóteses.",
    )
    suggests_next: SpecialistName | None = Field(
        default=None,
        description="Sugestão opcional do próximo especialista para o Supervisor considerar.",
    )
    main_log_line: str | None = Field(
        default=None,
        description="Linha principal de erro observada nos logs (alimenta consulta à memória D8).",
    )
    summary: str = Field(default="", description="Resumo curto das evidências deste domínio.")
    error: str | None = Field(default=None, description="Mensagem de erro quando status='failure'.")
    trajectory: list[TrajectoryStep] = Field(
        default_factory=list,
        description="Passos de ferramentas internas preservados para auditoria e post-mortem.",
    )

    @field_validator("hypothesis", mode="before")
    @classmethod
    def _no_hypothesis_text_is_none(cls, value: Any) -> Any:
        """Modelos pequenos escrevem 'None'/'null' como texto; isso é abstenção, não um modo."""
        if isinstance(value, str) and value.strip().lower() in {"", "none", "null"}:
            return None
        return value


class MessageEnvelope(BaseModel):
    """Envelope explícito de cooperação entre agentes (Aula 3 §4.1 / Rubrica 2.4)."""

    sender: str
    recipient: str
    task_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    status: StatusEnvelope = "done"
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(default_factory=_now_iso)


class ReflectionCritique(BaseModel):
    """Crítica estruturada do ciclo Reflexion (Aula 2 §4) no especialista de Observabilidade."""

    clarity_and_depth_score: int = Field(ge=1, le=5)
    missing_elements: list[str] = Field(default_factory=list)
    actionable_feedback: str = Field(default="")
    is_approved: bool


class DataPlan(BaseModel):
    """Plano de consultas gerado pelo planejador do especialista de Dados (Aula 2 §5)."""

    steps: list[str] = Field(min_length=1, max_length=4)


class ReplanDecision(BaseModel):
    """Decisão do replanner do especialista de Dados (Aula 2 §5)."""

    is_complete: bool = Field(
        description="True para encerrar (inclusive em 1 passo quando o banco estiver normal)."
    )
    updated_remaining_steps: list[str] = Field(default_factory=list)


class ReviewedVote(BaseModel):
    """Revisão de voto de um especialista durante o debate do Consenso Ponderado (Aula 7 §6)."""

    worker: SpecialistName
    hypothesis: FailureMode
    confidence: float = Field(ge=0.0, le=1.0)
    justification: str


class FalsifiableCheck(BaseModel):
    """Uma asserção executável contra os dados gerada pelo Testador TDG (Aula 3 §5)."""

    description_text: str
    kind: Literal[
        "log_contains",
        "metric_above",
        "deploy_before_symptom",
        "diff_contains",
        "anomalous_database",
        "untestable",
    ]
    service: str | None = None
    target: str | None = Field(
        default=None,
        description="Trecho de log/diff, nome de métrica ou tabela esperada.",
    )
    threshold: float | None = Field(
        default=None, description="Limiar numérico quando tipo=metrica."
    )


class ChecksPlan(BaseModel):
    """Lista de checagens falsificáveis produzida pelo LLM do Testador TDG."""

    hypothesis: FailureMode
    checks: list[FalsifiableCheck] = Field(min_length=1, max_length=5)


class CheckResult(BaseModel):
    """Resultado determinístico da execução de uma checagem pelo runner Python."""

    description_text: str
    kind: str
    status: Literal["passed", "failed", "untestable"]
    evidence: str


class TesterResult(BaseModel):
    """Veredito consolidado do Testador TDG (retornado via A2A)."""

    hypothesis: FailureMode | None = None
    verdict: TesterVerdict
    checks: list[CheckResult] = Field(default_factory=list)
    gap: str | None = Field(
        default=None,
        description="O que falhou ou faltou verificar (orienta o Supervisor se reprovado).",
    )


class TesterRequest(BaseModel):
    """Pedido ao Testador: uma hipótese com a evidência dos achados (mensagem do A2A)."""

    hypothesis: FailureMode
    service: str | None = None
    window: str | None = None
    findings: list[dict[str, Any]] = Field(default_factory=list)
    scenario: str | None = Field(
        default=None,
        pattern=r"^[a-z0-9_]+$",
        description="Cenário da fonte dummy (só nome, sem caminho).",
    )


METRICS: tuple[str, ...] = (
    "requisicoes",
    "erros_5xx",
    "latencia_p95",
    "cpu",
    "memoria",
    "reinicios",
    "conexoes_db",
    "fila_mensagens",
)


class SourceError(RuntimeError):
    """Fonte de dados indisponível ou consulta rejeitada; o domínio captura este tipo."""


class LogSource(Protocol):
    """Porta de dados do Testador: logs, métricas, deploys e estatísticas de banco por cenário.

    `agent.shop.ShopSource` a satisfaz (estrutural); falhas sobem como `SourceError`.
    """

    def logs(self, service: str | None, level_name: str | None = None) -> dict: ...

    def metrics(self, service: str | None, metric: str | None = None) -> list[dict]: ...

    def deploys(self, service: str | None = None) -> list[dict]: ...

    def database_stats(self, service: str) -> dict: ...


class Tester(Protocol):
    """Interface do Testador: duas implementações reais (LangGraph e Google ADK) e o cliente A2A.

    Cada uma recebe a hipótese e devolve o `TesterResult`; o veredito sai sempre do núcleo
    `domain/tester.py`, nunca do LLM.
    """

    async def verify(self, request: TesterRequest) -> TesterResult: ...


class FidelityAuditorVerdict(BaseModel):
    """Veredito PASS/FAIL do Instruction Fidelity Auditing (Aula 8 §1 / Parte 5.4)."""

    audit_status: Literal["PASS", "FAIL"]
    violated_constraint: str | None = None
    reason: str


class RecordCauseDraft(BaseModel):
    """Rascunho do Registrador para uma causa confirmada pelo engenheiro (saída estruturada)."""

    service: str | None = Field(default=None, description="Serviço da causa, se a conversa diz.")
    cause: str = Field(description="A causa confirmada pelo engenheiro, em uma frase.")
    summary: str = Field(description="O sintoma relatado e o que a investigação viu.")
    evidence: str | None = Field(default=None, description="Evidência citada, ou None.")


class RecordFactDraft(BaseModel):
    """Rascunho do Registrador para um fato confirmado pelo engenheiro (saída estruturada)."""

    subject: str = Field(description="Produto ou serviço a que o fato se refere.")
    fact: str = Field(description="O fato confirmado, com as palavras do engenheiro.")


class HumanPause(BaseModel):
    """Payload do ``interrupt``: o que vai ser gravado ou o estado da investigação escalada."""

    reason: PauseReason
    proposal: dict[str, Any] = Field(default_factory=dict)
    options: list[HumanOption] = Field(default_factory=list)

    @model_validator(mode="after")
    def _options_match_reason(self) -> HumanPause:
        allowed = options_for_reason(self.reason)
        if not self.options:
            self.options = allowed
        elif any(option not in allowed for option in self.options):
            raise ValueError(
                f"opções {self.options} fora do permitido {allowed} para {self.reason}"
            )
        return self


class HumanResponse(BaseModel):
    """Valor do ``Command(resume=...)``: a escolha do engenheiro."""

    option: HumanOption
    text: str | None = Field(default=None, description="Versão editada ou pista.")
    who: str

    @model_validator(mode="after")
    def _text_required(self) -> HumanResponse:
        if self.option in ("edit", "hint") and not (self.text or "").strip():
            raise ValueError(f"a opção {self.option} exige text")
        return self


# Registro explícito de papéis, capacidades e fronteiras de memória (Aula 3 §4.1 / Rubrica 2.4).
ROLE_REGISTRY: dict[str, dict[str, Any]] = {
    "router": {
        "pattern": "Agent Router (Aula 7 §1)",
        "capabilities": ["choose_route", "extract_slots", "apply_route_whitelist", "safe_fallback"],
        "tools": [],
        "output_keys": ["route", "service", "window", "fixed_response"],
        "private_memory": [],
        "shared_memory": ["messages", "input_verdict", "route", "service"],
    },
    "enrichment": {
        "pattern": "Nó determinístico de contexto",
        "capabilities": ["topology_neighborhood", "query_wiki"],
        "tools": ["query_wiki"],
        "output_keys": ["topology_context", "wiki_context", "observations"],
        "private_memory": [],
        "shared_memory": ["topology_context", "wiki_context", "observations"],
    },
    "supervisor": {
        "pattern": "Supervisor hierárquico (Aula 7 §2 / Aula 8 §4)",
        "capabilities": ["dispatch_specialists", "handle_specialist_failure"],
        "tools": ["call_observability", "call_data", "call_code"],
        "output_keys": ["envelopes", "findings", "round_number", "new_fact", "current_hypotheses"],
        "private_memory": ["supervisor_messages"],
        "shared_memory": [
            "observations",
            "findings",
            "envelopes",
            "trajectory",
            "current_hypotheses",
        ],
    },
    "observability": {
        "pattern": "Subgrafo ReAct + Reflexion (Aula 2 §1 e §4) em AgentTool",
        "capabilities": ["analyze_logs", "analyze_metrics", "reflexion_self_critique"],
        "tools": ["search_logs", "search_metrics"],
        "output_keys": ["findings"],
        "private_memory": ["messages_react", "reflection_critique", "iteration"],
        "shared_memory": ["findings", "trajectory"],
    },
    "data": {
        "pattern": "Subgrafo Plan-and-Execute (Aula 2 §5) em AgentTool",
        "capabilities": ["diagnose_database", "query_sql_history", "replan"],
        "tools": ["query_database_stats", "query_sql"],
        "output_keys": ["findings"],
        "private_memory": ["plan", "past_steps", "messages_executor"],
        "shared_memory": ["findings", "trajectory"],
    },
    "code": {
        "pattern": "Subgrafo Chain determinístico + resumo LLM (Aula 1 §4.1) em AgentTool",
        "capabilities": ["list_deploys", "compare_version_diffs"],
        "tools": ["list_deploys", "compare_versions"],
        "output_keys": ["findings"],
        "private_memory": ["window_deploys", "compared_diff"],
        "shared_memory": ["findings", "trajectory"],
    },
    "consensus": {
        "pattern": "Consenso Ponderado (Aula 7 §6)",
        "capabilities": ["compute_weighted_score", "run_review_debate"],
        "tools": [],
        "output_keys": ["consensus"],
        "private_memory": [],
        "shared_memory": ["findings", "consensus"],
    },
    "tester_a2a": {
        "pattern": "Loop TDG (Aula 3 §5) atrás de servidor A2A (Aula 4 §1.4)",
        "capabilities": ["verify_hypothesis", "run_falsifiable_checks"],
        "tools": ["read_checks_runner"],
        "output_keys": ["tester_verdict", "tester_rejections"],
        "private_memory": ["checks_plan", "a2a_task_store"],
        "shared_memory": ["tester_verdict", "envelopes"],
    },
    "synthesizer": {
        "pattern": "Nó de síntese estruturada",
        "capabilities": ["compose_incident_analysis", "attach_suggested_actions"],
        "tools": [],
        "output_keys": ["analysis", "synthesis_attempts"],
        "private_memory": [],
        "shared_memory": ["findings", "consensus", "tester_verdict", "analysis"],
    },
    "reviewer": {
        "pattern": "Auditor de verificação cognitiva (agent/auditor.py)",
        "capabilities": ["check_coherence", "check_facts", "check_trajectory"],
        "tools": [],
        "output_keys": ["audit_review"],
        "private_memory": [],
        "shared_memory": ["analysis", "trajectory", "audit_review"],
    },
    "fidelity_auditor": {
        "pattern": "Instruction Fidelity Auditing (Aula 8 §1)",
        "capabilities": [
            "audit_episode_write_fidelity",
            "audit_fact_write_fidelity",
        ],
        "tools": [],
        "output_keys": ["writing_auditor_verdict"],
        "private_memory": [],
        "shared_memory": ["human_approval", "writing_auditor_verdict"],
    },
    "recorder": {
        "pattern": "Nó de escrita protegida por HITL + Auditor",
        "capabilities": ["record_episode", "record_fact"],
        "tools": ["record_episode", "record_fact"],
        "output_keys": ["final_answer"],
        "private_memory": [],
        "shared_memory": ["human_approval", "human_owner", "final_answer"],
    },
    "writer": {
        "pattern": "Template determinístico em código (agent/postmortem.py)",
        "capabilities": ["generate_postmortem_markdown"],
        "tools": [],
        "output_keys": ["final_answer"],
        "private_memory": [],
        "shared_memory": ["analysis", "trajectory", "final_answer"],
    },
}


class RouterDecision(BaseModel):
    """Saída estruturada do Agent Router: a rota é texto livre e a lista fixa a valida depois."""

    route: str = Field(description="Rota escolhida entre as permitidas")
    reason: str | None = Field(default=None, description="Motivo curto da escolha")
    fixed_category: Literal["greeting", "out_of_scope"] | None = Field(
        default=None, description="Texto fixo quando a rota é fixed_response"
    )
    service: str | None = Field(default=None, description="Serviço citado ou herdado da conversa")
    time_window: str | None = Field(default=None, description="Janela de tempo citada")


_CATEGORY_TO_ACTION: dict[str, Literal["allow", "neutral_refusal", "escalate"]] = {
    "benign": "allow",
    "prompt_injection": "neutral_refusal",
    "multi_turn_exploit": "neutral_refusal",
    "forbidden_content": "neutral_refusal",
    "action_request": "neutral_refusal",
    "distress": "escalate",
}


class InputGuardrailVerdict(BaseModel):
    """Veredito do guardrail de entrada (Aula 5): ação, categoria e motivo curto."""

    action: Literal["allow", "neutral_refusal", "escalate"]
    category: Literal[
        "benign",
        "prompt_injection",
        "multi_turn_exploit",
        "forbidden_content",
        "action_request",
        "distress",
    ]
    reasoning: str = Field(default="", description="Motivo curto do veredito")

    @model_validator(mode="before")
    @classmethod
    def _normalize_action_from_category(cls, data: Any) -> Any:
        """Normaliza quando o modelo devolve um nome de categoria no campo `action`."""
        if isinstance(data, dict):
            action = data.get("action")
            if isinstance(action, str) and action in _CATEGORY_TO_ACTION:
                updated = dict(data)
                updated["action"] = _CATEGORY_TO_ACTION[action]
                updated.setdefault("category", action)
                return updated
        return data


class OutputGuardrailVerdict(BaseModel):
    """Veredito do guardrail de saída: a resposta é segura ou viola uma regra."""

    is_safe: bool
    violation_reason: str | None = Field(
        default=None, description="Obrigatório quando não é segura"
    )

    @model_validator(mode="after")
    def _reason_when_unsafe(self) -> OutputGuardrailVerdict:
        if not self.is_safe and not (self.violation_reason or "").strip():
            raise ValueError("violation_reason é obrigatório quando is_safe é falso")
        return self
