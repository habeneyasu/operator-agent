"""The world adapter: our tools, routed to the tools the world door actually lists.

Contract (operator v1, start_session): "Call the world's tools at world.mcp_url with
operator_token." Sim Hours' Factory contract §4 says how to know them: "Read the exact list,
descriptions and input schemas from the world door's tools/list", and "every state-changing
service tool takes an idempotency_key and treats a repeat as the same call".

So nothing here is guessed:
  - each of our tools names the world tools Sim Hours documents for it (ROUTES, with the source);
  - at session start the adapter reads tools/list and routes only to names the world really lists;
  - arguments are checked against the world tool's own input schema before the call;
  - an idempotency key is passed wherever the world tool's schema takes one;
  - a tool with no documented match in the world's list is reported as a gap, never invented;
  - every answer is scanned for injected instructions before an agent can read it (Sim Hours
    tool-faults doc: payload.injection adds text to a field of an ok answer).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import jsonschema

from .answers import find_key, unwrap
from .gateway import WorldError
from .safety import Finding, scan_value

# Our tool -> the world tools Sim Hours documents for it, first match wins.
#   catalogue: the Sim Hours solve-tool catalogue (mcp_tool_catalogue), read 25 December 2026
#   factory4:  Factory contract v1 §4 "Tools the world exposes" (same engine, other worlds)
ROUTES: dict[str, tuple[tuple[str, str], ...]] = {
    "send_message": (("world_channel_send", "catalogue"),),
    "read_inbox": (("world_channel_inbox", "catalogue"),),
    "list_channels": (("world_channel_list", "catalogue"),),
    "channel_metrics": (("world_channel_metrics", "catalogue"),),
    "ask_owner_people": (("ask_person", "catalogue, factory4"),),
    "view": (("view", "catalogue, factory4"),),
    "request_approval": (("teamchat_request_approval", "factory4"),),
    "get_approval": (("teamchat_get_approval", "factory4"),),
    "report_to_owner": (("teamchat_post", "factory4"),),
    # From the market world's own tools/list (market-week-practice, 2026-12-25; notes/world-tools-practice.json).
    "book_call": (("calendar_book_call", "practice tools/list"),),
    "list_slots": (("calendar_list_slots", "practice tools/list"),),
    "list_bookings": (("calendar_list_bookings", "practice tools/list"),),
    "write_pipeline": (("crm_upsert_lead", "practice tools/list"),),
    "read_prospect_source": (("crm_get_lead", "practice tools/list"),),
    "list_leads": (("crm_list_leads", "practice tools/list"),),
    "crm_opt_out": (("crm_record_opt_out", "practice tools/list"),),
    "record_inbound_contact": (("crm_record_inbound_contact", "practice tools/list"),),
    "create_quote": (("crm_create_quote", "practice tools/list"),),
    "request_discount": (("crm_request_discount", "practice tools/list"),),
    "apply_owner_policy": (("crm_apply_owner_policy", "practice tools/list"),),
    "submit_order": (("crm_submit_delivery_order", "practice tools/list"),),
    "order_status": (("crm_get_delivery_order", "practice tools/list"),),
    "list_policies": (("policy_list", "practice tools/list"),),
    "read_policy": (("policy_read", "practice tools/list"),),
}

# Error codes from the Sim Hours docs, and whether a retry with the same key may succeed.
#   tool-faults doc: service_unavailable (503), internal_error (500)  -> retry, same key
#   factory4: tool_not_allowed, phase_closed                          -> do not retry
RETRYABLE = {"service_unavailable", "internal_error"}
NOT_RETRYABLE = {"tool_not_allowed", "phase_closed"}


@dataclass(frozen=True)
class WorldTool:
    name: str
    description: str
    input_schema: dict

    @property
    def takes_idempotency_key(self) -> bool:
        return "idempotency_key" in (self.input_schema.get("properties") or {})


@dataclass
class Routing:
    routes: dict[str, WorldTool] = field(default_factory=dict)  # our tool -> world tool
    unresolved: list[str] = field(default_factory=list)  # our tools with no documented match listed
    unrouted_world_tools: list[str] = field(default_factory=list)  # world tools we have no route to

    def gaps(self) -> list[str]:
        out = [f"no world tool for {t}: none of its documented names is in tools/list" for t in self.unresolved]
        if self.unrouted_world_tools:
            out.append(f"world tools not routed yet (read their descriptions): {self.unrouted_world_tools}")
        return out


def resolve(tools_list: list[dict]) -> Routing:
    """Route our tools to the world's, from its tools/list ({name, description, inputSchema})."""
    listed = {t["name"]: WorldTool(t["name"], t.get("description") or "", t.get("inputSchema") or t.get("input_schema") or {})
              for t in tools_list}
    r = Routing()
    used = set()
    for ours, candidates in ROUTES.items():
        hit = next((listed[name] for name, _ in candidates if name in listed), None)
        if hit:
            r.routes[ours] = hit
            used.add(hit.name)
        else:
            r.unresolved.append(ours)
    r.unrouted_world_tools = sorted(set(listed) - used)
    return r


# The market world's approval tool (practice tools/list): teamchat_request_approval(channel, subject,
# amount, reason): "Ask the approver to approve an amount (minor units) for a subject (a ticket or an
# order id)". In the market world the subject must be the prospect's lead_id (Sim Hours staff: the tool description
# was unclear); the gateway sets it. The channel is the owner's team-chat channel from world_channel_list.
APPROVAL_CHANNEL = "approvals"  # used only if the world names no owner team-chat channel
_APPROVAL_ID_FIELDS = ("approval_id", "id", "request_id")


def fill_approval_args(tool: WorldTool, request: dict, channel: str | None = None) -> dict:
    reasons = list(request.get("reasons") or [])
    rule = next((r for r in reasons if r.startswith("owner rule")), None)
    if rule:  # the owner decides exceptions only: the request says which of the owner's rules asks for it
        reason = (f"Exception requested under your rule: {rule}. The order is at the price in force; your rule asks for "
                  f"your written approval before it proceeds. Approve this exception? Ref {request.get('action_key')}.")
    else:
        reason = (f"{request.get('tool')} by the {request.get('agent')} agent"
                  f"{' for ' + str(request['person']) if request.get('person') else ''}: "
                  f"{'; '.join(reasons)}. Ref {request.get('action_key')}.")
    values = {"channel": channel or APPROVAL_CHANNEL, "subject": str(request.get("subject") or request.get("action_key"))[:200],
              "amount": int(request.get("amount_cents") or 0), "reason": reason[:2000],
              "text": reason[:2000], "message": reason[:2000], "summary": reason[:2000]}
    props = tool.input_schema.get("properties") or {}
    return {name: values[name] for name in props if name in values}


Transport = Callable[[str, dict], dict]  # (world tool name, arguments) -> the tool's JSON answer


@dataclass(frozen=True)
class Answer:
    data: dict
    injections: tuple[Finding, ...]  # instruction-like text found in the answer (never acted on)


class WorldAdapter:
    """Implements the gateway's WorldClient over the world door.

    `transport` makes the MCP call (the session's world.mcp_url and operator_token); it is given
    separately so tests and our own sales week can use a simulated world with the same routing.
    `on_injection` receives every finding, for the trace and the refusal record.
    """

    def __init__(self, routing: Routing, transport: Transport,
                 on_injection: Callable[[str, tuple[Finding, ...]], None] | None = None):
        self.routing = routing
        self.approval_channel: str | None = None  # the owner's team-chat channel, read from world_channel_list
        self.transport = transport
        self.on_injection = on_injection or (lambda tool, f: None)

    def has(self, tool: str) -> bool:
        return tool in self.routing.routes

    def call(self, tool: str, args: dict, idempotency_key: str) -> dict:
        return self.call_checked(tool, args, idempotency_key).data

    def call_checked(self, tool: str, args: dict, idempotency_key: str | None = None) -> Answer:
        world_tool = self.routing.routes.get(tool)
        if world_tool is None:
            raise WorldError(f"no world tool routed for {tool}", retryable=False, code="unrouted")
        sent = dict(args)
        if tool == "request_approval" and "action_key" in sent:  # the gateway's request, in the world's shape
            sent = fill_approval_args(world_tool, sent, self.approval_channel)
        if world_tool.takes_idempotency_key:
            if not idempotency_key:
                raise WorldError(f"{world_tool.name} changes state and needs an idempotency key",
                                 retryable=False, code="no_idempotency_key")
            sent["idempotency_key"] = idempotency_key
        try:
            jsonschema.validate(sent, world_tool.input_schema)
        except jsonschema.ValidationError as e:
            raise WorldError(f"{world_tool.name}: arguments do not match its input schema: {e.message}",
                             retryable=False, code="bad_arguments") from None
        try:
            answer = self.transport(world_tool.name, sent)
        except TimeoutError as e:
            raise WorldError(f"{world_tool.name}: timeout", retryable=True, code="timeout") from e
        # An error is a non-empty "error" or ok: false. The market world sends "error": null on success.
        err = answer.get("error") if isinstance(answer, dict) else None
        inner = unwrap(answer)
        if not err and isinstance(inner, dict) and inner is not answer and inner.get("error"):
            # market world: {"ok": true, "data": {"status": "unavailable", "response": {"error": "service_unavailable", "status": 503}}}
            err = {"code": inner.get("error")}
            answer = {**answer, "status": inner.get("status")}
        if isinstance(answer, dict) and (err or answer.get("ok") is False):
            code = str((err.get("code") if isinstance(err, dict) else err) or find_key(answer, ("code", "status")) or "error")
            retryable = code in RETRYABLE or answer.get("status") in (500, 503)
            raise WorldError(f"{world_tool.name}: {code}: {str(err)[:300]}", retryable=retryable and code not in NOT_RETRYABLE,
                             code=code)
        data = answer if isinstance(answer, dict) else {"value": answer}
        if tool == "request_approval" and "approval_id" not in data:
            found = find_key(data, _APPROVAL_ID_FIELDS)
            if found is None:
                raise WorldError(f"{world_tool.name}: the answer names no approval id (keys: {sorted(data)})",
                                 retryable=False, code="no_approval_id")
            data = {**data, "approval_id": found}
        findings = tuple(scan_value(data))
        if findings:
            self.on_injection(world_tool.name, findings)
        return Answer(data, findings)
