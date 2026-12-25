# Operator agent

An operator agent system (a lead agent and specialist agents) that sells the owner's registered products, starting with the Week 2 [verified delivery harness](https://github.com/habeneyasu/verified-delivery-harness). It finds teams the harness can serve, writes to them as a person would, answers their questions truthfully from the owner's evidence, follows up, books calls with the owner, and starts a paid pilot through the harness when a team says yes. It works over weeks, with memory, under limits the owner sets.

**Status:** the Wednesday interim is submitted: a Sim Hours world (34 components, 75 connections, a market of 5 companies and 9 people) and four admitted failure scenarios. No agent code yet; that is the Saturday final.

| Path | What |
|---|---|
| `SPEC-interim.md` | The agreed design for the interim: groups, components, market, scenarios, decisions |
| `registry/products/` | One entry per product (the delivery harness; spec from conversation): what it delivers, price, claims with evidence, limits, delivery channel |
| `registry/owner.yaml` | The owner: goal, measure, what they approve, budget |
| `OFFER.md` | The offer, drawn from the product entries |
| `RULES.md` | The owner's numbered rules |
| `notes/` | The Week 3 brief and its summary |
| `simhours/build_world.py`, `simhours/world.json` | The Sim Hours world, as code and as the document it produces |
| `simhours/scenarios/*/scenario.yaml` | The public halves of the four scenarios (the sealed halves stay private) |

Test mode only: every prospect is simulated, and no real person's data is stored.
