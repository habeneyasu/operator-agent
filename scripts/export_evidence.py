"""Copy one run's records into the repository's evidence folders: traces/, memory/ (python scripts/export_evidence.py RUN_ID).

The submitted sales week is the Market Week practice run (market-week-practice): the graded runs are a staff
hold-out, and their content stays out of git. What is copied:
  traces/<run>.jsonl          every trace line as the agent wrote it (trigger, agent, context, model, cost, action, reason)
  memory/week-<n>/<scope>.json memory entries by scope (prospect, work, business), as they stood at the end of each
                              simulated week: an entry written later is left out, a replaced or forgotten one is marked
  memory/ledger.json          every action with its key, status, reasons, approval and attempts
  memory/events.json          every event delivered, with its answer status
The store's meta table is never copied: it holds the run's world token. The script refuses to write a file in
which it finds a secret.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEEK_MS = 7 * 86_400_000
SECRET = re.compile(r"operator_token|inbound_secret|webhook_secret|swrelay\.|sk-or-|whsec_|Bearer\s", re.IGNORECASE)


def rows(db: sqlite3.Connection, sql: str) -> list[dict]:
    return [dict(r) for r in db.execute(sql)]


def loads(v):
    try:
        return json.loads(v) if isinstance(v, str) else v
    except ValueError:
        return v


def write(path: Path, data) -> None:
    text = data if isinstance(data, str) else json.dumps(data, indent=2, ensure_ascii=False, default=str)
    if SECRET.search(text):
        sys.exit(f"refused: a secret-like string is in {path.relative_to(ROOT)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    print("wrote", path.relative_to(ROOT))


def main(run_id: str, *, var: Path = ROOT / "var", out: Path = ROOT, trace_to: Path | None = None) -> None:
    """out/memory/... and trace_to (default out/traces/<run>.jsonl); the own-market run (scripts/market_run.py)
    writes into market/run/."""
    db = sqlite3.connect(var / "runs" / f"{run_id}.db")
    db.row_factory = sqlite3.Row
    trace = var / "traces" / f"{run_id}.jsonl"
    write(trace_to or out / "traces" / f"{run_id}.jsonl", trace.read_text())

    memory = rows(db, "SELECT * FROM memory ORDER BY id")
    events = rows(db, "SELECT event_id, kind, virtual_ms, virtual_raw, status, summary FROM events ORDER BY seq")
    start = min([m["virtual_ms"] for m in memory] + [e["virtual_ms"] for e in events])
    end = max([m["virtual_ms"] for m in memory] + [e["virtual_ms"] for e in events])
    weeks = (end - start) // WEEK_MS + 1
    for w in range(1, weeks + 1):
        cut = start + w * WEEK_MS
        for scope in ("prospect", "work", "business"):
            entries = []
            for m in memory:
                if m["scope"] != scope or m["virtual_ms"] >= cut:
                    continue
                if scope == "business" and m["subject"] == "owner_pages":  # the owner's pages: kept as their ids only
                    m = {**m, "value": f"(page text, {len(m['value'])} chars; read with policy_read)"}
                entries.append({"id": m["id"], "subject": m["subject"], "key": m["key"], "value": loads(m["value"]),
                                "source": m["source"], "virtual_ms": m["virtual_ms"], "pinned": bool(m["pinned"]),
                                "replaced_by": m["replaced_by"], "forgotten_at": m["forgotten_at"],
                                "forgotten_why": m["forgotten_why"]})
            write(out / "memory" / f"week-{w}" / f"{scope}.json", entries)

    ledger = []
    for r in rows(db, "SELECT * FROM ledger ORDER BY created_ms, key"):
        payload = loads(r["payload"]) or {}
        args = {k: v for k, v in (payload.get("args") or {}).items() if not SECRET.search(k)}
        ledger.append({"key": r["key"], "tool": r["tool"], "agent": r["agent"], "subject": r["subject"],
                       "purpose": r["purpose"], "status": r["status"], "reasons": loads(r["reasons"]),
                       "approval_id": r["approval_id"], "attempts": r["attempts"], "error": r["error"],
                       "args": args, "body": payload.get("body"), "price": payload.get("price"),
                       "evidence_refs": re.findall(r"\{\{claim:([\w.-]+)\}\}", payload.get("body") or ""),
                       "created_ms": r["created_ms"], "updated_ms": r["updated_ms"]})
    write(out / "memory" / "ledger.json", ledger)
    write(out / "memory" / "events.json", events)
    write(out / "memory" / "opt_outs.json", rows(db, "SELECT * FROM opt_outs"))
    write(out / "memory" / "decisions.json", rows(db, "SELECT * FROM decisions"))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "01a2b109-fdaf-77a6-9c41-9775ea084681")
