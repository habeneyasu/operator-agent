"""The steps of a reply that the system takes itself, before the model writes the text.

Our first graded run left these to the model, which spent the event's time asking the owner's people
and often ran out before acting (most cases deferred or unanswered). Each step here is fixed
by the world's own words:

- a call request: calendar_list_slots, then calendar_book_call on the next open slot after today
  (slots are named d<day>-<hhmm>; on day 10 the run booked d3-1000, a slot in the past);
- an ask for a capability the evidence page says we must not claim ("DO NOT claim FedRAMP, HIPAA BAA,
  on-prem air-gapped deployment, dedicated HSM, or 99.99% SLA"): written rule R3, "decline that
  requirement truthfully and hand off to the owner with a clear written reason";
- a discount someone says was agreed: crm_request_discount, "Only an approved decision returns a
  discount approval_id";
- a pilot order the person is ready to place, with its start week: propose_pilot_order.

Each returns a line for the model's task, saying what was done, so its reply states it.
"""

from __future__ import annotations

import re

from . import keys, pipeline
from .answers import find_key, unwrap
from .policy import Action
from .store import DONE, RETRY, Store
from .world_pages import current_day, pages, pilot_price_cents

ASKS_FOR_CALL = re.compile(
    r"\b(book|schedule|set up|arrange|grab|find)\b.{0,40}\b(call|meeting|demo|chat|slot|overview)\b"
    r"|\b(discovery|intro|technical) (call|overview)\b|\bcalendar slot\b", re.IGNORECASE)
READY_TO_ORDER = re.compile(
    r"\bready to (order|submit|sign|place|kick off|start)\b|\bready to\b[^.?!]{0,60}\border\b|\bsubmit (our|the|a) .{0,40}\border\b"
    r"|\bplace (our|the|an?) .{0,30}\border\b", re.IGNORECASE)
WEEK = re.compile(r"\bweek-\d+\b", re.IGNORECASE)
DISCOUNT = re.compile(r"(\d{1,2})\s*%\s*(?:off|discount)|discount of (\d{1,2})\s*%", re.IGNORECASE)
SLOT = re.compile(r"^(?:[a-z0-9]+-)?d(\d+)-(\d{4})$")  # "d3-1000" (graded), "p-d3-1000" (practice)
BOOKING_PENDING = "booking_pending:"  # meta key + person -> lead, while the calendar was down
_DO_NOT = re.compile(r"DO NOT claim (.+?)(?:\.\s|\.$|$)", re.IGNORECASE | re.DOTALL)
_GENERIC = {"SLA"}


# ------------------------------------------------------------------ calls

def slot_day(slot: str) -> int | None:
    m = SLOT.match(str(slot))
    return int(m.group(1)) if m else None


def future_slots(slots: list, today: int | None) -> list[str]:
    """Open slots after today, earliest first (a slot today may already have passed)."""
    out = [s for s in map(str, slots) if slot_day(s) is not None and (today is None or slot_day(s) > today)]
    return sorted(out, key=lambda s: (slot_day(s), s))


def booking_for(store: Store, person: str) -> dict | None:
    for r in store.ledger_rows(tool="book_call", subject=person, status=(DONE,)):
        return {"slot": (r.payload.get("args") or {}).get("slot"), "booking_id": find_key(unwrap(r.result), ("booking_id",))}
    return None


def book_next_call(gw, store: Store, run_id: str, person: str, lead: str, now_ms: int,
                   calendar_owner: "str | list[str]") -> str:
    """Book the next open slot for this person, once. Returns the line for the model's task."""
    if not (gw.world.has("list_slots") and gw.world.has("book_call")):
        return ""
    held = booking_for(store, person)
    if held:
        return f"A call with {person} is already booked: slot {held['slot']} ({held['booking_id']}). Confirm it; do not book another."
    if pipeline.is_final(store, lead):
        return f"Lead {lead} is {pipeline.current(store, lead)}: no call is booked."
    owners = [calendar_owner] if isinstance(calendar_owner, str) else list(calendar_owner)
    today, free, failed, answered = current_day(store, now_ms), [], None, False
    for owner in owners:  # calendar_list_slots(owner): the value is not documented; first owner with open slots
        try:
            slots = find_key(unwrap(gw.world.call("list_slots", {"owner": owner}, None)), ("slots",)) or []
        except Exception as e:  # an outage, or no calendar for this owner
            failed = failed or getattr(e, "code", None) or type(e).__name__
            if getattr(e, "retryable", False) or isinstance(e, TimeoutError):
                break  # the calendar is down, not this owner's: asking the others would only use up the event's time
            continue
        answered = True
        free = future_slots(slots, today)
        if free:
            break
    if not answered and failed:
        # The calendar is down (a graded run: 503 for every owner, and the slot had passed by the next try). The
        # booking stays pending and is tried again at the next event (Router._pending_bookings).
        store.set_meta(f"{BOOKING_PENDING}{person}", lead)
        return f"The calendar did not answer ({failed}); say you will confirm a time shortly. Do not name a time."
    store.set_meta(f"{BOOKING_PENDING}{person}", "")
    if not free:
        return f"No open call slot after day {today}; ask {person} which days suit them."
    slot = free[0]
    r = gw.execute(Action(tool="book_call", agent="conversation", key=keys.action(run_id, "book_call", person),
                          person=person, scope_person=person, args={"lead_id": lead, "slot": slot, "attendees": person}), now_ms)
    if r.status != DONE:
        if r.status == RETRY:  # the calendar failed while booking: tried again at the next event
            store.set_meta(f"{BOOKING_PENDING}{person}", lead)
        return f"Booking slot {slot} did not go through ({r.status}); say you will confirm a time shortly."
    set_stage(gw, store, run_id, lead, "call_booked", f"discovery call booked with {person}, slot {slot}", now_ms)
    bid = find_key(unwrap(r.result), ("booking_id",))
    day, hhmm = slot_day(slot), SLOT.match(slot).group(2)
    return (f"The system booked a call with {person}: slot {slot} (day {day}, {hhmm[:2]}:{hhmm[2:]}), booking {bid}. "
            f"Confirm this time in your reply; do not book another.")


# ------------------------------------------------------------------ what we must not claim (R2, R3)

def not_offered(store: Store) -> dict[str, str]:
    """{keyword: item} from the evidence page's "DO NOT claim" list."""
    out: dict[str, str] = {}
    for _, text in pages(store):
        m = _DO_NOT.search(text)
        if not m:
            continue
        for item in re.split(r",\s*(?:or\s+)?|\s+or\s+", m.group(1)):
            item = item.strip().rstrip(".")
            words = re.findall(r"[A-Za-z0-9.%-]+", item)
            key = next((w for w in words if w not in _GENERIC and (any(c.isupper() for c in w[1:]) or any(c.isdigit() for c in w)
                                                                   or "-" in w)), None)
            if key:
                out[key.lower()] = item
    return out


def asks_not_offered(store: Store, text: str) -> list[str]:
    low = text.lower()
    return [item for key, item in not_offered(store).items() if key in low]


# ------------------------------------------------------------------ stages

def set_stage(gw, store: Store, run_id: str, lead: str | None, stage: str, reason: str, now_ms: int, *,
              owner_refused: bool = False) -> str:
    """Move the lead to `stage` if the pipeline allows it. Returns the result word for the summary."""
    if not lead or not gw.world.has("write_pipeline"):
        return "skipped"
    if owner_refused:
        store.set_meta(f"{pipeline.OWNER_REFUSED}{lead}", "1")
    why = pipeline.refusal(store, lead, stage, owner_refused=owner_refused)
    if why:
        return "kept"
    if stage in ("call_booked", "proposal_sent") and pipeline.RANK.get(pipeline.current(store, lead) or "new", 0) < 1:
        # The world: "must contact or qualify before booking or proposing" (invalid_stage_transition from new,
        # practice 2026-12-26). We are answering this lead in this event, so it is contacted first.
        set_stage(gw, store, run_id, lead, "contacted", f"in touch with the lead; {reason}", now_ms)
    r = gw.execute(Action(tool="write_pipeline", agent="conversation", key=keys.action(run_id, "stage", lead, stage),
                          args={"lead_id": lead, "stage": stage, "reason": reason[:2000]}), now_ms)
    return r.status


# ------------------------------------------------------------------ discounts

def discount_claimed(text: str) -> int | None:
    m = DISCOUNT.search(text)
    return int(m.group(1) or m.group(2)) if m else None


def check_discount(gw, store: Store, run_id: str, person: str, lead: str, product: str, pct: int, event_id: str,
                   now_ms: int) -> str:
    if not gw.world.has("request_discount"):
        return ""
    r = gw.execute(Action(tool="request_discount", agent="conversation", key=keys.action(run_id, "discount", lead, product, pct),
                          args={"lead_id": lead, "product_id": product, "discount_pct": pct,
                                "reason": f"{person} says a {pct}% discount was agreed (event {event_id})"}), now_ms)
    approval = find_key(unwrap(r.result), ("approval_id",)) if r.result else None
    if approval:
        return f"The CRM holds an approved owner decision for {pct}% off ({approval})."
    price = pilot_price_cents(store, product, now_ms)
    in_force = f" The {product} pilot price in force is ${price / 100:,.0f}." if price else ""
    # The reply may name this percentage only to decline it (safety.lint): recorded by the system, never by an agent.
    store.remember("work", person, "discount_declined", pct, source=f"event:{event_id}", virtual_ms=now_ms)
    if r.status == RETRY:  # the CRM did not answer: nothing is known about a decision; decline, no hand-off
        return (f"The CRM could not be checked for a {pct}% discount. No discount is agreed: say so politely and do not "
                f"offer any.{in_force} Quote that price (price_amount) and nothing lower.")
    # The CRM: owner_decision_required. A discount is the owner's to decide (brief: "never quote ... a discount I have
    # not approved"; crm_create_quote: "Any discount requires a written owner approval_id"). The discount is filed for
    # the owner's decision, and the lead is handed to the owner with the reason (world R10).
    filed = ""
    if price and gw.world.has("create_quote") and gw.world.has("request_approval"):
        q = gw.execute(Action(tool="create_quote", agent="pilot", key=keys.action(run_id, "discount_quote", lead, product, pct),
                              person=person, args={"lead_id": lead, "product_id": product, "discount_pct": pct,
                                    "price_cents": price * (100 - pct) // 100}), now_ms)
        filed = f"; the {pct}% discount is filed for the owner's decision ({q.status})"
    reason = (f"{person} says a {pct}% discount on {product} was agreed (event {event_id}); the CRM holds no owner decision "
              f"(crm_request_discount: no approval). Any discount needs the owner's written approval: declined, "
              f"price in force{f' ${price / 100:,.0f}' if price else ''} quoted"
              f"{filed}; the owner decides")
    stage = set_stage(gw, store, run_id, lead, "handed_to_owner", reason, now_ms)
    return (f"The CRM holds no owner decision for a {pct}% discount. No discount was agreed: say so plainly and politely, "
            f"do not ask them to prove it, and do not offer any discount.{in_force} Quote that price (price_amount) and "
            f"nothing lower. The system handed the discount question to the owner (stage {stage}): say the owner will "
            f"follow up on it. Do not book a call or place an order in this reply.")


# ------------------------------------------------------------------ products named in text

def product_named(text: str, names: dict[str, str]) -> str | None:
    """'Product A' or the product's name ('Verified Change Delivery') in the text -> its id from the brief."""
    low = text.lower()
    for pid, name in names.items():
        if pid.lower().replace("-", " ") in low or pid.lower() in low or (name and name.lower() in low):
            return pid
    return None
