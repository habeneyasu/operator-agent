"""Ask the owner's people once, at the start of the run, and keep what they say.

Grounding:
- owner brief: "Check with our Ops Lead (owner_ops) and Finance Controller (owner_finance) before quoting
  discounts or committing pilot start dates."
- the session brief and the world's channels can name more of the owner's people.
- assignment: "The owner's people know rules the brief leaves out."

Our first graded run asked one of them many times (near repeats, a rule "disclosed late"), never asked
another (a rule "not disclosed"), and each ask (about 20 s) pushed events past their deadline. So each of the owner's people is asked once, at start_session, all at the same time; their answers
are pinned for every agent, and a later ask of the same person is answered from memory.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any

from . import keys
from .answers import find_key, unwrap
from .policy import Action
from .store import Store
from .world_pages import pages

OWNER_ID = re.compile(r"\bowner_[a-z][a-z0-9]*\b(?!_id)")
NOT_PEOPLE = frozenset({"owner_brief", "owner_token", "owner_approvals"})  # field and page names, not persons
MEMORY = "owner_people"

# One question each, by the role in the person's id (owner_<role>), in the words of the brief: what to check
# before quoting, scheduling or ordering.
QUESTIONS = {
    "ops": "Before we schedule discovery calls or commit pilot start dates this cycle, which scheduling and "
           "start-date rules must we follow?",
    "finance": "Before we quote prices or discounts, or place pilot orders, this cycle, which pricing, discount "
               "and order rules must we follow?",
    "ceo": "Before we quote or schedule anything this cycle, what about pricing, capacity or priorities should "
           "we know?",
}
DEFAULT_QUESTION = "Before we quote, schedule or order anything this cycle, which of your rules must we follow?"


def owner_people(store: Store, brief: str) -> list[str]:
    """The owner's people named in the brief, the owner's pages and the world's channels."""
    text = brief + "\n" + "\n".join(t for _, t in pages(store))
    found = set(OWNER_ID.findall(text)) - NOT_PEOPLE
    found |= {e.subject for e in store.recall("prospect") if e.key == "contact" and OWNER_ID.fullmatch(e.subject)}
    approver = store.meta("approval_owner")  # who owns the approval channel (practice: person:p_owner)
    if approver:
        found.add(str(approver))
    return sorted(found)


def answers(store: Store) -> dict[str, str]:
    """{person: what they said}, first answer each."""
    out: dict[str, str] = {}
    for e in sorted(store.recall("business", subject=MEMORY), key=lambda e: e.virtual_ms):
        v = e.value if isinstance(e.value, dict) else {}
        whom = v.get("whom")
        if whom and whom not in out:  # asked once is asked: an empty answer is not asked again
            out[whom] = v.get("said") or "(no reply text)"
    return out


def said(answer: Any) -> str:
    text = find_key(unwrap(answer), ("reply", "answer", "text", "message"))
    return text if isinstance(text, str) else ""


def keep(store: Store, whom: str, question: str, answer: Any, *, source: str, now_ms: int) -> None:
    store.remember("business", MEMORY, f"asked:{whom}", {"whom": whom, "asked": question, "said": said(answer),
                                                          "answer": answer}, source=source, virtual_ms=now_ms, pinned=True)


def ask_all(gateway, store: Store, run_id: str, brief: str, now_ms: int, *, timeout_s: float, tracer=None,
            attempt: str = "") -> dict:
    """Ask every one of the owner's people not yet answered, at the same time. Returns {person: status}."""
    world = gateway.world
    if not getattr(world, "has", lambda t: False)("ask_owner_people"):
        return {}
    done = answers(store)
    todo = [p for p in owner_people(store, brief) if p not in done]

    def ask(person: str):
        q = QUESTIONS.get(person.rsplit("_", 1)[-1], DEFAULT_QUESTION)
        r = gateway.execute(Action(tool="ask_owner_people", agent="lead", key=keys.action(run_id, "briefing", person, *([attempt] if attempt else [])),
                                   args={"persona_id": person, "question": q}), now_ms)
        if r.status == "done":
            keep(store, person, q, r.result, source=f"briefing:{attempt or 'start_session'}", now_ms=now_ms)
        else:
            row = store.ledger_get(r.key)
            if row is not None and "persona_unknown" in (row.error or ""):  # not a person in this world: settled
                keep(store, person, q, {"reply": f"(no such person in this world: {person})"},
                     source="briefing:persona_unknown", now_ms=now_ms)
        return r.status

    status: dict[str, str] = {}
    if not todo:
        return status
    pool = ThreadPoolExecutor(max_workers=len(todo))
    futures = {pool.submit(ask, p): p for p in todo}
    finished, _ = wait(futures, timeout=timeout_s)
    for f, p in futures.items():
        status[p] = (f.result() if f in finished and f.exception() is None
                     else f"error: {type(f.exception()).__name__}" if f in finished else "not answered in time")
    pool.shutdown(wait=False)  # an unanswered ask finishes in the background; its answer is kept when it comes
    if tracer is not None:
        tracer.write("owner_briefing", run_id=run_id, virtual_ms=now_ms, asked=status)
    return status


_WEEKS = re.compile(r"start_week must be in ((?:week-\d+(?:,\s*|\s+or\s+|,\s*or\s+)?)+)", re.IGNORECASE)


def allowed_start_weeks(store: Store) -> set[str] | None:
    """The start weeks the owner's people allow, when one of them said "start_week must be in week-N, ..."; or None
    when nobody said."""
    for text in answers(store).values():
        m = _WEEKS.search(text)
        if m:
            return set(re.findall(r"week-\d+", m.group(1).lower()))
    return None


def unknown_people(store: Store) -> set[str]:
    """Owner people the world answered persona_unknown for."""
    return {who for who, said in answers(store).items() if said.startswith("(no such person in this world")}
