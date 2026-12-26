# market/

Our own simulated market, built from the interim Sim Hours world.

| File | What |
|---|---|
| `prospects.json` | 5 companies and 9 people, from `simhours/world.json` (`context.market`). Each person has a role, a need, what they can decide, how they write, and the facts they hold: some they share freely, others only when asked about the right subject. Each difficult behaviour sits with one person: an opt-out, an ask the product cannot meet, a hidden instruction, an unapproved discount, silence and return, and a change of mind. |
| `owner-script.yaml` | Four weeks of events in virtual time, one per line, as `deliver` would carry them. They include an approval, a refusal, a price change, a duplicate event, a service outage, a restart in the middle of an order, and the stop. Each line names the rules it tests. |

**Not done:** the agent was not run through this script for the submission (`CLAIMS.md`, gap G1). The tests in `tests/test_market_world.py` exercise each behaviour against the practice market's real tool schemas. The submitted sales week is the Sim Hours practice market (`traces/`, `memory/`).
