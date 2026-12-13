"""Read the second human anchor ballot (SR-2301, drift-check schematic pairs) against Opus, pair by pair.

    python harness/anchor_drift.py ~/silkroute-eval-data/drift_anchor/kit.json ~/Downloads/j_human.json

`kit.json` is written when the kit is built: per neutral id (d01..d22) the drift comparison it came
from, the sealed sides, why it was picked, and Opus's two ballots as a code in the standard
orientation (`LL`, `TR`, ...). Opus's vote is the shared letter when both orders agree and TIE when
they don't (the per-PR rule in the judge-schematic skill). Prints one row per pair, then how often
Opus agrees with the human, moves to or from a TIE, or picks the opposite side, per category.
"""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

LETTER = {"L": "LEFT", "R": "RIGHT", "T": "TIE"}


def opus_vote(code):
    a, b = code[0], code[1]
    return LETTER[a] if a == b else "TIE"


def classify(vote, human):
    if vote == human:
        return "agree"
    if {vote, human} == {"LEFT", "RIGHT"}:
        return "flip"
    return "tie-move"


def arm_of(vote, pair):
    return {"LEFT": pair["left"], "RIGHT": pair["right"]}.get(vote, "TIE")


def breakdown(kit, human, reasons=None):
    """Return (rows, tallies); rows = (category, id, fixture, human arm, opus arm, class, reason)."""
    reasons = reasons or {}
    rows, tallies = [], collections.defaultdict(collections.Counter)
    for pid in kit["order"]:
        if pid not in human:
            continue
        p = kit["pairs"][pid]
        cat = p["why"].split(":")[0]
        h, o = human[pid], opus_vote(p["code"])
        cls = classify(o, h)
        if not p["ctrl"]:
            tallies[cat][cls] += 1
            tallies["all"][cls] += 1
        rows.append((cat, pid, p["fixture"], p["comp"], arm_of(h, p), arm_of(o, p), cls, reasons.get(pid, "")))
    return rows, tallies


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    kit = json.loads(Path(argv[0]).read_text())
    hp = Path(argv[1])
    human = json.loads(hp.read_text())
    rp = hp.with_name(hp.stem + ".reasons.json")
    reasons = json.loads(rp.read_text()) if rp.exists() else {}
    rows, tallies = breakdown(kit, human, reasons)
    print("| category | id | fixture | vs | human | opus | | human's reason |")
    print("|---|---|---|---|---|---|---|---|")
    for cat, pid, fx, comp, h, o, cls, why in sorted(rows):
        print(f"| {cat} | {pid} | {fx} | {comp} | **{h}** | {o} | {cls} | {why} |")
    print()
    print("| category | agree | tie-move | flip | n |")
    print("|---|---|---|---|---|")
    for cat in sorted(tallies):
        t = tallies[cat]
        print(f"| {cat} | {t['agree']} | {t['tie-move']} | {t['flip']} | {sum(t.values())} |")
    ctrl = [r for r in rows if r[0] == "control"]
    false = sum(1 for r in ctrl if r[4] != "TIE")
    print(f"\nhuman false preferences on identical controls: {false}/{len(ctrl)}")


if __name__ == "__main__":
    main(sys.argv[1:])
