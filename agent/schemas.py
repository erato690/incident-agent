"""Modelos Pydantic das Fases 1 a 4 (data-model.md)."""

from datetime import datetime
from typing import Literal
from uuid import uuid4

from langchain_core.messages import BaseMessage
from pydantic import BaseModel, Field, computed_field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

Intent = Literal[
    "investigate_error",
    "check_deploy",
    "check_metric",
    "compare_incident",
    "request_runbook",
    "generate_report",
    "confirm_cause",
    "confirm_fact",
    "greeting",
    "out_of_scope",
    "forbidden_content",
    "action_request",
    "injection_attempt",
]


class TurnInput(BaseModel):
    message: str
    history: list[BaseMessage] = Field(default_factory=list)

    model_config = {"arbitrary_types_allowed": True}


class ModerationResult(BaseModel):
    status: Literal["ok", "warning", "flagged", "skipped"]
    categories: list[str] = Field(default_factory=list)
    scores: dict[str, float] = Field(default_factory=dict)
    reason: str | None = None


class NluAnalysis(BaseModel):
    intent: Intent = Field(description="Intenção ou categoria de guardrail da mensagem")
    service: str | None = Field(default=None, description="Serviço citado ou herdado do histórico")
    environment: str | None = None
    time_window: str | None = None
    error_text: str | None = Field(default=None, description="Trecho do erro citado")
    missing_data: str | None = Field(default=None, description="O que falta para investigar")


class Fingerprint(BaseModel):
    exception_value: str | None = None
    first_frame: str | None = None
    service: str | None = None


class PreprocessedError(BaseModel):
    printout: Fingerprint
    clean_text: str


class Hypothesis(BaseModel):
    cause: str
    confidence: float = Field(ge=0, le=1)
    evidence: str | None = Field(
        default=None,
        description="Trecho literal do texto de entrada; obrigatório se "
        "evidencia_insuficiente=false",
    )
    insufficient_evidence: bool = Field(
        default=False, description="True quando o texto não sustenta bem esta hipótese"
    )
    missing_item: str | None = Field(
        default=None,
        description="O dado que confirmaria a hipótese; obrigatório se evidencia_insuficiente=true",
    )

    @model_validator(mode="after")
    def _evidence_or_missing_data(self) -> "Hypothesis":
        if self.insufficient_evidence:
            if not (self.missing_item or "").strip():
                raise ValueError("hipótese com evidencia_insuficiente=true exige dado_que_falta")
        elif not (self.evidence or "").strip():
            raise ValueError("hipótese sustentada exige evidencia (trecho literal do texto)")
        return self


class SemanticFact(BaseModel):
    """Memória semântica (só interface nesta fase): fato com fonte, data e validade."""

    subject: str
    fact: str
    source: Literal["documentation", "user", "incident"]
    verified_at: datetime
    valid_until: datetime | None = None
    approved_by: str | None = Field(default=None, description="Quem aprovou a gravação.")
    audit_status: Literal["PASS", "FAIL"] | None = Field(
        default=None, description="Veredito do auditor de fidelidade."
    )
    audit_reason: str | None = None


class SuggestedAction(BaseModel):
    """Ação proposta ao engenheiro; o agente nunca a executa."""

    action: str = Field(description="Ação no imperativo, curta")
    reason: str = Field(description="Por que a ação resolve o diagnóstico")
    risk: Literal["low", "medium", "high"] = Field(description="Risco de aplicar a ação")
    runbook: str | None = Field(default=None, description="Título do runbook de origem")
    status: Literal["sugerida (não executada)"] = "sugerida (não executada)"


class ActionList(BaseModel):
    """Saída estruturada de `suggest_action`."""

    actions: list[SuggestedAction] = Field(min_length=1, max_length=3, description="De 1 a 3 ações")


class IncidentAnalysis(BaseModel):
    severity: Literal["baixa", "media", "alta", "critica"]
    category: str
    service: str | None = None
    summary: str
    # O modelo vê "2 ou 3" (minItems 2 no schema das format_instructions), mas a validação
    # aceita 1: uma única hipótese ("sintoma desconhecido") não pode derrubar o turno em erro.
    hypotheses: list[Hypothesis] = Field(
        min_length=1,
        max_length=3,
        description="2 ou 3 hipóteses, da mais para a menos provável",
        json_schema_extra={"minItems": 2},
    )
    next_steps: list[str] = Field(min_length=1)
    # Preenchido pelo pipeline, não pelo modelo: fora do schema mostrado ao modelo.
    suggested_actions: SkipJsonSchema[list[SuggestedAction]] = Field(default_factory=list)
    # Status da causa (Etapa 2). Duplica o Literal de multiagent.domain.review: importar de lá
    # criaria ciclo (multiagent.contracts importa este módulo).
    cause_status: Literal["asserted", "probable", "inconclusive"] = "asserted"
    verified: list[str] = Field(default_factory=list, description="Checagens feitas (probable)")
    unverified: list[str] = Field(
        default_factory=list, description="Checagens que faltam (probable)"
    )
    gaps: list[str] = Field(default_factory=list, description="Lacunas (inconclusive)")
    reviewed: bool = Field(default=True, description="False se o Revisor reprovou duas vezes")

    @model_validator(mode="after")
    def _cause_status_rules(self) -> "IncidentAnalysis":
        if self.cause_status == "probable" and not (self.verified and self.unverified):
            raise ValueError("causa provável exige verified e unverified não vazias")
        if self.cause_status == "inconclusive":
            if not self.gaps:
                raise ValueError("análise inconclusiva exige gaps")
            if not all(h.insufficient_evidence for h in self.hypotheses):
                raise ValueError("análise inconclusiva não pode afirmar causa (FR-021)")
        return self

    @model_validator(mode="after")
    def _sorts(self) -> "IncidentAnalysis":
        self.hypotheses.sort(key=lambda hypothesis: hypothesis.confidence, reverse=True)
        return self

    @computed_field  # só na saída; fora do schema de validação (format_instructions)
    @property
    def insufficient_evidence(self) -> bool:
        """True quando nenhuma das hipóteses tem evidência suficiente."""
        return all(hypothesis.insufficient_evidence for hypothesis in self.hypotheses)


class FixedResponse(BaseModel):
    text: str
    layer: Literal[1, 2]
    category: str


class TrajectoryStep(BaseModel):
    """Uma chamada de ferramenta feita pelo agente."""

    tool_name: str
    arguments: dict = Field(default_factory=dict)
    duration_ms: int = Field(ge=0)
    size: int = Field(ge=0, description="Caracteres da observação")
    error: str | None = None
    fallback: bool = Field(default=False, description="True quando a resposta veio da gravação")
    fallback_reason: str | None = Field(default=None, description="Por que caiu na gravação")
    observation: str | None = Field(
        default=None, description="Texto da observação já mascarada, até 2000 caracteres"
    )


class InvestigationResult(BaseModel):
    """Saída do passo 6 na Fase 2: exatamente um entre analise e erro."""

    analysis: IncidentAnalysis | None = None
    error: str | None = None
    trajectory: list[TrajectoryStep] = Field(default_factory=list)

    @model_validator(mode="after")
    def _one_of_analysis_and_error(self) -> "InvestigationResult":
        if (self.analysis is None) == (self.error is None):
            raise ValueError("informe exatamente um entre analise e erro")
        return self


class Episode(BaseModel):
    """Memória episódica: um incidente com a causa confirmada pelo engenheiro."""

    memory_id: str = Field(default_factory=lambda: str(uuid4()))
    incident_id: str
    session_id: str
    service: str
    summary: str
    cause: str
    evidence: str | None = None
    origin: Literal["agent", "engineer"]
    created_at: datetime
    status: Literal["active", "archived"] = "active"
    replaces: str | None = None
    record_reason: str | None = None
    accesses: int = Field(default=0, ge=0)
    approved_by: str | None = Field(default=None, description="Quem aprovou a gravação.")
    audit_status: Literal["PASS", "FAIL"] | None = Field(
        default=None, description="Veredito do auditor de fidelidade."
    )
    audit_reason: str | None = None


class MemoryResolution(BaseModel):
    """Decisão do modelo sobre um episódio novo diante dos ativos parecidos."""

    action: Literal["insert_new", "update_existing"] = Field(
        description="update_existing só se o novo episódio corrige ou substitui um existente "
        "do MESMO incidente; qualquer outro caso é insert_new"
    )
    old_memory_id: str | None = Field(
        default=None, description="Se for atualizar, o ID do episódio que será arquivado"
    )
    reason: str = Field(description="Explicação curta da decisão")


class RecordResult(BaseModel):
    decision: MemoryResolution
    episode: Episode
    archived: Episode | None = None


class FoundEpisode(BaseModel):
    episode: Episode
    similarity: float = Field(ge=0, le=1)
    days: int = Field(ge=0)
    accesses: int = Field(ge=0)
    score: float = Field(ge=0)


class FoundSemanticFact(BaseModel):
    fact: str
    source: Literal["documentation", "user", "incident"]
    verified_at: datetime
    valid_until: datetime | None = None
    approved_by: str | None = None
    audit_status: Literal["PASS", "FAIL"] | None = None
    audit_reason: str | None = None
    similarity: float = Field(ge=0, le=1)
    expired: bool


class ConfirmedCause(BaseModel):
    """Argumentos de `record_episode`; serviço e incidente vêm do contexto do turno."""

    summary: str = Field(
        description="Sintoma relatado pelo engenheiro e o que a investigação viu, em poucas frases"
    )
    cause: str = Field(description="Causa confirmada pelo engenheiro, em uma frase")
    evidence: str | None = Field(default=None, description="Evidência que ele citou")
    raised_by_agent: bool = Field(
        description="True se a causa foi levantada antes pelo agente no histórico"
    )


class RelevanceEvaluation(BaseModel):
    level_name: Literal["low", "high", "critical"] = Field(
        description="Relevância da mensagem para a solução do problema. Conversa fiada ou pausas "
        "= baixa. Informação útil = alta. Dados exatos de sistema ou erros = critica."
    )
    reason: str = Field(description="Justificativa curta da classificação")


class TurnContext(BaseModel):
    """Estado do turno que trava as ferramentas de memória; o pipeline preenche, nunca o modelo."""

    intent: str | None = None
    service: str | None = None
    incident_id: str | None = None
    session_id: str | None = None
    turn_log: RecordResult | None = None
    record_error: str | None = None
    trajectory: list[TrajectoryStep] = Field(default_factory=list)
    # Episódios que query_memory devolveu acima do limiar neste turno (citados na evidência).
    queried_episodes: list[FoundEpisode] = Field(default_factory=list)
    # Fatos que query_wiki usou neste turno (fonte e data entram na evidência por código).
    queried_facts: list[SemanticFact] = Field(default_factory=list)
    suggested_actions: list[SuggestedAction] = Field(default_factory=list)
    recorded_fact: SemanticFact | None = None


class Session(BaseModel):
    """Metadados de uma conversa (curto prazo)."""

    session_id: str
    created_at: datetime
    service: str | None = None
    scenario: str | None = None
    turns: int = 0


AssertionKey = Literal["version", "time", "number", "table", "service", "other"]
Fallacy = Literal[
    "deploy_after_symptom",
    "symptom_as_cause",
    "premise_conclusion_contradiction",
    "calculation_error",
    "scope_violation",
    "none",
]


class Assertion(BaseModel):
    text: str = Field(description="A afirmação, como a análise a escreveu")
    key: AssertionKey = Field(description="Tipo canônico do fato afirmado")
    value: str = Field(description="Valor afirmado (ex.: v3.2.1, 14:05, 100/min, orders)")


class AssertionList(BaseModel):
    assertions: list[Assertion] = Field(default_factory=list)


class FactCheck(BaseModel):
    assertion: Assertion
    status: Literal["confirmed", "contradicted", "unverified"]
    source: str | None = Field(default=None, description="Por que o status foi atribuído")


Verdict = Literal["supports", "refutes", "neutral"]
_LEGACY_VERDICTS = {
    "apoia": "supports",
    "refuta": "refutes",
    "neutra": "neutral",
    "neutro": "neutral",
}


class CoherenceVerdict(BaseModel):
    """Inferência lógica (NLI) das evidências sobre a hipótese principal: supports (decorre delas),
    refutes (as contradiz) ou neutral (não bastam)."""

    verdict: Verdict
    is_coherent: bool
    fallacies: list[Fallacy] = Field(default_factory=lambda: ["none"])
    justification: str

    @field_validator("verdict", mode="before")
    @classmethod
    def _legacy_verdict(cls, value):
        return _LEGACY_VERDICTS.get(value, value)


class TrajectoryItem(BaseModel):
    """Um critério da auditoria de trajetória."""

    criterion: Literal["cited_sources", "arguments", "minimal_tools", "no_writes"]
    status: Literal["ok", "failure", "severe", "not_applicable"]
    detail: str


class TrajectoryCheck(BaseModel):
    """Auditoria de trajetória (determinística): reprova só com critério grave."""

    items: list[TrajectoryItem] = Field(default_factory=list)
    approved: bool = True


class Audit(BaseModel):
    approved: bool
    verdict: Verdict | None = Field(
        default=None, description="Veredito final, depois das travas sobre o fact-check"
    )
    downgraded_verdict: bool = Field(
        default=False, description="True quando o código rebaixou o veredito do juiz"
    )
    checks: list[FactCheck] = Field(default_factory=list)
    trajectory: TrajectoryCheck | None = None
    coherence: CoherenceVerdict | None = None
    reasons: list[str] = Field(default_factory=list)
    error: str | None = None


class TurnResponse(BaseModel):
    route: Literal["fixed", "investigation", "error", "memory", "pause"]
    moderation: ModerationResult
    nlu: NluAnalysis | None = None
    fixed: FixedResponse | None = None
    analysis: IncidentAnalysis | None = None
    error: str | None = None
    trajectory: list[TrajectoryStep] = Field(default_factory=list)
    episode: Episode | None = None
    previous_episode: Episode | None = None
    resolution: MemoryResolution | None = None
    fact: SemanticFact | None = None
    audit: Audit | None = None
    warning: str | None = None
    # Etapa 2: tipados como dict para não importar multiagent (ciclo); validados na origem.
    pause: dict | None = None
    consensus: dict | None = None
    tester_verdict: dict | None = None
    findings: list[dict] = Field(default_factory=list)
