"""Compare the runs with one fact changed with the same routers' first runs (#1054).

    compare.py <work> [form ...]      reads <work>/rows24.jsonl and <work>/rows_<form>.jsonl
    compare.py <work> more:every      the runs of one form against those of another
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

from sort import bare, cause, errors, new_errors, report

DRAWN = re.compile(r"Polygon|text|Rectangle|Text")


def fact(v: dict, board: str) -> str:
    """The fact behind an error: the name of the form that changes it, or what it is."""
    kind, what = v["type"], cause(v)
    named = {"solder_mask_bridge": "mask", "annular_width": "ring", "starved_thermal": "fill",
             "skew_out_of_range": "skew"}
    if kind in named:
        return named[kind]
    if board == "c13" and "rule '" in v["description"]:
        return "custom"
    if DRAWN.search(what) or kind == "shorting_items":
        return "drawn"
    return {"track_width": "exact", "hole_clearance": "hole",
            "copper_edge_clearance": "edge"}.get(kind, kind)


def load(path: Path) -> dict[tuple[str, str], dict]:
    return {(r["router"], r["board"]): r for r in map(json.loads, path.read_text().splitlines())}


def counts(work: Path, row: dict) -> Counter:
    if "kinds" not in row:
        return Counter()
    out = Counter(fact(v, row["board"]) for v in new_errors(work, row))
    # KiCad fills the pours again and names other places for faults that the bare board has too:
    # of these two kinds only the surplus counts.
    was = Counter(k[0] for k in bare(work, row["board"]).elements())
    now = Counter(v["type"] for v in errors(report(work, row)))
    for kind, name in (("starved_thermal", "fill"), ("zones_intersect", "zones_intersect")):
        out[name] = min(out[name], max(0, now[kind] - was[kind]))
    return +out


def main() -> int:
    work, forms = Path(sys.argv[1]), sys.argv[2:]
    for form in forms:
        form, _, other = form.partition(":")
        first = load(work / (f"rows_{other}.jsonl" if other else "rows24.jsonl"))
        rows = load(work / f"rows_{form}.jsonl")
        before = {k: counts(work, first[k]) for k in rows}
        after = {k: counts(work, r) for k, r in rows.items()}
        old, new = sum(before.values(), Counter()), sum(after.values(), Counter())
        opens = [sum(r[k]["open"] for k in rows) for r in (first, rows)]
        clean = [sum(r[k]["open"] + r[k]["new_errors"] == 0 for k in rows) for r in (first, rows)]
        fewer = sum(rows[k]["open"] < first[k]["open"] for k in rows)
        more = sum(rows[k]["open"] > first[k]["open"] for k in rows)
        pace = [sum(r[k]["wall_s"] for k in rows) / sum(r[k]["cpu_s"] for k in rows)
                for r in (first, rows)]
        print(f"\n{form} against {other or 'given'}: {len(rows)} runs\n"
              f"  open {opens[0]} -> {opens[1]}, fewer in {fewer} runs, more in {more}\n"
              f"  clean {clean[0]} -> {clean[1]}; new errors {old.total()} -> {new.total()}\n"
              f"  seconds by the clock for a CPU second {pace[0]:.2f} -> {pace[1]:.2f}")
        for f in sorted(old | new, key=lambda f: -old[f]):
            better = sum(after[k][f] < before[k][f] for k in rows)
            worse = sum(after[k][f] > before[k][f] for k in rows)
            print(f"  {f:18} {old[f]:5} -> {new[f]:5}   runs better {better}, worse {worse}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
