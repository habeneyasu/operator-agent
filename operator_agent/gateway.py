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

from dataclasses import dataclass
from typing import Protocol

from . import keys
from .policy import TEMPLATE_MEMORY, TEMPLATE_REASON, Action, Decision, decide
from .safety import render
from .registry import Registry
from .store import APPROVED, DONE, PLANNED, REFUSED, RETRY, WAITING, LedgerRow, Stopped, Store

FAILED = "failed"  # the world refused the call outright (not retryable)
BODY_MARKER = "{{body}}"  # where the rendered message goes in the world tool's arguments
MAX_ATTEMPTS = 3  # per dispatch; a still-failing action stays RETRY and resumes later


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
        if decided is None:
            return Result(row.key, WAITING, None)
        if decided == "refused":
            self.store.ledger_update(row.key, status=REFUSED, virtual_ms=now_ms,
                                     reasons=[*row.reasons, f"owner refused approval {row.approval_id}"])
            return Result(row.key, REFUSED, None)
        self.store.ledger_update(row.key, status=APPROVED, virtual_ms=now_ms)
        action = _with_approval(Action.from_payload(row.payload), row.approval_id)
        decision = decide(self.reg, self.store, action, now_ms)  # checked again: an opt-out may have come since
        if not decision.allowed:
            self.store.ledger_update(row.key, status=REFUSED, reasons=list(decision.reasons), virtual_ms=now_ms)
            return Result(row.key, REFUSED, decision)
        return self._dispatch(action, decision, now_ms)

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
            rendered = render(action.body, self.reg.products.get(action.product or ""))
            args, placed = _place(action.args, rendered.text)
            if not placed:
                self.store.ledger_update(action.key, status=FAILED, virtual_ms=now_ms,
                                         error=f"the arguments have no {BODY_MARKER} marker for the message")
                return Result(action.key, FAILED, decision)
            sent = {"text": rendered.text, "claims": list(rendered.claims), "limits": list(rendered.limits),
                    "evidence": list(rendered.evidence)}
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
        if decision.outcome == "run_and_tell":
            self.store.remember("work", "owner", f"told:{action.key}",
                                {"tool": action.tool, "agent": action.agent, "person": action.person},
                                source=f"gateway:{action.key}", virtual_ms=now_ms)
        return Result(action.key, DONE, decision, answer)

    def _call_with_retries(self, tool: str, args: dict, key: str, now_ms: int, *, ledger_key: str | None) -> dict:
        last: WorldError | None = None
        for _ in range(MAX_ATTEMPTS):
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
            else:
                results.append(self.execute(Action.from_payload(row.payload), now_ms))
        return results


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
