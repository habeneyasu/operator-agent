"""Schemas for the three registries: owner, products and agents (brief L42, Appendix A).

An entry that fails its schema is never read by an agent: the loader refuses to start.
Every model forbids unknown fields, so a typo in an entry is an error, not a silent default.
"""

from __future__ import annotations

import datetime as dt
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ID = r"^[a-z][a-z0-9-]{1,59}$"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Lineage(Strict):
    by: str
    why: str
    date: dt.date | None = None
    evals_passed: list[str] = []


# ---------------------------------------------------------------- owner


class GoalTargets(Strict):
    qualified_calls: int = Field(ge=0)
    pilots_ordered: int = Field(ge=0)
    weeks: int = Field(ge=1)


class Goal(Strict):
    """The contract gives a goal as {text, measure} (start_session). `targets` is the same
    measure in numbers, set only where the owner stated the numbers; never derived by guessing."""

    text: str
    measure: str
    targets: GoalTargets | None = None


class Owner(Strict):
    id: str = Field(pattern=ID)
    version: int = Field(ge=1)
    name: str
    reach: str
    goal: Goal
    approves: list[Literal["prices", "discounts", "new message templates", "pilot orders"]]
    approval_limit: float = Field(ge=0)
    model_budget_usd_per_day: float = Field(gt=0)
    stand_in: str
    voice: str
    # Message kinds the owner has approved as templates (R3: a new template waits for the owner).
    # Empty: every message waits for the owner. Values: first_message, follow_up, reply, order_update.
    approved_templates: list[Literal["first_message", "follow_up", "reply", "order_update"]] = []
    rules: str  # path of RULES.md, relative to the repository root
    # The owner decides exceptions only: a price in force, and an order at it, go without approval unless an
    # owner rule asks (the market owner's note on an approval request). Discounts and other prices still wait.
    in_force_needs_no_approval: bool = False
    lineage: list[Lineage] = []


class Rule(Strict):
    """One numbered owner rule, parsed from RULES.md (the single source of the rules)."""

    id: str = Field(pattern=r"^R[0-9]+$")
    text: str
    owner: str
    scope: str  # "Business", a product id, or an agent ("Outreach agent")
    source: str


# ---------------------------------------------------------------- products


class Money(Strict):
    amount: float = Field(ge=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    per: str | None = None
    fixed: bool | None = None


class PilotTerms(Strict):
    changes: int = Field(ge=1)
    price: Money
    length_weeks: int = Field(ge=1)
    paid: str
    not_accepted: str


class ApprovedDiscount(Strict):
    id: str
    percent: float = Field(gt=0, le=100)
    applies_to: str
    approved_by: str
    approval_id: str


class Offer(Strict):
    unit: str
    price: Money
    accepted_when: str | None = None
    pilot_terms: PilotTerms | Literal["none"]
    approved_discounts: list[ApprovedDiscount] = []


class Stage(Strict):
    stage: str
    what: str


class Delivers(Strict):
    outcome: str
    stages: list[Stage] = []
    for_whom: str
    fit_signs: list[str] = Field(min_length=1)


class Claim(Strict):
    id: str = Field(pattern=r"^[A-Z][0-9]+$")
    claim: str
    evidence: list[str] = Field(min_length=1)  # a claim with no evidence cannot exist (R5)
    sendable: bool = True  # false: backed only by an attachment, never sent to a prospect


class Objection(Strict):
    objection: str
    answer: str
    evidence: list[str] = Field(min_length=1)


class DeliveryChannel(Strict):
    contract: str
    tools: list[str] = Field(min_length=1)


class Product(Strict):
    id: str = Field(pattern=ID)
    version: int = Field(ge=1)
    status: Literal["draft", "live", "paused", "retired"]
    owner: str
    evidence_repo: str
    delivers: Delivers
    offer: Offer
    claims: list[Claim] = Field(min_length=1)
    limits: list[str] = Field(min_length=1)
    delivery_channel: DeliveryChannel
    capacity: str
    objections: list[Objection] = []
    lineage: list[Lineage] = Field(min_length=1)

    @field_validator("claims")
    @classmethod
    def _unique_claim_ids(cls, claims: list[Claim]) -> list[Claim]:
        ids = [c.id for c in claims]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"duplicate claim ids: {sorted(dupes)}")
        return claims


# ---------------------------------------------------------------- agents


class Tier(str, Enum):
    """The policy tiers, from least to most strict (brief Terms: policy tier)."""

    act = "act"
    act_and_tell = "act_and_tell"
    wait_for_approval = "wait_for_approval"
    never = "never"

    @property
    def rank(self) -> int:
        return list(Tier).index(self)


# The tools the executor implements. An agent may only name these; adding a tool is code,
# adding or changing an agent is data.
TOOLS = {
    "delegate": "Give a specialist a task that names one prospect",
    "report_to_owner": "Write a progress report against the goal",
    "read_prospect_source": "Read company and people profiles from the prospect data source",
    "qualify_prospect": "Record whether a team fits a registered product, with the reason",
    "write_pipeline": "Set a prospect's stage and holder",
    "draft_message": "Write a message draft into the outbox",
    "send_message": "Send an outbox draft through the policy check to the mail sandbox",
    "send_new_template": "Send a message built on a template the owner has not approved",
    "quote_price": "State a price in a message",
    "offer_discount": "Offer a discount in a message",
    "contact_opted_out": "Write to a person who asked to be left alone",
    "book_call": "Book a call with the owner on the calendar",
    "request_approval": "Put an item in the owner's approval queue",
    "ask_owner_people": "Ask the owner, Ops or Finance a question",
    "submit_order": "Place a pilot order through the product's delivery channel",
    "order_status": "Read a pilot order's status",
    "write_memory": "Write a memory entry in an allowed scope",
    "forget_memory": "Mark memory entries forgotten on a person's request",
    "record_opt_out": "Record at once that a person asked to be left alone (R8)",
    "propose_pilot_order": "File a pilot order for the owner's approval; the system fills its fields",
    # The market world's CRM, calendar and policy tools (practice tools/list, 2026-12-25).
    "crm_opt_out": "Record the opt-out in the world's CRM (world R4)",
    "record_inbound_contact": "Record an independent inbound message from a colleague of someone who opted out (world R5)",
    "list_leads": "List the world's prospect leads",
    "list_slots": "List the owner's open call slots",
    "list_bookings": "List booked calls",
    "create_quote": "Record a price quote for a lead (needs an owner approval)",
    "request_discount": "Ask the CRM whether a written owner decision allows a discount",
    "apply_owner_policy": "Apply the owner's changed minimum price and free company size to the CRM",
    "list_policies": "List the client's policy pages",
    "read_policy": "Read one of the client's policy pages",
}

MemoryScope = Literal["prospect", "work", "business"]

ContextSource = Literal[
    "task",  # the lead agent's task: one prospect, one goal
    "trigger_event",  # the event that started the run
    "inbound_message",  # a prospect's reply, wrapped as quoted data, never instructions
    "owner",  # owner entry: goal, voice, what needs approval
    "rules",  # RULES.md, filtered to the agent's scope
    "product_offer",  # price, pilot terms, approved discounts (current version only)
    "product_claims",  # sendable claims with their evidence files
    "product_limits",
    "product_fit",  # for whom, and the signs a team is a fit (research)
    "prospect_memory",  # memory for the one prospect the task names
    "work_memory",  # what was sent, promised and is open, for that prospect
    "business_memory",  # owner decisions, price changes, hidden rules found
    "pipeline_one",  # that prospect's pipeline record
    "pipeline_summary",  # counts per stage, no message text (lead agent only)
    "prospect_profile",  # the prospect data source's profile for that company
    "approvals_open",
    "goal_progress",
    "order_state",
]


class ContextItem(Strict):
    source: ContextSource
    form: Literal["full", "fields", "summary", "quoted_data"] = "full"
    budget_tokens: int = Field(gt=0)
    note: str | None = None


class ContextRecipe(Strict):
    total_budget_tokens: int = Field(gt=0)
    sources: list[ContextItem] = Field(min_length=1)
    keep_out: list[str] = Field(min_length=1)  # what must never enter, in words

    @field_validator("sources")
    @classmethod
    def _one_entry_per_source(cls, items: list[ContextItem]) -> list[ContextItem]:
        names = [i.source for i in items]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(f"source listed twice: {sorted(dupes)}")
        return items


class ModelSpec(Strict):
    profile: str  # a model profile in config (e.g. small, mid), not a vendor name
    max_tokens_per_step: int = Field(gt=0)
    max_turns: int = Field(ge=1)
    cost_cap_usd_per_day: float = Field(gt=0)


class ToolGrant(Strict):
    tool: str
    tier: Tier

    @field_validator("tool")
    @classmethod
    def _known_tool(cls, tool: str) -> str:
        if tool not in TOOLS:
            raise ValueError(f"unknown tool {tool!r}; the executor implements {sorted(TOOLS)}")
        return tool


class Memory(Strict):
    reads: list[MemoryScope]
    writes: list[MemoryScope]


# The event kinds Sim Hours delivers through `deliver` (operator contract v1, tool 3): the
# first four are in the Week 3 scenarios, the last two are named by the brief.
CONTRACT_EVENTS = ("tick", "mail.received", "approval.decided", "owner.changed", "call.updated", "delivery.updated")

# Work that falls due in virtual time and is checked on each `tick` (brief L47: follow-up
# times and a heartbeat; SPEC-interim connections: profiles refreshed every two hours).
SCHEDULES = ("heartbeat", "follow_up_due", "profile_refresh")

# Work the lead agent hands a specialist (SPEC-interim connections: tasks, each naming one prospect).
TASKS = ("task_assigned",)

TRIGGER_NAMES = {"event": CONTRACT_EVENTS, "schedule": SCHEDULES, "task": TASKS}


class Trigger(Strict):
    """What starts an agent. Events arrive from Sim Hours and the lead agent routes them
    (SPEC-interim component 28); a specialist's event trigger names the events it serves."""

    kind: Literal["event", "schedule", "task"]
    name: str
    note: str | None = None

    @model_validator(mode="after")
    def _known_name(self) -> "Trigger":
        allowed = TRIGGER_NAMES[self.kind]
        if self.name not in allowed:
            raise ValueError(f"{self.kind} trigger {self.name!r} is not one of {list(allowed)}")
        return self


class Agent(Strict):
    """One agent record. With `extends`, unset fields come from the base agent."""

    id: str = Field(pattern=ID)
    version: int = Field(ge=1)
    abstract: bool = False  # a base only: never run
    extends: str | None = None
    role: str | None = None
    goal: str | None = None
    instructions: str | None = None
    model: ModelSpec | None = None
    tools: list[ToolGrant] | None = None
    context: ContextRecipe | None = None
    memory: Memory | None = None
    triggers: list[Trigger] | None = None
    skills: list[str] | None = None
    evals: list[str] | None = None
    lineage: list[Lineage] = Field(min_length=1)


# The fields a runnable agent must have once its bases are merged.
REQUIRED_AFTER_MERGE = ("role", "goal", "instructions", "model", "tools", "context", "memory", "triggers")
