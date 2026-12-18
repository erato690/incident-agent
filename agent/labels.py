"""Rótulos em português dos valores internos (em inglês) que aparecem para o engenheiro."""

MODERATION_LABEL = {"ok": "ok", "warning": "aviso", "flagged": "sinalizada", "skipped": "pulada"}
RISK_LABEL = {"low": "baixo", "medium": "medio", "high": "alto"}
SOURCE_LABEL = {"documentation": "documentacao", "user": "usuario", "incident": "incidente"}
VERDICT_LABEL = {"supports": "apoia", "refutes": "refuta", "neutral": "neutra"}


def label(mapping: dict[str, str], value: str) -> str:
    """Rótulo em português do valor interno; valor desconhecido passa como está."""
    return mapping.get(value, value)


FALLACY_LABEL = {
    "deploy_after_symptom": "deploy_posterior_ao_sintoma",
    "symptom_as_cause": "sintoma_como_causa",
    "premise_conclusion_contradiction": "contradicao_premissa_conclusao",
    "calculation_error": "erro_de_calculo",
    "scope_violation": "violacao_de_escopo",
    "none": "nenhuma",
}

TECHNIQUE_STATUS_LABEL = {"ok": "ok", "failure": "falha", "not_applicable": "nao_se_aplica"}
