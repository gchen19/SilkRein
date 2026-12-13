"""SR-3432 — score schematic ballot 2 against the committed Opus verdicts.

usage (repo root): kicad_mcp/.venv/bin/python experiments/human_anchor_sch2_3432/score_ballot.py [--answers FILE]

Reads the answers file the page downloaded, maps A/B back to base/head through sealed/key.json, and
prints, per pair: the human's answer, the judge's, and agree / tie-move (one says TIE, the other names a
side) / flip (opposite sides). Then the totals the pre-registration names: controls, agreement counts
per round and pooled, the human's head/tie/base count and a two-sided sign test on head vs base.
"""
from __future__ import annotations

import argparse
import json
from math import comb
from pathlib import Path

HERE = Path(__file__).resolve().parent
STORE = Path.home() / "silkroute-eval-data/sch_anchor2_3432"
DEFAULT_ANSWERS = STORE / "kit/answers/sch_anchor2_3432_answers.json"


def sign_test(k: int, n: int) -> float:
    if n == 0:
        return 1.0
    tail = sum(comb(n, i) for i in range(min(k, n - k) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def relation(h: str, j: str) -> str:
    if h == j:
        return "agree"
    return "tie-move" if "TIE" in (h, j) else "flip"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--answers", default=str(DEFAULT_ANSWERS))
    a = ap.parse_args()
    doc = json.loads((HERE / "pairs.json").read_text())
    key = json.loads((HERE / "sealed/key.json").read_text())
    ans = json.loads(Path(a.answers).read_text())
    if ans.get("ballot_id") != doc["ballot_id"]:
        raise SystemExit(f"answers are for ballot {ans.get('ballot_id')!r}, not {doc['ballot_id']!r}")
    by_id = {p["id"]: p for p in doc["pairs"]}
    rows, missing = [], []
    for pid, k in key.items():
        a_ = ans["answers"].get(pid)
        if not a_:
            missing.append(pid)
            continue
        p = by_id[k["pair"]]
        human = "TIE" if a_["vote"] == "TIE" else k[a_["vote"]]
        if p["class"] == "control":
            human = "TIE" if human == "TIE" else "pref"
        rows.append({"pid": pid, "pair": p["id"], "class": p["class"], "round": p["round"], "circuit": p["circuit"],
                     "human": human, "judge": p["judge"], "rel": relation(human, p["judge"]),
                     "reason": a_.get("reason", ""), "s": a_.get("seconds", 0)})
    print(f"{len(rows)} of {len(key)} answered" + (f"; missing {missing}" if missing else ""))
    print("\n| page | pair | human | judge | vs judge | reason |\n|---|---|---|---|---|---|")
    for r in sorted(rows, key=lambda r: (r["class"], r["round"], r["circuit"])):
        print(f"| {r['pid']} | {r['pair']} | **{r['human']}** | {r['judge']} | {r['rel']} | {r['reason']} |")
    ctl = [r for r in rows if r["class"] == "control"]
    print(f"\ncontrols: {sum(r['human'] == 'TIE' for r in ctl)} of {len(ctl)} TIE (a preference on one is a false preference)")
    jud = [r for r in rows if r["class"] == "judged"]
    print("\n| set | n | agree | tie-move | flip | human head / tie / base | judge head / tie / base | sign test (human) |")
    print("|---|---|---|---|---|---|---|---|")
    for name in [*sorted({r["round"] for r in jud}), "pooled"]:
        rs = jud if name == "pooled" else [r for r in jud if r["round"] == name]
        def c(f, v, rs=rs):
            return sum(r[f] == v for r in rs)
        hh, hb = c("human", "head"), c("human", "base")
        print(f"| {name} | {len(rs)} | {c('rel', 'agree')} | {c('rel', 'tie-move')} | {c('rel', 'flip')} | "
              f"{hh} / {c('human', 'TIE')} / {hb} | {c('judge', 'head')} / {c('judge', 'TIE')} / {c('judge', 'base')} | "
              f"p = {sign_test(hh, hh + hb):.3f} |")
    print(f"\ntime: {sum(r['s'] for r in rows) / 60:.0f} min")


if __name__ == "__main__":
    main()
