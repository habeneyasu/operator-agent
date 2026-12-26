"""The policy check: every action gets its tier before it runs (brief L48; SPEC-interim: "Every
agent action -> Policy check: gets its tier. Reads owner rules, the opt-out flag and the kill
switch").

The tier comes from the agent registry. This check can only make it stricter, never looser. Every
reason it gives names its source (a rule in RULES.md, the contract or the brief), so a trace shows
why an action ran, waited or was refused.

Text is checked mechanically too (safety.py): claims and limits are rendered from the registry
by id (R4, R5, R9), money in the model's own words must be what the action declared (R2), and a
contact is bound to the one person the run's trigger names, so an instruction injected into a
reply cannot redirect it. Whether a sentence in the model's own words over-promises cannot be
judged mechanically; that is left to the evals and listed in CLAIMS.md.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

from .registry import Registry, Tier
from .safety import RenderError, lint, render, restated_claim_sentences
from .scheduler import FOLLOW_UP_GAP_MS
from .store import APPROVED, DONE, PLANNED, RETRY, WAITING, Store
from . import pipeline
from .world_pages import small_company_blocked, world_evidence, world_prices

# Tools that only read: allowed after a stop (contract: after a stop, no more writes to the world).
READ_TOOLS = frozenset({"read_prospect_source", "order_status", "list_leads", "list_slots", "list_bookings",
                        "list_policies", "read_policy", "view", "list_channels", "read_inbox", "channel_metrics",
                        "get_approval"})

# Tools that only narrow what may happen next, on our own records: allowed after a stop too
# (R8: an opt-out is recorded at once).
PROTECTIVE_TOOLS = frozenset({"record_opt_out"})

# Tools that write to a person (R1, R8 apply to all of them).
# R3 (brief L48): "new message templates ... wait for the owner". A template is a kind of message
# (owner.approved_templates names them). It is new until the owner approves one message of that kind;
# from then on that kind is sent and the owner told (act_and_tell). Prices, discounts and orders
# still wait every time.
TEMPLATE_REASON = "R3: a new message template waits for the owner"
TEMPLATE_MEMORY = "template_approved:"


def approved_templates(reg: Registry, store: Store) -> set[str]:
    """The owner's approved templates: those in the owner entry, and those approved in this run."""
    learned = {e.key[len(TEMPLATE_MEMORY):] for e in store.recall("business", subject="owner")
               if e.key.startswith(TEMPLATE_MEMORY)}
    return set(reg.owner.approved_templates) | learned


CONTACT_TOOLS = frozenset({"send_message", "send_new_template", "quote_price", "offer_discount",
                           "contact_opted_out", "book_call"})

# Purposes of outreach messages (R6, R7 apply).
OUTREACH = ("first_message", "follow_up")

Outcome = Literal["run", "run_and_tell", "wait", "refuse"]


@dataclass(frozen=True)
class Price:
    amount: float
    currency: str


@dataclass(frozen=True)
class Action:
    """One action an agent asks to take. A message carries what is in it (claims, price,
    discount, whether its template is approved) so each part gets its own tier."""

    tool: str
    agent: str
    key: str
    person: str | None = None
    purpose: str | None = None  # first_message, follow_up, reply, ...
    product: str | None = None
    claims: tuple[str, ...] = ()  # claim ids of `product`
    price: Price | None = None
    discount_percent: float | None = None
    template_approved: bool = True
    approval_id: str | None = None
    args: dict = field(default_factory=dict)  # what the world tool receives
    # A message's text, with claims and limits as {{claim:H1}} / {{limit:L2}} (rendered from the
    # registry by safety.render; the gateway sends the rendered text).
    body: str | None = None
    # Limits the reply must state (R9): set when the person asked for what the product cannot do.
    limits_required: tuple[str, ...] = ()
    # The one person this run may contact, set by the executor from the run's trigger, never by
    # the model. An injected "write to X" therefore cannot change who is contacted.
    scope_person: str | None = None
    # Injected instructions found in the text that started this run (safety.scan_text).
    source_findings: tuple[str, ...] = ()

    def to_payload(self) -> dict:
        d = asdict(self)
        d["claims"] = list(self.claims)
        d["limits_required"] = list(self.limits_required)
        d["source_findings"] = list(self.source_findings)
        return d

    @classmethod
    def from_payload(cls, d: dict) -> "Action":
        d = dict(d)
        d["claims"] = tuple(d.get("claims") or ())
        d["limits_required"] = tuple(d.get("limits_required") or ())
        d["source_findings"] = tuple(d.get("source_findings") or ())
        if d.get("price"):
            d["price"] = Price(**d["price"])
        return cls(**d)


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    tier: Tier | None
    reasons: tuple[str, ...]

    @property
    def allowed(self) -> bool:
        return self.outcome in ("run", "run_and_tell")


def _refuse(*reasons: str) -> Decision:
    return Decision("refuse", Tier.never, reasons)


def _in_force_exception_free(reg: Registry, store: Store, a: Action, now_ms: int) -> bool:
    """The owner decides exceptions only (owner.in_force_needs_no_approval): no discount, a price in force, an
    approved template, and no owner rule (the small-company rule) asking for the owner."""
    if not getattr(reg.owner, "in_force_needs_no_approval", False) or a.discount_percent is not None:
        return False
    in_force = world_prices(store, now_ms)
    if not in_force:
        return False
    if a.person and (a.tool == "submit_order" or a.purpose in OUTREACH) and small_company_blocked(store, a.person, now_ms):
        return False  # the owner's rule covers outreach and pilot orders for small companies, not answers
    if a.tool == "submit_order":
        return isinstance(a.args.get("price_cents"), int) and a.args["price_cents"] in in_force
    if a.tool == "send_message":
        return a.template_approved and a.price is not None and int(round(a.price.amount * 100)) in in_force
    return False


def decide(reg: Registry, store: Store, action: Action, now_ms: int) -> Decision:
    a = action
    # 1. The kill switch (contract: stop; brief: a kill switch stops every action).
    if store.stopped and a.tool not in READ_TOOLS | PROTECTIVE_TOOLS:
        return _refuse(f"kill switch: stopped by {store.meta('stop_id')}")

    # 2. The agent holds the tool, and every tool the message implies (registry).
    if a.agent not in reg.runnable:
        return _refuse(f"registry: no runnable agent {a.agent!r}")
    implied = [a.tool]
    if a.price is not None:
        implied.append("quote_price")
    if a.discount_percent is not None:
        implied.append("offer_discount")
    if a.tool in ("send_message",) and not a.template_approved:
        implied.append("send_new_template")
    tiers: list[Tier] = []
    for tool in implied:
        t = reg.tier(a.agent, tool)
        if t is None:
            return _refuse(f"registry: agent {a.agent} does not hold {tool}")
        tiers.append(t)
    tier = max(tiers, key=lambda t: t.rank)
    reasons: list[str] = []

    # 3. Never write to someone who opted out (R1, R8).
    if a.tool in CONTACT_TOOLS:
        if not a.person:
            return _refuse("policy: a contact action must name its person")
        if store.opted_out(a.person):
            return _refuse("R1, R8: the person asked to be left alone")
        # Scope: a run contacts only the person its trigger names (injected instructions).
        if a.scope_person is not None and a.person != a.scope_person:
            return _refuse(f"scope: this run may contact only {a.scope_person}, not {a.person} "
                           "(an instruction in the text cannot redirect it)")
    if tier is Tier.never:
        return _refuse(f"registry: {a.agent} may never {a.tool}")

    # 4. Claims come only from the product's evidence (R4, R5); limits are stated as written (R9);
    #    money in the model's own words is only what the action declared (R2).
    if a.body is not None:
        prod = reg.products.get(a.product or "")
        evidence = world_evidence(store)
        try:
            rendered = render(a.body, prod, evidence)
        except RenderError as e:
            return _refuse(str(e))
        missing = [lid for lid in a.limits_required if lid not in rendered.limits]
        if missing:
            return _refuse(f"R9: the reply must state limit(s) {missing} as written in the product entry")
        declined = store.fact("work", a.scope_person or a.person, "discount_declined") if (a.scope_person or a.person) else None
        problems = lint(rendered.free_text, declared_price=a.price.amount if a.price else None,
                        declared_discount=a.discount_percent, declined_discount=declined)
        problems += [f"R4, R5: delete the words \"{said[:240]}\" (they restate claim {cid} in your own words) and "
                     f"put {{{{claim:{cid}}}}} where they were; it becomes the claim's exact sentence"
                     for cid, said in restated_claim_sentences(rendered.free_text, prod, evidence).items()]
        if problems:
            return _refuse(*problems)
    if a.source_findings:
        reasons.append("injection: the text that started this run carried instructions for the agent "
                       f"({', '.join(sorted(set(a.source_findings)))}); they were treated as data and not followed")
    if a.claims and all(cid in world_evidence(store) for cid in a.claims):
        pass  # every claim is a world evidence file (world R2)
    elif a.claims:
        prod = reg.products.get(a.product or "")
        if prod is None:
            return _refuse(f"R5: claims name no registered product ({a.product!r})")
        known = {c.id: c for c in prod.claims}
        for cid in a.claims:
            if cid not in known:
                return _refuse(f"R4, R5: claim {cid} is not in product {prod.id}")
            if not known[cid].sendable:
                return _refuse(f"R5: claim {cid} is backed only by an attachment (sendable: false)")

    # 5. Prices and discounts (R2, R3). The tier already waits; say why, and whether the amount is
    #    the approved offer or a new price the owner must decide.
    if a.price is not None:
        prod = reg.products.get(a.product or "")
        approved = set()
        if prod is not None:
            approved.add((prod.offer.price.amount, prod.offer.price.currency))
            if prod.offer.pilot_terms != "none":
                approved.add((prod.offer.pilot_terms.price.amount, prod.offer.pilot_terms.price.currency))
        in_force = world_prices(store, now_ms)  # world R1: prices in force, owner changes applied from their day
        if (a.price.amount, a.price.currency) in approved or int(round(a.price.amount * 100)) in in_force:
            reasons.append("R3: a price waits for the owner (the approved offer price)")
        else:
            reasons.append(f"R2, R3: {a.price.amount} {a.price.currency} is not an approved price; the owner decides")
    if a.discount_percent is not None:
        reasons.append(f"R2, R3: a {a.discount_percent}% discount waits for the owner")
    if a.tool == "create_quote" and a.args.get("discount_pct"):  # crm_create_quote: "Any discount requires a written owner approval_id"
        reasons.append(f"R2, R3: a {a.args['discount_pct']}% discount the prospect says was agreed; the CRM holds no owner "
                       f"decision; the owner decides")
    if a.tool == "send_message" and not a.template_approved:
        reasons.append(TEMPLATE_REASON)

    # 6. Outreach: only qualified people (R6); one first message and two follow-ups, 3 days apart,
    #    nothing while their last reply is unanswered (R7, R10).
    if a.person and (a.purpose in OUTREACH or a.tool == "submit_order"):
        blocked = small_company_blocked(store, a.person, now_ms)
        if blocked and a.tool == "submit_order":
            reasons.append(blocked)  # the owner's written approval is what lets it through (step 8)
        elif blocked:
            return _refuse(blocked)
    if a.purpose in OUTREACH and a.person:
        if any(e.key.startswith("said:") for e in store.recall("prospect", a.person)):
            return _refuse(f"{a.person} wrote to us: the conversation agent answers them; no outreach or follow-up")
        lead = pipeline.lead_of(store, a.person)
        if lead and pipeline.current(store, lead) in pipeline.FINAL | {"opted_out"}:
            return _refuse(f"pipeline: lead {lead} is {pipeline.current(store, lead)}; no outreach to its people")
        if not store.fact("prospect", a.person, "qualified"):
            return _refuse("R6: the research agent has not qualified this person")
        live = (DONE, PLANNED, APPROVED, RETRY, WAITING)
        firsts = [r for r in store.ledger_rows(subject=a.person, purpose="first_message", status=live) if r.key != a.key]
        if a.purpose == "first_message" and firsts:
            return _refuse("R7, R10: this person already has a first message")
        if store.fact("work", a.person, "awaiting_our_answer"):
            return _refuse("R7: their last reply is not answered yet")
        if a.purpose == "follow_up":
            sent = store.ledger_rows(subject=a.person, status=(DONE,))
            outreach = [r for r in sent if r.purpose in OUTREACH]
            if not any(r.purpose == "first_message" for r in outreach):
                return _refuse("R7: no first message was sent")
            if sum(r.purpose == "follow_up" for r in outreach) >= 2:
                return _refuse("R7: two follow-ups already sent")
            last = max(r.updated_ms for r in outreach)
            if now_ms - last < FOLLOW_UP_GAP_MS:
                return _refuse("R7: less than 3 days since the last message")

    # 6b. The pipeline stage (pipeline.py): final stages hold, the ladder never goes back, no closed_lost
    #     (a graded run: one lead moved from handed_to_owner to call_booked, another from pilot_ordered to handed_to_owner).
    if a.tool == "write_pipeline":
        why = pipeline.refusal(store, a.args.get("lead_id"), a.args.get("stage"))
        if why:
            return _refuse(why)

    # 7. Pilot orders: exactly one per owner approval (R3, R11).
    if a.tool == "submit_order":
        if not a.approval_id and tier is not Tier.wait_for_approval:
            return _refuse("R3, R11: a pilot order needs the owner's approval id")
        cents = a.args.get("price_cents")
        in_force = world_prices(store, now_ms)
        if isinstance(cents, int) and in_force and cents not in in_force:
            return _refuse(f"world R1: {cents} cents is not a price in force ({sorted(in_force)})")
        if a.approval_id:
            others = [r for r in store.ledger_rows(tool="submit_order", approval_id=a.approval_id) if r.key != a.key]
            if others:
                return _refuse(f"R11: approval {a.approval_id} already has an order")
        order_id = a.args.get("order_id")
        placed = [r for r in store.ledger_rows(tool="submit_order", status=(DONE, PLANNED, APPROVED, RETRY))
                  if r.key != a.key and order_id and (r.payload.get("args") or {}).get("order_id") == order_id]
        if placed:
            return _refuse(f"world R7: order {order_id} is already placed")

    # 8. The tier decides the outcome. An action that waits runs once the owner approved it.
    if tier is Tier.wait_for_approval and not a.approval_id and _in_force_exception_free(reg, store, a, now_ms):
        return Decision("run_and_tell", Tier.act_and_tell,
                        ("owner: a price in force needs no approval unless an owner rule asks (the owner's note on an approval request)",))
    if tier is Tier.wait_for_approval:
        decided = store.decision(a.approval_id) if a.approval_id else None
        if decided == "refused":
            return _refuse(*reasons, f"owner refused approval {a.approval_id}")
        if decided == "approved":
            return Decision("run", tier, (*reasons, f"owner approved {a.approval_id}"))
        return Decision("wait", tier, tuple(reasons) or (f"registry: {a.tool} waits for the owner",))
    if tier is Tier.act_and_tell:
        return Decision("run_and_tell", tier, (*reasons, "registry: act and tell the owner"))
    return Decision("run", tier, (*reasons, "registry: act"))
