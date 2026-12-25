"""Idempotency keys. A key says what an action is, so the same action always gets the same key.

Never random: after a crash, a timeout or a "committed" error (the world did the action but the
answer was lost; Sim Hours tool-faults doc), the retry carries the same key and the world can
recognise the repeat. Brief L46: no message is sent twice, no pilot is ordered twice.
"""

from __future__ import annotations

import hashlib
import json


def make_key(run_id: str, *parts: str | int) -> str:
    digest = hashlib.sha256(json.dumps([run_id, *parts], separators=(",", ":")).encode()).hexdigest()
    return f"op-{digest[:32]}"


def first_message(run_id: str, person: str) -> str:
    """R7, R10: one first message per person, ever."""
    return make_key(run_id, "first_message", person)


def follow_up(run_id: str, person: str, n: int) -> str:
    """R7: follow-up 1 and 2, each its own key."""
    return make_key(run_id, "follow_up", person, n)


def reply(run_id: str, mail_event_id: str) -> str:
    """One answer per mail received: a duplicated mail event answers once."""
    return make_key(run_id, "reply", mail_event_id)


def pilot_order(run_id: str, approval_id: str) -> str:
    """R11: the order's key is derived from the owner's approval, so one approval is one order."""
    return make_key(run_id, "pilot_order", approval_id)


def approval_request(action_key: str) -> str:
    """The request to the owner for one waiting action."""
    return f"apr-{action_key}"


def action(run_id: str, tool: str, *parts: str | int) -> str:
    """Any other action: name what makes it unique (the event it answers, the person, the slot)."""
    return make_key(run_id, tool, *parts)
