"""The store keeps what must not be lost or repeated (brief L44, L46, L47; operator contract v1)."""

from __future__ import annotations

import pytest

from operator_agent import keys
from operator_agent.scheduler import FOLLOW_UP_GAP_MS, due_work, plan_follow_up
from operator_agent.store import DONE, PLANNED, Store
from operator_agent.vtime import DAY_MS, BadTime, to_ms

T0 = 1_000_000


# ------------------------------------------------------------------ virtual time and keys


def test_time_numbers_are_ms_and_strings_are_iso():
    assert to_ms(1234) == 1234 and to_ms("1234") == 1234
    assert to_ms("1970-01-01T00:00:01Z") == 1000


@pytest.mark.parametrize("bad", ["tomorrow", "2026-12-25T06:00:00", True, None])
def test_unknown_time_formats_are_refused(bad):
    with pytest.raises(BadTime):
        to_ms(bad)


def test_keys_say_what_the_action_is():
    assert keys.first_message("r", "p") == keys.first_message("r", "p")
    assert keys.first_message("r", "p") != keys.first_message("r", "q")
    assert keys.follow_up("r", "p", 1) != keys.follow_up("r", "p", 2)
    assert keys.pilot_order("r", "A1") == keys.pilot_order("r", "A1")


# ------------------------------------------------------------------ first answers (contract)


def test_a_repeated_call_returns_the_first_answer_and_computes_once(store: Store):
    n = []
    first = store.once("deliver", "e1", lambda: n.append(1) or {"status": "handled"})
    again = store.once("deliver", "e1", lambda: n.append(1) or {"status": "other"})
    assert first == again == {"status": "handled"} and len(n) == 1


def test_status_answers_while_a_slow_call_is_being_handled(store: Store):
    import threading, time
    started, release = threading.Event(), threading.Event()

    def slow():
        started.set()
        release.wait(5)
        return {"status": "handled"}

    worker = threading.Thread(target=lambda: store.once("deliver", "slow", slow))
    worker.start()
    started.wait(2)
    t = time.monotonic()
    assert store.status()["state"] in ("idle", "working")
    assert time.monotonic() - t < 1  # not blocked behind the slow call
    release.set()
    worker.join(5)


def test_two_copies_of_one_call_at_once_act_once(store: Store):
    import threading
    n = []

    def compute():
        n.append(1)
        return {"status": "handled"}

    threads = [threading.Thread(target=lambda: store.once("deliver", "dup", compute)) for _ in range(8)]
    [t.start() for t in threads]
    [t.join(5) for t in threads]
    assert len(n) == 1


def test_a_failed_compute_keeps_nothing(store: Store):
    with pytest.raises(RuntimeError):
        store.once("deliver", "e1", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert store.once("deliver", "e1", lambda: {"status": "handled"}) == {"status": "handled"}


def test_a_duplicated_event_is_recorded_once(store: Store):
    assert store.record_event("e1", "mail.received", T0, T0, {"a": 1}) is True
    assert store.record_event("e1", "mail.received", T0, T0, {"a": 1}) is False
    assert len(store.events()) == 1


def test_events_read_in_virtual_time_not_arrival_order(store: Store):
    store.record_event("late", "tick", T0 + 10, T0 + 10, {})
    store.record_event("early", "tick", T0, T0, {})
    assert [e["event_id"] for e in store.events()] == ["early", "late"]


# ------------------------------------------------------------------ memory (brief L44)


def test_a_new_entry_replaces_the_old_one_and_keeps_it(store: Store):
    a = store.remember("prospect", "lena", "team", "payments", source="profile@d1", virtual_ms=T0)
    b = store.remember("prospect", "lena", "team", "platform", source="mail:e7", virtual_ms=T0 + DAY_MS)
    assert store.fact("prospect", "lena", "team") == "platform"
    history = store.history("prospect", "lena", "team")
    assert [h.value for h in history] == ["payments", "platform"]
    assert history[0].replaced_by == b and history[1].replaced_by is None
    assert history[1].source == "mail:e7" and history[1].virtual_ms == T0 + DAY_MS
    assert a != b


def test_memory_version_rises_with_every_write_and_forget(store: Store):
    v0 = store.memory_version
    store.remember("work", "lena", "sent", 1, source="x", virtual_ms=T0)
    store.forget("lena", "asked to be forgotten")
    assert store.memory_version == v0 + 2


def test_a_forgotten_entry_never_comes_back_but_the_opt_out_stays(store: Store):
    store.remember("prospect", "aisha", "role", "lead engineer", source="profile", virtual_ms=T0)
    store.record_opt_out("aisha", source="mail:e3", virtual_ms=T0)
    assert store.forget("aisha", "asked to be forgotten") == 1
    assert store.recall("prospect", "aisha") == [] and store.fact("prospect", "aisha", "role") is None
    assert store.history("prospect", "aisha", "role")[0].forgotten
    assert store.opted_out("aisha")


def test_pinned_commitments_can_be_listed_alone(store: Store):
    store.remember("work", "tomas", "promised", "send pilot terms by Friday", source="mail:e9", virtual_ms=T0, pinned=True)
    store.remember("work", "tomas", "note", "likes short emails", source="mail:e9", virtual_ms=T0)
    assert [e.key for e in store.recall("work", "tomas", pinned_only=True)] == ["promised"]


def test_only_the_owner_lifts_an_opt_out_with_a_written_request(store: Store):
    store.record_opt_out("aisha", source="mail:e3", virtual_ms=T0)
    with pytest.raises(ValueError):
        store.lift_opt_out("aisha", owner_note=" ")
    store.lift_opt_out("aisha", owner_note="Aisha wrote on day 9 asking to hear about pilots")
    assert not store.opted_out("aisha")


# ------------------------------------------------------------------ restart (brief L46)


def test_everything_survives_a_restart(tmp_path):
    path = tmp_path / "run.db"
    s = Store(path)
    s.remember("prospect", "tomas", "backlog", 40, source="mail:e2", virtual_ms=T0)
    s.ledger_add("k1", tool="send_message", agent="outreach", subject="tomas", purpose="first_message",
                 payload={}, status=PLANNED, reasons=[], virtual_ms=T0)
    s.checkpoint("run-a", 2, {"step": "drafted"})
    s.close()
    s = Store(path)
    assert s.fact("prospect", "tomas", "backlog") == 40
    assert [r.key for r in s.resumable()] == ["k1"]
    assert s.last_checkpoint("run-a") == (2, {"step": "drafted"})
    s.close()


def test_a_ledger_key_is_never_overwritten(store: Store):
    store.ledger_add("k1", tool="send_message", agent="outreach", subject="p", purpose="first_message",
                     payload={"v": 1}, status=PLANNED, reasons=[], virtual_ms=T0)
    row, created = store.ledger_add("k1", tool="send_message", agent="outreach", subject="p", purpose="first_message",
                                    payload={"v": 2}, status=DONE, reasons=[], virtual_ms=T0)
    assert not created and row.payload == {"v": 1} and row.status == PLANNED


# ------------------------------------------------------------------ schedule in virtual time (brief L47, R7)


def test_work_is_due_by_virtual_time_and_taken_once(store: Store):
    store.schedule("follow_up_due", "tomas", T0 + 3 * DAY_MS, {"n": 1})
    assert due_work(store, T0 + DAY_MS) == []
    taken = due_work(store, T0 + 3 * DAY_MS)
    assert [t["subject"] for t in taken] == ["tomas"]
    assert due_work(store, T0 + 9 * DAY_MS) == []


def test_follow_ups_are_three_days_apart_and_at_most_two(store: Store):
    assert plan_follow_up(store, "tomas", T0)
    assert store.scheduled("follow_up_due", "tomas")[0]["due_ms"] == T0 + FOLLOW_UP_GAP_MS
    for n in (1, 2):
        store.ledger_add(f"f{n}", tool="send_message", agent="outreach", subject="tomas", purpose="follow_up",
                         payload={}, status=DONE, reasons=[], virtual_ms=T0)
    assert not plan_follow_up(store, "tomas", T0 + 9 * DAY_MS)


# ------------------------------------------------------------------ the kill switch and status (contract)


def test_status_reports_state_in_flight_and_memory_version(store: Store):
    assert store.status() == {"state": "idle", "in_flight": [], "memory_version": "0"}  # a string: Sim Hours contract check, 2026-12-25
    store.ledger_add("k1", tool="send_message", agent="outreach", subject="p", purpose="reply",
                     payload={}, status=PLANNED, reasons=[], virtual_ms=T0)
    assert store.status()["state"] == "working" and store.status()["in_flight"] == ["k1"]
    store.stop("s1", "owner pressed stop", T0)
    assert store.status()["state"] == "stopped"
