"""Regras do Agent Router (domínio): lista fixa, compatibilidade com a intenção e fallback."""

import pytest

from agent.multiagent.domain.routing import (
    FIXED_INTENTS,
    allowed_routes,
    fixed_category,
    needs_router,
    resolve_route,
)


@pytest.mark.parametrize("intent", sorted(FIXED_INTENTS))
def test_guardrail_intents_never_reach_the_router(intent: str) -> None:
    assert not needs_router(intent)
    assert resolve_route(intent, "investigate") == "fixed_response"
    assert fixed_category(intent) == intent


@pytest.mark.parametrize(
    ("intent", "route"),
    [
        ("investigate_error", "investigate"),
        ("check_deploy", "investigate"),
        ("confirm_cause", "record_cause"),
        ("confirm_fact", "record_fact"),
        ("generate_report", "generate_report"),
    ],
)
def test_compatible_route_is_kept(intent: str, route: str) -> None:
    assert needs_router(intent)
    assert resolve_route(intent, route) == route


@pytest.mark.parametrize("proposed", ["delete_everything", "", None, "INVESTIGATE"])
def test_route_outside_the_fixed_list_falls_back(proposed: str | None) -> None:
    assert resolve_route("investigate_error", proposed) == "fixed_response"


def test_route_incompatible_with_the_intent_falls_back() -> None:
    assert resolve_route("investigate_error", "record_cause") == "fixed_response"
    assert resolve_route("confirm_fact", "generate_report") == "fixed_response"


def test_unknown_or_missing_intent_only_allows_the_fixed_route() -> None:
    assert allowed_routes(None) == ("fixed_response",)
    assert resolve_route(None, "investigate") == "fixed_response"
    assert fixed_category(None) == "out_of_scope"
    assert fixed_category("investigate_error") == "out_of_scope"
