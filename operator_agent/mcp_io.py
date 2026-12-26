"""MCP connections: the world door (start_session's world.mcp_url, with operator_token) and the
Sim Hours relay (an app behind NAT connects out with its relay key; Sim Hours reference docs,
"The relay transport").

Both are MCP over streamable HTTP. A new MCP session costs about 2 s to open (measured against the
relay: initialize plus one call), and the contract's health check allows 5 s, so each connection keeps
one session open on its own event-loop thread and every caller shares it. A failed call drops the
session; the next call opens a new one.
"""

from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


def _result(res: Any) -> Any:
    """A tools/call result as JSON: structured content if given, else the text content parsed."""
    if getattr(res, "structuredContent", None):
        data = res.structuredContent
        if isinstance(data, dict) and set(data) == {"result"}:
            data = data["result"]
    else:
        texts = [c.text for c in (res.content or []) if getattr(c, "type", None) == "text"]
        raw = "\n".join(texts)
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            data = {"text": raw}
    if getattr(res, "isError", False):
        return data if isinstance(data, dict) and "error" in data else {"error": str(data)[:500]}
    return data


def root_cause(e: BaseException) -> str:
    """The first real error inside the SDK's task-group wrappers, as 'Type: message'."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return f"{type(e).__name__}: {str(e)[:200]}"


# ask_person answers from a persona model: about 20 s in the first graded run, over 35 s in later ones. Asks run
# in the background (briefing.ask_all), so a long wait holds no event's answer.
SLOW_TOOLS = {"ask_person": 90.0}


class McpWorld:
    """One MCP server (the world door, or the relay), one session kept open, safe to call from any thread."""

    def __init__(self, mcp_url: str, token: str, timeout_s: float = 30.0):
        self.url = mcp_url
        self._token = token
        self.timeout_s = timeout_s
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, name=f"mcp:{mcp_url}", daemon=True).start()
        self._session: ClientSession | None = None
        self._close: asyncio.Event | None = None
        self._connecting: asyncio.Lock | None = None

    def __repr__(self) -> str:
        return f"McpWorld({self.url!r})"

    # -------------------------------------------------- on the loop thread

    async def _hold(self, ready: asyncio.Future) -> None:
        """Owns the session: opened and closed in this one task, as the SDK's task groups require."""
        try:
            async with streamablehttp_client(self.url, headers={"Authorization": f"Bearer {self._token}"} if self._token else None,
                                             timeout=self.timeout_s) as (r, w, _):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    self._session, self._close = s, asyncio.Event()
                    ready.set_result(s)
                    await self._close.wait()
        except BaseException as e:
            if not ready.done():
                ready.set_exception(e if isinstance(e, Exception) else RuntimeError(repr(e)))
        finally:
            self._session = None

    async def _get(self) -> ClientSession:
        if self._connecting is None:
            self._connecting = asyncio.Lock()
        async with self._connecting:
            if self._session is None:
                ready = self._loop.create_future()
                self._loop.create_task(self._hold(ready))
                await asyncio.wait_for(ready, self.timeout_s)
            return self._session

    def _drop(self) -> None:
        if self._close is not None:
            self._close.set()
        self._session = None

    async def _call(self, name: str, args: dict) -> Any:
        s = await self._get()
        try:
            return _result(await asyncio.wait_for(s.call_tool(name, args), self._timeout(name)))
        except BaseException:
            self._drop()
            raise

    async def _list(self) -> list[dict]:
        s = await self._get()
        try:
            out, cursor = [], None
            while True:
                page = await asyncio.wait_for(s.list_tools(cursor=cursor) if cursor else s.list_tools(), self.timeout_s)
                out += [{"name": t.name, "description": t.description or "", "inputSchema": t.inputSchema or {}}
                        for t in page.tools]
                cursor = getattr(page, "nextCursor", None)
                if not cursor:
                    return out
        except BaseException:
            self._drop()
            raise

    # -------------------------------------------------- from any thread

    def _timeout(self, name: str) -> float:
        return max(self.timeout_s, SLOW_TOOLS.get(name, 0.0))

    def _run(self, coro, wait_s: float | None = None) -> Any:
        try:
            return asyncio.run_coroutine_threadsafe(coro, self._loop).result((wait_s or self.timeout_s) * 2 + 5)
        except (asyncio.TimeoutError, TimeoutError) as e:
            raise TimeoutError(self.url) from e

    def list_tools(self) -> list[dict]:
        return self._run(self._list())

    def call(self, name: str, args: dict) -> dict:
        return self._run(self._call(name, args), self._timeout(name))

    def close(self) -> None:
        self._loop.call_soon_threadsafe(self._drop)


def world_factory(mcp_url: str, operator_token: str) -> McpWorld:
    # 15 s a call: three tries of a stuck call must still fit inside an event's 60 s (graded run 2026-12-26: 30 s
    # timeouts with retries made deliver answers expire).
    return McpWorld(mcp_url, operator_token, timeout_s=15)
