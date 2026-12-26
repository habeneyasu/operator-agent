# Operator agent

An operator agent system: a lead agent and specialist agents that sell the owner's registered products, starting with the Week 2 [verified delivery harness](https://github.com/habeneyasu/verified-delivery-harness). It qualifies teams, writes to them from the owner's evidence, answers truthfully, books calls, and orders pilots, within the owner's rules and with the owner's approval where a rule asks for it. It is served as an MCP endpoint that follows operator contract v1 (`operator@1.0.0`), reached over the Sim Hours relay.

**Results:** graded Market Week runs scored 15, 73, 85, 86, 67 and **100**. The mark is taken from the final run, run 6 (100). The submitted sales week (the practice market) scored 93. See `RESULTS.md`, generated from files, and `CLAIMS.md` for the gaps.

## How to start it

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
cp .env.example .env              # fill in the model key and the Sim Hours relay key
python -m pytest -q               # 203 tests, no network
python -m operator_agent describe # what the health check answers, no network
scripts/relay.sh                  # serve the endpoint over the Sim Hours relay
```

`scripts/relay.sh` keeps the computer awake while it runs (`systemd-inhibit`) and restarts the relay if it exits or hangs (watchdog, 180 s). Logs go to `var/relay.log`. Each run's store (SQLite) goes to `var/runs/` and its trace to `var/traces/`. All three are local and gitignored.

## How to run the sales week

1. Register the endpoint in Sim Hours and put its relay key in `.env`. Start `scripts/relay.sh` and pass the contract check.
2. Start the Market Week scenario in Sim Hours (practice or graded). Sim Hours calls `start_session`, delivers each event in virtual time, then calls `stop`. Do nothing by hand during a run.
3. Export the run's records and regenerate the results:

```bash
python scripts/export_evidence.py <run_id>   # traces/<run_id>.jsonl and memory/ (no secrets; the meta table is never copied)
python scripts/results.py                    # RESULTS.md and the Markdown copies of every evidence file
python evals/run_evals.py --version vN --k 3 # the eval cases, k times, with the real model (costs model credit)
```

## What is where

| Path | What |
|---|---|
| `operator_agent/` | The system. Each module's docstring says what it does and which rule or contract line it follows |
| `registry/` | Records for the owner, the products and the agents, plus the agent schema |
| `OFFER.md`, `RULES.md` | The offer, and the owner's numbered rules |
| `ARCHITECTURE.md`, `CONTEXT.md`, `AUTONOMY.md` | Design, context and memory, and what the system does alone, waits for, and never does |
| `market/` | Our simulated market (from the interim world), the owner's four-week script, and its one run through the agent (`market/run/README.md`: 0 of 8 calls, 1 of 2 pilots) |
| `traces/`, `memory/` | The submitted sales week: every step, and memory at the end of each simulated week. JSON as exported, with readable copies in `traces/<run>.md` and `memory/README.md` |
| `evals/` | Eval cases, each with its origin, and the results per version (pass^k). Readable copies: `evals/results.md`, `evals/traces/<version>.md`, `evals/graded-runs.md` |
| `FAILURES.md`, `RESULTS.md`, `CLAIMS.md` | Failures and fixes, results generated from files, claims and known gaps |
| `simhours/`, `SPEC-interim.md` | The interim Sim Hours world and its four failure scenarios (public halves) |
| `notes/` | The brief, the operator contract, and the practice world's tool and page answers |

## Framework, models, credits

- **Framework:** none. Plain Python 3.12 and SQLite. Each agent is a registry record that one executor runs (brief, Appendix A).
- **Libraries:** the [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) (`mcp`) for the endpoint and the relay, `pydantic` for the contract's input models, `pyyaml` for the registries, `pytest`.
- **Model:** `openai/gpt-4.1-mini` through OpenRouter's OpenAI-compatible API, at temperature 0, for every agent (`READER_MODEL`). Any OpenAI-compatible API works by setting `OPENAI_BASE_URL`, `READER_MODEL` and `PREFER_KEY`. Graded run 6 finished on `gemini-2.5-flash` after the OpenRouter key's weekly limit ran out (`CLAIMS.md`, G8).
- **Our own parts:** everything in `operator_agent/`, `registry/`, `scripts/`, `evals/`, `tests/` and `simhours/` was written for this project, with an AI coding assistant (Claude Code). No other code was reused. The delivery harness that the products sell is our own Week 2 project. The operator contract, the Sim Hours relay and the market worlds are Sim Hours' (10 Academy).

Test mode only: every prospect is simulated, every message stays in the Sim Hours sandbox, and no real person's data is stored.
