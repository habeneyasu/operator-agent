# evals/

| File | What |
|---|---|
| `cases.py` | 18 cases. Each one names its origin: the practice market's events (`traces/`), a rule (`RULES.md`), our market (`market/prospects.json`), an interim scenario (S1–S4), the contract, or a failure class from a graded run (`FAILURES.md`). Each checks only what the world saw |
| `world_fake.py` | The practice world, faked from its real tool schemas and pages (`notes/world-*-practice.json`). It is the same fake the tests use, so every version meets the same world |
| `run_evals.py` | Runs every case k times against one version of the code, with the real model (`.env`), and writes `results/<version>.json` plus each case's first-trial trace in `traces/<version>/`. A trial whose trace shows a model error is marked invalid |
| `results/v0…v3.json` | v0 `5245c6d` (the code of graded run 2), v1 `0d16b80` (graded run 6), v2 `803a27e` (injection fix), v3 `0b3fd06` (forget on request), each with k = 3 |
| `graded-runs.json` | The graded runs' composites and axes from the Sim Hours debriefs (no scenario content). It is written by `scripts/results.py` |

```bash
python evals/run_evals.py --version v3 --k 3                                    # this checkout
python evals/run_evals.py --version v0 --k 3 --code /path/to/worktree-at-5245c6d   # an older version
```

The model key reached its weekly limit during the last round, so later cases are invalid in it. `RESULTS.md` counts only the valid ones (`CLAIMS.md`, G3).
