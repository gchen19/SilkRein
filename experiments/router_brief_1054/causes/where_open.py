"""Are the nets that routers leave open the ones the brief calls hard? (#1054, causes)

    where_open.py <work> [--form every] [--jobs 6]

One row for each board: signal nets that at least one router left open against those no router left
open, among the routers that ran to the end. A figure is the chance that an open net has the higher
value of the two (0.5: the figure says nothing). Looked at after the runs, so a lead, not a proof.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import mean

import numpy as np
from silkrein.layout.authoring.pcb.router_brief import access, cuts, sets
from silkrein.layout.authoring.pcb.router_brief.view import read_view

FIGURES = ("tree length", "pads", "crossings", "crossings per mm", "fullest cell on the way",
           "a pad with a hard exit")
NET = re.compile(r"\[([^\]]*)\]")


def ended(row: dict) -> bool:
    return row["exit"] == 0 and row["open"] < 0.6 * row["connections"]


def higher(a: list[float], b: list[float]) -> float:
    x, y = np.array(a)[:, None], np.array(b)[None, :]
    return float((x > y).mean() + (x == y).mean() / 2)


def figures(v) -> dict[str, tuple]:
    xs, ys = cuts.cell_axes(v)
    full, crossed = cuts.demand_map(v, xs, ys), sets.tree_crossings(v)[1]
    if full.shape != (len(ys) - 1, len(xs) - 1):
        full = full.T
    hard = {pad.net for part, pitch, _ in access.dense_parts(v)
            for pad, way in access.pad_exits(v, part, pitch) if way != "surface"}

    def fullest(tree) -> float:
        out = 0.0
        for p, q, _ in tree:
            for t in np.linspace(0, 1, 40):
                i = np.searchsorted(xs, p[0] + t * (q[0] - p[0]), "right") - 1
                j = np.searchsorted(ys, p[1] + t * (q[1] - p[1]), "right") - 1
                out = max(out, full[min(max(j, 0), full.shape[0] - 1),
                                    min(max(i, 0), full.shape[1] - 1)])
        return float(out)
    out = {}
    for net, tree in v.trees.items():
        long = sum(e[2] for e in tree)
        if net in v.signals and long > 0:
            out[net] = (long, len(v.signals[net]), crossed[net], crossed[net] / long,
                        fullest(tree), float(net in hard))
    return out


def one(job: tuple[Path, str, str, list[str]]) -> dict | None:
    work, form, board, routers = job
    left = Counter()
    for w in routers:
        rep = json.loads((work / "routers" / w / "last" / f"{board}.{form}.details.json")
                         .read_text())
        left.update({m[1] for v in rep["open"] for i in v["items"]
                     if (m := NET.search(i["description"]))})
    figs = figures(read_view(work / "boards" / board / "board.kicad_pcb"))
    bad, good = [n for n in figs if left[n]], [n for n in figs if not left[n]]
    row = {"board": board, "routers": len(routers), "open": len(bad), "never": len(good),
           "by_most": sum(left[n] * 2 > len(routers) for n in bad),
           "poured": sum(n not in figs for n in left)}
    if min(len(bad), len(good)) >= 3:
        row["auc"] = [higher([figs[n][k] for n in bad], [figs[n][k] for n in good])
                      for k in range(len(FIGURES))]
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("work", type=Path)
    ap.add_argument("--form", default="every")
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args()
    rows = [json.loads(x) for x in (a.work / f"rows_{a.form}.jsonl").read_text().splitlines()]
    by: dict[str, list[str]] = {}
    for r in filter(ended, rows):
        by.setdefault(r["board"], []).append(r["router"])
    with ProcessPoolExecutor(a.jobs) as pool:
        out = list(pool.map(one, [(a.work, a.form, b, w) for b, w in sorted(by.items())]))
    for r in out:
        print(json.dumps(r | {"auc": [round(x, 2) for x in r.get("auc", [])]}))
    kept = np.array([r["auc"] for r in out if "auc" in r])
    rng = np.random.default_rng(1)
    print(f"\n{len(kept)} boards with at least 3 nets on either side; mean, 95 % range over boards")
    for k, name in enumerate(FIGURES):
        again = [mean(rng.choice(kept[:, k], len(kept))) for _ in range(2000)]
        lo, hi = np.percentile(again, [2.5, 97.5])
        print(f"{name:26} {kept[:, k].mean():.2f}  {lo:.2f} to {hi:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
