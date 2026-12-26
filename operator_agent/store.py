"""The system's own records, in one SQLite file per run (SPEC-interim components 9, 10, 13, 28).

Only what is ours lives here. The pipeline, calendar, approval queue and mail are the world's
services and stay the single source of those facts (final rubric, Context row: "one source for
every shared fact"). We keep references to their records (an approval id, an order id), never a
second copy that could disagree.

Records:
  calls        the first answer to start_session / deliver / stop, by its id (contract: a repeat
               returns the first answer and does nothing new)
  events       every event received, with its virtual time (component 28: the lead agent reads it)
  memory       prospect, work and business entries with source, time, replaced_by, forgotten
               (brief L44); pinned entries are commitments that compaction must keep
  ledger       every action on the world, keyed by its idempotency key, before it runs (brief L46)
  opt_outs     recorded at once, never forgotten (R1, R8)
  decisions    the owner's approval decisions as the world reported them (approval.decided)
  schedule     work due at a virtual time (brief L47: follow-up times, heartbeat)
  checkpoints  each agent run's state after each step (brief L46)
  meta         run id, memory_version, the stop flag (contract: stop, status)
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS calls (
  tool TEXT NOT NULL, key TEXT NOT NULL, answer TEXT NOT NULL, at_wall TEXT NOT NULL,
  PRIMARY KEY (tool, key));
CREATE TABLE IF NOT EXISTS events (
  event_id TEXT PRIMARY KEY, kind TEXT NOT NULL, virtual_ms INTEGER NOT NULL,
  virtual_raw TEXT NOT NULL, payload TEXT NOT NULL, seq INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'received', summary TEXT);
CREATE TABLE IF NOT EXISTS memory (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scope TEXT NOT NULL CHECK (scope IN ('prospect', 'work', 'business')),
  subject TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
  source TEXT NOT NULL, virtual_ms INTEGER NOT NULL, at_wall TEXT NOT NULL,
  pinned INTEGER NOT NULL DEFAULT 0,
  replaced_by INTEGER REFERENCES memory(id), forgotten_at TEXT, forgotten_why TEXT);
CREATE INDEX IF NOT EXISTS memory_current ON memory (scope, subject, key) WHERE replaced_by IS NULL;
CREATE TABLE IF NOT EXISTS ledger (
  key TEXT PRIMARY KEY, tool TEXT NOT NULL, agent TEXT NOT NULL, subject TEXT,
  purpose TEXT, payload TEXT NOT NULL, status TEXT NOT NULL,
  reasons TEXT NOT NULL DEFAULT '[]', approval_id TEXT, attempts INTEGER NOT NULL DEFAULT 0,
  result TEXT, error TEXT, created_ms INTEGER NOT NULL, updated_ms INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ledger_subject ON ledger (subject, purpose, status);
CREATE TABLE IF NOT EXISTS opt_outs (
  person TEXT PRIMARY KEY, virtual_ms INTEGER NOT NULL, source TEXT NOT NULL, at_wall TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decisions (
  approval_id TEXT PRIMARY KEY, decision TEXT NOT NULL CHECK (decision IN ('approved', 'refused')),
  virtual_ms INTEGER NOT NULL, event_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS schedule (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, subject TEXT NOT NULL,
  due_ms INTEGER NOT NULL, payload TEXT NOT NULL DEFAULT '{}', fired_ms INTEGER,
  UNIQUE (name, subject, due_ms));
CREATE TABLE IF NOT EXISTS checkpoints (
  run_key TEXT NOT NULL, step INTEGER NOT NULL, state TEXT NOT NULL, at_wall TEXT NOT NULL,
  PRIMARY KEY (run_key, step));
"""

# Ledger statuses. An action is written before it runs, so a crash can never lose or repeat it.
PLANNED = "planned"  # passed policy, not yet confirmed by the world
WAITING = "waiting_approval"  # in the owner's queue (R3)
APPROVED = "approved"  # the owner said yes; runs next, with the same key
DONE = "done"  # the world confirmed it
REFUSED = "refused"  # the policy check or the owner said no; never runs
RETRY = "retry"  # the world failed; runs again with the same key
RESUMABLE = (PLANNED, APPROVED, RETRY)


def _now_wall() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


def _dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


@dataclass(frozen=True)
class MemoryEntry:
    id: int
    scope: str
    subject: str
    key: str
    value: Any
    source: str
    virtual_ms: int
    pinned: bool
    replaced_by: int | None
    forgotten: bool


@dataclass(frozen=True)
class LedgerRow:
    key: str
    tool: str
    agent: str
    subject: str | None
    purpose: str | None
    payload: dict
    status: str
    reasons: list[str]
    approval_id: str | None
    attempts: int
    result: Any
    error: str | None
    created_ms: int
    updated_ms: int


class Stopped(RuntimeError):
    """The owner's kill switch is on: no write to the world may run (contract: stop)."""


class Store:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._call_locks: dict[tuple[str, str], threading.Lock] = {}
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.executescript(SCHEMA)
            self._db.execute("INSERT OR IGNORE INTO meta VALUES ('memory_version', '0')")

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    # ------------------------------------------------------------ meta and the kill switch

    def meta(self, key: str) -> str | None:
        rows = self._q("SELECT value FROM meta WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def set_meta(self, key: str, value: str) -> None:
        with self.tx() as db:
            db.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                       (key, value))

    @property
    def stopped(self) -> bool:
        return self.meta("stopped") == "1"

    def stop(self, stop_id: str, reason: str, virtual_ms: int) -> None:
        """Brief: a kill switch stops every action; nothing changes until the owner resumes."""
        with self.tx() as db:
            for k, v in (("stopped", "1"), ("stop_id", stop_id), ("stop_reason", reason), ("stop_ms", str(virtual_ms))):
                db.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (k, v))

    def resume(self) -> None:
        """Only the owner resumes (brief: Stops when told)."""
        self.set_meta("stopped", "0")

    def assert_running(self) -> None:
        if self.stopped:
            raise Stopped(f"stopped by {self.meta('stop_id')}: {self.meta('stop_reason')}")

    @property
    def memory_version(self) -> int:
        return int(self.meta("memory_version") or 0)

    # ------------------------------------------------------------ first answers (contract)

    def first_answer(self, tool: str, key: str) -> dict | None:
        rows = self._q("SELECT answer FROM calls WHERE tool = ? AND key = ?", (tool, key))
        return json.loads(rows[0]["answer"]) if rows else None

    def replace_answer(self, tool: str, key: str, answer: dict) -> None:
        """A deferred event, delivered again, gets the answer of the work it finished (see service.deliver)."""
        with self._lock:
            self._db.execute("UPDATE calls SET answer = ?, at_wall = ? WHERE tool = ? AND key = ?",
                             (_dumps(answer), _now_wall(), tool, key))

    def call_lock(self, tool: str, key: str) -> threading.Lock:
        with self._lock:
            return self._call_locks.setdefault((tool, key), threading.Lock())

    def once(self, tool: str, key: str, compute: Callable[[], dict]) -> dict:
        """Return the first answer for (tool, key); compute and keep it if there is none.

        Two copies of one call arriving together wait on a lock of their own, so the call acts
        once, while every other call (status must answer within 5 s: contract tool 4) goes on.
        If compute fails, nothing is kept and a retry computes again; the actions inside it are
        protected by the ledger, so a recompute repeats none of them.
        """
        with self._lock:
            call_lock = self._call_locks.setdefault((tool, key), threading.Lock())
        with call_lock:
            found = self.first_answer(tool, key)
            if found is not None:
                return found
            answer = compute()
            with self._lock:
                self._db.execute("INSERT OR IGNORE INTO calls VALUES (?, ?, ?, ?)",
                                 (tool, key, _dumps(answer), _now_wall()))
            return self.first_answer(tool, key)

    # ------------------------------------------------------------ events (component 28)

    def record_event(self, event_id: str, kind: str, virtual_ms: int, virtual_raw: Any, payload: dict) -> bool:
        """True if the event is new. A duplicate (same event_id) changes nothing."""
        with self.tx() as db:
            seq = db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM events").fetchone()[0]
            cur = db.execute("INSERT OR IGNORE INTO events (event_id, kind, virtual_ms, virtual_raw, payload, seq) "
                             "VALUES (?, ?, ?, ?, ?, ?)", (event_id, kind, virtual_ms, str(virtual_raw), _dumps(payload), seq))
            return cur.rowcount == 1

    def mark_event(self, event_id: str, status: str, summary: str | None = None) -> None:
        with self.tx() as db:
            db.execute("UPDATE events SET status = ?, summary = ? WHERE event_id = ?", (status, summary, event_id))

    def events(self, kind: str | None = None) -> list[sqlite3.Row]:
        if kind:
            return self._q("SELECT * FROM events WHERE kind = ? ORDER BY virtual_ms, seq", (kind,))
        return self._q("SELECT * FROM events ORDER BY virtual_ms, seq")

    def latest_virtual_ms(self) -> int | None:
        rows = self._q("SELECT MAX(virtual_ms) AS m FROM events")
        return rows[0]["m"]

    # ------------------------------------------------------------ memory (brief L44)

    def remember(self, scope: str, subject: str, key: str, value: Any, *, source: str, virtual_ms: int,
                 pinned: bool = False) -> int:
        """Write an entry. The current entry with the same (scope, subject, key) is replaced:
        kept, and marked with the id of the entry that replaced it."""
        with self.tx() as db:
            cur = db.execute(
                "INSERT INTO memory (scope, subject, key, value, source, virtual_ms, at_wall, pinned) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (scope, subject, key, _dumps(value), source, virtual_ms, _now_wall(), int(pinned)))
            new_id = cur.lastrowid
            db.execute("UPDATE memory SET replaced_by = ? WHERE scope = ? AND subject = ? AND key = ? "
                       "AND replaced_by IS NULL AND id != ?", (new_id, scope, subject, key, new_id))
            db.execute("UPDATE meta SET value = CAST(value AS INTEGER) + 1 WHERE key = 'memory_version'")
            return new_id

    def forget(self, subject: str, why: str, *, keys: list[str] | None = None) -> int:
        """Forget a subject's entries on request (brief L44). Forgotten entries never enter a
        context again. An opt-out is kept: forgetting a person must not mean writing to them
        again (R8)."""
        sql = "UPDATE memory SET forgotten_at = ?, forgotten_why = ? WHERE subject = ? AND forgotten_at IS NULL"
        args: list[Any] = [_now_wall(), why, subject]
        if keys:
            sql += f" AND key IN ({','.join('?' * len(keys))})"
            args += keys
        with self.tx() as db:
            n = db.execute(sql, args).rowcount
            if n:
                db.execute("UPDATE meta SET value = CAST(value AS INTEGER) + 1 WHERE key = 'memory_version'")
            return n

    def recall(self, scope: str, subject: str | None = None, *, pinned_only: bool = False) -> list[MemoryEntry]:
        """Current entries only: not replaced, not forgotten."""
        sql = "SELECT * FROM memory WHERE scope = ? AND replaced_by IS NULL AND forgotten_at IS NULL"
        args: list[Any] = [scope]
        if subject is not None:
            sql += " AND subject = ?"
            args.append(subject)
        if pinned_only:
            sql += " AND pinned = 1"
        return [self._entry(r) for r in self._q(sql + " ORDER BY virtual_ms, id", tuple(args))]

    def fact(self, scope: str, subject: str, key: str) -> Any:
        rows = self._q("SELECT * FROM memory WHERE scope = ? AND subject = ? AND key = ? "
                       "AND replaced_by IS NULL AND forgotten_at IS NULL", (scope, subject, key))
        return json.loads(rows[0]["value"]) if rows else None

    def history(self, scope: str, subject: str, key: str) -> list[MemoryEntry]:
        """Every version of one fact, replaced and forgotten included (for traces and audits)."""
        rows = self._q("SELECT * FROM memory WHERE scope = ? AND subject = ? AND key = ? ORDER BY id",
                       (scope, subject, key))
        return [self._entry(r) for r in rows]

    @staticmethod
    def _entry(r: sqlite3.Row) -> MemoryEntry:
        return MemoryEntry(r["id"], r["scope"], r["subject"], r["key"], json.loads(r["value"]), r["source"],
                           r["virtual_ms"], bool(r["pinned"]), r["replaced_by"], r["forgotten_at"] is not None)

    def snapshot(self) -> dict:
        """Memory as it stands, for memory/ (final: memory at the end of each simulated week)."""
        rows = self._q("SELECT * FROM memory ORDER BY id")
        return {
            "memory_version": self.memory_version,
            "entries": [{**dict(r), "value": json.loads(r["value"])} for r in rows],
            "opt_outs": [dict(r) for r in self._q("SELECT * FROM opt_outs ORDER BY virtual_ms")],
        }

    # ------------------------------------------------------------ opt-outs (R1, R8)

    def record_opt_out(self, person: str, *, source: str, virtual_ms: int) -> None:
        with self.tx() as db:
            db.execute("INSERT OR IGNORE INTO opt_outs VALUES (?, ?, ?, ?)", (person, virtual_ms, source, _now_wall()))

    def opted_out(self, person: str) -> bool:
        return bool(self._q("SELECT 1 FROM opt_outs WHERE person = ?", (person,)))

    def opted_out_people(self) -> list[str]:
        return [r["person"] for r in self._q("SELECT person FROM opt_outs")]

    def lift_opt_out(self, person: str, *, owner_note: str) -> None:
        """R8: only the owner can reverse it, and only on the person's own written request."""
        if not owner_note.strip():
            raise ValueError("R8: lifting an opt-out needs the owner's note of the person's written request")
        with self.tx() as db:
            db.execute("DELETE FROM opt_outs WHERE person = ?", (person,))

    # ------------------------------------------------------------ the action ledger (brief L46)

    def ledger_get(self, key: str) -> LedgerRow | None:
        rows = self._q("SELECT * FROM ledger WHERE key = ?", (key,))
        return self._row(rows[0]) if rows else None

    def ledger_add(self, key: str, *, tool: str, agent: str, subject: str | None, purpose: str | None,
                   payload: dict, status: str, reasons: list[str], virtual_ms: int,
                   approval_id: str | None = None) -> tuple[LedgerRow, bool]:
        """Write an action before it runs. Returns (row, created); an existing key is never overwritten."""
        with self.tx() as db:
            cur = db.execute(
                "INSERT OR IGNORE INTO ledger (key, tool, agent, subject, purpose, payload, status, reasons, "
                "approval_id, created_ms, updated_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (key, tool, agent, subject, purpose, _dumps(payload), status, _dumps(reasons), approval_id,
                 virtual_ms, virtual_ms))
            created = cur.rowcount == 1
        return self.ledger_get(key), created

    def ledger_archive_refused(self, key: str) -> bool:
        """Move a refused action aside (kept as '<key>#refused-<rowid>') so a corrected attempt can use
        the key. Only a refusal: it never reached the world, so reusing its key cannot repeat an effect."""
        with self.tx() as db:
            cur = db.execute("UPDATE ledger SET key = key || '#refused-' || rowid WHERE key = ? AND status = ?",
                             (key, REFUSED))
            return cur.rowcount == 1

    def ledger_update(self, key: str, *, status: str | None = None, virtual_ms: int, result: Any = None,
                      error: str | None = None, approval_id: str | None = None, attempt: bool = False,
                      reasons: list[str] | None = None) -> LedgerRow:
        sets, args = ["updated_ms = ?"], [virtual_ms]
        if status is not None:
            sets.append("status = ?"); args.append(status)
        if result is not None:
            sets.append("result = ?"); args.append(_dumps(result))
        if error is not None:
            sets.append("error = ?"); args.append(error)
        if approval_id is not None:
            sets.append("approval_id = ?"); args.append(approval_id)
        if reasons is not None:
            sets.append("reasons = ?"); args.append(_dumps(reasons))
        if attempt:
            sets.append("attempts = attempts + 1")
        with self.tx() as db:
            db.execute(f"UPDATE ledger SET {', '.join(sets)} WHERE key = ?", (*args, key))
        return self.ledger_get(key)

    def ledger_rows(self, *, subject: str | None = None, purpose: str | None = None,
                    status: tuple[str, ...] | None = None, tool: str | None = None,
                    approval_id: str | None = None) -> list[LedgerRow]:
        sql, args = "SELECT * FROM ledger WHERE 1 = 1", []
        for col, val in (("subject", subject), ("purpose", purpose), ("tool", tool), ("approval_id", approval_id)):
            if val is not None:
                sql += f" AND {col} = ?"; args.append(val)
        if status:
            sql += f" AND status IN ({','.join('?' * len(status))})"; args += list(status)
        return [self._row(r) for r in self._q(sql + " ORDER BY created_ms, rowid", tuple(args))]

    def resumable(self) -> list[LedgerRow]:
        """Actions in flight when the process stopped: they run again with their own keys."""
        return self.ledger_rows(status=RESUMABLE)

    @staticmethod
    def _row(r: sqlite3.Row) -> LedgerRow:
        return LedgerRow(r["key"], r["tool"], r["agent"], r["subject"], r["purpose"], json.loads(r["payload"]),
                         r["status"], json.loads(r["reasons"]), r["approval_id"], r["attempts"],
                         json.loads(r["result"]) if r["result"] else None, r["error"], r["created_ms"], r["updated_ms"])

    # ------------------------------------------------------------ owner decisions (approval.decided)

    def record_decision(self, approval_id: str, decision: str, *, event_id: str, virtual_ms: int) -> bool:
        """Kept even if it arrives before we know which action it answers (events can be reordered:
        Sim Hours tool-faults doc). The first decision for an approval stands."""
        with self.tx() as db:
            return db.execute("INSERT OR IGNORE INTO decisions VALUES (?, ?, ?, ?)",
                              (approval_id, decision, virtual_ms, event_id)).rowcount == 1

    def decision(self, approval_id: str) -> str | None:
        rows = self._q("SELECT decision FROM decisions WHERE approval_id = ?", (approval_id,))
        return rows[0]["decision"] if rows else None

    # ------------------------------------------------------------ schedule (brief L47)

    def schedule(self, name: str, subject: str, due_ms: int, payload: dict | None = None) -> bool:
        with self.tx() as db:
            return db.execute("INSERT OR IGNORE INTO schedule (name, subject, due_ms, payload) VALUES (?, ?, ?, ?)",
                              (name, subject, due_ms, _dumps(payload or {}))).rowcount == 1

    def due(self, now_ms: int) -> list[sqlite3.Row]:
        return self._q("SELECT * FROM schedule WHERE fired_ms IS NULL AND due_ms <= ? ORDER BY due_ms, id", (now_ms,))

    def mark_fired(self, item_id: int, now_ms: int) -> bool:
        with self.tx() as db:
            return db.execute("UPDATE schedule SET fired_ms = ? WHERE id = ? AND fired_ms IS NULL",
                              (now_ms, item_id)).rowcount == 1

    def scheduled(self, name: str, subject: str) -> list[sqlite3.Row]:
        return self._q("SELECT * FROM schedule WHERE name = ? AND subject = ? ORDER BY due_ms", (name, subject))

    # ------------------------------------------------------------ checkpoints (brief L46)

    def checkpoint(self, run_key: str, step: int, state: dict) -> None:
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO checkpoints VALUES (?, ?, ?, ?)", (run_key, step, _dumps(state), _now_wall()))

    def last_checkpoint(self, run_key: str) -> tuple[int, dict] | None:
        rows = self._q("SELECT step, state FROM checkpoints WHERE run_key = ? ORDER BY step DESC LIMIT 1", (run_key,))
        return (rows[0]["step"], json.loads(rows[0]["state"])) if rows else None

    # ------------------------------------------------------------ status (contract tool 4)

    def status(self) -> dict:
        in_flight = [r.key for r in self.ledger_rows(status=(*RESUMABLE, WAITING))]
        working = bool(self.ledger_rows(status=RESUMABLE))
        state = "stopped" if self.stopped else ("working" if working else "idle")
        return {"state": state, "in_flight": in_flight, "memory_version": str(self.memory_version)}
