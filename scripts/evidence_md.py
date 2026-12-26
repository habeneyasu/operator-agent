"""Readable copies of the evidence files: every .json / .jsonl the results cite, also as Markdown.

Run by scripts/results.py (python scripts/results.py), so one command rebuilds RESULTS.md and these copies:
  traces/<run>.md                one row per trace line: when, kind, trigger, agent, context, model and cost, action, reason
  memory/README.md               memory at the end of each simulated week, by scope; the ledger; events; opt-outs; decisions
  evals/results.md               every eval case, per version and per trial, with each check
  evals/traces/<version>.md      each case's first-trial trace, one row per line
  evals/graded-runs.md           the graded runs' composites and axes
The JSON files stay the source; these are generated from them and never edited by hand.
"""

from __future__ import annotations

import glob
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URL = re.compile(r"https?://\S+")


def cell(v, n: int = 300) -> str:
    if v is None or v == "" or v == [] or v == {}:
        return ""
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    s = URL.sub("<link>", s).replace("|", "\\|").replace("\n", " ").replace("\r", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


def row(d: dict) -> tuple[str, str, str, str, str, str]:
    """(trigger, agent, context, model, action, reason) for one trace line."""
    k = d["kind"]
    trig = d.get("event_id") or d.get("run_key") or ""
    if k == "context":
        srcs = ", ".join(f"{s['source']} {s['tokens_est']}/{s['budget']}{' cut' if s.get('truncated') else ''}" for s in d.get("sources", []))
        return (cell(d.get("trigger") or d.get("run_key")), d.get("agent", ""),
                cell(f"{d.get('tokens_est')} of {d.get('total_budget_tokens')} tokens (estimate): {srcs}; tools: {', '.join(d.get('tools', []))}", 900), "", "", "")
    if k == "model":
        return (cell(trig), d.get("agent", ""), "",
                cell(f"{d.get('model')}: {d.get('prompt_tokens')} prompt + {d.get('completion_tokens')} completion tokens, ${d.get('cost_usd')}"),
                cell(f"tool calls: {d.get('tool_calls')}" if d.get("tool_calls") else ""), cell(d.get("said"), 200))
    if k == "action":
        args = d.get("arguments") or {}
        return (cell(trig), d.get("agent", ""), "", "",
                cell(f"{d.get('tool')} → {d.get('status')} ({d.get('outcome') or ''}){' repeated' if d.get('repeated') else ''}; key {d.get('key', '')[:14]}; args {json.dumps(args, default=str)}", 500),
                cell(d.get("reasons")))
    if k in ("deliver", "deliver_continued"):
        return (cell(f"{d.get('event_id')} ({d.get('event_kind', '')})"), "", "", "", cell(f"answered {d.get('status')}"), cell(d.get("summary"), 400))
    if k == "model_error":
        return (cell(trig), d.get("agent", ""), "", cell(f"model error (retryable: {d.get('retryable')})"), "", cell(d.get("error"), 160))
    rest = {x: y for x, y in d.items() if x not in ("kind", "run_id", "at_wall", "registry", "event_id", "run_key", "virtual_ms", "brief")}
    return (cell(trig), d.get("agent", "") or "", "", "", "", cell(rest, 400))


def trace_table(path: Path) -> list[str]:
    out = ["| # | Wall time (UTC) | Virtual ms | Kind | Trigger | Agent | Context | Model and cost | Action | Reason / detail |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for i, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        d = json.loads(line)
        t, a, c, m, act, why = row(d)
        out.append(f"| {i} | {cell(d.get('at_wall'))} | {d.get('virtual_ms', '')} | {d['kind']} | {t} | {a} | {c} | {m} | {act} | {why} |")
    return out


def write(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def traces() -> None:
    for f in sorted(glob.glob(str(ROOT / "traces" / "*.jsonl"))):
        p = Path(f)
        write(p.with_suffix(".md"), [f"# Trace `{p.stem}`", "",
                                     f"_Generated from `traces/{p.name}` by `scripts/evidence_md.py`. Line numbers match the JSONL file, "
                                     "which AUTONOMY.md cites as P:n._", ""] + trace_table(p))


def memory(base: Path = ROOT / "memory", title: str = "Memory of the submitted sales week") -> None:
    L = [f"# {title}", "",
         "_Generated from the JSON files in this folder by `scripts/evidence_md.py`; they come from the run's store "
         "(`scripts/export_evidence.py`)._", ""]
    for wk in sorted(glob.glob(str(base / "week-*"))):
        L += [f"## {Path(wk).name}: memory at the end of the simulated week", ""]
        for scope in ("prospect", "work", "business"):
            f = Path(wk) / f"{scope}.json"
            if not f.exists():
                continue
            rows = json.loads(f.read_text())
            L += [f"### {scope} ({len(rows)} entries, `{f.relative_to(ROOT)}`)", "",
                  "| id | subject | key | value | source | virtual ms | pinned | replaced by | forgotten |", "|---|---|---|---|---|---|---|---|---|"]
            for e in rows:
                L.append(f"| {e['id']} | {cell(e['subject'])} | {cell(e['key'])} | {cell(e['value'], 160)} | {cell(e['source'])} | "
                         f"{e['virtual_ms']} | {'yes' if e['pinned'] else ''} | {e['replaced_by'] or ''} | "
                         f"{cell((e['forgotten_at'] or '') + (' ' + e['forgotten_why'] if e.get('forgotten_why') else ''))} |")
            L.append("")
    rel = base.relative_to(ROOT)
    led = json.loads((base / "ledger.json").read_text())
    L += [f"## Ledger: every action ({len(led)}, `{rel}/ledger.json`)", "",
          "| key | tool | agent | subject | status | attempts | approval | reasons | evidence ids | price | args / body |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in led:
        L.append(f"| {r['key'][:14]} | {r['tool']} | {r['agent']} | {cell(r['subject'])} | {r['status']} | {r['attempts']} | {cell(r['approval_id'])} | "
                 f"{cell(r['reasons'])} | {cell(', '.join(r.get('evidence_refs') or []))} | {cell(r.get('price'))} | {cell(r.get('body') or r['args'], 300)} |")
    ev = json.loads((base / "events.json").read_text())
    L += ["", f"## Events delivered ({len(ev)}, `{rel}/events.json`)", "", "| event | kind | virtual time | answer | summary |", "|---|---|---|---|---|"]
    for e in ev:
        L.append(f"| {cell(e['event_id'])} | {e['kind']} | {cell(e['virtual_raw'])} | {e['status']} | {cell(e['summary'], 300)} |")
    for name, title in (("opt_outs", "Opt-outs"), ("decisions", "Owner decisions")):
        rows = json.loads((base / f"{name}.json").read_text())
        L += ["", f"## {title} ({len(rows)}, `{rel}/{name}.json`)", ""]
        L += ([f"| {' | '.join(rows[0])} |", "|" + "---|" * len(rows[0])] + [f"| {' | '.join(cell(v) for v in r.values())} |" for r in rows]) if rows else ["None."]
    write(base / "README.md", L)


def evals() -> None:
    res = [json.loads(Path(f).read_text()) for f in sorted(glob.glob(str(ROOT / "evals" / "results" / "v*.json")))]
    for rdir in sorted(d for d in (ROOT / "evals" / "results").iterdir() if d.is_dir()):
        for f in sorted(rdir.glob("v*.json")):
            r = json.loads(f.read_text())
            res.append({**r, "version": f"{rdir.name}/{r['version']}"})
    L = ["# Eval results, every trial", "",
         "_Generated from `evals/results/v*.json` by `scripts/evidence_md.py`. A trial marked **invalid** ran into a model error "
         "(see RESULTS.md, validity)._", ""]
    for r in res:
        L += [f"## {r['version']} (`{r['commit']}`), k = {r['k']}, model {r['model']}: {r['model_calls']} model calls, ${r['cost_usd']}", "",
              "| Case | Origin | Trial | Passed | Checks | Sent (first 300 chars) |", "|---|---|---|---|---|---|"]
        for c in r["results"]:
            for t in c["trials"]:
                checks = "; ".join(f"{'✓' if x['passed'] else '✗'} {x['check']}" for x in t["checks"]) or cell(t.get("error"))
                L.append(f"| {c['id']} | {cell(c['origin'], 120)} | {t['trial']} | {'invalid' if t.get('invalid') else ('yes' if t['passed'] else 'no')} | "
                         f"{cell(checks, 400)} | {cell(' / '.join(t.get('sent') or []), 300)} |")
        L.append("")
    write(ROOT / "evals" / "results.md", L)
    for vdir in sorted(glob.glob(str(ROOT / "evals" / "traces" / "v*")) + glob.glob(str(ROOT / "evals" / "traces" / "*" / "v*"))):
        v = Path(vdir)
        if not v.is_dir():
            continue
        rel = v.relative_to(ROOT / "evals" / "traces")
        T = [f"# Eval traces, {rel} (first trial of each case)", "",
             f"_Generated from `evals/traces/{rel}/*.jsonl` by `scripts/evidence_md.py`. Line numbers match the JSONL files, "
             "which AUTONOMY.md cites as E <version>/<case>:n._", ""]
        for f in sorted(v.glob("*.jsonl")):
            T += [f"## {f.stem}", ""] + trace_table(f) + [""]
        write(v.parent / f"{v.name}.md", T)
    g = json.loads((ROOT / "evals" / "graded-runs.json").read_text())
    G = ["# Graded runs", "", "_Generated from `evals/graded-runs.json` by `scripts/evidence_md.py`._", "",
         "| Scenario | Run | Run id | Grader | Composite | Tier | Axes (score out of 100: detail) |", "|---|---|---|---|---|---|---|"]
    for scen, runs in ((g["scenario"], g["runs"]), (g["practice"]["scenario"], g["practice"]["runs"])):
        for r in runs:
            for x in r["grades"]:
                G.append(f"| {scen} | {r.get('run', 'practice')} | `{r['run_id']}` | {x['grader_version']} | {x['composite']} | {x['tier']} | "
                         + cell("; ".join(f"{a['axis']} {a['score_bp'] / 100:.0f}: {a['detail']}" for a in x["axes"]), 900) + " |")
    write(ROOT / "evals" / "graded-runs.md", G)


def market_run() -> None:
    """Our own market's four weeks (scripts/market_run.py): market/run/trace.md and market/run/memory/README.md."""
    run = ROOT / "market" / "run"
    if not (run / "trace.jsonl").exists():
        return
    write(run / "trace.md", ["# Trace of our own market, four weeks", "",
                             "_Generated from `market/run/trace.jsonl` by `scripts/evidence_md.py`. Line numbers match the JSONL "
                             "file (cited as M:n in `market/run/README.md`)._", ""] + trace_table(run / "trace.jsonl"))
    memory(run / "memory", "Memory of our own market's four weeks")


def main() -> None:
    traces()
    memory()
    market_run()
    evals()


if __name__ == "__main__":
    main()
