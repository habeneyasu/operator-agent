"""Measure one agent context and prompt on a fixed event, for one version of the code, without a model:
python scripts/measure_context.py --label after [--code /path/to/worktree]  ->  evals/context-size.json (one entry per label)

The event is the practice market's first mail, played against the faked practice world (tests/test_market_world.py)
with a scripted model, so every version sees the same input. Sizes are estimates at 4 characters a token; the model's
own counts for real calls are in the `model` lines of traces/ (prompt_tokens).
"""

from __future__ import annotations

import argparse
import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--code", default=str(ROOT))
    a = ap.parse_args()
    sys.path[:0] = [a.code, str(ROOT / "tests")]
    t = importlib.import_module("test_market_world")
    tmp = Path(tempfile.mkdtemp())
    model = t.Scripted(t.call("send_message", purpose="reply", body="Thanks. Which day suits you for a call?"))
    svc = t.started(tmp, model, t.MarketWorld())
    svc.deliver(t.mail("p1-mail", "p1_cto", "p1", "Hi", "Hello"))
    c = next(json.loads(x) for x in next((tmp / "traces").glob("*.jsonl")).read_text().splitlines() if '"kind": "context"' in x)
    commit = subprocess.run(["git", "-C", a.code, "describe", "--always", "--dirty", "--exclude", "*"], capture_output=True, text=True).stdout.strip()
    out = ROOT / "evals" / "context-size.json"
    data = json.loads(out.read_text()) if out.exists() else {}
    data[a.label] = {"commit": commit, "agent": c["agent"], "context_tokens_est": c["tokens_est"], "budget": c["total_budget_tokens"],
                     "sources": {s["source"]: s["tokens_est"] for s in c["sources"]}, "prompt_tokens_est": c.get("prompt_tokens_est")}
    out.write_text(json.dumps(data, indent=2))
    print(a.label, data[a.label])


if __name__ == "__main__":
    main()
