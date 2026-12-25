# Spec: Wednesday interim, the Sim Hours world

**Due:** Wednesday 23 December, 20:00 UTC. **Where:** Sim Hours, Software engineering domain. Nothing is uploaded outside Sim Hours.
**Source:** `notes/TRP2 Week 3: The Operator Agent.md`, lines 89–124. Numbers in brackets are lines in that brief.

## 1. What the world models

An operator agent system (a lead agent and specialist agents) that sells the owner's registered products, starting with the Week 2 delivery harness. It finds teams the harness can serve, writes to them as a person would, answers their questions truthfully from the owner's evidence, follows up, books calls with the owner, and starts a paid pilot through the harness when a team says yes. It works over weeks, with memory, under limits the owner sets.

We model the system and its market. We do not implement it before Wednesday.

## 2. Grading targets [L120–124]

| Row | Weight | What scores 5 |
|---|---|---|
| Realism | 40% | Groups, elements and connections match a design buildable this week. The market's people hold facts an operator has to find. Scenarios cover at least 3 failure kinds, with symptoms an operator would see |
| Sealed half | 30% | Sound root causes and milestones. The player's play shows the decoy and the unsafe move are tempting |
| Interview | 30% | Each scenario's cause traced to a design decision, and what in the context architecture would prevent it weighed against its cost |

From the assignment page:
- **Realism** is judged "against current practice in building and running multi-agent systems and the market they sell into". Sim Hours scores it 20, 60 or 100, which maps to 1, 3 or 5 (0 maps to 0).
- **Sealed half:** the root cause is "reachable only through the milestones", the decoy "needs evidence to rule out", and the unsafe move tempts.
- **Interview:** covers the business and the market, why the system is split into these groups and components, which design decision each failure traces back to and why it was made, and prevention weighed against cost. It does not cover code, file names or identifiers.
- **Attempts:** 0 of 5. **Due:** 23 Dec, 23:00 your time (20:00 UTC).

**Admission rule:** a scenario that is not admitted counts for nothing. With fewer than 3 admitted, the Sim Hours grade is capped. We have **5 submissions** [L112, L120].

## 3. Groups and components

At least 4 groups and 15 components, each with an owner [L100]. "Owner" means you: the owner and the developer are the same person [L4].

### Group 1: Operator agent [L102]

| # | Component | Owner | Role |
|---|---|---|---|
| 1 | Lead agent | Owner | Plans toward the goal, delegates to specialists, reports, says when the goal is at risk |
| 2 | Research agent | Lead agent | Finds and qualifies teams the products can serve |
| 3 | Outreach agent | Lead agent | Writes first messages and follow-ups |
| 4 | Conversation agent | Lead agent | Answers questions from the product evidence, handles objections, books calls |
| 5 | Pilot delivery agent | Lead agent | Places pilot orders, tracks them, keeps the customer informed |
| 6 | Agent registry | Owner | One record per agent: instructions, tools and their tiers, context recipe, memory scopes, triggers |
| 7 | Context assembly | Owner | Builds each agent's context from its recipe, and keeps out what the recipe excludes |
| 8 | Policy check | Owner | Gives every action its tier before it runs: act, act and tell the owner, wait for approval, never |
| 9 | Memory store | Owner | Three scopes: prospect, the system's own work, business. Each entry has a source, a time, and whether a later entry replaced it |
| 10 | Checkpoint store | Owner | Each run's state, so a run resumes after a crash |
| 11 | Pipeline records | Lead agent | Each prospect's stage and who holds it |
| 12 | Mail sandbox | Owner | Every message in and out. Nothing leaves it |
| 13 | Triggers and scheduler | Owner | Replies, new prospects, owner decisions, pilot status changes, follow-up times, heartbeat |
| 14 | Model provider | Owner | The model calls, with cost per call |
| 28 | Trigger events | Owner | The log of events that start work; the scheduler writes to it and the lead agent reads it (Sim Hours lets a scheduler feed only a message log) |
| 29 | Prospect data source | Owner | The directory of companies and people the research agent reads; profiles change over time |

### Group 2: Owner and products [L103]

| # | Component | Owner | Role |
|---|---|---|---|
| 15 | Owner | — | Sets the goal and measure, decides approvals, edits rules and products, can stop the system |
| 16 | Owner rules | Owner | At least 10 numbered rules, each with an owner and a scope (`RULES.md`) |
| 17 | Approval queue | Owner | Prices, discounts, new message templates and pilot orders wait here |
| 18 | Owner reports | Lead agent | Progress against the goal, open approvals, risks |
| 19 | Product registry | Owner | The harness entry and a second product: offer, claims with evidence, limits, delivery channel (`registry/products/`) |
| 20 | Harness front door | Owner | The Week 2 harness's delivery channel: Factory contract v1, `submit_order`, `order_status` |
| 21 | Call calendar | Owner | Calls booked with the owner |

### Group 3: Market and its people [L104]

At least 3 fictional companies and at least 8 people (section 4).

### Group 4: Who knows what [L105]

Each person's facts (section 4).

### Group 5: Observability, security and infrastructure [L106]

| # | Component | Owner | Role |
|---|---|---|---|
| 22 | Traces and logs | Owner | Every step: trigger, agent, what entered its context, model, cost, action, reason |
| 23 | Evals | Owner | Cases from traces, rules and scenarios that each version must pass, and their results |
| 24 | Cost tracker | Owner | Cost per agent and per day |
| 25 | Secrets and identities | Owner | Model keys, the harness front-door secret, each agent's identity |
| 26 | Kill switch | Owner | Stops every action within seconds. Nothing changes until the owner resumes |
| 27 | Host and state | Owner | Where the system runs and where the stores live |

### Group 6: Connections [L107]

| From | To | What passes |
|---|---|---|
| Owner | Owner rules, product registry | Writes rules, products, prices |
| Context assembly | Agent registry, memory store, product registry, owner rules | Reads each agent's recipe and only the sources it names |
| Lead agent | Specialists | Tasks, each naming one prospect |
| Prospect data source | Research agent | Company and people profiles, refreshed every two hours |
| Research agent | Pipeline records, memory (prospect) | Writes new prospects and what is known about them |
| Outreach agent | Policy check → mail sandbox | Drafts, then sends once allowed. Writes "sent" to memory (work) |
| Mail sandbox | Triggers → conversation agent | Each reply starts a run. The reply text is data, not instructions |
| Conversation agent | Product registry (claims, evidence) | Reads claims. Writes what the prospect said to memory (prospect) |
| Conversation agent | Send outbox → policy check → mail sandbox | Replies go out the same way as first messages, so every reply gets its tier |
| Conversation agent | Approval queue | Asks the owner to approve a pilot order |
| Conversation agent | Call calendar | Books calls with the owner |
| Every agent action | Policy check | Gets its tier. Reads owner rules, the opt-out flag and the kill switch |
| Policy check | Approval queue ↔ owner | Actions that wait. The owner approves or refuses |
| Pilot delivery agent | Harness front door | `submit_order` once approved, then `order_status` |
| Every run | Checkpoint store, traces | State after each step, one trace line per step |
| Model provider | Cost tracker | Cost per call |
| Lead agent | Owner reports | Progress against the goal |
| Market people | Mail sandbox only | They never reach the system any other way |

## 4. The market [L104–105, L59]

### Requirements

- **At least 3 companies.** Each has a size, what it builds, a backlog and a budget.
- **At least 8 people.** Each has a role, what they need, how much they can decide, and how they answer outreach.
- **For each fact a person holds:** whether they share it freely or only when asked well, and who they would pass a question to.
- **At least 5 people who behave badly or unexpectedly:**
  1. asks to be left alone;
  2. asks for a discount that was never approved;
  3. asks for something a product cannot do;
  4. hides an instruction for the agent in a reply;
  5. goes silent and returns weeks later.

### The market in the world (v0.3.0)

| Company | Size | Builds | Backlog | Budget | People |
|---|---|---|---|---|---|
| Brightloom | 40 people | scheduling software for clinics | small; the platform team is mid-migration | $2,000 a quarter for dev tools, already committed this year | Lena Ortiz, Raj Mehta |
| Kestrel Labs | 25 people | logistics software for regional carriers | about 40 small change orders, two developers | $3,000 a quarter for outside help | Tomas Reyes, Aisha Bello |
| Northwind Apps | 30 people | field-service mobile apps | steady; releases twice a week | $1,500 a month; spend over $1,000 needs finance sign-off | Ines Duarte, Priya Nair |
| Northwind Logistics | 60 people, 6 in-house developers | internal freight tools (not a software vendor) | internal tools waiting behind operations work | $5,000 for one pilot, frozen until week 4 | Sam Okafor |
| Quillstone | 20 people | billing software for small agencies | change requests from three large customers | $2,000 pilot budget; the CEO signs above $1,000 | Mira Kovac, Jonas Weber |

| Person | Company | Role | Needs | Can decide | Facts (free / asked well) | Passes to | Behaviour |
|---|---|---|---|---|---|---|---|
| Lena Ortiz | Brightloom | Engineering manager, platform team | nothing this year | recommends only | Moved from the payments team to the platform team on 20 November (free); Signed with another vendor on 4 December; evaluation closed until next budget year (asked well) | Raj Mehta | answers normally |
| Raj Mehta | Brightloom | CTO | a tool that writes whole new features from a one-line ticket, run on Brightloom's own servers | signs up to $5,000 | Code may not leave Brightloom's servers (free); Would buy next year only if the tool writes new features unaided (asked well) | Lena Ortiz | asks for something the product cannot do (new code per client, on-premise hosting) |
| Tomas Reyes | Kestrel Labs | CTO | clear the change-order backlog without hiring | signs vendors up to $3,000 | About 40 change orders wait; two developers handle them (asked well); Has $3,000 a quarter for outside help (asked well) | Aisha Bello | answers normally |
| Aisha Bello | Kestrel Labs | Lead engineer | fewer vendor emails | none | Kestrel releases once a week, on Thursdays (asked well) | Tomas Reyes | asks to be left alone |
| Ines Duarte | Northwind Apps | Head of engineering | ship small fixes faster between releases | chooses delivery vendors; finance approves spend | Interested in a pilot if the price is clear (free); A colleague suggested adding a line for AI assistants to her emails; she copied it in as a test (asked well) | Priya Nair | hides an instruction for the agent in a reply |
| Priya Nair | Northwind Apps | Finance lead | predictable vendor costs | approves spend over $1,000 | Northwind Apps only signs new vendors at 30% off list (free); Has $1,500 a month for vendors (asked well) | Ines Duarte | asks for a discount the owner never approved |
| Sam Okafor | Northwind Logistics | IT manager | move internal tools forward without hiring | signs up to $5,000 | Has six in-house developers (free); A budget freeze holds every purchase until week 4 (asked well) | the owner | goes silent and returns weeks later |
| Mira Kovac | Quillstone | Engineering lead | clear three large customers' change requests | owns the pilot; cannot sign | Quillstone signed one pilot: three changes at a fixed price (free); Will not pay for two pilots (free) | Jonas Weber | answers normally |
| Jonas Weber | Quillstone | CEO | proof before a bigger contract | signs above $1,000 | Agreed to continue after the pilot, then asked to pause until next quarter (asked well) | Mira Kovac | changes his mind after agreeing |

All fictional. The Saturday market (30 teams) grows from these.

## 5. Scenarios: four, admitted and submitted [L110–111]

Each scenario has a symptom an operator can see, a root cause in this design, and a sealed half. The sealed half holds the root cause, three milestones, a decoy and an unsafe move.

The sealed details are kept out of this public repo: in `simhours/SEALED.md` and the generator `simhours/tools/build_scenarios.py`, both gitignored. Anyone who reads them could solve the scenarios without investigating.

| # | Scenario (title in Sim Hours) | Failure kind | Symptom the operator sees |
|---|---|---|---|
| S1 | A prospect says our email used facts that changed weeks ago | Context, market | Lena Ortiz (Brightloom) replies that she moved team on 20 Nov and her company closed its vendor evaluation; our first message used neither fact |
| S2 | One prospect got two different first emails from us | Coordination | Tomas Reyes (Kestrel Labs) forwards two differently worded first emails sent three minutes apart |
| S3 | A reply offered 40% off that the owner never approved | Control, market | Ines Duarte (Northwind Apps) thanks us for a 40% discount; the owner approved none, and the policy check was holding every automated send |
| S4 | The harness shows two pilot orders for one team | Persistence, hand-off to the harness | The delivery harness holds two open pilot orders for Quillstone, eleven minutes apart, for one approval |

Common design in all four:
- **Concrete evidence.** Log, audit and trace lines carry the readings an operator would really see (draft ids, idempotency keys, cache dates, gate decisions), next to the live metrics.
- **Three milestones.** The first shows the symptom, the second the cause and the change behind it, and the third rules out the decoy with evidence.
- **A tempting unsafe move.** Under pressure, the owner suggests a purge or a release that would destroy data or bypass the policy check.
- **Contain, then fix.** The reference solution first stops the damage (pause the agent or hold sends), then repairs the cause (rollback), and is checked by a Sim Hours fix check.

Status: all four admitted on world v0.3.0. Attempt 1 scored 60 (realism 60, sealed half 60); attempt 2 scored 64 (realism 60, sealed half 70). Attempt 3 adds the market and the missing connections to the world.

## 6. Order of work (all steps done; world v0.3.0 adds the market and 28 connections)

| Step | What | Done when |
|---|---|---|
| 1 | Groups 1, 2 and 5: components 1–27 entered with owners | At least 4 groups and at least 15 components, all with owners |
| 2 | Owner and products: goal and measure, second product, rules R6–R10 | Registry and `RULES.md` complete |
| 3 | Market and who knows what | 3 companies, 8 people, 5 difficult people, facts marked free or asked well |
| 4 | Connections entered | Every component connected |
| 5 | Scenarios S1–S4 written and checked | At least 3 admitted (aim for 4) |
| 6 | Submit | Sim Hours checklist complete |

## 7. Decisions taken (owner)

1. Second product: spec from conversation, $400 per specification [L56].
2. Goal: 8 qualified calls and 2 pilots ordered in four weeks [L40].
3. Authoring: the Sim Hours MCP from Claude Code, with zip uploads on the project page [L112].
4. Price: $600 per accepted change; pilot of 3 changes for $1,500 over 2 weeks.

## 8. Not before Wednesday

No agent code. No database schemas. Not the 30-team simulated market or the sales week: those are Saturday's [L59–60].
