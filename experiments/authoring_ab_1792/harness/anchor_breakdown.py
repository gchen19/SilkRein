"""Read the human anchor ballot (SR-2108 recommendation 1, SR-2139) against the judges, pair by pair.

    python harness/anchor_breakdown.py judging/r4_api/anchor_human \
        judging/r4_api/run_a+judging/r4_api/d1_m judging/r4_api/d3_haiku+judging/r4_api/d3_haiku2

The first run dir holds `kit.json` (the anchor set's categories and modalities) and
`batch*/j_human.json`; the second is the three-judge panel (both orders); the third, optional, is
Haiku both orders. Prints one row per pair and, per judge, how often it agrees with the human,
moves to or from a TIE, or says the opposite side.
"""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_designs import judge_vote, load_design, panel_vote

NAMES = {"j1": "opus", "j2": "sonnet", "j3": "fable"}


def classify(vote, human):
    if vote == human:
        return "agree"
    if {vote, human} == {"LEFT", "RIGHT"}:
        return "flip"
    return "tie-move"


def breakdown(anchor_dir, panel_spec, haiku_spec=None):
    """Return (rows, tallies); rows = (category, modality, pair, human, {design: vote}, reason)."""
    anchor = Path(anchor_dir)
    kit = json.loads((anchor / "kit.json").read_text())
    human, reasons = {}, {}
    for f in sorted(anchor.glob("batch*/j_human.json")):
        human.update(json.loads(f.read_text()))
        rf = f.with_name("j_human.reasons.json")
        if rf.exists():
            reasons.update(json.loads(rf.read_text()))
    panel, _, _ = load_design(panel_spec)
    haiku = load_design(haiku_spec)[0] if haiku_spec else None
    cat_of = {p: c for c, ps in kit["why"].items() for p in ps}
    rows, tallies = [], collections.defaultdict(collections.Counter)
    for pid in kit["order"]:
        if pid not in human:
            continue
        cat, mod, h = cat_of[pid], kit["modality"][pid], human[pid]
        per = {NAMES.get(j, j): judge_vote(panel, j, pid) for j in panel}
        per["panel"] = panel_vote(panel, pid)
        if haiku is not None:
            per["haiku"] = panel_vote(haiku, pid)
        if cat != "identical_controls":
            for d, v in per.items():
                tallies[(d, mod)][classify(v, h)] += 1
                tallies[(d, "all")][classify(v, h)] += 1
        rows.append((cat, mod, pid, h, per, reasons.get(pid, "")))
    return rows, tallies


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    rows, tallies = breakdown(argv[0], argv[1], argv[2] if len(argv) > 2 else None)
    designs = list(rows[0][4]) if rows else []
    print(
        "| category | mod | pair | human | "
        + " | ".join(designs)
        + " | human's reason |"
    )
    print("|---|---|---|---|" + "---|" * len(designs) + "---|")
    for cat, mod, pid, h, per, why in sorted(rows, key=lambda r: (r[0], r[1], r[2])):
        votes = " | ".join(per[d] for d in designs)
        print(f"| {cat} | {mod} | {pid} | **{h}** | {votes} | {why} |")
    print()
    print("| design | modality | agree | tie-move | flip | n |")
    print("|---|---|---|---|---|---|")
    for d in designs:
        for mod in ("schematic", "pcb", "all"):
            c = tallies[(d, mod)]
            print(
                f"| {d} | {mod} | {c['agree']} | {c['tie-move']} | {c['flip']} | {sum(c.values())} |"
            )


if __name__ == "__main__":
    main(sys.argv[1:])
