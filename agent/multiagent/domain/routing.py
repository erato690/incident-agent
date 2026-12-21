"""Regras do Agent Router (domínio): lista fixa de rotas e fallback para a resposta fixa."""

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
ROUTER_FIXED_CATEGORIES = frozenset({"greeting", "out_of_scope"})


def resolve_route(proposed: str | None) -> Route:
    """Rota final: a proposta vale só se estiver na lista fixa; senão, o fallback."""
    if proposed in ROUTES:
        return proposed  # type: ignore[return-value]
    return FALLBACK_ROUTE


def fixed_category(category: str | None) -> str:
    """Categoria do texto fixo do Router: só `greeting` e `out_of_scope`; o resto é fallback."""
    if category in ROUTER_FIXED_CATEGORIES:
        return str(category)
    return FALLBACK_CATEGORY
