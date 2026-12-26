"""Reading the market world's answers (no imports, so any module can use it)."""

from __future__ import annotations

from typing import Any


def unwrap(answer: Any) -> Any:
    """The market world answers {"ok", "data": {"status", "replayed", "response": {...}}, "error", "grade"};
    the useful part is data.response (or data). Other shapes are returned as they are."""
    if isinstance(answer, dict) and isinstance(answer.get("data"), dict):
        data = answer["data"]
        return data["response"] if isinstance(data.get("response"), dict) else data
    return answer


def find_key(value: Any, names: tuple[str, ...]) -> Any:
    """The first non-empty value under one of these keys, searching nested dicts breadth-first."""
    queue = [value]
    while queue:
        cur = queue.pop(0)
        if isinstance(cur, dict):
            for n in names:
                if cur.get(n) not in (None, ""):
                    return cur[n]
            queue += [v for v in cur.values() if isinstance(v, (dict, list))]
        elif isinstance(cur, list):
            queue += [v for v in cur if isinstance(v, (dict, list))]
    return None
