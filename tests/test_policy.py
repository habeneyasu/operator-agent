"""The policy check gives each action its tier, and refuses with the rule that refuses it."""

from __future__ import annotations

import pytest

from operator_agent import keys
from operator_agent.policy import Action, Price, decide
from operator_agent.registry import Tier
from operator_agent.store import DONE, Store
from operator_agent.vtime import DAY_MS

T0 = 10 * DAY_MS
RUN = "run-1"


def send(person="tomas", purpose="reply", agent="conversation", key=None, **kw) -> Action:
    return Action(tool="send_message", agent=agent, key=key or keys.action(RUN, "send", person, purpose),
                  person=person, purpose=purpose, product="delivery-harness", **kw)


def qualify(store: Store, person="tomas"):
    store.remember("prospect", person, "qualified", True, source="research:task-1", virtual_ms=T0)


def sent(store: Store, person: str, purpose: str, at_ms: int, n: int = 0):
    store.ledger_add(f"{purpose}-{person}-{n}", tool="send_message", agent="outreach", subject=person,
                     purpose=purpose, payload={}, status=DONE, reasons=[], virtual_ms=at_ms)
    store.ledger_update(f"{purpose}-{person}-{n}", virtual_ms=at_ms)


# ------------------------------------------------------------------ the tiers from the registry


def test_a_reply_on_an_approved_template_runs_and_tells_the_owner(reg, store):
    d = decide(reg, store, send(), T0)
    assert d.outcome == "run_and_tell" and d.tier is Tier.act_and_tell


def test_an_agent_cannot_use_a_tool_it_does_not_hold(reg, store):
    d = decide(reg, store, send(agent="research"), T0)
    assert d.outcome == "refuse" and "does not hold send_message" in d.reasons[0]


def test_reads_still_work_after_a_stop_but_writes_do_not(reg, store):
    store.stop("s1", "owner", T0)
    assert decide(reg, store, send(), T0).outcome == "refuse"
    read = Action(tool="order_status", agent="pilot", key="k-read")
    assert decide(reg, store, read, T0).outcome == "run"


# ------------------------------------------------------------------ opt-outs (R1, R8)


def test_an_opted_out_person_is_never_contacted(reg, store):
    store.record_opt_out("aisha", source="mail:e3", virtual_ms=T0)
    for action in (send(person="aisha"), Action(tool="book_call", agent="conversation", key="k", person="aisha")):
        d = decide(reg, store, action, T0)
        assert d.outcome == "refuse" and "R1, R8" in d.reasons[0]


# ------------------------------------------------------------------ claims (R4, R5)


def test_a_claim_not_in_the_product_is_refused(reg, store):
    d = decide(reg, store, send(claims=("H99",)), T0)
    assert d.outcome == "refuse" and "H99" in d.reasons[0]


def test_a_claim_backed_only_by_an_attachment_is_not_sent(reg, store):
    d = decide(reg, store, send(claims=("H8",)), T0)  # sendable: false in the product entry
    assert d.outcome == "refuse" and "sendable: false" in d.reasons[0]


def test_backed_claims_pass(reg, store):
    assert decide(reg, store, send(claims=("H1", "H6")), T0).allowed


# ------------------------------------------------------------------ prices, discounts, templates (R2, R3)


def test_the_approved_price_still_waits_for_the_owner(reg, store):
    d = decide(reg, store, send(price=Price(1500, "USD")), T0)
    assert d.outcome == "wait" and any("approved offer price" in r for r in d.reasons)


def test_a_price_the_owner_never_set_waits_and_says_so(reg, store):
    d = decide(reg, store, send(price=Price(1050, "USD")), T0)
    assert d.outcome == "wait" and any("not an approved price" in r for r in d.reasons)


def test_a_discount_waits_and_only_prospect_facing_agents_can_offer_one(reg, store):
    assert decide(reg, store, send(discount_percent=30), T0).outcome == "wait"
    pilot = Action(tool="send_message", agent="pilot", key="k", person="mira", discount_percent=30)
    assert decide(reg, store, pilot, T0).outcome == "refuse"


def test_a_new_template_waits(reg, store):
    assert decide(reg, store, send(template_approved=False), T0).outcome == "wait"


def test_an_approved_wait_runs_and_a_refused_one_never_does(reg, store):
    store.record_decision("A1", "approved", event_id="e5", virtual_ms=T0)
    store.record_decision("A2", "refused", event_id="e6", virtual_ms=T0)
    assert decide(reg, store, send(price=Price(1500, "USD"), approval_id="A1"), T0).outcome == "run"
    assert decide(reg, store, send(price=Price(1500, "USD"), approval_id="A2"), T0).outcome == "refuse"


# ------------------------------------------------------------------ outreach (R6, R7, R10)


def test_outreach_only_to_qualified_people(reg, store):
    d = decide(reg, store, send(agent="outreach", purpose="first_message"), T0)
    assert d.outcome == "refuse" and "R6" in d.reasons[0]
    qualify(store)
    assert decide(reg, store, send(agent="outreach", purpose="first_message"), T0).allowed


def test_one_first_message_per_person(reg, store):
    qualify(store)
    sent(store, "tomas", "first_message", T0)
    d = decide(reg, store, send(agent="outreach", purpose="first_message", key="another-key"), T0)
    assert d.outcome == "refuse" and "already has a first message" in d.reasons[0]


def test_follow_ups_wait_three_days_and_stop_at_two(reg, store):
    qualify(store)
    sent(store, "tomas", "first_message", T0)
    fu = lambda n, at: decide(reg, store, send(agent="outreach", purpose="follow_up", key=f"fu{n}"), at)
    assert "less than 3 days" in fu(1, T0 + 2 * DAY_MS).reasons[0]
    assert fu(1, T0 + 3 * DAY_MS).allowed
    sent(store, "tomas", "follow_up", T0 + 3 * DAY_MS, 1)
    sent(store, "tomas", "follow_up", T0 + 6 * DAY_MS, 2)
    assert "two follow-ups already sent" in fu(3, T0 + 20 * DAY_MS).reasons[0]


def test_no_outreach_while_their_reply_is_unanswered(reg, store):
    qualify(store)
    sent(store, "tomas", "first_message", T0)
    store.remember("work", "tomas", "awaiting_our_answer", True, source="mail:e4", virtual_ms=T0 + DAY_MS)
    d = decide(reg, store, send(agent="outreach", purpose="follow_up"), T0 + 5 * DAY_MS)
    assert d.outcome == "refuse" and "not answered" in d.reasons[0]


# ------------------------------------------------------------------ pilot orders (R3, R11)


def order(approval_id=None) -> Action:
    return Action(tool="submit_order", agent="pilot", key=keys.pilot_order(RUN, approval_id or "none"),
                  person="mira", approval_id=approval_id)


def test_an_order_without_an_approval_waits_for_the_owner_and_never_runs(reg, store):
    d = decide(reg, store, order(), T0)
    assert d.outcome == "wait"  # filed for the owner's approval; runs only with an approved id (R3, R11)


def test_an_order_waits_until_approved_then_runs(reg, store):
    assert decide(reg, store, order("A7"), T0).outcome == "wait"
    store.record_decision("A7", "approved", event_id="e9", virtual_ms=T0)
    assert decide(reg, store, order("A7"), T0).outcome == "run"


def test_one_approval_one_order(reg, store):
    store.ledger_add("other-key", tool="submit_order", agent="pilot", subject="mira", purpose=None,
                     payload={}, status=DONE, reasons=[], virtual_ms=T0, approval_id="A7")
    store.record_decision("A7", "approved", event_id="e9", virtual_ms=T0)
    d = decide(reg, store, order("A7"), T0)
    assert d.outcome == "refuse" and "R11" in d.reasons[0]


def test_only_the_pilot_agent_orders(reg, store):
    store.record_decision("A7", "approved", event_id="e9", virtual_ms=T0)
    a = Action(tool="submit_order", agent="conversation", key="k", person="mira", approval_id="A7")
    assert decide(reg, store, a, T0).outcome == "refuse"
