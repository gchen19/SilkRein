"""The two information sets under test (#1054, trial): where it will be hard, what belongs together.

``hard_set`` says for each signal net what made nets stay open in ``causes/``, as one rank.
``pairs_set`` says which nets are pairs, and which pad of one belongs to which pad of the other.
Both are measured on the bare board. They are here and not in the tool: the trial decides.
"""
from __future__ import annotations

import json
import math

import numpy as np
from silkrein.layout.authoring.pcb.router_brief import access, cuts, sets
from silkrein.layout.authoring.pcb.router_brief.view import View

#: what the rank is made of; each told nets left open from the others in ``causes/`` (0.68 - 0.73)
RANKED = ("crossings", "tree_mm", "fullest_cell_mm")


def _order(values: list[float]) -> np.ndarray:
    """0 for the lowest, 1 for the highest; equal values share their place."""
    x = np.array(values, float)
    return ((x[:, None] > x).sum(1) + ((x[:, None] == x).sum(1) - 1) / 2) / max(1, len(x) - 1)


def _fullest(tree, xs, ys, fill) -> float:
    out = 0.0
    for p, q, _ in tree:
        for t in np.linspace(0, 1, 40):
            i = np.searchsorted(xs, p[0] + t * (q[0] - p[0]), "right") - 1
            j = np.searchsorted(ys, p[1] + t * (q[1] - p[1]), "right") - 1
            out = max(out, fill[min(max(j, 0), len(ys) - 2)][min(max(i, 0), len(xs) - 2)])
    return float(out)


def hard_nets(v: View) -> list[dict]:
    """The signal nets, hardest first."""
    xs, ys = cuts.cell_axes(v)
    asked, crossed = cuts.demand_map(v, xs, ys), sets.tree_crossings(v)[1]
    number = {n: k for k, n in enumerate(v.nets)}
    tight: dict[str, int] = {}
    for part, pitch, _ in access.dense_parts(v):
        for pad, way in access.pad_exits(v, part, pitch):
            tight[pad.net] = tight.get(pad.net, 0) + (way != "surface")
    rows = [{"net": number[n], "crossings": crossed[n],
             "tree_mm": round(sum(e[2] for e in tree), 1),
             "fullest_cell_mm": round(_fullest(tree, xs, ys, asked), 1),
             "pads_with_no_plain_exit": tight.get(n, 0)}
            for n, tree in v.trees.items() if tree]
    place = np.mean([_order([r[k] for r in rows]) for k in RANKED], 0) if rows else []
    for r, x in zip(rows, place, strict=True):
        r["rank"] = round(float(x), 3)
    return sorted(rows, key=lambda r: (-r["rank"], r["net"]))


def hard_set(v: View) -> dict:
    rows = hard_nets(v)
    keys = ["net", "rank", *RANKED, "pads_with_no_plain_exit"]
    most = cuts.congestion_set(v)
    return {"decides": "which nets to route first, protect or plan as a group; where to spend time",
            "what": "rank: 1 is the hardest signal net of the board, 0 the easiest. It is the mean "
                    "place of crossings (with the straight trees of other nets), tree_mm and "
                    "fullest_cell_mm (track that all nets ask for in the fullest cell on its "
                    "way; map has the same as a share of the free area). On 18 other boards "
                    "nets with a high rank were the ones that routers left open",
            "columns": keys, "nets_hardest_first": [[r[k] for k in keys] for r in rows],
            "map": most["map"], "fullest_cuts": most["fullest_cuts"],
            "part_pairs": sets.order_set(v)["part_pairs"]}


def _together(v: View, a: str, b: str, row: dict[int, int]) -> tuple[list, list[int]]:
    """``([[pad of a, pad of b, mm]], pads with no partner)``: the nearest free pads of one part."""
    near = sorted((math.dist(p.at, q.at), row[id(p)], row[id(q)])
                  for p in v.nets[a] for q in v.nets[b] if p.ref and p.ref == q.ref)
    used, out = set(), []
    for d, i, j in near:
        if not used & {i, j}:
            used |= {i, j}
            out.append([i, j, round(d, 2)])
    return out, sorted({row[id(p)] for n in (a, b) for p in v.nets[n]} - used)


def pairs_set(v: View) -> dict:
    number = {n: k for k, n in enumerate(v.nets)}
    row = {id(p): k for k, p in enumerate(v.pads)}      # as problem() numbers them
    out = []
    for a, b in v.pairs:
        ends, alone = _together(v, a, b, row)
        c = v.of(a)
        out.append({"nets": [number[a], number[b]], "ends": ends, "pads_without_partner": alone,
                    "width": c["track_width"], "least_gap": c["clearance"],
                    "tree_mm": [round(sum(e[2] for e in v.trees.get(n, ())), 1) for n in (a, b)]})
    out.sort(key=lambda r: (len(r["ends"]) < 2, -max(r["tree_mm"])))
    return {"decides": "which nets to route as one object, and from which pads to which",
            "what": "nets: the two nets, by number. ends: [pad of the first, pad of the second, mm "
                    "between them], pads by their place in problem.json: where the pair starts, "
                    "ends or passes a part. With two ends or more it is a run from part to part. "
                    "Pairs go by the names of the nets; the longest are first",
            "pairs": out,
            "crystal_or_control_nets": [number[n] for n in sets.nets_set(v, 0)
                                        ["crystal_or_control"]]}


def text(what: dict) -> str:
    """JSON with one line for each row of a list, so that a reader can see its form."""
    def put(x, deep: int) -> str:
        flat = json.dumps(x)
        if len(flat) < 160 or not x or deep > 4:
            return flat
        pad = " " * deep
        if isinstance(x, dict):
            return "{\n" + ",\n".join(f"{pad} {json.dumps(k)}: {put(y, deep + 1)}"
                                      for k, y in x.items()) + f"\n{pad}}}"
        if isinstance(x, list):
            return "[\n" + ",\n".join(f"{pad} {json.dumps(y)}" for y in x) + f"\n{pad}]"
        return flat
    return put(what, 0) + "\n"
