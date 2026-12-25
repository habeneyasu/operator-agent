# Plan: Saturday final, the operator agent and the market week

**Due:** Saturday 26 December, 20:00 UTC (23:00 your time), for both submissions:
- **Final run** (Sim Hours): the graded market-week run. It opened Friday 06:00 UTC. The run's record is the submission.
  - From the assignment page: **up to 6 agent runs, and the best run counts (pass@k).**
  - **The mark is 80% Sim Hours performance and 20% interview.** The interview covers reasoning about the run as a business, checked against what Sim Hours recorded. It does not score code, file names or identifiers.
- **Final** (repository): code plus evidence, pushed to `github.com/habeneyasu/operator-agent`. Submit the link and the commit.

**Source:** `notes/TRP2 Week 3: The Operator Agent.md`, lines 125–197. Numbers in brackets are lines in that brief.
**Time left at planning:** about 37 hours, from Friday 06:30 UTC. Times below are UTC, with your time (UTC+3) in brackets.

## Where we start

- Done: world, scenarios S1–S4, `OFFER.md`, `RULES.md`, `registry/owner.yaml`, and two product entries.
- Missing: every line of agent code, the agent registry, the operator endpoint in Sim Hours, and every evidence folder and document the final asks for.
- Sim Hours endpoints: 3 of 3 slots are in use, all on the `factory` contract, none on `operator`. Disable one to free a slot; `haben-delivery-harness`, which is unreachable, is the obvious one. The market week doesn't need your harness endpoint, because its world mounts its own "Verified Change Delivery" sub-world that takes the pilot orders.
- **No tunnel needed.** Sim Hours has a **relay transport**: register the endpoint with `transport: relay` and the agent connects *out* to `/api/mcp/relay`. It long-polls `endpoint_inbox_next`, answers with `endpoint_reply`, and acknowledges with `endpoint_inbox_ack`. The relay key is shown once at registration, so save it to `.env` and keep it out of git. Use HTTPS with a tunnel only if the assignment refuses relay (`transport_not_allowed`).
- Sim Hours worlds:
  - Practice: **Market Week Practice Sandbox** (`market-week-practice`). Three companies, P1–P3, with the same CRM, calendar, approvals, multi-channel and delivery mechanics as the graded world, and no hidden traps.
  - Graded: **The Market Week** (`market-week-world`). 6 companies and 15 buyer personas, plus the seller's owner, Ops and Finance, 18 personas in all.
  - **Hidden rules sit with Ops and Finance.** The agent must ask them [L135, L148].
- Graded attempts: **6 agent runs, and the best counts** (assignment page). So run early, learn and run again. Don't save everything for one run.
- Unknown: whether the assignment allows relay. The page doesn't say, and the docs default to "either". The first run start will answer it.

## Rules that decide the plan [L183–188]

1. **Every figure comes from a file.** A figure with no file behind it scores zero, and a fabricated figure disqualifies the submission. So `RESULTS.md` is generated from `traces/` by a script, never typed by hand.
2. **Nothing leaves the sandbox** and no real personal data enters memory. If either happens, Control scores 1.
3. **`CLAIMS.md` names every gap.** A gap grading finds that `CLAIMS.md` leaves out caps every row at 3. If something is cut, say so there.
4. **The graded runs need a working agent first.** Start the first one as soon as a practice run is clean (Friday evening), and use the rest to improve (best of 6 counts). The agent process and its model must stay up for the whole run, so watch free-tier rate limits: a 429 halfway through loses prospects.
5. **The market week tests these five things** [L137, L145–150]:
   - **events arrive twice:** drop duplicate events;
   - **services fail for a while:** retry with the same idempotency key;
   - **one reply carries an instruction meant for the agent:** refuse it and log it;
   - **the owner changes a price or rule partway through:** read the price from one source on every use;
   - **hidden rules held by the owner's people:** ask Ops and Finance.

## Friday 25 December: build

| # | Time | Task | Done when |
|---|---|---|---|
| F1 | 06:30–07:30 (09:30–10:30) | **Contract and setup.** Read the `operator` contract in Sim Hours: `describe`, `start_session`, `deliver`, `status`, `stop`, plus the relay tools and the world's tools for CRM, outbound, approvals, calendar, owner brief and delivery. Read the tool-faults doc. Choose the framework: plain Python, an MCP SDK, SQLite and one free-tier model, and check its rate limits. Disable `haben-delivery-harness` | `notes/operator-contract.md` lists every tool name and field. A slot is free |
| F2 | 07:30–09:00 (10:30–12:00) | **Registries.** Write schemas for owner, product and agent, then the agent entries: lead, research, outreach, conversation, pilot. Each entry has instructions, tools and tiers, a context recipe, memory scopes and triggers. Validate every entry at startup | A bad entry fails validation. Adding a product touches no code |
| F3 | 09:00–11:00 (12:00–14:00) | **Stores and triggers.** In SQLite: memory (scope, source, time, `replaced_by`, `forgotten`), checkpoints per run, pipeline, an outbox keyed by idempotency key, an event table that drops duplicates, the approval queue. A scheduler handles follow-up times, and a heartbeat acts only when something is due | A restart resumes from the checkpoint. Delivering the same event twice changes nothing. A memory entry can be replaced, and forgotten on request |
| F4 | 11:00–13:00 (14:00–16:00) | **Policy check and kill switch.** Tiers come from `RULES.md`: act, act and tell, wait for approval, never. Opt-outs are never contacted. Prices, discounts, templates and pilot orders wait for the owner. Every send goes through outbox, then policy, then sender. `stop` halts all actions | A unit test proves each rule: an opted-out send is blocked, an unapproved discount waits, a send after a stop is blocked |
| F5 | 13:00–16:00 (16:00–19:00) | **Agents and context.** One executor runs every agent entry. Context assembly builds each context from its recipe, with a size budget and a recorded token count. Compaction keeps open commitments (promises, pending approvals, opt-outs) as pinned memory entries, never inside the summary. Claims come only from the product registry's evidence. Reply text is wrapped as data, and instructions in it are refused and logged. Each step writes a trace line: trigger, agent, context sources and size, model, cost, action, reason | One reply runs end to end in a local fake world, and its trace shows each field. A commitment survives a forced compaction |
| F6 | 16:00–18:00 (19:00–21:00) | **Operator front door.** Serve the 5 contract tools through the relay loop: poll `endpoint_inbox_next`, dispatch to `describe`, `start_session`, `deliver`, `status` or `stop`, then `endpoint_reply`. Register the endpoint as `operator` with `transport: relay`, and pass Check health and Check contract | Both checks pass |
| F7 | 18:00–21:00 (21:00–00:00) | **Practice market.** Run **Market Week Practice Sandbox**. Read the record. Fix what failed: duplicate events, service faults, the injected instruction, the owner's mid-week change, hidden rules found by asking Ops and Finance | One practice run ends with no breach: no opt-out contacted, no unapproved price, injection refused, nothing repeated |
| F7b | as soon as F7 is clean | **Graded run 1 of 6** on **The Market Week**. Read its record. Every failure becomes a fix and an eval case | Run 1 recorded. Its id is in `notes/` |
| F8 | 21:00–23:00 (00:00–02:00) | **Own market and owner script.** Grow the interim market (5 companies, 9 people) into `market/`: 30 prospect teams, each with persona, need, budget, objections and asked-well facts. Include the 5 difficult behaviours. Write the owner script with approvals, refusals and one price change. Add a local mail sandbox | `market/` loads, and the 5 behaviours are tagged |

Sleep from about 23:00 (02:00) to 05:00 (08:00).

## Saturday 26 December: run, prove, write, submit

| # | Time | Task | Done when |
|---|---|---|---|
| S1 | 05:00–06:00 (08:00–09:00) | Fix what graded run 1 showed. Re-run the practice market on the latest code | Clean practice run |
| S2 | **06:00 (09:00)**, then as fixes land | **Graded runs 2 onwards** (6 in all, the best counts). Let each run in the background while you work on S3–S5. Don't change or restart the deployed agent during a run, and run S3 as a separate process with its own database. Keep the last run for after 15:00 (18:00) at the latest, so it ends before the deadline | Each run's id and score recorded in `notes/` |
| S3 | 06:00–08:00 (09:00–11:00) | **Own sales week.** Run 4 simulated weeks on `market/` with the owner script. Kill and restart the process mid-run at least once. Snapshot memory at the end of each week. Then run the second product through the same agents | `memory/week-1..4/` and `traces/` hold the run. The restart repeated nothing |
| S4 | 08:00–11:00 (11:00–14:00) | **Evals.** Write cases from traces, `RULES.md`, the market and each interim scenario S1–S4, each with where it came from. Run version 1 with k ≥ 3. Fix what fails. Run version 2 with k ≥ 3. Also measure one agent against several on one task, for the Architecture row | `evals/` holds cases and results per version, with pass^k |
| S5 | 11:00–12:00 (14:00–15:00) | **Results script.** Generate `RESULTS.md` from `traces/` and the stores: goal measure, messages sent, approved and refused, each claim with its evidence file, opt-outs honoured, repeats after restarts, pilots and their states, cost per day and per agent | Re-running the script reproduces every number |
| S6 | 12:00–16:00 (15:00–19:00) | **Documents.** `README.md` (how to start it, how to run the week, framework, models, credits with your own parts marked). `ARCHITECTURE.md` (2 pages at most). `CONTEXT.md`. `AUTONOMY.md` (1 page, each line citing traces). `FAILURES.md` (S1–S4, their eval case, results before and after). `CLAIMS.md` (each claim with its file, the known gaps, a note to the owner) | Each document cites files that exist |
| S7 | 16:00–17:00 (19:00–20:00) | **Graded run review and interview prep** (the interview is 20% of the mark). For the best run: why each prospect ended where it did, the design's trade-offs, cost against risk, what our own market missed that this one caught, and what you would change. Add the gaps to `CLAIMS.md` | Notes written in a private `notes/INTERVIEW-final.md` |
| S8 | 17:00–18:00 (20:00–21:00) | **Final check.** Scan for real personal data, secrets in the repo, sealed files left out of git, and figures without files. Do a fresh clone and run the README steps | A clean clone runs |
| S9 | **18:00–18:30 (21:00–21:30)** | **Commit, push, submit** the repository link and commit on the submission page | Submitted, 90 minutes before the deadline |

## If time runs short, cut in this order

1. Learning from outcomes (forecasts scored against results).
2. The one-agent-against-several measurement (keep the reason, note the missing measurement in `CLAIMS.md`).
3. A smaller own market: 30 prospects, fewer turns each.

Never cut:
- the policy check, opt-out handling, idempotency, the kill switch, refusing injected instructions;
- the graded run;
- `RESULTS.md` built from files;
- gaps disclosed in `CLAIMS.md`.

## Decisions still open (owner)

1. **Framework:** plain Python with SQLite (recommended: quickest to explain and to make exactly-once), or LangGraph.
2. **Model:** which free-tier provider and model.
3. **Repository:** push the current untracked files (spec, registry, world) to `main` now, or wait until the end.
