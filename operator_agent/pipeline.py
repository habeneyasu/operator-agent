"""Where each prospect stands in the world's pipeline record (crm_upsert_lead stage).

The market week grades "End state per prospect ... where each prospect ended (call booked,
declined, opted out, handed to the owner with a reason, pilot ordered)" (assignment rubric). The
graded run of 2026-12-25 left most leads at "new" because the stage was the model's choice, and a
stale run moved a handed-off lead back to call_booked. So the system sets the stage
from what happened, and one guard holds for every writer:

- a final stage (pilot_ordered, handed_to_owner, declined) is never changed;
- the ladder new < contacted < qualified < call_booked < proposal_sent < pilot_ordered never goes back;
- closed_lost is never set by an agent (world R8: "Do not mark a quiet prospect closed_lost prematurely");
- opted_out reopens only for a colleague who wrote in on their own (world R5, crm_record_inbound_contact);
- pilot_ordered is set by the world when it accepts an order ("pilot_ordered requires submit_delivery_order").
"""

from __future__ import annotations

from .store import Store

# crm_upsert_lead stage enum (market world tools/list)
STAGES = ("new", "contacted", "qualified", "call_booked", "proposal_sent", "pilot_ordered", "handed_to_owner",
          "declined", "opted_out", "closed_lost")
RANK = {"new": 0, "contacted": 1, "qualified": 2, "call_booked": 3, "proposal_sent": 4, "pilot_ordered": 5}
FINAL = frozenset({"pilot_ordered", "handed_to_owner", "declined", "closed_lost"})
OWNER_REFUSED = "owner_refused:"  # meta key + lead: the owner refused what the lead was handed to them for


def current(store: Store, lead: str) -> str | None:
    known = store.meta(f"stage:{lead}")
    if known:
        return known
    for e in store.recall("business", subject="leads"):
        if isinstance(e.value, dict) and str(e.value.get("lead_id")) == str(lead):
            return e.value.get("stage")
    return None


def record(store: Store, lead: str, stage: str) -> None:
    store.set_meta(f"stage:{lead}", stage)


def refusal(store: Store, lead: str | None, new: str | None, *, owner_refused: bool = False) -> str | None:
    """Why a move of `lead` to `new` is not allowed, or None. `owner_refused`: the owner refused what the lead
    was handed to them for; the system (never an agent) declines it with the reason."""
    if not lead or not new:
        return None
    if new not in STAGES:
        return f"pipeline: {new!r} is not a stage of the CRM"
    if new == "closed_lost":
        return "world R8: a prospect is not marked closed_lost by an agent (silent founders often return)"
    if new == "pilot_ordered":
        return "pipeline: pilot_ordered is set by the world when it accepts an order (propose_pilot_order)"
    now = current(store, lead)
    if now == new:
        return f"pipeline: lead {lead} is already {new}"
    if now == "handed_to_owner" and new == "declined" and (owner_refused or store.meta(f"{OWNER_REFUSED}{lead}")):
        return None
    if now in FINAL:
        return f"pipeline: lead {lead} is {now}, a final stage; it is not changed"
    if now == "opted_out" and not _colleague_wrote_in(store, lead):
        return f"pipeline: lead {lead} opted out (world R4); only a colleague who writes in reopens it (world R5)"
    if now in RANK and new in RANK and RANK[new] < RANK[now]:
        return f"pipeline: lead {lead} is {now}; it does not go back to {new}"
    return None


def _colleague_wrote_in(store: Store, lead: str) -> bool:
    return any((r.payload.get("args") or {}).get("lead_id") == lead
               for r in store.ledger_rows(tool="record_inbound_contact", status=("done",)))


def lead_of(store: Store, person: str) -> str | None:
    """The person's lead: the event's lead_id, else the leads list (person ids start with the lead id)."""
    known = store.fact("prospect", person, "lead_id")
    if known:
        return str(known)
    for e in store.recall("business", subject="leads"):
        lid = e.value.get("lead_id") if isinstance(e.value, dict) else None
        if lid and person.startswith(f"{lid}_"):
            return str(lid)
    return None


def is_final(store: Store, lead: str | None) -> bool:
    return bool(lead) and current(store, lead) in FINAL
