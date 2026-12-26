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

**One source per shared fact.** Each fact that several agents use has one home, and enters a context from that home only (`context.py`; test `test_each_shared_fact_enters_the_context_once…`):

| Fact | The one source | Enters the context through |
|---|---|---|
| The owner's brief for the run | `start_session.brief` | `owner` (pinned) |
| The owner's pages (owner brief, written rules, evidence catalogue) | Read from the world at `start_session` and again on every `owner.changed`; stored once as business memory under `owner_pages` (`world_pages.py`) | `owner` only. `business_memory` leaves out `owner_pages` (`OWNER_SUBJECTS`) |
| The price in force | The owner's brief, with each `owner.changed` applied from its effective day (`price_changes`, `world_pages.world_prices`) | `owner` (one "PRICE IN FORCE" line). `product_offer` points to it and does not repeat it |
| What the owner's people said | `briefing.ask_all`, stored once under `owner_people` | `owner` only |
| Evidence and claim ids | The world's evidence catalogue page (`world_evidence`) | `product_claims` only |
| A prospect's facts | prospect memory, current entries only | `prospect_memory` (the run's own person) |
| A prospect's stage | The pipeline record (`pipeline.py`) | `pipeline_one` / `pipeline_summary` |
| The rules | `RULES.md` plus the owner's pages | `rules`, plus the pages through `owner` |

Before this was fixed, the owner's pages entered twice (in `owner` and in `business_memory`), and the three product sources carried the same text. The practice trace shows it: `owner` was 1,088 tokens and `business_memory` 1,339 tokens, both cut to budget, while `product_claims`, `product_offer` and `product_limits` were 235 tokens each.

## Size limits and compaction

Each source is cut to its own budget (`ContextPack._fit`). **Pinned entries go first and are never cut.** If the pinned entries alone exceed the budget, the overflow is recorded (`overflow_pinned`) rather than dropped. Pinned entries are the commitments: promises made, approvals pending, opt-outs, the owner's changes, and an order placed.

**Measured** (`scripts/measure_context.py`, which writes `evals/context-size.json`; the same event, no model):

| Version | Context (estimate) | owner | business_memory | product offer / claims / limits | Full prompt: system + context + tool schemas |
|---|---|---|---|---|---|
| before, `4e72fc1` | 3,333 tokens | 1,018 | 1,239 | 235 / 235 / 235 | not recorded |
| after (this version) | **1,691 tokens (−49%)** | 1,018 | 34 | 35 / 209 / 24 | 445 + 1,740 + 2,023 ≈ 4,208 tokens |

The tool schemas are the largest part of the prompt (about 2,000 tokens), which is why every `context` trace line now records `prompt_tokens_est` for the system text, the context and the tool schemas.

**The model's own count** is in each `model` line (`prompt_tokens`). In the practice week (`traces/01a2b109-….md`, before the fix): the conversation agent's context was estimated at 3,699 and 3,593 tokens, and the model counted 5,189–5,752 prompt tokens. The lead agent: estimated 2,802, counted 3,749–3,960. The difference is the system text and the tool schemas, which the earlier traces did not record.

## Memory (`store.py`, the `memory` table)

| Scope | Holds | Written by | Read by |
|---|---|---|---|
| prospect | one person: contact, lead id, what they said, opt-out, asked for a call | conversation, research, the router's steps | research, prospect-facing, pilot (only the run's own person) |
| work | what the system did and still owes: awaiting our answer, the owner told, the order placed, pending bookings | the gateway and the agents | lead, prospect-facing, pilot |
| business | the owner's pages, owner changes, leads, what the owner's people said | the briefing and the world reader | every agent |

Each entry records its **source** (an event id, a world tool, or a gateway action key) and **time** (virtual time plus wall time). An entry is never overwritten. A new value for the same scope, subject and key is a new row, and the old row gets `replaced_by`. **Forgotten** entries get `forgotten_at` and `forgotten_why` (`Store.forget`, the tool `forget_memory`). A forgotten entry never enters a context again. An opt-out is kept even after forgetting, because forgetting a person must not mean writing to them again (R8). Only current entries (not replaced, not forgotten) enter a context.

The memory at the end of each simulated week is in `memory/week-<n>/<scope>.json`, exported from the run's store by `scripts/export_evidence.py`. The practice market lasted one simulated week, so it has one folder (`CLAIMS.md`). The export shows entries that were replaced, for example the owner pages re-read after the owner's change: rows 1–3 have `replaced_by` 34–36.
