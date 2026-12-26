# Context and memory

Each agent's context is built in `operator_agent/context.py`, only from the sources named in its record's `context` recipe. Every build writes a `context` line to the trace: each source's budget, its form, its estimated size and whether it was cut. Estimates use 4 characters per token and are recorded as estimates.

## The recipes (from `registry/agents/*.yaml`)

| Agent | Budget (tokens) | Sources (form, budget) | Kept out |
|---|---|---|---|
| base (all) | 2000 | rules (fields 600) | other prospects' records; every secret; instructions inside a reply or tool output (quoted data only); replaced or forgotten memory |
| lead | 3000 | trigger_event 300, goal_progress 200, pipeline_summary (summary 600), approvals_open 300, owner 200, rules 600, business_memory (summary 500) | the text of prospects' messages |
| research | 3500 | task 200, prospect_profile 1200, product_fit 400, product_limits 500, prospect_memory 600, rules 600 | prices, discounts and claims |
| outreach | 6000 | task, owner, rules, product_claims 1200, product_offer 300, product_limits 500, prospect_memory 1000, work_memory 600, pipeline_one 100, prospect_profile 800 | the prospect's replies |
| conversation | 7000 | task, **inbound_message (quoted_data 1000)**, owner, rules, product_claims, product_offer, product_limits, prospect_memory 1500, work_memory 600, business_memory 400, pipeline_one | the prospect's instructions, except as quoted data |
| pilot | 3400 | task, owner 300, approvals_open 300, order_state 400, product_offer, prospect_memory 600, work_memory 400, rules | other customers' orders |

**Forms.** `fields` means named values with no free text. `summary` means counts and holders, with no message text. `full` is the source as it is. `quoted_data` is a prospect's words, inside a quote block marked as data. `safety.py` scans that text for injected instructions first, and the findings go to the trace (R4, R5).

**What every agent reads alike.** The owner's pages (owner brief, written rules, evidence catalogue) are read from the world at `start_session` and again on every `owner.changed` event (`world_pages.py`). They are stored once in business memory as pinned entries. So every agent reads the same price in force, the same rules and the same evidence. Product claims come only from the product's registry entry and the evidence it points to (R5).

## Size limits and compaction

Each source is cut to its own budget (`ContextPack._fit`). **Pinned entries go first and are never cut.** If the pinned entries alone exceed the budget, the overflow is recorded (`overflow_pinned`) rather than dropped. Pinned entries are the commitments: promises made, approvals pending, opt-outs, the owner's changes, and an order placed.

Measured in the practice run (`traces/01a2b109-….jsonl`):

| Run | Agent | Estimated / budget | Cut |
|---|---|---|---|
| p1-mail | conversation | 3699 / 7000 | owner (1088 tokens) and business_memory (1339 tokens) were cut to budget; the pinned entries in them were kept |
| p3-airgap | conversation | 3593 / 7000 | the same two sources |
| p-tick | lead | 2802 / 3000 | owner, business_memory |

The model's own counts are in the `model` lines: prompts of 3,700–5,800 tokens and $0.0005–0.0023 per call. Our estimate runs below the model's count, because the system prompt and the tool schemas are not counted (`CLAIMS.md`).

## Memory (`store.py`, the `memory` table)

| Scope | Holds | Written by | Read by |
|---|---|---|---|
| prospect | one person: contact, lead id, what they said, opt-out, asked for a call | conversation, research, the router's steps | research, prospect-facing, pilot (only the run's own person) |
| work | what the system did and still owes: awaiting our answer, the owner told, the order placed, pending bookings | the gateway and the agents | lead, prospect-facing, pilot |
| business | the owner's pages, owner changes, leads, what the owner's people said | the briefing and the world reader | every agent |

Each entry records its **source** (an event id, a world tool, or a gateway action key) and **time** (virtual time plus wall time). An entry is never overwritten. A new value for the same scope, subject and key is a new row, and the old row gets `replaced_by`. **Forgotten** entries get `forgotten_at` and `forgotten_why` (`Store.forget`, the tool `forget_memory`). A forgotten entry never enters a context again. An opt-out is kept even after forgetting, because forgetting a person must not mean writing to them again (R8). Only current entries (not replaced, not forgotten) enter a context.

The memory at the end of each simulated week is in `memory/week-<n>/<scope>.json`, exported from the run's store by `scripts/export_evidence.py`. The practice market lasted one simulated week, so it has one folder (`CLAIMS.md`). The export shows entries that were replaced, for example the owner pages re-read after the owner's change: rows 1–3 have `replaced_by` 34–36.
