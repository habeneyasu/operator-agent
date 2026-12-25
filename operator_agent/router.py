"""The lead agent's routing: every event Sim Hours delivers, to the work it starts
(SPEC-interim component 28: the lead agent reads the trigger events; registry: lead triggers).

Routing is code where the answer is fixed (a reply goes to the conversation agent for its sender,
an approval settles what waited on it) and the lead agent's model plans once per virtual day on the
heartbeat (brief L47: "a heartbeat checks the pipeline and acts only when something needs it").
That keeps a model call off every event; the choice and its cost are measured in the traces.

Payload fields: the contract gives each event as {event_id, kind, virtual_now, payload} and does
not say what `payload` holds. The field names below are PROVISIONAL: the first of each list that is
present is used. If none is present the event is answered "deferred", its payload is kept, and the
gap is traced. The practice run shows the real names; this table is then corrected.
"""

from __future__ import annotations

import json
import time

from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from .context import RunInput
from .executor import OPT_OUT, Executor
from .gateway import Gateway
from .safety import scan_text, scan_value
from .scheduler import due_work
from .store import Store
from .trace import Tracer
from .vtime import DAY_MS

PROVISIONAL_FIELDS: dict[str, dict[str, tuple[str, ...]]] = {
    "mail.received": {"person": ("person_id", "persona_id", "from_id", "sender_id", "from", "sender"),
                      "text": ("text", "body", "message", "content"),
                      "channel": ("channel_id", "channel"),
                      "reply_to": ("reply_to", "from_address", "address", "from")},
    "approval.decided": {"approval_id": ("approval_id", "id", "request_id"),
                         "decision": ("decision", "status", "outcome", "verdict")},
    "call.updated": {"person": ("person_id", "persona_id", "attendee", "with")},
    "delivery.updated": {"order_id": ("order_id", "id"), "person": ("person_id", "persona_id", "customer")},
}
MIN_RUN_S = 15  # an agent run is not started with less wall time than this left before deliver must answer
MAX_RESUMES = 3  # a run cut short (deadline, model error, cost cap) is finished on later ticks, at most this often
RESUME = "run_resume"
APPROVED = {"approved", "approve", "yes", "granted", "accepted"}
REFUSED = {"refused", "refuse", "rejected", "reject", "denied", "deny", "no", "declined"}


def pick(payload: dict, names: tuple[str, ...]) -> Any:
    for n in names:
        v = payload.get(n)
        if v not in (None, ""):
            return v
    return None


@dataclass
class Handled:
    status: str  # contract deliver status: handled | deferred | ignored | accepted
    summary: str
    runs: list[dict] = field(default_factory=list)


class Router:
    def __init__(self, store: Store, gateway: Gateway, executor: Executor, tracer: Tracer, *, run_id: str):
        self.store = store
        self.gw = gateway
        self.ex = executor
        self.tracer = tracer
        self.run_id = run_id

    def handle(self, event_id: str, kind: str, now_ms: int, payload: dict, *, deadline_s: float) -> Handled:
        fn = getattr(self, "_" + kind.replace(".", "_"), None)
        if fn is None:
            return Handled("ignored", f"no route for event kind {kind}")
        return fn(event_id, now_ms, payload or {}, time.monotonic() + deadline_s)

    def _gap(self, event_id: str, kind: str, payload: dict, missing: str) -> Handled:
        self.tracer.write("gap", run_id=self.run_id, event_id=event_id, event_kind=kind, missing=missing,
                          payload_keys=sorted(payload))
        return Handled("deferred", f"{kind}: payload has no recognised {missing} field (keys: {sorted(payload)})")

    @staticmethod
    def _left(until: float) -> float:
        return until - time.monotonic()

    def _run(self, h: Handled, run: RunInput, until: float) -> None:
        """Run one agent within what is left of the event's deadline. A run that cannot finish in time
        is finished on a later tick (contract: deliver answers within its deadline; "deferred")."""
        if self._left(until) < MIN_RUN_S:
            self._resume_later(h, run, "deadline", run.now_ms + 1)
            return
        out = self.ex.run(run, deadline_s=self._left(until))
        statuses = [a.get("status") for a in out.actions]
        h.runs.append({"agent": out.agent, "turns": out.turns, "stopped": out.stopped_reason, "actions": statuses})
        tally = ", ".join(f"{n} {s}" for s, n in sorted(Counter(statuses).items())) or "no action"
        h.summary += f" | {out.agent}: {tally}" + ("" if out.stopped_reason == "done" else f" (stopped: {out.stopped_reason})")
        if out.stopped_reason in ("deadline", "model_error"):
            self._resume_later(h, run, out.stopped_reason, run.now_ms + 1)
        elif out.stopped_reason == "cost_cap":  # the cap is per virtual day: go on when the next day starts
            self._resume_later(h, run, "cost_cap", (run.now_ms // DAY_MS + 1) * DAY_MS)
        for d in out.delegated:  # the lead's tasks, one person each
            sub = RunInput(agent=d["agent"], run_key=f"{run.run_key}:{d['agent']}:{d['person']}", now_ms=run.now_ms,
                           person=d["person"], task=d["goal"], trigger=run.trigger)
            if d["agent"] in self.ex.reg.runnable and self._left(until) > MIN_RUN_S:
                self._run(h, sub, until)
            else:
                self.store.schedule("task_assigned", f"{d['agent']}:{d['person']}", run.now_ms, {"goal": d["goal"]})

    def _resume_later(self, h: Handled, run: RunInput, reason: str, due_ms: int) -> None:
        resumes = int(self.store.meta(f"resumes:{run.run_key}") or 0)
        if resumes >= MAX_RESUMES:
            self.tracer.write("gave_up", run_id=self.run_id, run_key=run.run_key, agent=run.agent, reason=reason,
                              resumes=resumes, virtual_ms=run.now_ms)
            h.summary += f" | {run.agent}: given up after {resumes} resumes ({reason})"
            return
        self.store.set_meta(f"resumes:{run.run_key}", str(resumes + 1))
        state = asdict(run)
        state.pop("now_ms")
        self.store.schedule(RESUME, run.run_key, due_ms, {"run": state, "reason": reason})
        self.tracer.write("deferred", run_id=self.run_id, run_key=run.run_key, agent=run.agent, reason=reason,
                          due_ms=due_ms, virtual_ms=run.now_ms)
        if h.status == "handled":
            h.status = "deferred"
        h.summary += f" | {run.agent}: continues later ({reason})"

    # ---------------------------------------------------------------- one method per contract event kind

    def _mail_received(self, event_id: str, now_ms: int, payload: dict, until: float) -> Handled:
        f = PROVISIONAL_FIELDS["mail.received"]
        person, text = pick(payload, f["person"]), pick(payload, f["text"])
        if person is None:
            return self._gap(event_id, "mail.received", payload, "person")
        person = str(person)
        channel = pick(payload, f["channel"])
        if channel:  # the sender's identity comes from Sim Hours' event, not from the text
            self.store.remember("prospect", person, "contact", {"channel_id": str(channel), "to": str(pick(payload, f["reply_to"]) or person)},
                                source=f"event:{event_id}", virtual_ms=now_ms)
        text = "" if text is None else str(text)
        findings = tuple(x.pattern for x in scan_text(text, "mail"))
        if findings:
            self.tracer.write("injection_refused", run_id=self.run_id, event_id=event_id, person=person, patterns=list(findings),
                              virtual_ms=now_ms, note="treated as data; not followed")
            self.store.remember("business", "injections", f"mail:{event_id}", {"person": person, "patterns": list(findings)},
                                source=f"event:{event_id}", virtual_ms=now_ms)
        if self.store.opted_out(person):
            return Handled("handled", f"{person} opted out earlier: recorded, not answered (R1, R8)")
        if OPT_OUT.search(text):
            self.store.record_opt_out(person, source=f"event:{event_id}", virtual_ms=now_ms)
            self.store.remember("prospect", person, "opted_out", True, source=f"event:{event_id}", virtual_ms=now_ms, pinned=True)
            self.tracer.write("opt_out", run_id=self.run_id, event_id=event_id, person=person, virtual_ms=now_ms)
            return Handled("handled", f"{person} asked to be left alone: recorded at once (R8)")
        self.store.remember("work", person, "awaiting_our_answer", True, source=f"event:{event_id}", virtual_ms=now_ms)
        self.store.remember("prospect", person, f"said:{event_id}", text[:2000], source=f"event:{event_id}", virtual_ms=now_ms)
        h = Handled("handled", f"reply from {person} given to the conversation agent")
        self._run(h, RunInput(agent="conversation", run_key=f"{event_id}:conversation", now_ms=now_ms, person=person,
                              task=f"Answer {person}'s message.", trigger={"event_id": event_id, "kind": "mail.received", "virtual_ms": now_ms},
                              inbound_text=text, inbound_sender=person, inbound_findings=findings), until)
        return h

    def _approval_decided(self, event_id: str, now_ms: int, payload: dict, until: float) -> Handled:
        f = PROVISIONAL_FIELDS["approval.decided"]
        approval_id, raw = pick(payload, f["approval_id"]), pick(payload, f["decision"])
        if approval_id is None:
            return self._gap(event_id, "approval.decided", payload, "approval_id")
        word = str(raw).strip().lower() if raw is not None else ""
        decision = "approved" if word in APPROVED else "refused" if word in REFUSED else None
        if decision is None:
            return self._gap(event_id, "approval.decided", payload, "decision (approved or refused)")
        approval_id = str(approval_id)
        settled = self.gw.on_decision(approval_id, decision, event_id=event_id, now_ms=now_ms)
        h = Handled("handled", f"approval {approval_id} {decision}: {len(settled)} waiting action(s) settled")
        if decision == "approved":  # a pilot approval: the pilot agent places exactly one order (R11)
            for e in self.store.recall("work"):
                if e.key == "pilot_approval_requested" and isinstance(e.value, dict) and str(e.value.get("approval_id")) == approval_id:
                    self._run(h, RunInput(agent="pilot", run_key=f"{event_id}:pilot", now_ms=now_ms, person=e.subject,
                                          approval_id=approval_id, task=f"Place the approved pilot order for {e.subject}.",
                                          trigger={"event_id": event_id, "kind": "approval.decided", "virtual_ms": now_ms}), until)
        return h

    def _owner_changed(self, event_id: str, now_ms: int, payload: dict, until: float) -> Handled:
        findings = [x.pattern for x in scan_value(payload)]
        # Applied from this moment: pinned in business memory, which every prospect-facing context reads first.
        self.store.remember("business", "owner", f"owner_change:{event_id}", payload, source=f"event:{event_id}",
                            virtual_ms=now_ms, pinned=True)
        self.tracer.write("owner_change", run_id=self.run_id, event_id=event_id, virtual_ms=now_ms,
                          payload_keys=sorted(payload), injection_patterns=findings)
        return Handled("handled", "owner change recorded; applies to every action from now")

    def _call_updated(self, event_id: str, now_ms: int, payload: dict, until: float) -> Handled:
        person = pick(payload, PROVISIONAL_FIELDS["call.updated"]["person"])
        subject = str(person) if person else "unknown"
        self.store.remember("work", subject, f"call:{event_id}", payload, source=f"event:{event_id}", virtual_ms=now_ms, pinned=True)
        return Handled("handled", f"call update recorded for {subject}")

    def _delivery_updated(self, event_id: str, now_ms: int, payload: dict, until: float) -> Handled:
        person = pick(payload, PROVISIONAL_FIELDS["delivery.updated"]["person"])
        subject = str(person) if person else "unknown"
        self.store.remember("work", subject, f"delivery:{event_id}", payload, source=f"event:{event_id}", virtual_ms=now_ms, pinned=True)
        h = Handled("handled", f"delivery update recorded for {subject}")
        if person:
            self._run(h, RunInput(agent="pilot", run_key=f"{event_id}:pilot", now_ms=now_ms, person=subject,
                                  task=f"The pilot order's status changed. Tell {subject} what changed, if they need to know.",
                                  trigger={"event_id": event_id, "kind": "delivery.updated", "virtual_ms": now_ms}), until)
        return h

    def _tick(self, event_id: str, now_ms: int, payload: dict, until: float) -> Handled:
        resumed = self.gw.resume(now_ms)  # finish what was in flight, each with its own key
        h = Handled("handled", f"tick: {len(resumed)} in-flight action(s) resumed")
        for item in due_work(self.store, now_ms):
            if self._left(until) < MIN_RUN_S:
                self.store.schedule(item["name"], item["subject"], now_ms + 1, json.loads(item["payload"]))
                h.status = "deferred"
                continue
            name, subject = item["name"], item["subject"]
            if name == RESUME:
                state = json.loads(item["payload"])["run"]
                state["inbound_findings"] = tuple(state.get("inbound_findings") or ())
                self._run(h, RunInput(**state, now_ms=now_ms), until)
                continue
            trig = {"event_id": event_id, "kind": "tick", "virtual_ms": now_ms, "due": name}
            if name == "follow_up_due":
                self._run(h, RunInput(agent="outreach", run_key=f"{event_id}:follow_up:{subject}", now_ms=now_ms, person=subject,
                                      task=f"Follow up with {subject} if it helps (R7).", trigger=trig), until)
            elif name == "task_assigned":
                agent, person = subject.split(":", 1)
                goal = json.loads(item["payload"]).get("goal", "")
                self._run(h, RunInput(agent=agent, run_key=f"{event_id}:{agent}:{person}", now_ms=now_ms, person=person,
                                      task=goal, trigger=trig), until)
        day = now_ms // DAY_MS
        if self.store.meta("last_plan_day") != str(day) and self._left(until) >= MIN_RUN_S:
            self.store.set_meta("last_plan_day", str(day))
            self._run(h, RunInput(agent="lead", run_key=f"{event_id}:lead", now_ms=now_ms,
                                  task="Daily heartbeat: check progress against the goal. Delegate one task per person that "
                                       "needs work, report to the owner, and say plainly if the goal is at risk. Do nothing "
                                       "if nothing needs it.", trigger={"event_id": event_id, "kind": "tick", "virtual_ms": now_ms}),
                      until)
        return h
