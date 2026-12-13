"""Assignment-search grounding probe (placement-is-the-bottleneck, prior_art_and_codebase_eval §7b/§1).

For each oracle-best cluster build, enumerate every inter-net wire crossing and classify it by the
LENGTH of the two crossing segments (short legs can't be routed/labelled around → the crossing is an
ASSIGNMENT problem: the two blocks were fanned to pins/sides whose legs cross). Also report, per
crossing, the two NETS + the IC EDGE the crossing sits off, so the assignment search knows WHAT to
vary (which block → which half / lane / side). Run from kicad_mcp/:

    .venv/bin/python ../experiments/greenfield_sch/_probe_assignment.py
"""
from __future__ import annotations
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import _eval_corpus as EC
from kicad_mcp.authoring.sch.geometry import body_world_bbox, pin_world_position, pin_outward_unit
from kicad_mcp.authoring.sch_gd._util import _lib_id

LONG_MM = 20.0          # the doc's "long" threshold (≈ the label-span threshold)

# the oracle-best strategy per cluster (mirrors _eval_corpus oracle pick)
BEST = {"U2": {"divider_lane": "deepest"},
        "U3": {"divider_lane": "deepest", "route_legs": True},
        "U4": {"divider_lane": "deepest"},
        "U5": {"divider_lane": "deepest", "lane_order": "pin"}}


def _seg_len(w):
    return abs(w.a[0] - w.b[0]) + abs(w.a[1] - w.b[1])


def _seg_cross(a, b, c, d):
    def ccw(p, q, r):
        return (r[1] - p[1]) * (q[0] - p[0]) - (q[1] - p[1]) * (r[0] - p[0])
    d1, d2, d3, d4 = ccw(c, d, a), ccw(c, d, b), ccw(a, b, c), ccw(a, b, d)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


def _ic_edge_of(pt, ic, cat):
    """Which IC edge (outward unit) is the point nearest to — labels the crossing's region."""
    bb = body_world_bbox(ic, _lib_id(ic), cat)
    cx, cy = (bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0
    dx, dy = pt[0] - cx, pt[1] - cy
    return ("L/R", "-" if dx < 0 else "+") if abs(dx) >= abs(dy) else ("T/B", "-" if dy < 0 else "+")


def probe(cluster, ic_ref):
    spec = EC._load(cluster)
    geom, parts, cat, plan, items, deferred = EC._build_geom(spec, ic_ref, BEST[ic_ref])
    ic = parts[ic_ref]
    W = list(geom.wires)
    rows = []
    for i in range(len(W)):
        for j in range(i + 1, len(W)):
            a, b = W[i], W[j]
            if a.net == b.net:
                continue
            if _seg_cross(a.a, a.b, b.a, b.b):
                la, lb = _seg_len(a), _seg_len(b)
                mid = ((a.a[0] + a.b[0] + b.a[0] + b.b[0]) / 4.0, (a.a[1] + a.b[1] + b.a[1] + b.b[1]) / 4.0)
                kind = "both-short" if max(la, lb) < LONG_MM else ("both-long" if min(la, lb) >= LONG_MM else "one-long")
                rows.append((kind, round(la, 1), round(lb, 1), str(a.net)[:18], str(b.net)[:18],
                             _ic_edge_of(mid, ic, cat)))
    return rows


def main():
    tot = Counter()
    for cluster, ic in EC.FIX:
        rows = probe(cluster, ic)
        tot.update(r[0] for r in rows)
        print(f"\n=== {ic}: {len(rows)} inter-net crossings ===")
        by_edge = defaultdict(int)
        for kind, la, lb, na, nb, edge in sorted(rows):
            by_edge[(edge, kind)] += 1
            print(f"   {kind:10s} len=({la:5.1f},{lb:5.1f})  {na:18s} X {nb:18s}  @edge {edge}")
        if rows:
            print("   --- by edge×kind:", dict(by_edge))
    print(f"\n==== TOTALS by kind: {dict(tot)} ====")
    n = sum(tot.values())
    if n:
        bs = tot.get("both-short", 0)
        print(f"   both-short (ASSIGNMENT-fixable): {bs}/{n} = {100*bs//n}%   "
              f"≥1-long (route/label): {n-bs}/{n} = {100*(n-bs)//n}%")


if __name__ == "__main__":
    main()
