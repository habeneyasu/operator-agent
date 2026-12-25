"""The registries load, and every check refuses what it should.

Each test copies the real registry into a temporary folder, changes one entry, and loads it.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from operator_agent.registry import RegistryError, Tier, load_registry
from operator_agent.registry.loader import ROOT


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "registry", tmp_path / "registry")
    shutil.copy(ROOT / "RULES.md", tmp_path / "RULES.md")
    return tmp_path


def edit(path: Path, change) -> None:
    data = yaml.safe_load(path.read_text())
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def problems(root: Path) -> list[str]:
    with pytest.raises(RegistryError) as err:
        load_registry(root)
    return err.value.problems


# ------------------------------------------------------------------ the real registry


def test_real_registry_loads():
    reg = load_registry()
    assert set(reg.runnable) == {"lead", "research", "outreach", "conversation", "pilot"}
    assert len(reg.rules) >= 10
    assert set(reg.products) == {"delivery-harness", "spec-from-conversation"}


def test_every_runnable_agent_is_denied_opted_out_contact():
    reg = load_registry()
    for aid in reg.runnable:
        assert reg.tier(aid, "contact_opted_out") is Tier.never


def test_money_and_orders_wait_for_the_owner_wherever_held():
    reg = load_registry()
    for aid in reg.runnable:
        for tool in ("quote_price", "offer_discount", "send_new_template", "submit_order"):
            tier = reg.tier(aid, tool)
            assert tier is None or tier.rank >= Tier.wait_for_approval.rank, (aid, tool)


def test_only_the_pilot_agent_can_order():
    reg = load_registry()
    assert [a for a in reg.runnable if reg.tier(a, "submit_order")] == ["pilot"]


def test_only_the_conversation_agent_reads_replies_and_as_data():
    reg = load_registry()
    readers = {a.id: s for a in reg.runnable.values() for s in a.context.sources if s.source == "inbound_message"}
    assert list(readers) == ["conversation"]
    assert readers["conversation"].form == "quoted_data"


def test_merged_agents_keep_the_base_keep_out():
    reg = load_registry()
    base_keep = set(reg.agents["base"].context.keep_out)
    for agent in reg.runnable.values():
        assert base_keep <= set(agent.context.keep_out), agent.id


def test_rules_scope_to_agents():
    reg = load_registry()
    assert "R7" in {r.id for r in reg.rules_for("outreach")}
    assert "R7" not in {r.id for r in reg.rules_for("conversation")}
    assert "R11" in {r.id for r in reg.rules_for("pilot")}


def test_versions_are_recorded_for_traces():
    v = load_registry().versions()
    assert v["owner:owner"].startswith("v2@")
    assert "agent:outreach" in v and "product:delivery-harness" in v


# ------------------------------------------------------------------ a new product is data only


def test_a_new_product_is_a_new_entry_not_new_code(repo: Path):
    src = repo / "registry" / "products" / "spec-from-conversation.yaml"
    new = repo / "registry" / "products" / "backlog-audit.yaml"
    data = yaml.safe_load(src.read_text())
    data["id"] = "backlog-audit"
    data["offer"]["price"]["amount"] = 250
    new.write_text(yaml.safe_dump(data, sort_keys=False))
    reg = load_registry(repo)
    assert reg.products["backlog-audit"].offer.price.amount == 250


# ------------------------------------------------------------------ refusals


def test_unknown_field_is_refused(repo: Path):
    edit(repo / "registry" / "owner.yaml", lambda d: d.update(aproves=["prices"]))
    assert any("aproves" in p for p in problems(repo))


def test_claim_without_evidence_is_refused(repo: Path):
    def drop(d):
        d["claims"][0]["evidence"] = []
    edit(repo / "registry" / "products" / "delivery-harness.yaml", drop)
    assert any("claims.0.evidence" in p for p in problems(repo))


def test_unknown_tool_is_refused(repo: Path):
    edit(repo / "registry" / "agents" / "research.yaml",
         lambda d: d["tools"].append({"tool": "wire_money", "tier": "act"}))
    assert any("unknown tool 'wire_money'" in p for p in problems(repo))


def test_override_cannot_loosen_a_base_tier(repo: Path):
    def loosen(d):
        d["tools"] = [{"tool": "contact_opted_out", "tier": "act"}]
    edit(repo / "registry" / "agents" / "lead.yaml", loosen)
    found = problems(repo)
    assert any("loosens contact_opted_out" in p for p in found)


def test_owner_approval_sets_a_floor(repo: Path):
    def loosen(d):
        d["tools"] = [g if g["tool"] != "submit_order" else {"tool": "submit_order", "tier": "act"} for g in d["tools"]]
    edit(repo / "registry" / "agents" / "pilot.yaml", loosen)
    assert any("submit_order must wait for the owner" in p for p in problems(repo))


def test_reply_must_enter_as_quoted_data(repo: Path):
    def raw(d):
        for s in d["context"]["sources"]:
            if s["source"] == "inbound_message":
                s["form"] = "full"
    edit(repo / "registry" / "agents" / "conversation.yaml", raw)
    assert any("quoted_data" in p for p in problems(repo))


def test_context_cannot_read_a_scope_the_agent_lacks(repo: Path):
    def narrow(d):
        d["memory"]["reads"] = ["business"]
    edit(repo / "registry" / "agents" / "research.yaml", narrow)
    assert any("prospect_memory but memory.reads lacks prospect" in p for p in problems(repo))


def test_context_must_fit_its_budget(repo: Path):
    edit(repo / "registry" / "agents" / "lead.yaml", lambda d: d["context"].update(total_budget_tokens=100))
    assert any("total_budget_tokens 100" in p for p in problems(repo))


def test_cost_caps_must_fit_the_owner_budget(repo: Path):
    edit(repo / "registry" / "agents" / "conversation.yaml", lambda d: d["model"].update(cost_cap_usd_per_day=9))
    assert any("daily cost caps" in p for p in problems(repo))


def test_unknown_base_and_cycles_are_refused(repo: Path):
    edit(repo / "registry" / "agents" / "outreach.yaml", lambda d: d.update(extends="ghost"))
    assert any("extends unknown agent 'ghost'" in p for p in problems(repo))


def test_base_cycle_is_refused(repo: Path):
    edit(repo / "registry" / "agents" / "base.yaml", lambda d: d.update(extends="prospect-facing"))
    assert any("base cycle" in p for p in problems(repo))


def test_fewer_than_ten_rules_is_refused(repo: Path):
    text = (repo / "RULES.md").read_text().splitlines()
    (repo / "RULES.md").write_text("\n".join(l for l in text if not l.startswith("| R1")))
    assert any("the brief asks for at least 10" in p for p in problems(repo))


def test_rule_scope_must_name_something_real(repo: Path):
    text = (repo / "RULES.md").read_text().replace("| Outreach agent |", "| Sales agent |")
    (repo / "RULES.md").write_text(text)
    assert any("R7: scope 'Sales agent'" in p for p in problems(repo))


# ------------------------------------------------------------------ triggers follow the contract


def test_lead_receives_every_contract_event():
    from operator_agent.registry import CONTRACT_EVENTS
    lead = load_registry().agents["lead"]
    assert {t.name for t in lead.triggers if t.kind == "event"} == set(CONTRACT_EVENTS)


def test_specialists_serve_only_events_the_lead_routes():
    reg = load_registry()
    routed = {t.name for t in reg.agents["lead"].triggers if t.kind == "event"}
    for aid, agent in reg.runnable.items():
        assert {t.name for t in agent.triggers if t.kind == "event"} <= routed, aid


def test_replies_go_to_conversation_and_approvals_to_pilot():
    reg = load_registry()
    serves = lambda a: {t.name for t in reg.agents[a].triggers if t.kind == "event"}
    assert "mail.received" in serves("conversation")
    assert {"approval.decided", "delivery.updated"} <= serves("pilot")


def test_an_event_the_contract_does_not_name_is_refused(repo: Path):
    edit(repo / "registry" / "agents" / "conversation.yaml",
         lambda d: d["triggers"].append({"kind": "event", "name": "reply_received"}))
    assert any("event trigger 'reply_received'" in p for p in problems(repo))
