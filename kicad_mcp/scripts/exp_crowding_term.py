#!/usr/bin/env python3
"""Prototype a CROWDING term the overlap-only metric is missing.

Diagnosis (diag_four_sided_metric): area_weighted_legibility_cost = Sum(overlap_area
x weight) sees only bbox OVERLAP. four_sided pgr fans 20 VCC labels into a non-
overlapping pinwheel -> metric 3.3 (~gold) but still a knot: 10 power glyphs packed
in the ring around the chip. gold uses 3.

Two candidate crowding signals (NOT wired into production — measured here):
  A. per-body annotation LOAD: for each component body, count floating annotation
     glyphs (power_symbol / label / free_text) whose CENTER falls within `margin` of
     the body; penalize load beyond `baseline`. Directly captures "too many glyphs
     crammed at one part".
  B. pairwise PROXIMITY among annotation glyphs: ramp penalty for 0<=gap<D (a soft
     overlap that rotation can't escape — fanned-but-close still scores).

Pass: four_sided default ~ pgr (rotation doesn't save it) >> gold; mcu/opamp ~0.

RESULT (measured): REFUTED. crowdA is HIGHER for gold than ours on 4/8 fixtures
(gold is dense AND readable), and four_sided(knot) == mcu(fine) at worst-load 10.
Raw glyph density does not correlate with legibility. See exp_crowding_term_v2.
"""
from __future__ import annotations

import json
import sys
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

FXD = REPO / "tests" / "datasets" / "hand_authored_references"
FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]
ANNOT = {"power_symbol", "label", "free_text"}


def pool_for(fx, variant):
    if variant == "gold":
        return build_pool_from_sch(FXD / fx / "hand_wired.kicad_sch")
    spec = json.loads((FXD / fx / "spec.json").read_text())
    res = run_on_spec(spec, power_glyph_refine=(variant == "pgr"))
    out = scratch_dir(prefix="exp_crowding_term_") / f"{variant}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return build_pool_from_sch(out)


def _c(bb):
    return ((bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0)


def _sep(a, b):
    gx = max(0.0, a[0] - b[2], b[0] - a[2])
    gy = max(0.0, a[1] - b[3], b[1] - a[3])
    return hypot(gx, gy)


def area_metric(pool):
    sc = score_pool(pool, detect_net_merge=True)
    return area_weighted_legibility_cost(sc, pool).total


def crowd_load(pool, margin=7.62, baseline=3, weight=6.0):
    """A: per-body annotation load beyond baseline."""
    obs = [(o.kind.value, o.bbox) for o in pool.iter_obstacles()]
    bodies = [b for k, b in obs if k == "body"]
    annot = [_c(b) for k, b in obs if k in ANNOT]
    pen, worst = 0.0, 0
    for bb in bodies:
        ex = (bb[0] - margin, bb[1] - margin, bb[2] + margin, bb[3] + margin)
        load = sum(1 for (cx, cy) in annot if ex[0] <= cx <= ex[2] and ex[1] <= cy <= ex[3])
        worst = max(worst, load)
        pen += weight * max(0, load - baseline)
    return pen, worst


def crowd_prox(pool, D=6.35, weight=1.5):
    """B: pairwise proximity among annotation glyphs (ramp for 0<=gap<D)."""
    boxes = [o.bbox for o in pool.iter_obstacles() if o.kind.value in ANNOT]
    pen = 0.0
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            g = _sep(boxes[i], boxes[j])
            if g < D:
                pen += weight * (D - g) / D
    return pen


def main():
    print(f"{'fixture':<20}{'variant':<9}{'area':>8}{'crowdA':>9}{'wbody':>6}{'crowdB':>9}")
    print("-" * 62)
    flags = []
    for fx in FIXTURES:
        row = {}
        for v in ("default", "pgr", "gold"):
            pool = pool_for(fx, v)
            a = area_metric(pool)
            cA, worst = crowd_load(pool)
            cB = crowd_prox(pool)
            row[v] = (a, cA, worst, cB)
            print(f"{fx:<20}{v:<9}{a:>8.1f}{cA:>9.1f}{worst:>6}{cB:>9.1f}")
        # discrimination checks
        if fx == "four_sided_chip":
            flags.append(("four_sided pgr crowdA >> gold crowdA",
                          row["pgr"][1] > row["gold"][1] + 10))
            flags.append(("four_sided pgr crowdA ~ default (rotation didn't save)",
                          row["pgr"][1] >= row["default"][1] * 0.6))
        if fx in ("mcu_quad_decoupling", "opamp_inverter"):
            flags.append((f"{fx} default crowdA small (<15)", row["default"][1] < 15))
        print("-" * 62)
    print("\nDISCRIMINATION CHECKS:")
    for desc, ok in flags:
        print(f"  [{'PASS' if ok else 'FAIL'}] {desc}")


if __name__ == "__main__":
    main()
