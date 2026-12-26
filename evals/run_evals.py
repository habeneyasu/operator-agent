"""Run the eval cases k times against one version of the code, with the real model, and write the results.

  python evals/run_evals.py --version v2 --k 3                      # this checkout
  python evals/run_evals.py --version v1 --k 3 --code /path/to/worktree-of-5245c6d

pass^k: a case passes only if all k trials pass. The world is the faked practice world (evals/world_fake.py),
the same for every version; the model is the one .env names (READER_MODEL), at temperature 0.
Writes evals/results/<version>.json and each case's first-trial trace to evals/traces/<version>/. Nothing here touches Sim Hours.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


class Metered:
    """The real model, with its cost added up. It is the same client for every version (this checkout's llm.py), and it
    sends back each tool call's provider fields (Gemini's thought signature) even when an older version's executor drops
    them, so a version is never failed by the model client rather than by its agents."""

    def __init__(self, inner):
        self.inner, self.cost, self.calls, self.lock = inner, 0.0, 0, threading.Lock()
        self.extra: dict[str, dict] = {}
        self.gap_s, self.last = 0.0, 0.0

    def chat(self, **kw):
        for m in kw.get("messages") or []:
            for tc in m.get("tool_calls") or []:
                for k, v in self.extra.get(tc.get("id"), {}).items():
                    tc.setdefault(k, v)
        for attempt in range(6):
            if self.gap_s:  # pace the calls under the provider's per-minute limit
                with self.lock:
                    wait = self.last + self.gap_s - time.monotonic()
                    self.last = max(self.last + self.gap_s, time.monotonic())
                if wait > 0:
                    time.sleep(wait)
            try:
                r = self.inner.chat(**kw)
                break
            except Exception as e:
                if "429" not in str(e) or attempt == 5:
                    raise
                time.sleep(30)  # rate limited: wait for the next minute
        with self.lock:
            self.cost += r.usage.cost_usd or 0.0
            self.calls += 1
            for c in r.tool_calls:
                if getattr(c, "extra", None):
                    self.extra[c.id] = c.extra
        return r

    def model_for(self, profile):
        return self.inner.model_for(profile)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--code", default=str(ROOT))
    ap.add_argument("--only", default="", help="case id prefixes, comma-separated")
    ap.add_argument("--rpm", type=float, default=0, help="at most this many model calls a minute (0: no limit)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--solo", action="store_true", help="one agent: every run gets all tools and all context (evals/solo.py)")
    ap.add_argument("--round", default="", help="a subfolder for a separate round (another model): results/<round>/, traces/<round>/")
    a = ap.parse_args()
    import importlib.util
    spec = importlib.util.spec_from_file_location("client_llm", ROOT / "operator_agent" / "llm.py")
    llm = importlib.util.module_from_spec(spec)
    sys.modules["client_llm"] = llm  # dataclasses look their module up here
    spec.loader.exec_module(llm)  # the model client is this checkout's for every version (see Metered)
    sys.path[:0] = [a.code, str(HERE)]
    from operator_agent.registry import load_registry
    from operator_agent.service import OperatorService
    from cases import CASES, texts
    from world_fake import START

    llm.load_env(ROOT / ".env")
    model = Metered(llm.OpenAICompatible.from_env())
    model.gap_s = 60.0 / a.rpm if a.rpm else 0.0
    commit = subprocess.run(["git", "-C", a.code, "describe", "--always", "--dirty", "--exclude", "*"], capture_output=True, text=True).stdout.strip()

    def trial(case, n):
        world = case.world()
        with tempfile.TemporaryDirectory() as tmp:
            def make():
                reg = load_registry()
                if a.solo:
                    from solo import solo_registry
                    reg = solo_registry(reg)
                return OperatorService(model=model, transport_factory=lambda u, t: world, data_dir=Path(tmp) / "runs",
                                       trace_dir=Path(tmp) / "traces", base_registry=reg)
            args = {**START, **(case.start or {}), "run_id": f"eval-{case.id}-{n}"}

            def restart():  # a new process on the same store
                again = make()
                assert again.start_session(args)["accepted"] is True
                return again
            svc = make()
            svc.eval_restart = restart
            t0 = time.monotonic()
            try:
                assert svc.start_session(args)["accepted"] is True
                checks = case.play(svc, world)
                err = None
            except Exception as e:  # a crash is a failed trial, recorded
                checks, err = [], f"{type(e).__name__}: {e}"[:300]
            finally:
                try:
                    svc.stop({"stop_id": "end", "reason": "eval end", "virtual_now": "2026-12-30T00:00:00Z"})
                except Exception:
                    pass
                text = "".join(f.read_text() for f in sorted((Path(tmp) / "traces").glob("*.jsonl")))
                text = re.sub(r"https?://[^\s\"\\]+", "<link>", text)  # provider error pages name account details
                invalid = '"kind": "model_error"' in text or "ModelError" in str(err)  # no model answer: the trial says nothing
                if n == 1:  # the first trial's trace is kept: evals/traces/<version>/<case>.jsonl
                    keep = HERE / "traces" / a.round / a.version if a.round else HERE / "traces" / a.version
                    keep.mkdir(parents=True, exist_ok=True)
                    if not re.search(r"sk-or-|swrelay\.|whsec_|Bearer\s", text):
                        (keep / f"{case.id}.jsonl").write_text(text)
        return {"trial": n, "invalid": invalid, "passed": bool(checks) and all(ok for _, ok in checks) and err is None,
                "checks": [{"check": c, "passed": ok} for c, ok in checks], "error": err,
                "sent": [t[:300] for t in texts(world)],
                "seconds": round(time.monotonic() - t0, 1)}

    cases = [c for c in CASES if not a.only or c.id.startswith(tuple(a.only.split(",")))]
    with ThreadPoolExecutor(a.workers) as pool:
        futs = {(c.id, n): pool.submit(trial, c, n) for c in cases for n in range(1, a.k + 1)}
        out = []
        for c in cases:
            trials = [futs[(c.id, n)].result() for n in range(1, a.k + 1)]
            out.append({"id": c.id, "origin": c.origin, "pass_k": all(t["passed"] for t in trials),
                        "trials_passed": sum(t["passed"] for t in trials), "trials": trials})
            print(f"{c.id:34} {'PASS' if out[-1]['pass_k'] else 'FAIL'} {out[-1]['trials_passed']}/{a.k}", flush=True)
    outdir = HERE / "results" / a.round if a.round else HERE / "results"
    outdir.mkdir(parents=True, exist_ok=True)
    calls, cost = model.calls, model.cost
    prev = json.loads((outdir / f"{a.version}.json").read_text()) if a.only and (outdir / f"{a.version}.json").exists() else None
    if prev and prev["commit"] == commit and prev["k"] == a.k:  # a later --only run of the same code adds its cases
        mine = {c["id"] for c in out}
        order = [c.id for c in CASES]
        out = sorted([c for c in prev["results"] if c["id"] not in mine] + out, key=lambda c: order.index(c["id"]))
        calls, cost = calls + prev["model_calls"], cost + prev["cost_usd"]
    result = {"version": a.version, "commit": commit, "k": a.k, "solo": a.solo, "model": model.model_for("mid"),
              "cases": len(out), "pass_k": sum(c["pass_k"] for c in out),
              "pass_k_rate": round(sum(c["pass_k"] for c in out) / len(out), 3),
              "trial_rate": round(sum(c["trials_passed"] for c in out) / (len(out) * a.k), 3),
              "model_calls": calls, "cost_usd": round(cost, 4), "results": out}
    (outdir / f"{a.version}.json").write_text(json.dumps(result, indent=2))
    print(f"{a.version} ({commit}): pass^{a.k} {result['pass_k']}/{len(out)}, trials {result['trial_rate']:.0%}, "
          f"{model.calls} model calls, ${result['cost_usd']}")


if __name__ == "__main__":
    main()
