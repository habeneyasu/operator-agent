"""Shared fixtures: the real registry, a store per test, and a fake world.

The fake world behaves as the Sim Hours tool-faults doc describes: it keeps one effect per
idempotency key, and it can fail a call before acting (500/503), fail after acting ("committed":
the action ran and the answer was lost), or refuse outright.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from operator_agent.gateway import WorldError
from operator_agent.registry import load_registry
from operator_agent.store import Store


class FakeWorld:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict, str]] = []  # every attempt, as sent
        self.effects: dict[str, tuple[str, dict]] = {}  # what happened, once per key
        self.faults: list[str] = []  # next calls fail in this order: "unavailable", "committed", "fatal"
        self._approvals = 0

    def call(self, tool: str, args: dict, idempotency_key: str) -> dict:
        self.calls.append((tool, args, idempotency_key))
        fault = self.faults.pop(0) if self.faults else None
        if fault == "unavailable":
            raise WorldError("service_unavailable", retryable=True, code="503")
        if fault == "fatal":
            raise WorldError("bad_request", retryable=False, code="400")
        if idempotency_key not in self.effects:
            answer = {"ok": True}
            if tool == "request_approval":
                self._approvals += 1
                answer["approval_id"] = f"A{self._approvals}"
            self.effects[idempotency_key] = (tool, answer)
        if fault == "committed":
            raise WorldError("internal_error", retryable=True, code="500")
        return self.effects[idempotency_key][1]

    def done(self, tool: str) -> int:
        return sum(1 for t, _ in self.effects.values() if t == tool)


@pytest.fixture(scope="session")
def reg():
    return load_registry()


@pytest.fixture
def store(tmp_path: Path):
    s = Store(tmp_path / "run.db")
    yield s
    s.close()


@pytest.fixture
def world():
    return FakeWorld()
