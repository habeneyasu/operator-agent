"""One agent instead of several, for measurement only (evals/run_evals.py --solo; scripts/measure_context.py --solo).

Every runnable agent's record is replaced by the union of all of them: every tool (each record gives a tool the same
tier; the strictest is kept in case one ever differs), every context source (at the largest budget any record gives it), every memory scope. Each run keeps its own
instructions and trigger, so the only difference from the real system is what the split narrows: tools and context.
That is the reason ARCHITECTURE.md gives for the split, measured.
"""

from __future__ import annotations

from dataclasses import replace

ORDER = ["act", "act_and_tell", "wait_for_approval", "never"]


def solo_registry(reg):
    runnable = [a for a in reg.agents.values() if not a.abstract]
    tools: dict[str, object] = {}
    for a in runnable:
        for g in a.tools or []:
            old = tools.get(g.tool)
            if old is None or ORDER.index(g.tier.value) > ORDER.index(old.tier.value):
                tools[g.tool] = g
    sources: dict[str, object] = {}
    for a in runnable:
        for item in a.context.sources:
            old = sources.get(item.source)
            if old is None or item.budget_tokens > old.budget_tokens:
                sources[item.source] = item
    keep_out = sorted({k for a in runnable for k in a.context.keep_out})
    total = sum(i.budget_tokens for i in sources.values())
    reads = sorted({s for a in runnable for s in (a.memory.reads if a.memory else [])}, key=str)
    writes = sorted({s for a in runnable for s in (a.memory.writes if a.memory else [])}, key=str)
    agents = dict(reg.agents)
    for a in runnable:
        ctx = a.context.model_copy(update={"sources": list(sources.values()), "total_budget_tokens": total, "keep_out": keep_out})
        mem = a.memory.model_copy(update={"reads": reads, "writes": writes}) if a.memory else None
        agents[a.id] = a.model_copy(update={"tools": list(tools.values()), "context": ctx, "memory": mem})
    return replace(reg, agents=agents)
