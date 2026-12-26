"""The one door every action on the world goes through.

For each action: the ledger first (so a crash can neither lose nor repeat it), then the policy
check, then the world call with the action's own idempotency key. Because every write passes here:
  - after a stop no write can run (contract: stop), whichever agent asks;
  - a duplicated event or a restart finds the action already in the ledger and does not repeat it
    (brief L46; contract: a repeat does not act twice);
  - a failed call is retried with the same key, so a "committed" error (the world did it, the
    answer was lost) is not done twice (Sim Hours tool-faults doc);
  - an action that waits is filed in the owner's approval queue, and runs once approved (R3).

The world's tool names and answer shapes are not in the contract. The adapter that talks to the
world (built when the practice run shows its tools) maps our tool names to the world's and returns
answers in the shape documented on `WorldClient`. Nothing here guesses them.
"""

from __future__ import annotations

import re

from dataclasses import dataclass
from typing import Protocol

from . import keys, pipeline
from .policy import READ_TOOLS, TEMPLATE_MEMORY, TEMPLATE_REASON, Action, Decision, decide
from .world_pages import world_evidence
from .safety import render
from .registry import Registry
from .vtime import DAY_MS
from .store import APPROVED, DONE, PLANNED, REFUSED, RETRY, WAITING, LedgerRow, Stopped, Store

FAILED = "failed"  # the world refused the call outright (not retryable)
BODY_MARKER = "{{body}}"  # where the rendered message goes in the world tool's arguments
MAX_ATTEMPTS = 3  # per dispatch; a still-failing action stays RETRY and resumes later


# Our tools whose world tool takes lead_id (practice tools/list: calendar_book_call, crm_create_quote, crm_get_lead,
# crm_record_inbound_contact, crm_request_discount, crm_submit_delivery_order, crm_upsert_lead).
LEAD_KEYED = {"book_call", "create_quote", "record_inbound_contact", "request_discount", "submit_order", "write_pipeline"}

class WorldError(Exception):
    def __init__(self, message: str, *, retryable: bool, code: str | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.code = code


class WorldClient(Protocol):
    """What the gateway needs from the world adapter.

    call(tool, args, idempotency_key) runs one of our tools on the world and returns its answer.
    For `request_approval` the answer must include "approval_id": the id the world's approval queue
    gave the request. Errors raise WorldError: retryable for the contract's 500/503 and timeouts.
    """

    def call(self, tool: str, args: dict, idempotency_key: str) -> dict: ...


@dataclass(frozen=True)
class Result:
    key: str
    status: str  # a ledger status
    decision: Decision | None
    result: dict | None = None
    repeated: bool = False  # the action was already in the ledger; nothing new ran


class Gateway:
    def __init__(self, registry: Registry, store: Store, world: WorldClient, *, run_id: str):
        self.reg = registry
        self.store = store
        self.world = world
        self.run_id = run_id

    # ---------------------------------------------------------------- one action

    def execute(self, action: Action, now_ms: int) -> Result:
        existing = self.store.ledger_get(action.key)
        if existing is not None and existing.status == REFUSED and existing.payload != action.to_payload():
            # The agent corrected a refused action (e.g. a claim now written as {{claim:ID}}): nothing was sent,
            # so the refusal is kept aside and the new attempt is decided on its own.
            self.store.ledger_archive_refused(action.key)
            existing = None
        if existing is not None:
            if existing.status in (DONE, REFUSED, FAILED):
                return Result(action.key, existing.status, None, existing.result, repeated=True)
            if existing.status == WAITING:
                return self._check_waiting(existing, now_ms)
            # PLANNED, APPROVED, RETRY: in flight; run it again with the same key (below).
            action = Action.from_payload(existing.payload)
            if existing.approval_id and not action.approval_id:
                action = _with_approval(action, existing.approval_id)

        decision = decide(self.reg, self.store, action, now_ms)
        row, _ = self.store.ledger_add(
            action.key, tool=action.tool, agent=action.agent, subject=action.person, purpose=action.purpose,
            payload=action.to_payload(), status=PLANNED, reasons=list(decision.reasons), virtual_ms=now_ms,
            approval_id=action.approval_id)

        if decision.outcome == "refuse":
            self.store.ledger_update(action.key, status=REFUSED, reasons=list(decision.reasons), virtual_ms=now_ms)
            return Result(action.key, REFUSED, decision)
        if decision.outcome == "wait":
            return self._file_for_approval(action, decision, now_ms)
        return self._dispatch(action, decision, now_ms)

    # ---------------------------------------------------------------- the owner's queue (R3)

    def _file_for_approval(self, action: Action, decision: Decision, now_ms: int) -> Result:
        self.store.ledger_update(action.key, status=WAITING, reasons=list(decision.reasons), virtual_ms=now_ms)
        try:
            self.store.assert_running()
            answer = self._call_with_retries("request_approval", {
                "action_key": action.key, "tool": action.tool, "agent": action.agent, "person": action.person,
                "reasons": list(decision.reasons), "args": action.args,
                "amount_cents": _amount_cents(action),
                # The approval matches only when subject is the prospect's lead_id as the CRM shows it, for orders
                # too (Sim Hours staff, 2026-12-26: a request with an order id as subject was rejected); the details
                # go in the reason.
                "subject": action.args.get("lead_id") or self.lead_of(action.person or "") or action.person or action.key,
            }, keys.approval_request(action.key), now_ms, ledger_key=None)
        except (WorldError, Stopped) as e:
            # The request is not filed yet; the action stays WAITING without an approval id and
            # is filed again on resume (same request key, so the world sees one request).
            self.store.ledger_update(action.key, error=str(e), virtual_ms=now_ms)
            return Result(action.key, WAITING, decision)
        approval_id = str(answer["approval_id"])
        row = self.store.ledger_update(action.key, approval_id=approval_id, virtual_ms=now_ms)
        return self._check_waiting(row, now_ms)

    def _check_waiting(self, row: LedgerRow, now_ms: int) -> Result:
        if row.approval_id is None:  # filing failed earlier: file again
            action = Action.from_payload(row.payload)
            return self._file_for_approval(action, decide(self.reg, self.store, action, now_ms), now_ms)
        decided = self.store.decision(row.approval_id)
        if decided is None:  # the reasons go with it: a hand-off states them (world R10; a graded run's was empty)
            return Result(row.key, WAITING, Decision("wait", None, tuple(row.reasons)))
        if decided == "refused":
            reasons = [*row.reasons, f"owner refused approval {row.approval_id}"]
            self.store.ledger_update(row.key, status=REFUSED, virtual_ms=now_ms, reasons=reasons)
            return Result(row.key, REFUSED, Decision("refuse", None, tuple(reasons)))
        self.store.ledger_update(row.key, status=APPROVED, virtual_ms=now_ms)
        action = _with_approval(Action.from_payload(row.payload), row.approval_id)
        decision = decide(self.reg, self.store, action, now_ms)  # checked again: an opt-out may have come since
        if not decision.allowed:
            self.store.ledger_update(row.key, status=REFUSED, reasons=list(decision.reasons), virtual_ms=now_ms)
            return Result(row.key, REFUSED, decision)
        return self._dispatch(action, decision, now_ms)

    def world_opt_out(self, person: str, reason: str, *, agent: str, now_ms: int) -> Result | None:
        """World R4: record the opt-out in the world's CRM too. One key per person, so it is recorded once."""
        has = getattr(self.world, "has", None)
        if has is None or not has("crm_opt_out"):
            return None
        return self.execute(Action(tool="crm_opt_out", agent=agent, key=keys.action(self.run_id, "crm_opt_out", person),
                                   args={"person_id": person, "reason": (reason or "asked to be left alone")[:500]}), now_ms)

    def lead_of(self, person: str) -> str | None:
        if not person:
            return None
        known = self.store.fact("prospect", person, "lead_id")
        if known:
            return str(known)
        for e in self.store.recall("business", subject="leads"):
            lead = e.value if isinstance(e.value, dict) else {}
            if lead.get("lead_id") and person.startswith(f"{lead['lead_id']}_"):
                return str(lead["lead_id"])
        return None

    def world_inbound_contact(self, person: str, lead_id: str, note: str, *, agent: str, now_ms: int) -> Result | None:
        """World R5: a colleague of someone who opted out wrote in on their own: crm_record_inbound_contact, once."""
        has = getattr(self.world, "has", None)
        if has is None or not has("record_inbound_contact"):
            return None
        return self.execute(Action(tool="record_inbound_contact", agent=agent,
                                   key=keys.action(self.run_id, "record_inbound_contact", person),
                                   args={"person_id": person, "lead_id": lead_id, "note": (note or "wrote in")[:2000]}), now_ms)

    def on_decision(self, approval_id: str, decision: str, *, event_id: str, now_ms: int) -> list[Result]:
        """approval.decided: record it, then settle every action waiting on it."""
        self.store.record_decision(approval_id, decision, event_id=event_id, virtual_ms=now_ms)
        waiting = self.store.ledger_rows(approval_id=approval_id, status=(WAITING,))
        if decision == "approved":
            for r in waiting:  # the owner was asked about a new template and said yes: that kind is approved (R3)
                if r.tool == "send_message" and r.purpose and TEMPLATE_REASON in r.reasons:
                    self.store.remember("business", "owner", TEMPLATE_MEMORY + r.purpose,
                                        {"approval_id": approval_id, "action_key": r.key, "agent": r.agent},
                                        source=f"event:{event_id}", virtual_ms=now_ms, pinned=True)
        return [self._check_waiting(r, now_ms) for r in waiting]

    # ---------------------------------------------------------------- running it

    def _dispatch(self, action: Action, decision: Decision, now_ms: int) -> Result:
        args, sent = action.args, None
        if action.body is not None:
            # The text the policy checked is the text sent: rendered here, from the same registry.
            rendered = render(action.body, self.reg.products.get(action.product or ""), world_evidence(self.store))
            args, placed = _place(action.args, rendered.text)
            if not placed:
                self.store.ledger_update(action.key, status=FAILED, virtual_ms=now_ms,
                                         error=f"the arguments have no {BODY_MARKER} marker for the message")
                return Result(action.key, FAILED, decision)
            sent = {"text": rendered.text, "claims": list(rendered.claims), "limits": list(rendered.limits),
                    "evidence": list(rendered.evidence)}
            refs = [e for e in rendered.evidence if _EVIDENCE_REF.match(e)]
            if refs and action.tool == "send_message":  # world_channel_send takes evidence_refs
                args = {**args, "evidence_refs": refs}
        if action.approval_id and action.tool in ("create_quote", "submit_order"):
            args = {**args, "approval_id": action.approval_id}  # the owner's approval, bound by the system
        try:
            answer = self._call_with_retries(action.tool, args, action.key, now_ms, ledger_key=action.key)
        except Stopped as e:
            self.store.ledger_update(action.key, status=REFUSED, reasons=[*decision.reasons, f"kill switch: {e}"],
                                     virtual_ms=now_ms)
            return Result(action.key, REFUSED, decision)
        except WorldError as e:
            status = RETRY if e.retryable else FAILED
            self.store.ledger_update(action.key, status=status, error=str(e), virtual_ms=now_ms)
            return Result(action.key, status, decision)
        self.store.ledger_update(action.key, status=DONE, virtual_ms=now_ms,
                                 result={"world": answer, "sent": sent} if sent else answer)
        if action.tool == "write_pipeline" and args.get("lead_id") and args.get("stage"):
            pipeline.record(self.store, str(args["lead_id"]), str(args["stage"]))
        elif action.tool == "submit_order" and args.get("lead_id"):  # the world sets pilot_ordered on an accepted order
            pipeline.record(self.store, str(args["lead_id"]), "pilot_ordered")
        if decision.outcome == "run_and_tell":
            self.store.remember("work", "owner", f"told:{action.key}",
                                {"tool": action.tool, "agent": action.agent, "person": action.person},
                                source=f"gateway:{action.key}", virtual_ms=now_ms)
        return Result(action.key, DONE, decision, answer)

    def _call_with_retries(self, tool: str, args: dict, key: str, now_ms: int, *, ledger_key: str | None) -> dict:
        last: WorldError | None = None
        for _ in range(1 if tool in SINGLE_TRY else MAX_ATTEMPTS):
            self.store.assert_running()  # checked before every attempt: a stop wins at once
            if ledger_key:
                self.store.ledger_update(ledger_key, attempt=True, virtual_ms=now_ms)
            try:
                return self.world.call(tool, args, key)
            except WorldError as e:
                last = e
                if not e.retryable:
                    raise
        assert last is not None
        raise last

    # ---------------------------------------------------------------- after a restart

    def resume(self, now_ms: int) -> list[Result]:
        """Finish what was in flight when the process stopped, each with its own key (brief L46)."""
        results = []
        for row in self.store.ledger_rows(status=(PLANNED, APPROVED, RETRY, WAITING)):
            if row.status == WAITING:
                results.append(self._check_waiting(row, now_ms))
            elif row.tool == "send_message" and now_ms - row.created_ms > STALE_SEND_MS:
                # A message held by an outage for more than a day answers a moment that has passed: dropped.
                self.store.ledger_update(row.key, status=FAILED, error="not resumed: held more than a day", virtual_ms=now_ms)
            elif row.tool in NOT_RESUMED:  # a question or a read changes nothing: asked again by the agent if needed
                self.store.ledger_update(row.key, status=FAILED, error="not resumed: a question or read", virtual_ms=now_ms)
            else:
                results.append(self.execute(Action.from_payload(row.payload), now_ms))
        return results


STALE_SEND_MS = DAY_MS
# ask_person takes about 20 s (market world); re-asking on every tick used up the event's time.
NOT_RESUMED = frozenset({"ask_owner_people"}) | READ_TOOLS
# A slow question is not asked again inside the same event: each try can take the whole call timeout.
SINGLE_TRY = frozenset({"ask_owner_people", "ask_person"})

_EVIDENCE_REF = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$")  # world_channel_send evidence_refs item pattern


def _amount_cents(action: Action) -> int:
    """The amount the owner is asked to approve, in minor units (teamchat_request_approval: amount)."""
    if action.price is not None:
        return int(round(action.price.amount * 100))
    cents = action.args.get("price_cents")
    return int(cents) if isinstance(cents, (int, float)) else 0


def _place(value, text: str):
    """Put the rendered text where the marker is. Returns (new value, whether a marker was found)."""
    if value == BODY_MARKER:
        return text, True
    if isinstance(value, dict):
        out, found = {}, False
        for k, v in value.items():
            out[k], f = _place(v, text)
            found = found or f
        return out, found
    if isinstance(value, list):
        items = [_place(v, text) for v in value]
        return [v for v, _ in items], any(f for _, f in items)
    return value, False


def _with_approval(action: Action, approval_id: str) -> Action:
    data = action.to_payload()
    data["approval_id"] = approval_id
    return Action.from_payload(data)
