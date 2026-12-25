"""The session layer takes exactly the start_session fields of operator contract v1."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from operator_agent.registry import SessionStart, load_registry, session_registry

# Field names from operator contract v1, tool 2. The values are test fixtures.
START = {
    "run_id": "run-test-1",
    "client_name": "Test Client",
    "brief": "The owner's brief as text.",
    "goal": {"text": "Book qualified calls", "measure": "calls booked by the end of the week"},
    "world": {"mcp_url": "https://world.example/mcp", "operator_token": "tok-secret", "expires_at": "2026-12-26T20:00:00Z"},
    "virtual_now": "2026-12-25T06:00:00Z",
}


def test_contract_fields_parse():
    s = SessionStart.model_validate(START)
    assert s.run_id == "run-test-1" and s.products is None and s.owner_brief_id is None


@pytest.mark.parametrize("missing", ["run_id", "client_name", "brief", "goal", "world", "virtual_now"])
def test_a_required_field_is_required(missing):
    with pytest.raises(ValidationError):
        SessionStart.model_validate({k: v for k, v in START.items() if k != missing})


def test_the_token_is_never_printed():
    s = SessionStart.model_validate(START)
    assert "tok-secret" not in repr(s) and "tok-secret" not in s.model_dump_json()


def test_the_session_goal_replaces_ours_without_invented_targets():
    reg = session_registry(load_registry(), SessionStart.model_validate(START))
    assert reg.owner.goal.text == "Book qualified calls"
    assert reg.owner.goal.targets is None


def test_agents_and_rules_are_unchanged():
    base = load_registry()
    reg = session_registry(base, SessionStart.model_validate(START))
    assert reg.agents == base.agents and reg.rules == base.rules


def test_our_product_files_are_not_sold_in_the_world():
    reg = session_registry(load_registry(), SessionStart.model_validate(START))
    assert reg.products == {}
    assert any("sent no products" in g for g in reg.gaps)


def test_products_of_unknown_shape_are_kept_not_guessed():
    start = SessionStart.model_validate({**START, "products": [{"name": "Change delivery", "price": "600"}]})
    reg = session_registry(load_registry(), start)
    assert reg.products == {}
    assert start.products == [{"name": "Change delivery", "price": "600"}]
    assert any("does not match the product schema" in g for g in reg.gaps)


def test_fields_the_contract_does_not_list_are_kept_and_reported():
    start = SessionStart.model_validate({**START, "surprise": 1})
    reg = session_registry(load_registry(), start)
    assert start.extra_fields == ["surprise"]
    assert any("surprise" in g for g in reg.gaps)


def test_the_run_is_recorded_in_versions():
    reg = session_registry(load_registry(), SessionStart.model_validate(START))
    assert "session:run-test-1" in reg.versions()
    assert not any(k.startswith("product:") for k in reg.versions())
