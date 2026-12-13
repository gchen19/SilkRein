#!/usr/bin/env python3
"""Why does four_sided score ~3.3 (near gold) yet render as a knot?

Hypothesis: area_weighted_legibility_cost = Sum(overlap_area x weight) only — it
has NO crowding/density term (whitespace is gated weight 0). So a layout whose
parts are jammed into a tiny region but whose bboxes don't quite overlap scores
~0. Quantify: (1) the scored contributors default vs pgr vs gold; (2) the spatial
extent / packing density / nearest-neighbour gaps that the metric is blind to.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from math import hypot
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_pool  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch  # noqa: E402
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (  # noqa: E402
    area_weighted_legibility_cost,
)
from kicad_mcp.scratch_dir import scratch_dir  # noqa: E402

FX = REPO / "tests" / "datasets" / "hand_authored_references" / "four_sided_chip"

# obstacle kinds that are the sheet frame / subsystem container, not components
FRAME_KINDS = {"sheet_rectangle", "subsystem_region", "region", "textbox", "title"}


def emit(variant):
    if variant == "gold":
        return FX / "hand_wired.kicad_sch"
    spec = json.loads((FX / "spec.json").read_text())
    res = run_on_spec(spec, power_glyph_refine=(variant == "pgr"))
    out = scratch_dir(prefix="diag_four_sided_metric_") / f"{variant}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return out


def obstacles(pool):
    obs = []
    for ob in pool.iter_obstacles():
        obs.append((ob.kind.value, tuple(round(v, 3) for v in ob.bbox), ob.name))
    return obs


def comp_obs(obs):
    return [o for o in obs if o[0] not in FRAME_KINDS]


def area(bb):
    return max(0.0, bb[2] - bb[0]) * max(0.0, bb[3] - bb[1])


def sep(a, b):
    gx = max(0.0, a[0] - b[2], b[0] - a[2])
    gy = max(0.0, a[1] - b[3], b[1] - a[3])
    return hypot(gx, gy)


def overlaps(a, b):
    return (a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3])


def analyze(name, sch):
    pool = build_pool_from_sch(sch)
    sc = score_pool(pool, detect_net_merge=True)
    cost = area_weighted_legibility_cost(sc, pool)
    obs = obstacles(pool)
    comps = comp_obs(obs)
    boxes = [o[1] for o in comps]

    kinds = defaultdict(int)
    for o in obs:
        kinds[o[0]] += 1
    contrib = defaultdict(float)
    for c in cost.contributors:
        contrib[c["kind"]] += c["cost"]

    # spatial extent over component obstacles (the region the circuit fills)
    xs0 = min(b[0] for b in boxes); ys0 = min(b[1] for b in boxes)
    xs1 = max(b[2] for b in boxes); ys1 = max(b[3] for b in boxes)
    extent_w, extent_h = xs1 - xs0, ys1 - ys0
    extent_area = extent_w * extent_h
    ink = sum(area(b) for b in boxes)
    fill = ink / extent_area if extent_area else 0.0

    # crowding the metric can't see: near-touching, non-overlapping pairs
    near = 0
    nn = []  # nearest-neighbour gap per box
    for i, a in enumerate(boxes):
        best = 1e9
        for j, b in enumerate(boxes):
            if i == j:
                continue
            if overlaps(a, b):
                best = 0.0
                continue
            s = sep(a, b)
            best = min(best, s)
            if 0.0 < s < 1.0:
                near += 1
        if best < 1e8:
            nn.append(best)
    near //= 2
    nn.sort()
    med_nn = nn[len(nn) // 2] if nn else 0.0

    print(f"\n===== {name} =====")
    print(f"  metric total = {cost.total:.2f}   lex = {sc.lex_tuple()}")
    print("  scored contributors by kind: "
          + (", ".join(f"{k}={v:.1f}" for k, v in sorted(contrib.items(), key=lambda kv: -kv[1]))
             or "(none)"))
    print(f"  component obstacles: {len(comps)}  "
          f"(kinds: {dict(sorted(kinds.items()))})")
    print(f"  circuit extent: {extent_w:.1f} x {extent_h:.1f} mm = {extent_area:.0f} mm^2")
    print(f"  ink area (sum of component bboxes): {ink:.0f} mm^2   fill ratio = {fill:.2f}")
    print(f"  median nearest-neighbour gap: {med_nn:.2f} mm")
    print(f"  near-touching non-overlapping pairs (gap<1mm): {near}")
    return extent_area, fill, med_nn, near, cost.total


def main():
    rows = {}
    for name in ("default", "pgr", "gold"):
        rows[name] = analyze(name, emit(name))
    print("\n" + "=" * 78)
    print(f"{'':<10}{'metric':>9}{'extent_mm2':>12}{'fill':>7}{'med_nn_gap':>12}{'near<1mm':>10}")
    for name in ("default", "pgr", "gold"):
        ea, fill, nn, near, tot = rows[name]
        print(f"{name:<10}{tot:>9.1f}{ea:>12.0f}{fill:>7.2f}{nn:>12.2f}{near:>10}")
    print("\nIf pgr's metric ~ gold's metric but pgr's extent is far SMALLER, fill far")
    print("HIGHER, nn-gap far SMALLER, near<1mm far HIGHER => the knot is CROWDING")
    print("(density / tiny gaps), which the overlap-only metric does not measure.")


if __name__ == "__main__":
    main()
