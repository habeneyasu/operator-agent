"""The relay loop: our app connects out to Sim Hours and answers the items it sends.

From the Sim Hours relay tools (mcp_tool_catalogue, relay_tools):
  endpoint_inbox_next(wait_s <= 25) -> {message_id, run_id, kind (call|webhook|probe|health),
                                        tool + args (call, health), ..., deadline}; item null if none
  endpoint_inbox_ack(message_id)     -> not handed out again (unacknowledged items come back after 30 s)
  endpoint_reply(message_id, output | error{code}) -> accepted | duplicate | expired | unknown
At most 4 concurrent long-polls per endpoint; a reply's output is at most 64 KiB.
"""

from __future__ import annotations

import faulthandler
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout

from .mcp_io import McpWorld, root_cause
from .service import OperatorService, wire_answer

# The relay address Sim Hours returned when the endpoint was registered (endpoint_register: connect.mcp_url);
# SIMHOURS_RELAY_URL in .env overrides it.
RELAY_URL = "https://simhours.10academy.org/api/mcp/relay"
MAX_WORKERS = 6  # items handled at once: a health check (5 s) is never queued behind slow events
MAX_REPLY = 64 * 1024
# deliver is answered within this many seconds of the item reaching us, whatever the world does (contract: deliver
# 60 s; a graded run's answers expired while world calls hung). Work still running goes on and keeps its keys; the
# answer says "deferred".
HARD_S = 48.0
# A graded run's relay froze after an event (no poll, no IO, every thread waiting) and missed the stop. If no
# poll completes for this long, every thread's stack is written to the log and the process exits; scripts/relay.sh
# starts it again and it resumes the open session. faulthandler's timer runs without the interpreter lock, so it
# fires even when Python itself is stuck.
WATCHDOG_S = 180


def shape(v, depth: int = 0):
    """Field names and types only, never values (a token or a prospect's words must not reach the log)."""
    if isinstance(v, dict) and depth < 4:
        return {k: shape(x, depth + 1) for k, x in v.items()}
    if isinstance(v, list):
        return [shape(v[0], depth + 1)] if v else []
    return type(v).__name__


class Relay:
    def __init__(self, service: OperatorService, relay_key: str, url: str = RELAY_URL, log=print):
        self.service = service
        self.url = url
        self.client = McpWorld(url, relay_key, timeout_s=40)
        self.log = log
        self.pool = ThreadPoolExecutor(MAX_WORKERS)
        self.work = ThreadPoolExecutor(6)  # the deliver work itself, so a slow event never holds a relay worker
        self.inflight: set[str] = set()  # message ids being handled: an item handed out again is not handled twice
        self.lock = threading.Lock()
        self.running = True
        self.watchdog_s = WATCHDOG_S

    def _rpc(self, tool: str, args: dict) -> dict:
        out = self.client.call(tool, args)
        return out if isinstance(out, dict) else {"value": out}

    def handle(self, item: dict) -> None:
        mid = item["message_id"]
        started = time.monotonic()
        tool = item.get("tool") or ("describe" if item.get("kind") == "health" else None)
        try:
            if item.get("kind") in ("call", "health") and tool:
                args = item.get("args") or {}
                full = self._deliver(args) if tool == "deliver" else None  # the log shows it whole
                output = wire_answer(full) if full is not None else self.service.dispatch(tool, args)
                if tool in ("start_session", "status"):  # shapes, to check against the contract's schemas
                    self.log(f"[relay] {tool} in={json.dumps(shape(args))} out={json.dumps(shape(output))}"
                             + (f" message={output.get('message', '')[:300]!r}" if tool == "start_session" else ""))
                if tool == "start_session":  # values that are ids, not secrets or prose
                    self.log(f"[relay] start_session run_id={args.get('run_id')!r} client={args.get('client_name')!r} "
                             f"products={args.get('products')!r} owner_brief_id={args.get('owner_brief_id')!r} "
                             f"brief_chars={len(str(args.get('brief') or ''))}")
                if tool == "deliver":
                    self.log(f"[relay] deliver {args.get('kind')} {args.get('event_id')} payload={json.dumps(shape(args.get('payload')))} "
                             f"-> {full.get('status')}: {str(full.get('summary', ''))[:160]}")
                body = json.dumps(output, default=str)
                if len(body.encode()) > MAX_REPLY:
                    output = {**output, "summary": (output.get("summary") or "")[:500]}
                reply = self._rpc("endpoint_reply", {"message_id": mid, "output": output})
            elif item.get("kind") == "webhook":
                body = item.get("args") if isinstance(item.get("args"), dict) else (item.get("body") or {})
                if isinstance(body, str):
                    body = json.loads(body)
                wid = item.get("webhook_id") or (item.get("headers") or {}).get("webhook-id")
                self.log(f"[relay] webhook item_keys={sorted(item)} body={json.dumps(shape(body))} type={body.get('type')!r}")
                output = self.service.deliver_webhook(body, wid)
                reply = self._rpc("endpoint_reply", {"message_id": mid, "output": output})
            else:
                reply = self._rpc("endpoint_reply", {"message_id": mid, "error": {"code": "unsupported", "message": f"kind {item.get('kind')}"}})
            self.log(f"[relay] {item.get('kind')} {tool or ''} -> {reply.get('status', reply)} "
                     f"in {time.monotonic() - started:.2f}s")
            self._ack(mid)
        except Exception as e:  # never leave an item unanswered on our side: report the error code
            self.log(f"[relay] {tool} failed: {root_cause(e)}")
            try:
                self._rpc("endpoint_reply", {"message_id": mid, "error": {"code": "internal_error", "message": type(e).__name__}})
                self._ack(mid)
            except Exception:
                pass

    def _deliver(self, args: dict) -> dict:
        job = self.work.submit(self.service.deliver, args)
        try:
            return job.result(timeout=HARD_S)
        except FuturesTimeout:
            return {"event_id": str(args.get("event_id") or ""), "status": "deferred",
                    "summary": "still working; every action keeps its key"}

    def _ack(self, mid: str) -> None:
        try:
            self._rpc("endpoint_inbox_ack", {"message_id": mid})
        except Exception as e:
            self.log(f"[relay] ack failed: {root_cause(e)}")

    def run_forever(self) -> None:
        self.log(f"[relay] polling {self.url}")
        backoff = 1.0
        while self.running:
            self._arm()
            try:
                got = self._rpc("endpoint_inbox_next", {"wait_s": 20})
                backoff = 1.0
            except Exception as e:
                self.log(f"[relay] poll failed: {root_cause(e)}; retrying in {backoff:.0f}s")
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
                continue
            item = got.get("item", got) if isinstance(got, dict) else None
            if not item or not isinstance(item, dict) or "message_id" not in item:
                continue
            with self.lock:
                if item["message_id"] in self.inflight:  # handed out again after 30 s while we are still on it
                    continue
                self.inflight.add(item["message_id"])
            self.pool.submit(self._handle_once, item)  # answered first, acknowledged after (health allows 5 s)

    def _handle_once(self, item: dict) -> None:
        try:
            self.handle(item)
        finally:
            with self.lock:
                self.inflight.discard(item["message_id"])

    def _arm(self) -> None:
        if self.watchdog_s:
            faulthandler.dump_traceback_later(self.watchdog_s, exit=True, file=sys.stderr)

    def stop(self, *_):
        self.running = False
        faulthandler.cancel_dump_traceback_later()
