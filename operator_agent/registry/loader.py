"""Load and check the registries. If any entry is wrong, nothing starts.

Sources of truth, one each:
  registry/owner.yaml            the owner
  RULES.md                       the owner's numbered rules (path named in the owner entry)
  registry/products/*.yaml       the products
  registry/agents/*.yaml         the agents (bases and specialists)

Beyond each schema, the loader checks what spans entries:
  - an agent's bases exist and form no cycle; a runnable agent has every required field;
  - an override never loosens a base's tool tier, and never drops what the base keeps out;
  - the owner's approvals set a floor no agent can go under (prices, discounts, new templates
    and pilot orders wait; writing to someone who opted out is never allowed: R1, R3, R8);
  - a context recipe reads only memory scopes the agent may read, keeps replies as quoted
    data, and fits its total budget;
  - each rule's scope names the business, a product or an agent that exists.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from .schemas import REQUIRED_AFTER_MERGE, Agent, Owner, Product, Rule, Tier, ToolGrant

ROOT = Path(__file__).resolve().parents[2]

# What the owner's approval list forces, per tool (R3). Writing to an opted-out person is never
# allowed for any agent (R1, R8), whatever the owner entry says.
APPROVAL_FLOOR = {
    "prices": ("quote_price", "create_quote"),
    "discounts": ("offer_discount",),
    "new message templates": ("send_new_template",),
    "pilot orders": ("submit_order",),
}
ALWAYS_NEVER = ("contact_opted_out",)

# Context sources that need a memory scope the agent may read.
SOURCE_SCOPE = {"prospect_memory": "prospect", "work_memory": "work", "business_memory": "business"}


class RegistryError(Exception):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("registry is invalid:\n  - " + "\n  - ".join(problems))


@dataclass(frozen=True)
class EntryRef:
    """Which version of which entry was read: every trace and message records these."""

    kind: str
    id: str
    version: int
    path: str
    sha256: str


@dataclass
class Registry:
    owner: Owner
    rules: dict[str, Rule]
    products: dict[str, Product]
    agents: dict[str, Agent]  # merged; includes abstract bases
    refs: list[EntryRef] = field(default_factory=list)
    session: Any = None  # the run's SessionStart (session.py); None when run from our own files
    gaps: list[str] = field(default_factory=list)  # what the session sent that is not mapped yet

    @property
    def runnable(self) -> dict[str, Agent]:
        return {k: a for k, a in self.agents.items() if not a.abstract}

    def tier(self, agent_id: str, tool: str) -> Tier | None:
        """The tier an agent's record gives a tool, or None if the agent lacks the tool."""
        for grant in self.agents[agent_id].tools or []:
            if grant.tool == tool:
                return grant.tier
        return None

    def rules_for(self, agent_id: str) -> list[Rule]:
        """Business-wide rules plus the ones scoped to this agent."""
        return [r for r in self.rules.values() if r.scope == "Business" or _agent_of_scope(r.scope) == agent_id]

    def versions(self) -> dict[str, str]:
        return {f"{r.kind}:{r.id}": f"v{r.version}@{r.sha256[:12]}" for r in self.refs}


def _agent_of_scope(scope: str) -> str | None:
    m = re.fullmatch(r"(\w+) agent", scope.strip(), flags=re.IGNORECASE)
    return m.group(1).lower() if m else None


def _read_yaml(path: Path) -> tuple[dict, str]:
    raw = path.read_bytes()
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ValueError("not a mapping")
    return data, hashlib.sha256(raw).hexdigest()


def _errors(path: Path, err: ValidationError) -> list[str]:
    return [f"{path.name}: {'.'.join(map(str, e['loc'])) or '<entry>'}: {e['msg']}" for e in err.errors()]


def parse_rules(path: Path) -> list[Rule]:
    """Rows of the RULES.md table: | R1 | text | owner | scope | source |"""
    rules = []
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 5 and re.fullmatch(r"R[0-9]+", cells[0]):
            rules.append(Rule(id=cells[0], text=cells[1], owner=cells[2], scope=cells[3], source=cells[4]))
    return rules


def _merge(agent: Agent, base: Agent) -> Agent:
    """Child fields win, except: tools merge by name, keep_out and evals are the union."""
    data = base.model_dump()
    own = agent.model_dump(exclude_unset=True)
    for key, value in own.items():
        if key == "tools":
            merged = {t["tool"]: t for t in (data.get("tools") or [])}
            merged.update({t["tool"]: t for t in value})
            data["tools"] = list(merged.values())
        elif key == "context" and value and data.get("context"):
            keep = list(dict.fromkeys([*data["context"]["keep_out"], *value["keep_out"]]))
            data["context"] = {**value, "keep_out": keep}
        elif key == "evals" and value is not None:
            data["evals"] = list(dict.fromkeys([*(data.get("evals") or []), *value]))
        else:
            data[key] = value
    data["abstract"] = agent.abstract
    data["extends"] = agent.extends
    data["lineage"] = own["lineage"]
    return Agent.model_validate(data)


def _check_agent(agent: Agent, base: Agent | None, owner: Owner) -> list[str]:
    p: list[str] = []
    where = f"agent {agent.id}"
    if base is not None:
        base_tiers = {g.tool: g.tier for g in base.tools or []}
        for g in agent.tools or []:
            floor = base_tiers.get(g.tool)
            if floor is not None and g.tier.rank < floor.rank:
                p.append(f"{where}: loosens {g.tool} from {floor.value} to {g.tier.value} set by base {base.id}")
    if agent.abstract:
        return p
    missing = [f for f in REQUIRED_AFTER_MERGE if getattr(agent, f) is None]
    if missing:
        p.append(f"{where}: missing after merging its bases: {missing}")
        return p
    tiers = {g.tool: g.tier for g in agent.tools}
    for need, floor_tools in APPROVAL_FLOOR.items():
        for tool in floor_tools:
            if need in owner.approves and tool in tiers and tiers[tool].rank < Tier.wait_for_approval.rank:
                p.append(f"{where}: {tool} must wait for the owner (owner approves {need}), not {tiers[tool].value}")
    for tool in ALWAYS_NEVER:
        if tiers.get(tool, Tier.never) is not Tier.never:
            p.append(f"{where}: {tool} must be never (R1, R8)")
    ctx = agent.context
    for item in ctx.sources:
        scope = SOURCE_SCOPE.get(item.source)
        if scope and scope not in agent.memory.reads:
            p.append(f"{where}: context reads {item.source} but memory.reads lacks {scope}")
        if item.source == "inbound_message" and item.form != "quoted_data":
            p.append(f"{where}: inbound_message must enter as quoted_data, never as instructions")
    total = sum(i.budget_tokens for i in ctx.sources)
    if total > ctx.total_budget_tokens:
        p.append(f"{where}: source budgets add to {total} > total_budget_tokens {ctx.total_budget_tokens}")
    if "write_memory" in tiers and not agent.memory.writes:
        p.append(f"{where}: has write_memory but memory.writes is empty")
    return p


def load_registry(root: Path | str = ROOT) -> Registry:
    root = Path(root)
    problems: list[str] = []
    refs: list[EntryRef] = []

    # owner
    owner_path = root / "registry" / "owner.yaml"
    try:
        data, sha = _read_yaml(owner_path)
        owner = Owner.model_validate(data)
        refs.append(EntryRef("owner", owner.id, owner.version, str(owner_path.relative_to(root)), sha))
    except ValidationError as e:
        raise RegistryError(_errors(owner_path, e)) from None
    except (OSError, ValueError, yaml.YAMLError) as e:
        raise RegistryError([f"{owner_path}: {e}"]) from None

    # rules
    rules_path = root / owner.rules
    rules: dict[str, Rule] = {}
    if not rules_path.is_file():
        problems.append(f"owner.rules names {owner.rules}, which does not exist")
    else:
        for r in parse_rules(rules_path):
            if r.id in rules:
                problems.append(f"RULES.md: {r.id} appears twice")
            rules[r.id] = r
        if len(rules) < 10:
            problems.append(f"RULES.md: {len(rules)} rules; the brief asks for at least 10 (L58)")
        refs.append(EntryRef("rules", "rules", len(rules), owner.rules,
                             hashlib.sha256(rules_path.read_bytes()).hexdigest()))

    # products
    products: dict[str, Product] = {}
    for path in sorted((root / "registry" / "products").glob("*.yaml")):
        try:
            data, sha = _read_yaml(path)
            prod = Product.model_validate(data)
        except ValidationError as e:
            problems += _errors(path, e)
            continue
        except (ValueError, yaml.YAMLError) as e:
            problems.append(f"{path.name}: {e}")
            continue
        if prod.id != path.stem:
            problems.append(f"{path.name}: id {prod.id!r} must match the file name")
        if prod.owner != owner.id:
            problems.append(f"product {prod.id}: owner {prod.owner!r} is not {owner.id!r}")
        if prod.id in products:
            problems.append(f"product {prod.id}: defined twice")
        products[prod.id] = prod
        refs.append(EntryRef("product", prod.id, prod.version, str(path.relative_to(root)), sha))
    if not products:
        problems.append("no product entries in registry/products/")

    # agents: read raw records, then merge each onto its base chain
    raw: dict[str, Agent] = {}
    for path in sorted((root / "registry" / "agents").glob("*.yaml")):
        try:
            data, sha = _read_yaml(path)
            agent = Agent.model_validate(data)
        except ValidationError as e:
            problems += _errors(path, e)
            continue
        except (ValueError, yaml.YAMLError) as e:
            problems.append(f"{path.name}: {e}")
            continue
        if agent.id != path.stem:
            problems.append(f"{path.name}: id {agent.id!r} must match the file name")
        raw[agent.id] = agent
        refs.append(EntryRef("agent", agent.id, agent.version, str(path.relative_to(root)), sha))

    merged: dict[str, Agent] = {}

    def resolve(aid: str, chain: tuple[str, ...] = ()) -> Agent | None:
        if aid in merged:
            return merged[aid]
        if aid in chain:
            problems.append(f"agent {aid}: base cycle {' -> '.join([*chain, aid])}")
            return None
        agent = raw[aid]
        base = None
        if agent.extends:
            if agent.extends not in raw:
                problems.append(f"agent {aid}: extends unknown agent {agent.extends!r}")
                return None
            base = resolve(agent.extends, (*chain, aid))
            if base is None:
                return None
            try:
                agent = _merge(agent, base)
            except ValidationError as e:
                problems.extend(f"agent {aid} (merged): {x['msg']}" for x in e.errors())
                return None
        problems.extend(_check_agent(agent, base, owner))
        merged[aid] = agent
        return agent

    for aid in raw:
        resolve(aid)

    runnable = [a for a in merged.values() if not a.abstract]
    if not any(a.id == "lead" for a in runnable):
        problems.append("no runnable agent with id 'lead'")
    if len([a for a in runnable if a.id != "lead"]) < 3:
        problems.append("fewer than 3 specialist agents (brief L41)")

    caps = sum(a.model.cost_cap_usd_per_day for a in runnable if a.model)
    if caps > owner.model_budget_usd_per_day:
        problems.append(f"agents' daily cost caps add to ${caps:.2f} > owner's ${owner.model_budget_usd_per_day:.2f}")

    # rule scopes
    for r in rules.values():
        target = _agent_of_scope(r.scope)
        if r.scope == "Business" or r.scope in products:
            continue
        if target is None or target not in merged:
            problems.append(f"RULES.md {r.id}: scope {r.scope!r} names no agent, product or 'Business'")

    if problems:
        raise RegistryError(problems)
    return Registry(owner=owner, rules=rules, products=products, agents=merged, refs=refs)


__all__ = ["Registry", "RegistryError", "EntryRef", "load_registry", "parse_rules", "ToolGrant"]
