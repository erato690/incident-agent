"""Regras do Agent Router: lista fixa de rotas, compatibilidade com a intenção e fallback."""

from typing import Literal

Route = Literal["investigate", "record_cause", "record_fact", "generate_report", "fixed_response"]

ROUTES: tuple[Route, ...] = (
    "investigate",
    "record_cause",
    "record_fact",
    "generate_report",
    "fixed_response",
)
FALLBACK_ROUTE: Route = "fixed_response"
FALLBACK_CATEGORY = "out_of_scope"
# Intenções que sempre recebem resposta fixa: o Router nem é consultado.
FIXED_INTENTS = frozenset(
    {"greeting", "out_of_scope", "forbidden_content", "action_request", "injection_attempt"}
)
INVESTIGATION_INTENTS = frozenset(
    {"investigate_error", "check_deploy", "check_metric", "compare_incident", "request_runbook"}
)
_BY_INTENT: dict[str, tuple[Route, ...]] = {
    **dict.fromkeys(INVESTIGATION_INTENTS, ("investigate", "fixed_response")),
    "confirm_cause": ("record_cause", "fixed_response"),
    "confirm_fact": ("record_fact", "fixed_response"),
    "generate_report": ("generate_report", "fixed_response"),
}


def needs_router(intent: str | None) -> bool:
    """O Router só decide quando a intenção não é de resposta fixa e é conhecida."""
    return intent in _BY_INTENT


def allowed_routes(intent: str | None) -> tuple[Route, ...]:
    """Rotas que a intenção aceita; intenção de guardrail ou desconhecida só aceita a fixa."""
    return _BY_INTENT.get(intent or "", (FALLBACK_ROUTE,))


def resolve_route(intent: str | None, proposed: str | None) -> Route:
    """Rota final: a proposta vale só se estiver na lista fixa e combinar com a intenção."""
    allowed = allowed_routes(intent)
    if proposed in ROUTES and proposed in allowed:
        return proposed  # type: ignore[return-value]
    return FALLBACK_ROUTE


def fixed_category(intent: str | None) -> str:
    """Categoria do texto fixo: a do guardrail; qualquer outro caso cai no fora do escopo."""
    return intent if intent in FIXED_INTENTS else FALLBACK_CATEGORY
