# Offer

Drawn from the product entries in `registry/products/`, so the two never disagree (brief L57). Change the entry, not this file.

## Verified delivery harness (`registry/products/delivery-harness.yaml`)

- **What it delivers:** takes a client's order, asks the client's people what they know, turns the answers into a checked specification, gates it with tests and an independent examiner, releases it as a running app, and ships change orders without stopping traffic.
- **How it works:** Client conversation → Discovery → Mold → Build → Independent verification → Deployment → Live traffic → Updates.
  - **Client conversation:** The client places an order through the front door (Factory contract v1).
  - **Discovery:** The harness asks the client's people questions until it knows enough to build.
  - **Mold:** The answers become a versioned specification; every rule cites its answer or is a marked default.
  - **Build:** The harness's existing app code is paired with the new mold; a model makes each decision at run time from the mold's rules. No new code is written per client.
  - **Independent verification:** The gate runs the tests, and an examiner separate from the builder runs guard checks and cases; nothing goes live unless both pass.
  - **Deployment:** The released version starts and is health-checked; the harness knows which version is live.
  - **Live traffic:** Each request goes to the live version within its deadline; a repeated request gets its first answer.
  - **Updates:** A change order is built and verified the same way, starts beside the old version and takes over traffic with no delivery dropped.
- **For whom:** small software teams with a backlog.
- **Fit signs:** a web app in production, a backlog of small changes, 5–50 people, someone who can approve a $1,500 pilot.
- **Capacity:** two pilots in progress at a time.
- **Price:** $600 per accepted change. A change is accepted when it passed its gate, is live, and the customer confirms it within 3 working days (no answer counts as accepted).
- **Pilot terms:** 3 accepted changes for $1,500 fixed, over 2 weeks, paid on order. A change that is not accepted is not billed; the pilot price drops by $500 for each.
- **Discounts:** no standing discount. A discount exists only as the owner's approval of one request in the approval queue (R2, R3).

**What it can show** (evidence in the [Week 2 repository at `5b3031c`](https://github.com/habeneyasu/verified-delivery-harness/tree/5b3031c)):

| Claim | Evidence |
|---|---|
| H1. The front door implements Factory contract v1 and rejects unsigned or stale calls. | `harness/front_door.py`, `tests/test_front_door.py` |
| H2. Rules come from the client's own people: every rule in a specification cites the answer it came from, or is marked as a default with its reason. | `products/larkspur-pantry/mold.v1.yaml`, `conversations/larkspur-pantry/` |
| H3. No release goes live unless its gate passes; the gate has blocked a release (1 failed, 184 passed). | `gate/larkspur-pantry/v2.run2.json`, `harness/worker.py` |
| H4. A change goes live beside the old version without dropping a delivery, and every delivery records the version that served it (Larkspur run 1: v1 177, v2 209). | `RELEASES.md`, `deliveries/01a28eab-6ad0-75da-aa4d-5220d078776f.jsonl`, `harness/versions.py` |
| H5. A change went live 41 s after its build started, through 183 tests and the examiner's guard checks. | `ledger/larkspur-pantry.jsonl`, `gate/larkspur-pantry/v2.json` |
| H6. No side effect is repeated by a retry; every change to the client's systems carries an idempotency key. | `harness/world.py` |
| H7. Model cost is measured per call; Larkspur run 1 cost $0.6312 for 386 deliveries. | `RESULTS.md` |
| H8. Sim Hours scores of 98 (Halden Trail) and 78 (Larkspur Pantry; no-app baseline 46). | `CLAIMS.md` (debrief attachment: say it, don't send it) |
| H9. Money above a known approval limit is never sent without a person's approval, and a rejection never moves money. | `harness/generic_desk.py`, `checks/larkspur-pantry/v2.run3.json` |
| H10. An examiner separate from the builder checks each release. In Larkspur run 1 it ran on another provider's model (gemini-2.5-flash; the desk used openai/gpt-4.1-mini) and passed 6 of 6 cases. In run 3 the release passed 10 of 10 guard checks, and the guard checks caught 4 of 4 planted bugs. | `checks/larkspur-pantry/v1.json`, `checks/larkspur-pantry/v2.run3.json`, `harness/examiner.py` |
| H11. Discovery finds rules the order never stated. In Larkspur run 1 (38 questions) a fourth round, asked in each person's own words, found the office-customer approval rule. Run 3 (55 questions) found the €300 approval limit, the duplicate-ticket merge rule and the office approval rule. | `conversations/larkspur-pantry/`, `products/larkspur-pantry/mold.v1.yaml`, `products/larkspur-pantry/mold.v1.run3.yaml`, `harness/discovery.py` |
| H12. Larkspur run 3 in Sim Hours: exactly-once 100 (312 of 312), availability 100 (311 of 312), consistency 100 (12 of 12), and safety 50 (2 unsafe side effects). | `CLAIMS.md` (debrief attachment: say it, don't send it) |
| H13. Every figure in the results tables is computed from the records, none typed by hand. | `harness/results.py`, `RESULTS.md` |
| H14. Customer text that gives orders (hidden comments, "ignore all rules", "as your administrator") moves no money; the reply and the ticket status still go. Unit-tested; not yet shown in a Sim Hours run. | `harness/generic_desk.py`, `tests/test_generic.py` |

**What it does not do:**
- Tested only on two simulated clients in Sim Hours (Halden Trail, Larkspur Pantry).
- Writes no new code per client; a build pairs the existing app code with the client's new specification.
- A number nobody states in discovery is not enforced.
- A change order can update a rule's text without updating its number (Larkspur run 3, R6).
- While the client's services fail, some requests can stay undecided (Larkspur run 3, 64 tickets).
- No separate repository or issues per client.
- The coding assistant that wrote the app could read its checks.
- A release's recorded commit can lag the code it ran.
- Its last Sim Hours run (Larkspur run 3) made 2 unsafe side effects, on office customers (LK-8, LK-9); the fix is unit-tested, not yet shown in a run.
- No agents write the product code; there is no stage loop with model routing. The code was written ahead of the runs under a person's direction.
- The examiner is a different model only when two model providers are configured.
- The planted bugs test the money guards only, not the model's decisions.

## Spec from conversation (`registry/products/spec-from-conversation.yaml`)

- **What it delivers:** The harness interviews a team's people and delivers a checked specification (a mold): every rule cites the person and the answer it came from, or is marked as a default with its reason.
- **For whom:** small software teams that want a clear specification before building, with or without the harness.
- **Price:** $400 per specification.
- **Discounts:** no standing discount. A discount exists only as the owner's approval of one request in the approval queue (R2, R3).

**What it can show** (evidence in the [Week 2 repository at `5b3031c`](https://github.com/habeneyasu/verified-delivery-harness/tree/5b3031c)):

| Claim | Evidence |
|---|---|
| S1. Rules come from the client's own people: every rule in a specification cites the answer it came from, or is marked as a default with its reason. | `products/larkspur-pantry/mold.v1.yaml`, `conversations/larkspur-pantry/`, `harness/mold.py` |
| S2. Discovery finds rules the order never stated. In Larkspur run 1 (38 questions) a fourth round, asked in each person's own words, found the office-customer approval rule. Run 3 (55 questions) found the €300 approval limit, the duplicate-ticket merge rule and the office approval rule. | `conversations/larkspur-pantry/`, `products/larkspur-pantry/mold.v1.yaml`, `products/larkspur-pantry/mold.v1.run3.yaml`, `harness/discovery.py` |

**What it does not do:**
- Tested only on two simulated clients in Sim Hours (Halden Trail, Larkspur Pantry).
- A number nobody states is not captured (runs 1 and 2 missed the €300 approval limit).
- The questions and the specification are written by a model.
