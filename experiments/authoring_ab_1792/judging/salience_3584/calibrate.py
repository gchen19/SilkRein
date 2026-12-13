"""SR-3584 — salience of every human-labelled schematic pair, for calibrating the floor.

usage (repo root): kicad_mcp/.venv/bin/python experiments/authoring_ab_1792/judging/salience_3584/calibrate.py
writes calibration.json beside this script and prints one line per pair, sorted by score.

Sets (images in ~/silkroute-eval-data, never in git):
  a3432  ballot SR-3432: 36 label-nudge pairs, human TIE on all 36          -> must be BELOW the floor
  a3281  ballot SR-3281: 36 crystal-wiring pairs, human picked 36 of 36 ... -> picked ones ABOVE
  drift  SR-2301 drift anchor: 20 small-change pairs, human picked 8         -> picked ones ABOVE
  r4     SR-2139 round-4 anchor: schematic arm pairs (different agents' designs)
Controls (pixel-identical) are measured too and must score 0.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "experiments/authoring_ab_1792/harness"))
import salience

DATA = Path.home() / "silkroute-eval-data"
SIDE = {"A": "LEFT", "B": "RIGHT"}


def ballot(name, anchor_dir, store):
    """SR-3281 / SR-3432 kit: pairs.json sides, sealed key, the human's answers."""
    pairs = {p["id"]: p for p in json.loads((REPO / anchor_dir / "pairs.json").read_text())["pairs"]}
    key = json.loads((REPO / anchor_dir / "sealed/key.json").read_text())
    ans = json.loads((DATA / store / f"{store}_answers.json").read_text())["answers"]
    for q, k in sorted(key.items()):
        p = pairs[k["pair"]]
        vote = ans[q]["vote"]
        human = "TIE" if vote == "TIE" else k[vote]
        ctrl = p["class"] == "control"
        if ctrl:
            img = DATA / store / next(iter(p["sides"].values()))["png"]
            left = right = img
        else:
            left, right = (DATA / store / p["sides"][s]["png"] for s in ("base", "head"))
        yield {"set": name, "id": q, "pair": k["pair"], "control": ctrl, "human": human,
               "judge": p.get("judge"), "reason": ans[q].get("reason", "")}, left, right


def drift():
    kit = json.loads((DATA / "drift_anchor/kit.json").read_text())["pairs"]
    hum = json.loads((DATA / "drift_anchor/j_human.json").read_text())
    why = json.loads((DATA / "drift_anchor/j_human.reasons.json").read_text())
    for d, k in sorted(kit.items()):
        v = hum[d]
        human = "TIE" if v == "TIE" else k["left" if v == "LEFT" else "right"]
        L, R = salience.split_pair(DATA / f"drift_anchor/pairs/{d}.png")
        yield {"set": "drift", "id": d, "pair": f"{k['comp']}_{k['fixture']}", "control": k["ctrl"],
               "human": human, "judge": k["panel"], "reason": why.get(d, "")}, L, R


def r4():
    kit = json.loads((DATA / "r4_anchor/kit.json").read_text())
    hum = json.loads((REPO / "experiments/authoring_ab_1792/judging/r4_api/anchor_human/batch1/j_human.json")
                     .read_text())
    ctrl = set(kit["why"]["identical_controls"])
    for pid, mod in sorted(kit["modality"].items()):
        if mod != "schematic":
            continue
        L, R = salience.split_pair(DATA / f"r4_anchor/pairs/{pid}.png")
        yield {"set": "r4", "id": pid, "pair": pid, "control": pid in ctrl, "human": hum[pid],
               "judge": None, "reason": ""}, L, R


def main():
    rows = []
    gens = [ballot("a3432", "experiments/human_anchor_sch2_3432", "sch_anchor2_3432"),
            ballot("a3281", "experiments/human_anchor_sch_3281", "sch_anchor_3281"), drift(), r4()]
    for g in gens:
        for row, L, R in g:
            m = salience.measure(L, R)
            row.update(m)
            rows.append(row)
            print(f"{row['set']:6} {row['id']:11} {row['pair'][:34]:34} ctl={int(row['control'])} "
                  f"human={row['human']:5} score={m['score']:.4f} changed={m['changed_ink']:6} "
                  f"regions={m['regions']:3} reg={m['registration']}", flush=True)
    (HERE / "calibration.json").write_text(json.dumps(rows, indent=1) + "\n")


if __name__ == "__main__":
    main()
