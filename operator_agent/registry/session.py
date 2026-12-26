"""The session layer: the registry for one Sim Hours run, built from `start_session`.

In the market week the owner's brief, goal and products come from Sim Hours (operator contract
v1, tool 2; brief L135: "the goal and its measure, the offer and its evidence, the prices and the
owner's rules"). This module takes exactly the fields the contract names and builds the run's
registry from them. The same agent entries run unchanged.

What the contract does not specify is kept as received and listed in `Registry.gaps`, never
guessed: the shape of `brief`, of `products`, and the format of the time fields. The practice run
shows them; the mapping is added then.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError

from .loader import EntryRef, Registry
from .schemas import Goal, Product

Timestamp = str | int | float  # the contract does not give the format


class SessionGoal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    text: str
    measure: str


class SessionWorld(BaseModel):
    # extra="allow": the practice run (2026-12-25) sent world fields the contract PDF does not list;
    # refusing them refused the whole run. Unknown fields are kept and named in the gaps.
    model_config = ConfigDict(extra="allow", frozen=True)
    mcp_url: str
    # Listed in the contract PDF, but Sim Hours' own contract check sends world without it
    # (relay log, 2026-12-25): optional, so the session is accepted; without it the world door is
    # called with no token and any refusal is traced as a gap.
    operator_token: SecretStr | None = None  # never printed, logged or traced
    expires_at: Timestamp
    # Sent by the practice run (2026-12-25), not in the contract PDF: where and how we call Sim Hours
    # back (inbound webhooks) and how its webhooks to us are signed. Secrets: never printed or traced.
    inbound_url: str | None = None
    inbound_secret: SecretStr | None = None
    webhook_secret: SecretStr | None = None


class SessionStart(BaseModel):
    """`start_session` input, field for field from operator contract v1.

    Fields the contract does not list are kept (extra="allow") so the practice run can show
    them, but nothing reads them.
    """

    model_config = ConfigDict(extra="allow", frozen=True)

    run_id: str
    client_name: str
    brief: Any
    goal: SessionGoal
    world: SessionWorld
    virtual_now: Timestamp
    owner_brief_id: str | None = None
    products: Any = None
    deadline_at: Timestamp | None = None

    @property
    def extra_fields(self) -> list[str]:
        return sorted(self.model_extra or {})


def session_registry(base: Registry, start: SessionStart) -> Registry:
    """The registry for one run: our agents and rules, the session's goal and products.

    - Agents: unchanged, from the agent registry.
    - Rules: RULES.md stays the floor. R1-R5 are the brief's own safety rules (L8, L45, L48),
      which the market week grades (opt-outs, unapproved prices, claims without evidence).
      Rules the world's owner adds are read during the run, not here.
    - Goal: the session's {text, measure}. No numeric targets are derived from the text.
    - Products: the session's, only where an entry passes the product schema as sent. Our own
      product files are not used in a session: the world's offer comes with the world's
      evidence (L135), and a claim backed only by our files would not be backed there.
    """
    gaps: list[str] = []

    # The client is the session's (contract: client_name); our owner entry keeps voice and approvals.
    owner = base.owner.model_copy(update={"goal": Goal(text=start.goal.text, measure=start.goal.measure),
                                          "name": start.client_name or base.owner.name})

    products: dict[str, Product] = {}
    raw = start.products
    if raw is None:
        gaps.append("start_session sent no products: the offer must be read from the owner's brief in the world")
    else:
        items = raw if isinstance(raw, list) else [raw]
        for i, item in enumerate(items):
            if isinstance(item, str):  # the practice run sends product ids (2026-12-25)
                if item in base.products:
                    products[item] = base.products[item]  # the same id as our registered, evidence-backed entry
                else:
                    gaps.append(f"session product id {item!r} is not in our product registry; its offer is read from the brief")
                continue
            try:
                prod = Product.model_validate(item)
            except ValidationError:
                gaps.append(f"session product #{i} does not match the product schema; kept as received, unmapped")
                continue
            products[prod.id] = prod

    if not isinstance(start.brief, str):
        gaps.append(f"start_session brief is a {type(start.brief).__name__}, not text; kept as received")
    if start.extra_fields:
        gaps.append(f"start_session sent fields the contract does not list: {start.extra_fields}")
    world_extra = sorted(start.world.model_extra or {})
    if world_extra:
        gaps.append(f"start_session world sent fields we do not read: {world_extra}")

    refs = [r for r in base.refs if r.kind != "product"]
    refs.append(EntryRef("session", start.run_id, 1, "start_session", ""))
    refs += [EntryRef("product", p.id, p.version, "start_session", "") for p in products.values()]

    return replace(base, owner=owner, products=products, refs=refs, session=start, gaps=gaps)
