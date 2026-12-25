"""Traces: one JSON line per step (brief L49: "what triggered it, which agent ran, what entered its
context, which model at what cost, what it did, and why"; SPEC-interim component 22).

Each line is written before the next step starts, so a crash keeps every finished step.
RESULTS.md is computed from these files, never typed (final rubric, gates).
"""

from __future__ import annotations

import datetime as dt
import json
import threading
from pathlib import Path
from typing import Any


class Tracer:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def write(self, kind: str, **fields: Any) -> dict:
        line = {"at_wall": dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds"), "kind": kind, **fields}
        text = json.dumps(line, sort_keys=True, default=str)
        with self._lock, self.path.open("a", encoding="utf-8") as f:
            f.write(text + "\n")
            f.flush()
        return line

    def lines(self) -> list[dict]:
        if not self.path.is_file():
            return []
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]
