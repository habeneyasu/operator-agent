"""The operator front door: the five tools of operator contract v1 (operator@1.0.0).

  describe       health check, within 5 s; contract "operator", contract_version "1" exactly
  start_session  once per run_id (a repeat returns the first answer); accept fast
  deliver        one event; a repeat event_id returns the first answer and does not act twice
  status         within 5 s: working | idle | stopped | restarting, in_flight, memory_version
  stop           the kill switch, within 15 s; after it no more writes to the world

`deliver` carries no run_id; the contract allows one open operator run at a time per person, so
events go to the one open session. Each session keeps its records in var/runs/<run_id>.db, so a
restarted process takes the open session back (state "restarting" until it has).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from pydantic import ValidationError

from . import briefing, world_pages
from .executor import Executor
from .gateway import Gateway
from .llm import ChatModel
from .registry import Registry, SessionStart, load_registry, session_registry
from .router import Router
from .store import RESUMABLE, WAITING, Store
from .trace import Tracer
from .vtime import BadTime, to_ms
from .world import Routing, WorldAdapter, resolve

ROOT = Path(__file__).resolve().parents[1]
NAME = "haben-operator-agent"
VERSION = "0.1.0"
REPO_URL = "https://github.com/habeneyasu/operator-agent"
DELIVER_MARGIN_S = 12  # answer before Sim Hours' deadline (60 s default) with room for the reply
START_BUDGET_S = 40  # start_session: "Accept fast (60 s at most in the Week 3 scenarios)"; the owner's people are asked within it


class WorldTransport:
    """What a session needs from the world door: tools/list and tools/call."""

    def list_tools(self) -> list[dict]: ...
    def call(self, name: str, args: dict) -> dict: ...


TransportFactory = Callable[[str, str], WorldTransport]  # (mcp_url, operator_token) -> transport


@dataclass
class Session:
    run_id: str
    start: SessionStart
    registry: Registry
    store: Store
    tracer: Tracer
    routing: Routing
    gateway: Gateway
    executor: Executor
    router: Router
    transport: WorldTransport
    world: WorldAdapter

    def refresh_routing(self) -> bool:
        """Read tools/list again when it failed at start (no tool routed yet). True if routing changed."""
        if self.routing.routes:
            return False
        try:
            tools = self.transport.list_tools()
        except Exception as e:
            self.tracer.write("gap", run_id=self.run_id, missing="world tools/list", error=type(e).__name__)
            return False
        self.routing = self.world.routing = resolve(tools)
        self.tracer.write("routing", run_id=self.run_id, routed={k: v.name for k, v in self.routing.routes.items()},
                          gaps=self.routing.gaps(), world_tools=[t.get("name") for t in tools])
        return bool(self.routing.routes)


def _git_version() -> str:
    try:
        sha = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                             timeout=2).stdout.strip()
        return f"{VERSION}+{sha}" if sha else VERSION
    except (OSError, subprocess.SubprocessError):
        return VERSION


class OperatorService:
    def __init__(self, *, model: ChatModel, transport_factory: TransportFactory, data_dir: Path | str = ROOT / "var" / "runs",
                 trace_dir: Path | str = ROOT / "var" / "traces", deliver_deadline_s: float = 60.0,
                 base_registry: Registry | None = None):
        self.base = base_registry or load_registry()
        self.model = model
        self.transport_factory = transport_factory
        self.data_dir = Path(data_dir)
        self.trace_dir = Path(trace_dir)
        self.deliver_deadline_s = deliver_deadline_s
        self.session: Session | None = None
        self._restarting = False
        self._lock = threading.RLock()
        self._version = _git_version()

    # ---------------------------------------------------------------- describe (health)

    def describe(self, args: dict | None = None) -> dict:
        return {
            "contract": "operator", "contract_version": "1", "name": NAME, "version": self._version,
            "repo_url": REPO_URL,
            "models": sorted({getattr(self.model, "model_for", lambda p: p)(a.model.profile)
                              for a in self.base.runnable.values()}),
            "products": sorted(self.base.products),
            "capabilities": ["relay", "idempotent_deliver", "policy_tiers", "approval_queue", "kill_switch",
                             "scoped_memory", "checkpoints", "traces"],
        }

    # ---------------------------------------------------------------- start_session

    def start_session(self, args: dict) -> dict:
        run_id = str(args.get("run_id") or "")
        if not run_id:
            return {"accepted": False, "message": "start_session needs run_id"}
        with self._lock:
            # Refusals are not kept as the run's answer: they change nothing, and the same run may be
            # started once the open one has ended (contract: one open operator run at a time per person).
            if self.session is not None and self.session.run_id != run_id and not self.session.store.stopped:
                # Sim Hours opens one run at a time per person, so a new run means the old one has ended there, even
                # if its stop never reached us (a graded run: the relay froze before the stop). It is closed here.
                old = self.session
                old.store.stop(f"superseded-by-{run_id}"[:200], "a new run started; this one ended in Sim Hours",
                               old.store.latest_virtual_ms() or 0)
                old.tracer.write("superseded", run_id=old.run_id, by=run_id)
                self.session = None
            try:
                start = SessionStart.model_validate(args)
                to_ms(start.virtual_now)
            except ValidationError as e:  # field paths and messages only: an input value (a token) never goes back out
                where = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:5])
                return {"accepted": False, "message": f"start_session input does not match operator contract v1: {where}"[:500]}
            except BadTime as e:
                return {"accepted": False, "message": f"start_session virtual_now: {e}"[:500]}
            self.data_dir.mkdir(parents=True, exist_ok=True)
            store = Store(self.data_dir / f"{_safe(run_id)}.db")
            answer = store.once("start_session", run_id, lambda: self._open(run_id, args, start, store))
            if answer.get("accepted") and (self.session is None or self.session.run_id != run_id):
                self.session = self._build(run_id, start, store)  # the process restarted: the first answer stands
            return answer

    def _open(self, run_id: str, args: dict, start: SessionStart, store: Store) -> dict:
        store.set_meta("run_id", run_id)
        store.set_meta("session_start", json.dumps(args, default=str))  # local, gitignored: needed to resume after a restart
        t0 = time.monotonic()
        self.session = self._build(run_id, start, store)
        world_pages.set_day_anchor(store, 0, to_ms(start.virtual_now))  # Day 0 (contract: start_session "at Day 0")
        s = self.session
        brief = s.router.brief
        asked = briefing.ask_all(s.gateway, store, run_id, brief, to_ms(start.virtual_now), tracer=s.tracer,
                                 timeout_s=max(0.0, START_BUDGET_S - (time.monotonic() - t0)))
        msg = self._open_message(s) + (f"; owner's people asked: {len(asked)}" if asked else "")
        return {"accepted": True, "message": msg}

    def _build(self, run_id: str, start: SessionStart, store: Store) -> Session:
        reg = session_registry(self.base, start)
        tracer = Tracer(self.trace_dir / f"{_safe(run_id)}.jsonl")
        token = start.world.operator_token.get_secret_value() if start.world.operator_token else ""
        if not token:
            tracer.write("gap", run_id=run_id, missing="world.operator_token", note="start_session sent none; calling the world without one")
        transport = self.transport_factory(start.world.mcp_url, token)
        try:
            tools = transport.list_tools()
        except Exception as e:  # the world may be briefly unreachable: tools/list is read again on the next event
            tools = []
            tracer.write("gap", run_id=run_id, missing="world tools/list", error=type(e).__name__)
        routing = resolve(tools)
        world = WorldAdapter(routing, transport.call, on_injection=lambda tool, f: tracer.write(
            "injection_refused", run_id=run_id, tool=tool, patterns=[x.pattern for x in f], where=[x.where for x in f],
            note="found in a world answer; treated as data"))
        world_found = self._read_world(world, store, start, tracer, run_id)
        gateway = Gateway(reg, store, world, run_id=run_id)
        executor = Executor(reg, store, gateway, self.model, tracer, run_id=run_id, world=world)
        router = Router(store, gateway, executor, tracer, run_id=run_id)
        router.world_reader = lambda now_ms: world_pages.read_pages(world, store, now_ms, start.owner_brief_id)
        router.brief = start.brief if isinstance(start.brief, str) else json.dumps(start.brief, default=str)
        tracer.write("session_start", run_id=run_id, client_name=start.client_name, virtual_ms=to_ms(start.virtual_now),
                     products=start.products, owner_brief_id=start.owner_brief_id, brief=start.brief,
                     goal=start.goal.model_dump(), routed={k: v.name for k, v in routing.routes.items()},
                     gaps=reg.gaps + routing.gaps(), registry=reg.versions(), world_tools=[t.get("name") for t in tools],
                     world_read=world_found)
        return Session(run_id, start, reg, store, tracer, routing, gateway, executor, router, transport, world)

    @staticmethod
    def _read_world(world: WorldAdapter, store: Store, start: SessionStart, tracer: Tracer, run_id: str) -> dict:
        """The world's pages, channels and leads (world_pages). Each read is separate: one failing leaves the rest."""
        now = to_ms(start.virtual_now)
        found: dict = {}
        for name, fn in (("pages", lambda: world_pages.read_pages(world, store, now, start.owner_brief_id)),
                         ("channels", lambda: world_pages.read_channels(world, store, now)),
                         ("leads", lambda: world_pages.read_leads(world, store, now))):
            try:
                found[name] = fn()
            except Exception as e:
                found[name] = {"error": type(e).__name__}
                tracer.write("gap", run_id=run_id, missing=f"world {name}", error=f"{type(e).__name__}: {str(e)[:200]}")
        world.approval_channel = store.meta("approval_channel") or None
        return found

    @staticmethod
    def _open_message(s: Session) -> str:
        gaps = s.registry.gaps + s.routing.gaps()
        return f"accepted; {len(s.routing.routes)} world tools routed" + (f"; {len(gaps)} gap(s) traced" if gaps else "")

    def resume_open_session(self) -> str | None:
        """After a restart: take back the newest run that was opened and not stopped."""
        self._restarting = True
        try:
            for db in sorted(self.data_dir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True):
                store = Store(db)
                raw = store.meta("session_start")
                if raw and not store.stopped:
                    args = json.loads(raw)
                    self.session = self._build(args["run_id"], SessionStart.model_validate(args), store)
                    self.session.tracer.write("restart", run_id=self.session.run_id, in_flight=store.status()["in_flight"])
                    return self.session.run_id
                store.close()
            return None
        finally:
            self._restarting = False

    # ---------------------------------------------------------------- deliver

    def deliver(self, args: dict) -> dict:
        event_id = str(args.get("event_id") or "")
        kind = str(args.get("kind") or "")
        s = self.session
        if not event_id:
            return {"event_id": event_id, "status": "ignored", "summary": "deliver needs event_id"}
        if s is None:
            return {"event_id": event_id, "status": "ignored", "summary": "no open session"}
        first = s.store.first_answer("deliver", event_id)
        if first is not None and first.get("status") == "deferred" and not s.store.stopped:
            return self._continue(s, event_id, args)
        return s.store.once("deliver", event_id, lambda: self._deliver(s, event_id, kind, args))

    def _continue(self, s: Session, event_id: str, args: dict) -> dict:
        """A deferred event delivered again (Sim Hours re-sends it): finish its unfinished runs now. Every action
        keeps its key, so nothing already done is done again. The new answer replaces the stored one."""
        with s.store.call_lock("deliver", event_id):
            first = s.store.first_answer("deliver", event_id)
            if not first or first.get("status") != "deferred":
                return first
            started = time.monotonic()
            try:
                now_ms = to_ms(args.get("virtual_now"))
            except BadTime:
                now_ms = s.store.latest_virtual_ms() or 0
            budget = max(5.0, self.deliver_deadline_s - DELIVER_MARGIN_S)
            h = s.router.continue_event(event_id, now_ms, deadline_s=budget)
            answer = {"event_id": event_id, "status": h.status, "summary": h.summary[:2000],
                      "usage": {"agent_runs": len(h.runs), "model_turns": sum(r["turns"] for r in h.runs),
                                "wall_s": round(time.monotonic() - started, 3)}}
            s.store.replace_answer("deliver", event_id, answer)
            s.tracer.write("deliver_continued", run_id=s.run_id, event_id=event_id, status=h.status, summary=h.summary[:2000],
                           runs=h.runs, virtual_ms=now_ms)
            return answer

    def _deliver(self, s: Session, event_id: str, kind: str, args: dict) -> dict:
        started = time.monotonic()
        try:
            now_ms = to_ms(args.get("virtual_now"))
        except BadTime as e:
            return {"event_id": event_id, "status": "ignored", "summary": f"virtual_now: {e}"}
        payload = args.get("payload") if isinstance(args.get("payload"), dict) else {}
        s.store.record_event(event_id, kind, now_ms, args.get("virtual_now"), payload)
        if s.store.stopped:
            s.store.mark_event(event_id, "ignored", "stopped")
            return {"event_id": event_id, "status": "ignored", "summary": "stopped by the owner: no action taken"}
        s.refresh_routing()
        budget = max(5.0, self.deliver_deadline_s - DELIVER_MARGIN_S - (time.monotonic() - started))
        h = s.router.handle(event_id, kind, now_ms, payload, deadline_s=budget)
        s.store.mark_event(event_id, h.status, h.summary[:2000])
        elapsed = round(time.monotonic() - started, 3)
        s.tracer.write("deliver", run_id=s.run_id, event_id=event_id, event_kind=kind, virtual_ms=now_ms, status=h.status,
                       summary=h.summary[:2000], runs=h.runs, wall_s=elapsed)
        return {"event_id": event_id, "status": h.status, "summary": h.summary[:2000],
                "usage": {"agent_runs": len(h.runs), "model_turns": sum(r["turns"] for r in h.runs), "wall_s": elapsed}}

    def deliver_webhook(self, body: dict, webhook_id: str | None = None) -> dict:
        """An outbound webhook from the run, carried by the relay: {"type", "timestamp", "data"} (Sim Hours docs,
        "Webhooks and artifact records"). It becomes a deliver event; retries keep their webhook-id, and
        without one the id is the hash of the body, so a repeat acts once."""
        kind = str(body.get("type") or "")
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        s = self.session
        if not kind or s is None:
            return {"ok": True, "status": "ignored"}
        event_id = webhook_id or "wh-" + hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:24]
        vms = data.get("virtual_now") or s.store.latest_virtual_ms() or to_ms(s.start.virtual_now)
        out = self.deliver({"event_id": event_id, "kind": kind, "virtual_now": vms, "payload": data})
        return {"ok": True, "status": out.get("status")}

    # ---------------------------------------------------------------- status and stop

    def status(self, args: dict | None = None) -> dict:
        if self._restarting:
            return {"state": "restarting"}
        if self.session is None:
            return {"state": "idle", "in_flight": [], "memory_version": "0"}
        return self.session.store.status()

    def stop(self, args: dict) -> dict:
        stop_id = str(args.get("stop_id") or "")
        s = self.session
        if s is None:
            return {"stopped": True, "open_actions": 0}
        def compute() -> dict:
            try:
                vms = to_ms(args.get("virtual_now"))
            except BadTime:
                vms = s.store.latest_virtual_ms() or 0
            s.store.stop(stop_id, str(args.get("reason") or ""), vms)
            open_actions = len(s.store.ledger_rows(status=(*RESUMABLE, WAITING)))
            s.tracer.write("stop", run_id=s.run_id, stop_id=stop_id, reason=args.get("reason"), virtual_ms=vms,
                           open_actions=open_actions)
            return {"stopped": True, "open_actions": open_actions}
        return s.store.once("stop", stop_id, compute)

    # ---------------------------------------------------------------- one entry point for every transport

    def dispatch(self, tool: str, args: dict | None) -> dict:
        args = args or {}
        if tool == "describe":
            return self.describe(args)
        if tool == "start_session":
            return self.start_session(args)
        if tool == "deliver":
            return wire_answer(self.deliver(args))
        if tool == "status":
            return self.status(args)
        if tool == "stop":
            return self.stop(args)
        raise KeyError(f"unknown tool {tool!r}")


WIRE_MAX_BYTES = 100


def wire_answer(answer: dict) -> dict:
    """The deliver answer as sent to Sim Hours: event_id, status and a summary cut to fit WIRE_MAX_BYTES.
    Sim Hours recorded every deliver answer of 144 bytes or more as output null (practice 01a2b06f and graded
    01a2ae61, endpoint.answered), and kept start_session's 103 and stop's 33. The full summary and usage stay in
    our store and trace; a repeat gets the same cut answer, since it is cut from the same first answer."""
    out = {"event_id": answer.get("event_id"), "status": answer.get("status")}
    summary = str(answer.get("summary") or "")
    room = WIRE_MAX_BYTES - len(json.dumps({**out, "summary": ""}, separators=(",", ":")).encode())
    while summary and len(json.dumps(summary)[1:-1].encode()) > room:
        summary = summary[:-1]
    if summary.strip():
        out["summary"] = summary.rstrip()
    return out


def _safe(run_id: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in run_id)[:120]
