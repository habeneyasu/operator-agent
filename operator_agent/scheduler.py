"""Work due in virtual time, fired on the `tick` that passes it (brief L47; contract: deliver tick).

Never the wall clock. Our own sales week drives time with ticks the same way, so one code path
serves both.
"""

from __future__ import annotations

from .store import DONE, Store
from .vtime import DAY_MS, HOUR_MS

FOLLOW_UP_GAP_MS = 3 * DAY_MS  # R7: at least 3 days apart
MAX_FOLLOW_UPS = 2  # R7: one first message and two follow-ups
PROFILE_REFRESH_MS = 2 * HOUR_MS  # SPEC-interim: profiles refreshed every two hours


def plan_follow_up(store: Store, person: str, last_send_ms: int) -> bool:
    """Schedule the next follow-up for a person, if R7 allows one. True if one was scheduled."""
    sent = store.ledger_rows(subject=person, purpose="follow_up", status=(DONE,))
    if len(sent) >= MAX_FOLLOW_UPS:
        return False
    n = len(sent) + 1
    return store.schedule("follow_up_due", person, last_send_ms + FOLLOW_UP_GAP_MS, {"n": n})


def due_work(store: Store, now_ms: int) -> list[dict]:
    """Everything due at or before now, each returned once (marked fired as it is taken)."""
    taken = []
    for item in store.due(now_ms):
        if store.mark_fired(item["id"], now_ms):
            taken.append({"id": item["id"], "name": item["name"], "subject": item["subject"],
                          "due_ms": item["due_ms"], "payload": item["payload"]})
    return taken
