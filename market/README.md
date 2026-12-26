# market/

Our own simulated market, built from the interim Sim Hours world.

| File | What |
|---|---|
| `prospects.json` | 5 companies and 9 people, from `simhours/world.json` (`context.market`). Each person has a role, a need, what they can decide, how they write, and the facts they hold: some they share freely, others only when asked about the right subject. Each difficult behaviour sits with one person: an opt-out, an ask the product cannot meet, a hidden instruction, an unapproved discount, silence and return, and a change of mind. |
| `run/` | The one run through the script: `README.md` (each line of the script and its result), `trace.jsonl`, `memory/`, `outcome.json`, `deliveries.json` |
| `owner-script.yaml` | Four weeks of events in virtual time, one per line, as `deliver` would carry them. They include an approval, a refusal, a price change, a duplicate event, a service outage, a restart in the middle of an order, and the stop. Each line names the rules it tests. |

**Run once** (`run/README.md`): four weeks on `gemini-2.5-flash` through `scripts/market_run.py`. The goal was missed (0 of 8 calls, 1 of 2 pilots), and the failures are in `FAILURES.md` (F12–F16). The trace, memory per week, ledger and events are in `run/`, with readable copies (`run/trace.md`, `run/memory/README.md`). The tests in `tests/test_market_world.py` exercise each behaviour against the practice market's real tool schemas.
