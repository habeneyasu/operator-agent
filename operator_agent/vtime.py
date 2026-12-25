"""Virtual time. Sim Hours drives time: every event carries `virtual_now` (operator contract v1).

Nothing in the system reads the wall clock to decide what is due. The contract does not give the
format of `virtual_now`. Sim Hours' own records count virtual time in milliseconds
(`t_virtual_ms`, `max_hold_ms` in the tool-faults doc), so a number is read as milliseconds and a
string as an ISO-8601 time. Anything else is refused, never guessed.
"""

from __future__ import annotations

import datetime as dt

SECOND_MS = 1_000
HOUR_MS = 3_600_000
DAY_MS = 86_400_000


class BadTime(ValueError):
    pass


def to_ms(value: str | int | float) -> int:
    if isinstance(value, bool):
        raise BadTime(f"not a time: {value!r}")
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        s = value.strip()
        if s.lstrip("-").isdigit():
            return int(s)
        try:
            t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            raise BadTime(f"not a time: {value!r}") from None
        if t.tzinfo is None:
            raise BadTime(f"time without a zone: {value!r}")
        return int(t.timestamp() * 1000)
    raise BadTime(f"not a time: {value!r}")
