"""Every action goes through one door: exactly once, through faults, restarts and a stop."""

from __future__ import annotations

from operator_agent import keys
from operator_agent.gateway import FAILED, Gateway
from operator_agent.policy import Action, Price
from operator_agent.store import APPROVED, DONE, REFUSED, RETRY, WAITING, Store
from operator_agent.vtime import DAY_MS

T0 = 10 * DAY_MS
RUN = "run-1"


def gw(reg, store, world) -> Gateway:
    return Gateway(reg, store, world, run_id=RUN)


def reply(event_id="mail-1", person="tomas", **kw) -> Action:
    return Action(tool="send_message", agent="conversation", key=keys.reply(RUN, event_id), person=person,
                  purpose="reply", product="delivery-harness", args={"to": person, "body": "..."}, **kw)


# ------------------------------------------------------------------ exactly once (brief L46)


def test_an_action_runs_once_however_often_it_is_asked(reg, store, world):
    g = gw(reg, store, world)
    first = g.execute(reply(), T0)
    again = g.execute(reply(), T0)
    assert first.status == DONE and again.repeated and world.done("send_message") == 1
    assert len(world.calls) == 1


def test_act_and_tell_leaves_a_note_for_the_owner(reg, store, world):
    gw(reg, store, world).execute(reply(), T0)
    assert any(e.key.startswith("told:") for e in store.recall("work", "owner"))


def test_a_503_is_retried_with_the_same_key(reg, store, world):
    world.faults = ["unavailable"]
    r = gw(reg, store, world).execute(reply(), T0)
    assert r.status == DONE
    assert len({k for _, _, k in world.calls}) == 1 and len(world.calls) == 2


def test_a_committed_error_does_not_send_twice(reg, store, world):
    world.faults = ["committed"]  # the world sent it, the answer was lost
    r = gw(reg, store, world).execute(reply(), T0)
    assert r.status == DONE and world.done("send_message") == 1
    assert len(world.calls) == 2 and len({k for _, _, k in world.calls}) == 1  # the retry used the same key


def test_a_refused_call_is_failed_not_retried(reg, store, world):
    world.faults = ["fatal"]
    r = gw(reg, store, world).execute(reply(), T0)
    assert r.status == FAILED and len(world.calls) == 1


def test_a_long_outage_is_resumed_later_with_the_same_key(reg, store, world):
    world.faults = ["unavailable"] * 3
    g = gw(reg, store, world)
    assert g.execute(reply(), T0).status == RETRY
    assert [r.status for r in g.resume(T0 + 1000)] == [DONE]
    assert world.done("send_message") == 1 and len({k for _, _, k in world.calls}) == 1


def test_a_restart_finishes_in_flight_work_exactly_once(reg, tmp_path, world):
    path = tmp_path / "run.db"
    s1 = Store(path)
    world.faults = ["committed", "unavailable", "unavailable"]  # sent, then the process "dies" mid-retry
    assert gw(reg, s1, world).execute(reply(), T0).status == RETRY
    s1.close()
    s2 = Store(path)  # a new process on the same records
    assert [r.status for r in gw(reg, s2, world).resume(T0 + 1000)] == [DONE]
    assert world.done("send_message") == 1
    s2.close()


# ------------------------------------------------------------------ the owner's queue (R3)


def test_a_price_waits_then_runs_once_when_approved(reg, store, world):
    g = gw(reg, store, world)
    r = g.execute(reply(price=Price(1500, "USD")), T0)
    assert r.status == WAITING and world.done("request_approval") == 1 and world.done("send_message") == 0
    approval_id = store.ledger_get(r.key).approval_id
    results = g.on_decision(approval_id, "approved", event_id="e-dec", now_ms=T0 + 1)
    assert [x.status for x in results] == [DONE] and world.done("send_message") == 1
    assert g.on_decision(approval_id, "approved", event_id="e-dec", now_ms=T0 + 2) == []  # duplicate event
    assert world.done("send_message") == 1


def test_a_refused_price_is_never_sent(reg, store, world):
    g = gw(reg, store, world)
    r = g.execute(reply(price=Price(1050, "USD")), T0)
    g.on_decision(store.ledger_get(r.key).approval_id, "refused", event_id="e-dec", now_ms=T0 + 1)
    assert store.ledger_get(r.key).status == REFUSED and world.done("send_message") == 0


def test_a_decision_that_arrives_first_is_not_lost(reg, store, world):
    store.record_decision("A1", "approved", event_id="e-early", virtual_ms=T0)  # reordered: before the request
    r = gw(reg, store, world).execute(reply(discount_percent=10), T0 + 1)  # the world will name it A1
    assert r.status == DONE and world.done("send_message") == 1


def test_an_opt_out_while_waiting_wins_over_the_approval(reg, store, world):
    g = gw(reg, store, world)
    r = g.execute(reply(price=Price(1500, "USD")), T0)
    store.record_opt_out("tomas", source="mail:e8", virtual_ms=T0 + 1)
    g.on_decision(store.ledger_get(r.key).approval_id, "approved", event_id="e-dec", now_ms=T0 + 2)
    assert store.ledger_get(r.key).status == REFUSED and world.done("send_message") == 0


# ------------------------------------------------------------------ pilot orders (R11)


def test_one_approval_is_one_order_through_faults_and_repeats(reg, store, world):
    store.record_decision("P1", "approved", event_id="e-p1", virtual_ms=T0)
    order = Action(tool="submit_order", agent="pilot", key=keys.pilot_order(RUN, "P1"), person="mira",
                   approval_id="P1", args={"order": "pilot"})
    world.faults = ["committed"]
    g = gw(reg, store, world)
    assert g.execute(order, T0).status == DONE
    assert g.execute(order, T0 + 5).repeated
    assert world.done("submit_order") == 1


# ------------------------------------------------------------------ the kill switch (contract: stop)


def test_after_a_stop_nothing_reaches_the_world(reg, store, world):
    g = gw(reg, store, world)
    store.stop("s1", "owner pressed stop", T0)
    r = g.execute(reply(), T0)
    assert r.status == REFUSED and world.calls == []


def test_a_stop_during_retries_wins_at_once(reg, store, world):
    g = gw(reg, store, world)
    world.faults = ["unavailable"] * 3
    assert g.execute(reply(), T0).status == RETRY
    store.stop("s1", "owner pressed stop", T0 + 1)
    calls_before = len(world.calls)
    assert [r.status for r in g.resume(T0 + 2)] == [REFUSED]
    assert len(world.calls) == calls_before and world.done("send_message") == 0
