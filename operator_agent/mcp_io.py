"""MCP connections: the world door (start_session's world.mcp_url, with operator_token) and the
Sim Hours relay (an app behind NAT connects out with its relay key; Sim Hours reference docs,
"The relay transport").

Both are MCP over streamable HTTP. Calls are made from synchronous code, each on a fresh session:
a little slower, but nothing is shared between threads and a dropped connection costs one call.
"""

from __future__ import annotations

import asyncio
import json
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


async def _call(url: str, token: str, name: str, args: dict, timeout_s: float) -> Any:
    async with streamablehttp_client(url, headers={"Authorization": f"Bearer {token}"}, timeout=timeout_s) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return _result(await s.call_tool(name, args))


async def _list(url: str, token: str, timeout_s: float) -> list[dict]:
    async with streamablehttp_client(url, headers={"Authorization": f"Bearer {token}"}, timeout=timeout_s) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            out, cursor = [], None
            while True:
                page = await s.list_tools(cursor=cursor) if cursor else await s.list_tools()
                out += [{"name": t.name, "description": t.description or "", "inputSchema": t.inputSchema or {}} for t in page.tools]
                cursor = getattr(page, "nextCursor", None)
                if not cursor:
                    return out


def root_cause(e: BaseException) -> str:
    """The first real error inside the SDK's task-group wrappers, as 'Type: message'."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return f"{type(e).__name__}: {str(e)[:200]}"


class McpWorld:
    """The world door for one session."""

    def __init__(self, mcp_url: str, operator_token: str, timeout_s: float = 30.0):
        self.url = mcp_url
        self._token = operator_token
        self.timeout_s = timeout_s

    def __repr__(self) -> str:
        return f"McpWorld({self.url!r})"

    def list_tools(self) -> list[dict]:
        return asyncio.run(_list(self.url, self._token, self.timeout_s))

    def call(self, name: str, args: dict) -> dict:
        try:
            return asyncio.run(asyncio.wait_for(_call(self.url, self._token, name, args, self.timeout_s), self.timeout_s))
        except asyncio.TimeoutError as e:
            raise TimeoutError(name) from e


def world_factory(mcp_url: str, operator_token: str) -> McpWorld:
    return McpWorld(mcp_url, operator_token)
