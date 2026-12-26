"""The model provider (SPEC-interim component 14: "the model calls, with cost per call").

An OpenAI-compatible chat API, configured from .env:
  OPENAI_BASE_URL  e.g. https://openrouter.ai/api/v1
  PREFER_KEY       the name of the variable holding the key (e.g. OPENROUTER_API_KEY)
  READER_MODEL     the model every profile uses unless MODEL_<PROFILE> names another

Cost is recorded only as the provider reports it (OpenRouter returns usage.cost when the request
asks for usage accounting). When a provider reports no cost, the call records None, never an
estimate: a figure with no source behind it is not written (final rubric, gates).
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx


def load_env(path: Path | str = Path(__file__).resolve().parents[1] / ".env") -> None:
    """Read KEY=value lines into os.environ (existing variables win). No secrets are printed."""
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict
    extra: dict | None = None  # provider fields to send back as received (Gemini: extra_content.google.thought_signature)


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cost_usd: float | None = None  # as reported by the provider; None when it reports none


@dataclass(frozen=True)
class Reply:
    model: str
    content: str | None
    tool_calls: tuple[ToolCall, ...]
    usage: Usage
    raw_finish: str | None = None


class ModelError(Exception):
    def __init__(self, message: str, *, retryable: bool):
        super().__init__(message)
        self.retryable = retryable


class ChatModel(Protocol):
    def chat(self, *, profile: str, messages: list[dict], tools: list[dict], max_tokens: int,
             timeout_s: float) -> Reply: ...


@dataclass
class OpenAICompatible:
    base_url: str
    api_key: str = field(repr=False)
    default_model: str
    profiles: dict[str, str] = field(default_factory=dict)
    max_retries: int = 2

    @classmethod
    def from_env(cls) -> "OpenAICompatible":
        load_env()
        key_var = os.environ.get("PREFER_KEY", "OPENROUTER_API_KEY")
        key = os.environ.get(key_var, "")
        base = os.environ.get("OPENAI_BASE_URL", "")
        model = os.environ.get("READER_MODEL", "")
        if not (key and base and model):
            raise RuntimeError("model provider not configured: OPENAI_BASE_URL, READER_MODEL and the key "
                               f"named by PREFER_KEY ({key_var}) must be set in .env")
        profiles = {k[len("MODEL_"):].lower(): v for k, v in os.environ.items() if k.startswith("MODEL_") and v}
        return cls(base.rstrip("/"), key, model, profiles)

    def model_for(self, profile: str) -> str:
        return self.profiles.get(profile, self.default_model)

    def chat(self, *, profile: str, messages: list[dict], tools: list[dict], max_tokens: int,
             timeout_s: float) -> Reply:
        model = self.model_for(profile)
        body: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0}
        if "openrouter" in self.base_url:  # OpenRouter's cost report; other OpenAI-compatible APIs reject the field
            body["usage"] = {"include": True}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        deadline = time.monotonic() + timeout_s
        last: Exception | None = None
        for attempt in range(self.max_retries + 1):
            left = deadline - time.monotonic()
            if left <= 1:
                break
            try:
                r = httpx.post(f"{self.base_url}/chat/completions", json=body, timeout=left,
                               headers={"Authorization": f"Bearer {self.api_key}"})
            except httpx.TimeoutException as e:
                last = ModelError("model timeout", retryable=True)
                continue
            except httpx.HTTPError as e:
                last = ModelError(f"model transport error: {type(e).__name__}", retryable=True)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                last = ModelError(f"model HTTP {r.status_code}", retryable=True)
                time.sleep(min(2 ** attempt, max(0.0, deadline - time.monotonic() - 1)))
                continue
            if r.status_code >= 400:
                raise ModelError(f"model HTTP {r.status_code}: {r.text[:200]}", retryable=False)
            return _parse(r.json(), model)
        raise last or ModelError("model deadline reached", retryable=True)


def _parse(data: dict, model: str) -> Reply:
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    calls = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {"_unparsed": fn.get("arguments")}
        extra = {k: v for k, v in tc.items() if k not in ("id", "type", "function", "index")} or None
        calls.append(ToolCall(tc.get("id") or "", fn.get("name") or "", args if isinstance(args, dict) else {}, extra))
    u = data.get("usage") or {}
    cost = u.get("cost")
    return Reply(data.get("model") or model, msg.get("content"), tuple(calls),
                 Usage(u.get("prompt_tokens"), u.get("completion_tokens"), float(cost) if cost is not None else None),
                 choice.get("finish_reason"))
