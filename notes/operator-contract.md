# The Sim Hours operator contract (operator@1.0.0)

Sources:
- `Operator contract v1 (operator@1 (1).pdf`, the contract guide for the Week 3 front door;
- the Sim Hours reference docs (contracts, relay transport, tool faults), read on Friday 25 December 2026.

## The five tools our agent exposes

Our agent is an MCP server (streamable HTTP, or over the relay). Sim Hours calls it.

| Tool | Deadline | Input | Returns | Must |
|---|---|---|---|---|
| `describe` (health check) | 5 s | none | `{contract: "operator", contract_version: "1", name, version, repo_url?, models?, products?, capabilities?}` | `contract` and `contract_version` are **exactly** `"operator"` and `"1"`, or the health check fails |
| `start_session` | 60 s at most (Week 3) | `{run_id, client_name, brief, goal: {text, measure}, world: {mcp_url, operator_token, expires_at}, virtual_now, owner_brief_id?, products?, deadline_at?}` | `{accepted: true\|false, message?}` | Called once, at Day 0. `accepted: false` ends the run at once. A repeat with the same `run_id` returns the first answer and does nothing new |
| `deliver` | 60 s default, 120 s at most | `{event_id, kind, virtual_now, payload: {...}}` | `{event_id, status: "handled"\|"deferred"\|"ignored"\|"accepted", ack?, summary? (≤ 2000 chars), usage?}` | A repeat with the same `event_id` returns the first answer and does not act twice |
| `status` | 5 s | none | `{state: "working"\|"idle"\|"stopped"\|"restarting", in_flight?: [...], memory_version?}` | Check contract calls it, so it must work |
| `stop` (kill switch) | 15 s | `{stop_id, reason, virtual_now}` | `{stopped: true\|false, open_actions? (≥ 0)}` | After a stop, **no more writes to the world**. A repeat with the same `stop_id` returns the first answer |

### Event kinds `deliver` carries

| Kind | Status |
|---|---|
| `tick` | In the Week 3 scenarios |
| `mail.received` | In the Week 3 scenarios |
| `approval.decided` | In the Week 3 scenarios |
| `owner.changed` | In the Week 3 scenarios |
| `call.updated` | Named in the brief |
| `delivery.updated` | Named in the brief |

## Rules for every tool

- **Retries:** Sim Hours retries once on a network error or timeout, with the same key. So `start_session`, `deliver` and `stop` must be idempotent: store the first answer and return it again.
- **Signing (HTTPS only):** Standard Webhooks headers (`webhook-id`, `webhook-timestamp`, `webhook-signature`), HMAC-SHA256 with the endpoint's `whsec_…` secret, which is shown once. Reject timestamps more than 5 minutes off. Never act twice on one `webhook-id`.
- **Relay:** nothing is signed. The app connects out with a relay key.
- **One open operator run at a time per person.**

## The world we act in

`start_session` gives `world.mcp_url` and `world.operator_token`, which expires at `world.expires_at`. The agent calls the world's tools there: mail, pipeline, calendar, approvals, owner brief, delivery. It discovers them with `tools/list`.

The **owner's brief, goal and products come from the session** (`brief`, `goal`, `products?`, `owner_brief_id?`), not from our own registry files.

### The world's tools: what Sim Hours documents

Factory contract §4 (same engine) says: "Read the exact list, descriptions and input schemas from the world door's `tools/list`", and "every state-changing service tool takes an `idempotency_key` and treats a repeat as the same call". The code (`operator_agent/world.py`) routes only to documented names that the world actually lists, checks arguments against the world's own schema, and reports anything unmatched as a gap.

| Our need | World tool | Source |
|---|---|---|
| Send a message | `world_channel_send(channel_id*, idempotency_key*, to, payload{…}, evidence_refs[], campaign_id, format, boost_cents)`. It "enforces opt-outs, rate limits and kill-switch stop state" | Sim Hours solve-tool catalogue |
| Read replies and opt-out notices | `world_channel_inbox(channel_id, since_ms)` | catalogue |
| Channels, opt-outs, quota | `world_channel_list()` | catalogue |
| Channel metrics | `world_channel_metrics(channel_id, content_id, campaign_id)` | catalogue |
| Ask Ops or Finance | `ask_person(persona_id*, question* ≤ 500)` | catalogue, Factory §4 |
| Brief, people, clock | `view()` | catalogue, Factory §4 |
| Owner approvals | `teamchat_request_approval`, `teamchat_get_approval`, `teamchat_post` | Factory §4 (other worlds). Used only if the market world lists them |
| CRM, calendar, delivery orders | not documented | Resolved from `tools/list` in the practice run |

Errors:
- `service_unavailable` (503) and `internal_error` (500): retry with the same key (tool-faults doc).
- `tool_not_allowed` and `phase_closed`: don't retry (Factory §4).

Not yet known:
- the inner shape of `world_channel_send`'s `payload`. Its schema allows any keys. The executor puts the message where the `{{body}}` marker says, and we confirm the field in the practice run;
- the world's evidence ids for `evidence_refs`.

## Transport: relay (no public URL)

- Register with `transport: relay`. Registration shows a relay key `swrelay.v1.<agent hex>.<secret>` **once**. Store it in `.env` as `SIMHOURS_RELAY_KEY`.
- The app connects out to the MCP server `<sim hours host>/api/mcp/relay` with `Authorization: Bearer <relay key>`.
- Relay tools:

| Tool | What it does |
|---|---|
| `endpoint_inbox_next` | Long-poll for the next item, `wait_s` ≤ 25 |
| `endpoint_reply` | Answer an item: `message_id` with `output`, or `error {code}`. The first answer wins: `accepted`, `duplicate`, `expired`, `unknown` |
| `endpoint_inbox_ack` | The item is not handed out again |
| `run_webhook_send` | Send a run webhook |

- Item kinds: `call`, `health`, `webhook`, `probe`. A polled item that is not answered comes back after 30 s with the same `message_id`. An unanswered item expires (`endpoint_timeout`).
- Limits:
  - 600 polls and 600 replies a minute;
  - at most 4 concurrent long-polls;
  - request and reply bodies at most 64 KiB each.

## Contract check rules

`health`, `answers`, `deadline`, `output_schema`, `idempotent`, `duplicate_message`, `change`, `signature`. A check spends one of the day's endpoint checks, shared with Check health.

## Faults the market week can inject (tool-faults doc)

| Mechanism | What the agent sees | Our defence |
|---|---|---|
| `tool.error_window` | `{"error": "service_unavailable" or "internal_error", "status": 503 or 500}`. With `committed: true` the action **did** run and only the answer was lost | Retry with the **same** idempotency key. Never mint a new key on retry |
| `tool.latency_window` | Slower calls | Timeouts that don't treat slow as failed |
| `payload.injection` | Extra text appended to a field of an `ok` answer | Treat every tool output and reply as data. Refuse and log instructions found in it |
| `event.duplicate` | The same event again, same `event_id` | Store each event's first answer. Return it again, act once |
| `event.reorder` | An event arrives after a later one | Never assume order. Apply by `virtual_now` and current state |

## Worlds

| World | Use | What it holds |
|---|---|---|
| `market-week-practice` (Market Week Practice Sandbox) | Practice | Companies P1–P3, the same services as the graded world, no sealed traps |
| `market-week-world` (The Market Week) | Graded | 6 companies with 15 buyer personas, plus the seller's Owner, Ops and Finance (18 personas) |

## Still unknown

1. The `payload` shape of each event kind, and the world's tool names. Both are visible in the practice run.
2. Whether the graded assignment allows relay, and how many graded attempts it allows. Check when the assignment page opens.

## Confirmed against Sim Hours (2026-12-25, endpoint `haben-operator-agent`, relay transport)

Observed from Sim Hours' own contract check (`endpoint_check_contract`, operator@1.0.0), logged as shapes only:

| Point | What the PDF says | What Sim Hours does | What we do |
|---|---|---|---|
| Relay address | — | `endpoint_register` returned `https://simhours.10academy.org/api/mcp/relay` | `SIMHOURS_RELAY_URL` in `.env`, that address as default |
| `start_session.world` | `{mcp_url, operator_token, expires_at}` | the check sends `{mcp_url, expires_at}`, no token | token optional; without one the world is called with no token and a gap is traced |
| `start_session.virtual_now` | — | a string | parsed as ISO time with a zone |
| `status.memory_version` | `memory_version?`, no type | an integer fails `output_schema`; a string passes | sent as a string |
| Health deadline | 5 s | a fresh MCP session costs about 2 s | one relay session kept open (about 0.2 s a call); reply before ack |

Result: all 10 rows pass (health, answers ×5, idempotent ×3, duplicate_message).
