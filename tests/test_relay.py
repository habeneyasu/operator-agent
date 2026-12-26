"""The relay answers a deliver before Sim Hours' deadline, whatever the world does."""

from __future__ import annotations

import threading
import time

from operator_agent import relay as relay_mod
from operator_agent.relay import Relay


class SlowService:
    def __init__(self, wait_s: float):
        self.wait_s, self.calls = wait_s, 0

    def deliver(self, args):
        self.calls += 1
        time.sleep(self.wait_s)
        return {"event_id": args["event_id"], "status": "handled", "summary": "done late", "usage": {"agent_runs": 1}}


def relay_with(service, monkeypatch, hard_s=0.2):
    monkeypatch.setattr(relay_mod, "HARD_S", hard_s)
    r = Relay.__new__(Relay)
    r.service, r.log, r.running, r.url, r.watchdog_s = service, (lambda *_: None), True, "relay", 0
    r.work = relay_mod.ThreadPoolExecutor(2)
    r.inflight, r.lock = set(), threading.Lock()
    r.replies = []
    r._rpc = lambda tool, args: (r.replies.append((tool, args)), {"status": "accepted"})[1]
    return r


def test_a_slow_deliver_is_answered_deferred_before_the_deadline_and_the_work_goes_on(monkeypatch):
    svc = SlowService(0.6)
    r = relay_with(svc, monkeypatch)
    started = time.monotonic()
    r.handle({"message_id": "m1", "kind": "call", "tool": "deliver", "args": {"event_id": "E1", "kind": "tick"}})
    assert time.monotonic() - started < 0.5
    out = [a["output"] for t, a in r.replies if t == "endpoint_reply"][0]
    assert out["status"] == "deferred" and out["event_id"] == "E1"
    r.work.shutdown(wait=True)
    assert svc.calls == 1  # the work finished in the background, once


def test_an_item_handed_out_again_while_in_flight_is_not_handled_twice(monkeypatch):
    svc = SlowService(0.3)
    r = relay_with(svc, monkeypatch, hard_s=1.0)
    items = [{"message_id": "m1", "kind": "call", "tool": "deliver", "args": {"event_id": "E1", "kind": "tick"}}] * 2
    r.pool = relay_mod.ThreadPoolExecutor(2)
    polls = iter([{"item": i} for i in items])

    def rpc(tool, args):
        if tool == "endpoint_inbox_next":
            try:
                return next(polls)
            except StopIteration:
                r.running = False
                return {"item": None}
        r.replies.append((tool, args))
        return {"status": "accepted"}
    r._rpc = rpc
    r.run_forever()
    r.pool.shutdown(wait=True)
    assert svc.calls == 1 and len([t for t, _ in r.replies if t == "endpoint_reply"]) == 1
