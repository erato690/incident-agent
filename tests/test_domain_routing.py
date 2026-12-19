"""Regras do Agent Router (domínio): lista fixa de rotas e fallback."""

import pytest

from agent.multiagent.domain.routing import ROUTES, fixed_category, resolve_route


@pytest.mark.parametrize("route", ROUTES)
def test_route_in_the_fixed_list_is_kept(route: str) -> None:
    assert resolve_route(route) == route


@pytest.mark.parametrize("proposed", ["delete_everything", "", None, "INVESTIGATE"])
def test_route_outside_the_fixed_list_falls_back(proposed: str | None) -> None:
    assert resolve_route(proposed) == "fixed_response"


@pytest.mark.parametrize("category", ["greeting", "out_of_scope"])
def test_router_fixed_categories_are_kept(category: str) -> None:
    assert fixed_category(category) == category


@pytest.mark.parametrize("category", [None, "", "injection_attempt", "action_request", "x"])
def test_other_categories_fall_back_to_out_of_scope(category: str | None) -> None:
    assert fixed_category(category) == "out_of_scope"
