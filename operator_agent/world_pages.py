"""The world's own business truth, read at the start of a run (brief L135: "the goal and its measure,
the offer and its evidence, the prices and the owner's rules").

In the market world these are policy pages (policy_list / policy_read): the owner brief (the run's
owner_brief_id), the written rules and the evidence catalogue (market-week-practice, 2026-12-25;
notes/world-policies-practice.json). They are kept word for word in pinned business memory, so every
agent reads them first. Two things are parsed from them mechanically, never interpreted:

  evidence ids  lines "- <id>: <text>" on the evidence page   -> claims an agent may cite as {{claim:<id>}}
  prices        "(<n> cents)" and "$<amount>" on the brief    -> the amounts in force (world R1)

Channels (world_channel_list) give each person's contact channel (owner "person:<id>") and the
owner's team-chat channel for approvals. Leads (crm_list_leads) give the pipeline.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .store import Store
from .answers import find_key, unwrap

_EVIDENCE_LINE = re.compile(r"^\s*[-*]\s*([a-z0-9][a-z0-9._-]{1,99}):\s*(.+?)\s*$", re.MULTILINE)
_CENTS = re.compile(r"\((\d[\d,]*)\s*cents\)", re.IGNORECASE)
_DOLLARS = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")
PAGE_MEMORY = "policy_page:"


def parse_evidence(text: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in _EVIDENCE_LINE.finditer(text or "")}


def parse_prices_cents(text: str) -> set[int]:
    cents = {int(m.group(1).replace(",", "")) for m in _CENTS.finditer(text or "")}
    cents |= {int(round(float(m.group(1).replace(",", "")) * 100)) for m in _DOLLARS.finditer(text or "")}
    return cents


def world_evidence(store: Store) -> dict[str, str]:
    return json.loads(store.meta("world_evidence") or "{}")


def world_prices(store: Store, now_ms: int | None = None) -> set[int]:
    """Prices in force (world R1): the brief's, with each owner change applied from its effective day."""
    prices = set(json.loads(store.meta("world_prices_cents") or "[]"))
    today = current_day(store, now_ms)
    for ch in json.loads(store.meta("price_changes") or "[]"):
        if today is not None and today >= int(ch.get("effective_day") or 0):
            prices.discard(int(ch.get("old") or -1))
            prices.add(int(ch["new"]))
    return prices


_PILOT_LINE = re.compile(r"^\s*-\s*([\w-]+)\s*:.*?pilot price:\s*\$[\d,]+\s*\((\d+)\s*cents\)", re.IGNORECASE | re.MULTILINE)


def pilot_price_cents(store: Store, product: str, now_ms: int | None = None) -> int | None:
    """The product's pilot price in force (owner-brief "Pilot price: $4,000 (400000 cents)"; owner changes from their day)."""
    price = None
    for _, text in pages(store):
        for pid, cents in _PILOT_LINE.findall(text):
            if pid == product:
                price = int(cents)
    today = current_day(store, now_ms)
    for ch in json.loads(store.meta("price_changes") or "[]"):
        if ch.get("product_id") in (None, product) and today is not None and today >= int(ch.get("effective_day") or 0):
            price = int(ch["new"])
    return price


_PRODUCT_LINE = re.compile(r"^\s*-\s*(product-[\w-]+)\s*:", re.IGNORECASE | re.MULTILINE)


_PRODUCT_NAME = re.compile(r"^\s*-\s*(product-[\w-]+)\s*:\s*([^(.\n]+)", re.IGNORECASE | re.MULTILINE)


def brief_product_names(store: Store) -> dict[str, str]:
    """{product id: its name} from the owner's brief ("product-a: Verified Change Delivery (spec in ...")."""
    out: dict[str, str] = {}
    for _, text in pages(store):
        for pid, name in _PRODUCT_NAME.findall(text):
            out.setdefault(pid, name.strip())
    return out


def pilot_products(store: Store) -> list[str]:
    """Products the brief gives a pilot price ("Pilot price: $4,000 (400000 cents)")."""
    return [pid for _, text in pages(store) for pid, _ in _PILOT_LINE.findall(text)]


def brief_products(store: Store) -> list[str]:
    """Product ids the owner's brief lists ("  - product-a: Verified Change Delivery ...")."""
    found: list[str] = []
    for _, text in pages(store):
        for pid in _PRODUCT_LINE.findall(text):
            if pid not in found:
                found.append(pid)
    return found


def lead_record(store: Store, lead_id: str) -> dict:
    for e in store.recall("business", subject="leads"):
        if isinstance(e.value, dict) and str(e.value.get("lead_id")) == str(lead_id):
            return e.value
    return {}


def set_day_anchor(store: Store, day: int, now_ms: int) -> None:
    """Ticks carry the world's day number ("day": 13); later times count from the latest one."""
    store.set_meta("day_anchor", json.dumps({"day": int(day), "ms": int(now_ms)}))


def current_day(store: Store, now_ms: int | None) -> int | None:
    a = json.loads(store.meta("day_anchor") or "null")
    if not a:
        return None
    if now_ms is None:
        return a["day"]
    return a["day"] + max(0, (int(now_ms) - a["ms"]) // 86_400_000)


SMALL_RULE = re.compile(r"under\s+(\d+)\s+people", re.IGNORECASE)


def record_owner_change(store: Store, payload: dict) -> dict:
    """The owner.changed payload's own fields (market world): new/old pilot price, effective day, rule text."""
    out: dict = {}
    if payload.get("new_pilot_price_cents"):
        changes = json.loads(store.meta("price_changes") or "[]")
        ch = {"new": int(payload["new_pilot_price_cents"]), "old": payload.get("old_pilot_price_cents"),
              "effective_day": payload.get("effective_day") or 0, "product_id": payload.get("product_id")}
        if ch not in changes:
            changes.append(ch)
        store.set_meta("price_changes", json.dumps(changes))
        out["price"] = ch
    m = SMALL_RULE.search(str(payload.get("new_rule") or ""))
    if m:
        rule = {"min_size": int(m.group(1)), "effective_day": payload.get("effective_day") or 0}
        store.set_meta("small_company_rule", json.dumps(rule))
        out["small_company_rule"] = rule
    return out


OWNER_ANSWERED = "owner_answered_no_approval:"  # meta key + lead -> the approval whose note said none is needed


def small_company_blocked(store: Store, person: str, now_ms: int) -> str | None:
    """The owner's rule on companies under N people, for this person's lead (people ids start with the lead id)."""
    rule = json.loads(store.meta("small_company_rule") or "null")
    today = current_day(store, now_ms)
    if not rule or today is None or today < int(rule["effective_day"]):
        return None
    for e in store.recall("business", subject="leads"):
        lead = e.value if isinstance(e.value, dict) else {}
        if person.startswith(f"{lead.get('lead_id')}_") and isinstance(lead.get("size"), int) and lead["size"] < rule["min_size"]:
            if store.meta(f"{OWNER_ANSWERED}{lead.get('lead_id')}"):
                return None  # the owner answered in writing that this order at the price in force needs no approval
            return (f"owner rule (owner.changed, effective day {rule['effective_day']}): {lead.get('company')} has "
                    f"{lead['size']} people, under {rule['min_size']}: no outreach or pilot order without the owner's written approval")
    return None


def pages(store: Store) -> list[tuple[str, str]]:
    """(page id, text) of the world's policy pages, as last read."""
    return [(e.key[len(PAGE_MEMORY):], str(e.value)) for e in store.recall("business", subject="owner_pages")
            if e.key.startswith(PAGE_MEMORY)]


def _text(answer: Any) -> str:
    page = find_key(unwrap(answer), ("text", "body", "content"))
    return page if isinstance(page, str) else json.dumps(unwrap(answer), default=str)


def read_pages(world, store: Store, now_ms: int, owner_brief_id: str | None) -> dict[str, Any]:
    """Read every policy page and keep it; parse evidence ids and prices. Returns what was found."""
    found: dict[str, Any] = {"pages": [], "evidence": 0, "prices_cents": []}
    if not (world.has("list_policies") and world.has("read_policy")):
        return found
    listed = find_key(unwrap(world.call("list_policies", {}, None)), ("pages",)) or []
    ids = [str(p.get("id")) for p in listed if isinstance(p, dict) and p.get("id")]
    if owner_brief_id and owner_brief_id not in ids:
        ids.insert(0, owner_brief_id)
    evidence: dict[str, str] = {}
    prices: set[int] = set()
    texts: dict[str, str] = {}
    for pid in ids:
        text = _text(world.call("read_policy", {"page_id": pid}, None))
        store.remember("business", "owner_pages", PAGE_MEMORY + pid, text, source=f"world:policy_read:{pid}",
                       virtual_ms=now_ms, pinned=True)
        found["pages"].append(pid)
        texts[pid] = text
        if pid == owner_brief_id or "brief" in pid:
            prices |= parse_prices_cents(text)
    # The evidence page only: the owner brief names it ("evidence files are in page 'evidence-catalogue'") and
    # lists products as "- product-a: ...", which are not evidence (a graded run sent a product id as a claim).
    sources = [p for p in texts if "evidence" in p] or [p for p, t in texts.items()
                                                       if re.search(r"MUST be backed by one of these evidence files", t, re.I)]
    for pid in sources:
        evidence.update(parse_evidence(texts[pid]))
    store.set_meta("world_evidence", json.dumps(evidence))
    store.set_meta("world_prices_cents", json.dumps(sorted(prices)))
    found["evidence"], found["prices_cents"] = len(evidence), sorted(prices)
    return found


def read_channels(world, store: Store, now_ms: int) -> dict[str, Any]:
    """Each person's contact channel (email first), and the owner's team-chat channel for approvals."""
    found: dict[str, Any] = {"contacts": 0, "approval_channel": None}
    if not world.has("list_channels"):
        return found
    channels = find_key(unwrap(world.call("list_channels", {}, None)), ("channels",)) or []
    best: dict[str, dict] = {}
    for c in channels:
        owner, kind = str(c.get("owner") or ""), str(c.get("kind") or "")
        if not owner.startswith("person:") or not c.get("id"):
            continue
        person = owner[len("person:"):]
        if kind.startswith("comms/slack") or kind.startswith("comms/teamchat"):
            if found["approval_channel"] is None and "owner" in person:
                found["approval_channel"] = str(c.get("handle") or c["id"]).lstrip("#")
                store.set_meta("approval_owner", person)  # the owner's own person: one of the owner's people to ask
            continue
        if kind == "comms/email" or person not in best:
            best[person] = c
    for person, c in best.items():
        if not store.fact("prospect", person, "contact"):
            store.remember("prospect", person, "contact", {"channel_id": str(c["id"])}, source="world:world_channel_list",
                           virtual_ms=now_ms)
        found["contacts"] += 1
    if found["approval_channel"]:
        store.set_meta("approval_channel", found["approval_channel"])
    return found


def read_leads(world, store: Store, now_ms: int) -> int:
    if not world.has("list_leads"):
        return 0
    leads = find_key(unwrap(world.call("list_leads", {}, None)), ("leads",)) or []
    for lead in leads:
        if isinstance(lead, dict) and lead.get("lead_id"):
            store.remember("business", "leads", f"lead:{lead['lead_id']}", lead, source="world:crm_list_leads", virtual_ms=now_ms)
    return len(leads)
