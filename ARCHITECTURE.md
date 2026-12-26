# Architecture

Plain Python 3.12 and SQLite, the MCP Python SDK for the operator contract and the relay, and one OpenAI-compatible model API (`openai/gpt-4.1-mini` through OpenRouter, `operator_agent/llm.py`). It has no agent framework: each agent is a registry record that one executor runs.

## The agents

| Agent | Record | Does | Its own tools (tier) |
|---|---|---|---|
| Lead | `registry/agents/lead.yaml` | Reads every event, chooses which specialist acts on which single prospect, reports against the measure, asks the owner's people | delegate, report_to_owner (act); ask_owner_people (act_and_tell) |
| Research | `research.yaml` | Qualifies teams for a registered product, with a reason (R6) | read_prospect_source, qualify_prospect (act) |
| Outreach | `outreach.yaml` (extends `prospect-facing`) | First messages and at most two follow-ups (R7) | send_message (act_and_tell); quote_price, offer_discount, send_new_template (wait_for_approval) |
| Conversation | `conversation.yaml` (extends `prospect-facing`) | Answers replies from the evidence, records opt-outs, books calls, proposes pilots | book_call (act_and_tell); record_opt_out, propose_pilot_order (act) |
| Pilot | `pilot.yaml` | Places the approved order, tracks it, tells the customer | submit_order, create_quote, quote_price (wait_for_approval) |

`base.yaml` gives every agent `contact_opted_out: never` (R1, R8). An extending record can only add tools or make a tier stricter (`tests/test_registry.py`).

**Why several agents and not one.** Each one sees only what its job needs. The research agent never sees mail. The lead agent never sees what prospects wrote (`keep_out` in `lead.yaml`). Only prospect-facing agents can write to a prospect, and only the pilot agent can order. If an injected line reaches the conversation agent, it still cannot order: the tool is not in that agent's record. A single agent would need all the tools and all the context in every call.

**Measured: one agent against several.** `evals/solo.py` turns the registry into one agent: every run gets every tool (24) and every context source (budget 10,200 tokens), and keeps its own instructions and trigger. Two measurements:

| | Specialists (v4) | One agent (`--solo`) | Source |
|---|---|---|---|
| Tools offered to the model, per agent | outreach 2, research 5, pilot 8, lead 11, conversation 14 | 24 in every run | `evals/context-size.json` (`per_agent_tools`) |
| Tool schemas, estimated tokens | 381 to 2,023 | 3,340 in every call | same |
| Prompt tokens per call, the model's own count (C04, C05, C11, C19, first trials) | 56,944 in 13 calls: 4,380 a call | 71,014 in 12 calls: 5,918 a call (+35%) | `evals/traces/gemini-2.5-flash/v4/`, `…/v4-solo/` (`model` lines) |
| pass^3 on C04 hidden instruction, C05 discount, C11 one approval one order, C19 discount reply | 4 of 4 | 4 of 4 | `evals/results/gemini-2.5-flash/` |

What this shows: on these four cases, the split changed cost, not outcomes. The safety held in the one-agent version too, because it does not depend on the split: the policy tiers, the ledger and the steps done in code (`policy.py`, `gateway.py`, `steps.py`) check every action, whichever agent proposes it. The split buys a smaller prompt in every call and a narrower reach for each agent (an injected line at outreach cannot reach the order tool), which these four cases do not test. Not measured: more cases, other models, the graded world.

## How an event flows

```
Sim Hours ── relay (operator_agent/relay.py) ── service.deliver (service.py: idempotent per event_id)
   └─ Router (router.py): routing in code, by event kind
        ├─ steps.py: steps the system takes itself (opt-out, discount check, booking, stage)
        └─ Executor (executor.py): the agent's record → context (context.py) → model → actions
              └─ Gateway (gateway.py): ledger → policy (policy.py) → world call with the action's key
```

- **Routing is code, not the model** (`router.py`). `mail.received` goes to the conversation agent and `approval.decided` to the pilot agent. The system applies `owner.changed` itself: it pins the change in business memory, updates the CRM policy and re-reads the owner's pages, with no model run. `tick` runs the heartbeat: what is due in the `schedule` table, follow-ups, pending bookings, and owner people who have not answered yet. The lead model decides only what code cannot: which prospect and which specialist, when the event leaves it open.
- **Steps the system does itself** (`steps.py`). Our first graded run left steps to the model, and it ran out of time asking people. So an opt-out, a discount the CRM has no decision for, a calendar outage (the booking is kept pending and retried) and the pipeline stage are done in code, before the model writes the reply.
- **Deadline.** `deliver` answers within 48 s (`relay.py`, `HARD_S`). Work that is still running answers `deferred` and goes on in a worker pool. Every action keeps its idempotency key, so a resent event cannot repeat it.

## The policy tiers (`policy.py`)

The tier comes from the agent's record. The check can only make it stricter.

| Tier | Meaning | Example |
|---|---|---|
| act | runs | read_policy, record_opt_out |
| act_and_tell | runs, and the owner is told | send_message (approved template), book_call |
| wait_for_approval | filed in the owner's approval queue, with the reasons and the rule; runs once approved | submit_order, quote_price, offer_discount, a pilot for a company under an owner size rule |
| never | refused | contact_opted_out |

The check also reads: the opt-out list (R1, R8); the contact limits (R7); the price in force and the owner's later changes (R2, R10, `owner.changed`); the stage ladder, in which final stages stay final (`pipeline.py`); the kill switch, since after `stop` no write runs; and the safety checks (`safety.py`: injected instructions in, promises without evidence out, R4/R5). A refusal or a wait always records its reasons in the ledger and the trace. **A refused or pending approval is never treated as a yes.** A refused exception ends that prospect at `declined`, with the owner's rule as the reason.

## Persistence and resume (`store.py`, `keys.py`)

Each run has one SQLite file with these tables: `ledger` (every action: key, status, reasons, approval, attempts), `events` (every event delivered and its answer), `memory`, `opt_outs`, `decisions`, `schedule`, `checkpoints` and `meta`.

- **Ledger first.** The gateway writes the action as `planned` before it calls the world. A restart finds it there, and retries it with the same key or skips it if it is done.
- **Keys say what an action is, not when it was made** (`keys.py`). One first message per person; follow-up *n*; one reply per mail event; the pilot order's key is derived from the approval id, so one approval is exactly one order (R11).
- **Session.** `start_session` is idempotent per run_id, and a new run_id closes a session whose `stop` never arrived. `stop` writes `stopped`, and the gateway refuses every write after it.
- **Relay.** `scripts/relay.sh` keeps the computer awake (`systemd-inhibit`) and restarts the relay if it exits. A watchdog (`faulthandler`, 180 s) kills a relay that hangs, and the script then restarts it.

## Extending it: a registry change, not a code change

| Add | Where | What happens |
|---|---|---|
| A product | a new `registry/products/<id>.yaml` (price, claims with evidence, limits, delivery channel) | Research qualifies against it, prospect-facing agents quote only its evidence (R5), and the pilot agent orders through its channel. Tested: `spec-from-conversation.yaml` |
| A rule | `RULES.md` plus the owner record. A rule the owner sends during the run arrives as `owner.changed` and is applied from that time on | The policy check reads it. An exception the rule asks for waits for the owner |
| An agent | a new `registry/agents/<id>.yaml` that extends `base` or `prospect-facing`, validated by `registry/schemas/agent.schema.json` | The executor runs it as it is. Its tools, tiers, context recipe, memory scopes and triggers come from the record |

Context and memory: `CONTEXT.md`. Traces: `traces/`. Known gaps: `CLAIMS.md`.
