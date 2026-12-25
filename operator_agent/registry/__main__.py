"""python -m operator_agent.registry [validate|schemas]

validate  load every entry, run every check, print what was read (exit 1 if anything is wrong)
schemas   write the JSON Schemas to registry/schemas/ (the files reviewers and editors read)
"""

from __future__ import annotations

import json
import sys

from .loader import ROOT, RegistryError, load_registry
from .schemas import Agent, Owner, Product


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "validate"
    if cmd == "schemas":
        out = ROOT / "registry" / "schemas"
        out.mkdir(exist_ok=True)
        for name, model in (("owner", Owner), ("product", Product), ("agent", Agent)):
            path = out / f"{name}.schema.json"
            path.write_text(json.dumps(model.model_json_schema(), indent=2) + "\n")
            print(f"wrote {path.relative_to(ROOT)}")
        return 0
    if cmd == "validate":
        try:
            reg = load_registry()
        except RegistryError as e:
            print(e, file=sys.stderr)
            return 1
        print(f"owner {reg.owner.id} v{reg.owner.version}; {len(reg.rules)} rules")
        for p in reg.products.values():
            print(f"product {p.id} v{p.version} ({p.status}): {len(p.claims)} claims, "
                  f"{sum(c.sendable for c in p.claims)} sendable")
        for a in reg.runnable.values():
            tiers = {}
            for g in a.tools:
                tiers.setdefault(g.tier.value, []).append(g.tool)
            print(f"agent {a.id} v{a.version} (extends {a.extends}): context {a.context.total_budget_tokens} tok, "
                  f"cap ${a.model.cost_cap_usd_per_day}/day; " + "; ".join(f"{k}: {', '.join(v)}" for k, v in tiers.items()))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
