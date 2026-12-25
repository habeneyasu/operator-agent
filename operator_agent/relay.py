"""The relay loop: our app connects out to Sim Hours and answers the items it sends.

From the Sim Hours relay tools (mcp_tool_catalogue, relay_tools):
  endpoint_inbox_next(wait_s <= 25) -> {message_id, run_id, kind (call|webhook|probe|health),
                                        tool + args (call, health), ..., deadline}; item null if none
  endpoint_inbox_ack(message_id)     -> not handed out again (unacknowledged items come back after 30 s)
  endpoint_reply(message_id, output | error{code}) -> accepted | duplicate | expired | unknown
At most 4 concurrent long-polls per endpoint; a reply's output is at most 64 KiB.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor

from .mcp_io import McpWorld, root_cause
from .service import OperatorService

RELAY_URL = "https://swan.10academy.org/api/mcp/relay"  # the Sim Hours host of our MCP connection
MAX_WORKERS = 3  # items handled at once (the relay allows 4 concurrent long-polls; one stays polling)
MAX_REPLY = 64 * 1024


class Relay:
    def __init__(self, service: OperatorService, relay_key: str, url: str = RELAY_URL, log=print):
        self.service = service
        self.url = url
        self.client = McpWorld(url, relay_key, timeout_s=40)
        self.log = log
        self.pool = ThreadPoolExecutor(MAX_WORKERS)
        self.running = True

    def _rpc(self, tool: str, args: dict) -> dict:
        out = self.client.call(tool, args)
        return out if isinstance(out, dict) else {"value": out}

    def handle(self, item: dict) -> None:
        mid = item["message_id"]
        tool = item.get("tool") or ("describe" if item.get("kind") == "health" else None)
        try:
            if item.get("kind") in ("call", "health") and tool:
                output = self.service.dispatch(tool, item.get("args") or {})
                body = json.dumps(output, default=str)
                if len(body.encode()) > MAX_REPLY:
                    output = {**output, "summary": (output.get("summary") or "")[:500]}
                reply = self._rpc("endpoint_reply", {"message_id": mid, "output": output})
            elif item.get("kind") == "webhook":
                reply = self._rpc("endpoint_reply", {"message_id": mid, "output": {}})
            else:
                reply = self._rpc("endpoint_reply", {"message_id": mid, "error": {"code": "unsupported", "message": f"kind {item.get('kind')}"}})
            self.log(f"[relay] {item.get('kind')} {tool or ''} -> {reply.get('status', reply)}")
        except Exception as e:  # never leave an item unanswered on our side: report the error code
            self.log(f"[relay] {tool} failed: {root_cause(e)}")
            try:
                self._rpc("endpoint_reply", {"message_id": mid, "error": {"code": "internal_error", "message": type(e).__name__}})
            except Exception:
                pass

    def run_forever(self) -> None:
        self.log(f"[relay] polling {self.url}")
        backoff = 1.0
        while self.running:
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
            try:
                self._rpc("endpoint_inbox_ack", {"message_id": item["message_id"]})
            except Exception as e:
                self.log(f"[relay] ack failed: {type(e).__name__}")
            self.pool.submit(self.handle, item)

    def stop(self, *_):
        self.running = False
