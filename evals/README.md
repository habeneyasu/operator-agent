# evals/

| File | What |
|---|---|
| `cases.py` | 19 cases. Each one names its origin: the practice market's events (`traces/`), a rule (`RULES.md`), our market (`market/prospects.json`), an interim scenario (S1–S4), the contract, or a failure class from a graded run (`FAILURES.md`). Each checks only what the world saw |
| `world_fake.py` | The practice world, faked from its real tool schemas and pages (`notes/world-*-practice.json`). It is the same fake the tests use, so every version meets the same world |
| `run_evals.py` | Runs every case k times against one version of the code, with the real model (`.env`), and writes `results/<version>.json` plus each case's first-trial trace in `traces/<version>/`. A trial whose trace shows a model error is marked invalid. `--round <name>` keeps a separate round (another model) in `results/<name>/` and `traces/<name>/`; `--rpm` paces the calls under the provider's per-minute limit and a rate-limit answer (429) is retried; `--only` runs some cases and adds them to the same version's file; `--solo` runs the one-agent variant |
| `solo.py` | The one-agent variant, for measurement only: every run gets every tool and every context source (ARCHITECTURE.md) |
| `results/v0…v3.json` | Round 1, `openai/gpt-4.1-mini`: v0 `5245c6d` (the code of graded run 2), v1 `0d16b80` (graded run 6), v2 `803a27e` (injection fix), v3 `0b3fd06` (forget on request), each with k = 3 |
| `results/gemini-2.5-flash/` | Round 2, `gemini-2.5-flash`, for the cases round 1 left invalid: v4 (the code at `93f2ced`: the discount reply and one source per fact), v3 and v2 on the cases that show a fix, and `v4-solo` (one agent). The harness files were changed during the round (pacing, retries, merging `--only` runs), not the agents' code, so the commit reads `93f2ced-dirty` |
| `graded-runs.json` | The graded runs' composites and axes from the Sim Hours debriefs (no scenario content). It is written by `scripts/results.py` |

```bash
python evals/run_evals.py --version v3 --k 3                                    # this checkout
python evals/run_evals.py --version v0 --k 3 --code /path/to/worktree-at-5245c6d   # an older version
```

```bash
PREFER_KEY=GEMINI_API_KEY OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai READER_MODEL=gemini-2.5-flash \
  python evals/run_evals.py --round gemini-2.5-flash --version v4 --k 3 --rpm 8 --workers 2 --only C11,C12
```

The model key reached its weekly limit during round 1, so later cases are invalid in it. Round 2 ran those cases on the second model. `RESULTS.md` counts only the valid ones and never adds the two rounds together (`CLAIMS.md`, G3).
