"""Hold history constant and exchange the two roles' interests in the shared library."""
from copy import deepcopy

from persona_memory.policy.api import plan_archive
from .audit_probes import S, capacity_rows, day


def compare_roles():
    out = []
    for variant in ("pure_decay", "capped_floor"):
        for name, strengths in (("original", (.9, .2)), ("swapped", (.2, .9)),
                                ("both-high", (.9, .9)), ("both-low", (.2, .2))):
            for role, strength in zip(("role-bird", "role-neutral"), strengths):
                rule = deepcopy(S["policy"])
                rule.update(variant=variant)
                rule["directions"]["自然观察"] = strength
                actual = plan_archive(capacity_rows(role, replacement=True), rule, day(0))
                fourth = "halfyear" if variant == "capped_floor" and strength == .9 else "bird"
                expected = ["old430", "old400", "old370", fourth]
                out.append({"role": role, "strength": strength, "treatment": name, "variant": variant,
                            "expected": expected, "actual": actual["move_ids"], "pass": expected == actual["move_ids"]})
    return out
