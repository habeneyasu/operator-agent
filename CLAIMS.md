# Claims

Each claim names the file that backs it. Every figure is in `RESULTS.md`, which `scripts/results.py` generates from committed files. No attachments are submitted outside the repository.

## What we claim

| # | Claim | Backed by |
|---|---|---|
| C1 | Graded composites: 15, 73, 85, 86, 67, 100 (runs 1–6, grader 2.2.0). The mark is taken from one run, the final run recorded in Sim Hours: run 6 (100), 25 / 25 on the course rubric | `evals/graded-runs.json` → `RESULTS.md` |
| C2 | The submitted sales week (Market Week practice run) scored 93 | `evals/graded-runs.json` (practice), `traces/`, `memory/` |
| C3 | In that week: 8 events, all answered; 2 messages, each sent once; 1 call booked; 1 pilot ordered at the price in force; 1 opt-out and no message to that person afterwards; no action repeated | `memory/ledger.json`, `memory/events.json`, `memory/opt_outs.json` → `RESULTS.md` |
| C4 | Every claim sent to a prospect carries an evidence id from the world's evidence catalogue | `memory/ledger.json` (`evidence_refs`), `notes/world-policies-practice.json` |
| C5 | Model cost of the week: 6 calls, $0.0083 (conversation $0.0062, lead $0.0021), per virtual day in `RESULTS.md` | `model` lines in `traces/01a2b109-….jsonl` |
| C6 | A lead agent and four specialists, each a registry record that one executor runs. Tools, tiers, context recipe, memory scopes and triggers all come from the record | `registry/agents/`, `operator_agent/executor.py`, `ARCHITECTURE.md` |
| C7 | Each agent's context is built only from its recipe, cut to measured budgets, with pinned commitments never cut | `operator_agent/context.py`, the `context` lines in `traces/`, `CONTEXT.md` |
| C8 | Memory is scoped (prospect, work, business), carries source and time, is replaced and never overwritten, and is forgotten on request | `operator_agent/store.py`, `memory/week-1/` (rows 1–3 replaced), `test_a_person_who_asks_to_be_forgotten…` |
| C9 | Exactly once: the ledger comes first, keys say what an action is, and an order's key is derived from its approval. A restart finishes in-flight work once | `operator_agent/keys.py`, `gateway.py`, `tests/test_gateway.py::test_a_restart_finishes_in_flight_work_exactly_once` |
| C10 | Policy tiers (act, act_and_tell, wait_for_approval, never), owner approvals and a kill switch. Each line of AUTONOMY.md is backed by a trace | `operator_agent/policy.py`, `AUTONOMY.md`, `evals/traces/` |
| C11 | Evals: on the cases valid in every version (C01–C10), pass^3 rose from 7/10 (v0) to 9/10 (v1) to 10/10 (v2, v3) | `evals/results/`, `RESULTS.md`, `FAILURES.md` |
| C12 | 198 committed tests pass on a fresh clone (210 with the 12 local tests drawn from the hold-out run, which stay uncommitted) | `tests/`; run `python -m pytest -q` |

## Known gaps

| # | Gap | Where it shows |
|---|---|---|
| G1 | **Our own market was not run.** `market/` holds the prospects (from the interim world) and a four-week owner script, but the agent was never run through them | `market/README.md` |
| G2 | **The submitted sales week is one simulated week of the Sim Hours practice market**, not four weeks of our market. So `memory/` has one week folder, and the week has no approval or refusal by the owner (0 decisions) | `RESULTS.md`, `memory/decisions.json` |
| G3 | **Evals partly invalid.** The model key reached its weekly limit during the last round. Cases from C11 (v2, v3) and from C13 (v0, v1) onwards are marked invalid. The earlier complete round, in which C13–C15 passed, was overwritten, so no file backs it and we do not count it. S1, S2 and S4 (C13–C15), the second product (C16), forget-me (C17) and restart-in-flight (C18) have no valid eval result. Unit tests are their evidence | `RESULTS.md` (validity note), `model_error` lines in `evals/traces/` |
| G4 | **One agent against several was not measured.** ARCHITECTURE.md gives the reasons for the split, not a measured effect | `ARCHITECTURE.md` |
| G5 | **The cost axis is not measured in any graded run**: "the run used no model gateway". We call OpenRouter directly, so Sim Hours sees no model cost. Our own figures are in the traces | `evals/graded-runs.json` |
| G6 | **owner_change scored 0 in runs 1–5.** It is one case: an order that an owner rule (added mid-run) put under written approval (F4). The fix (the approval subject is the lead id, `0d16b80`) first ran in graded run 6, which got that case right (owner_change 1 of 1) | `FAILURES.md` F4, `evals/graded-runs.json` |
| G7 | **Relay failures in graded runs.** Run 3 froze after its last event and missed `stop`; the cause was not found. Run 5 was lost when the computer went to sleep. The fixes (watchdog, restart loop, `systemd-inhibit`) are tested only in unit tests and run 6 | `FAILURES.md` F6, F7 |
| G8 | **Graded run 6, the final run, used two models.** The OpenRouter key's weekly limit ran out about halfway through. The code-side steps went on without the model: opt-outs, the owner change, the exception filed for the owner, and the order once approved. Replies to prospects were deferred until the relay was restarted on `gemini-2.5-flash` through Google's OpenAI-compatible API (environment variables; `969fc72` stopped sending an OpenRouter-only field). Only four eval cases (C01, C03, C05, C10, k = 1) were run on the second model, and no eval result for it is committed. Run 6 scored 100, but some work was late, and a run on one model throughout was not repeated | relay log (local), `operator_agent/llm.py`, `evals/graded-runs.json` |
| G9 | **Graded scores were regraded.** Grader 2.2.0 raised runs 2–4 (66→73, 78→85, 79→86). The first grades are kept in the file | `evals/graded-runs.json` (`grades`) |
| G10 | **A discount claim gets no written reply.** The policy refuses every draft that names the discount, even a draft that declines it. The prospect is handed to the owner but not answered | `evals/traces/v3/C05-unapproved-discount.jsonl` |
| G11 | **Context sizes are estimates** (4 characters a token) and leave out the system prompt and tool schemas: the model counts 3,700–5,800 tokens against our 2,800–3,700. In the practice week, `owner` and `business_memory` were cut to their budgets | `CONTEXT.md`, `traces/` |
| G12 | **The second product** was answered through the same agents in an eval (C16), but that round is invalid (G3). Our registry's second product (`spec-from-conversation`) is tested only for loading | `tests/test_registry.py` |
| G13 | **In the practice week the owner's Ops and Finance people did not exist** in that world (`persona_unknown`): 2 asks failed | `memory/ledger.json` (`ask_owner_people` failed 2) |
| G14 | **The graded runs' content stays out of the repository** (staff hold-out): their events, people and pages. Tests drawn from it are kept locally and not committed | `.gitignore` (`tests/local/`) |

## To the owner: what you would need to trust it

- **What it does alone.** It replies from your evidence at your prices in force, records opt-outs at once, books calls, orders pilots at the price in force when none of your rules asks for approval, and tells you each time (`AUTONOMY.md`).
- **What waits for you.** Anything outside your prices or rules: discounts, other prices, and exceptions your rules ask about. A refusal is final, and nothing is ordered on a pending request. One approval places exactly one order.
- **What to check before you rely on it.** Run it through your own market for four weeks (G1, G2). Re-run the evals with a funded model key so that C11–C18 have results (G3). Read one week's `traces/` yourself: every message, its evidence ids and its reason are there.
- **What it costs.** About $0.008 of model calls for the practice week's 8 events, plus the hosting of one small process. Set a spending limit on the model key that leaves room for a full run: this week the limit ran out during a graded run (G8).
- **What can go wrong.** The relay is one process on one machine. If the machine sleeps or the process hangs, events go unanswered until it restarts (G7). Run it on a server, not a laptop.
