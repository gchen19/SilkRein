#!/usr/bin/env python3
"""Crowding term v2 — normalize glyph load by body PERIMETER.

v1 finding (exp_crowding_term): raw glyph-load near a body does NOT separate
readable from knot — gold has higher load than ours on 4/8 fixtures, and
four_sided(knot) == mcu(fine) at worst-load 10. The structural difference is that
four_sided crams 10 glyphs around a tiny 10x10 4-sided QFN while mcu spreads 10
along a tall symbol. So normalize by available body edge (perimeter).

Hard bar for ANY candidate term: gold must score <= ours-default on (most) fixtures
(gold is the readable target), AND four_sided ours >> gold, AND four_sided ours >>
mcu ours (same raw load, opposite legibility).

RESULT (measured): ALSO REFUTED. mcu (the most readable) has the HIGHEST density
(7.16); gold > ours on 3/8 (sum_excess) / matches on dens; four_sided(knot) 6.26 is
NOT >> mcu(fine) 7.16. Density — raw or perimeter-normalized — does not correlate
with legibility. The knot is STRUCTURAL (4-sided radial convergence vs linear flow),
not a scalar crowding deficit. Conclusion: legibility needs placement/flow work,
not a scalar metric term.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch  # noqa: E402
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
    out = scratch_dir(prefix="exp_crowding_term_v2_") / f"{variant}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return build_pool_from_sch(out)


def _c(bb):
    return ((bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0)


def metrics(pool, margin=7.62):
    obs = [(o.kind.value, o.bbox) for o in pool.iter_obstacles()]
    bodies = [b for k, b in obs if k == "body"]
    annot = [_c(b) for k, b in obs if k in ANNOT]
    # per-body: load (count near) and perimeter; density = load / (perimeter/10mm)
    worst_dens = 0.0
    sum_excess = 0.0          # Sigma max(0, load - 0.6*perimeter_cm) over bodies
    for bb in bodies:
        w, h = bb[2] - bb[0], bb[3] - bb[1]
        perim = 2 * (w + h)
        ex = (bb[0] - margin, bb[1] - margin, bb[2] + margin, bb[3] + margin)
        load = sum(1 for (cx, cy) in annot if ex[0] <= cx <= ex[2] and ex[1] <= cy <= ex[3])
        dens = load / (perim / 10.0) if perim > 1e-6 else 0.0   # glyphs per cm of edge
        worst_dens = max(worst_dens, dens)
        # a body can carry ~1 glyph per cm of perimeter readably; penalize beyond
        sum_excess += max(0.0, load - 1.0 * (perim / 10.0))
    return worst_dens, sum_excess


def main():
    print(f"{'fixture':<20}{'variant':<9}{'worst_dens':>11}{'sum_excess':>11}")
    print("-" * 51)
    data = {}
    for fx in FIXTURES:
        data[fx] = {}
        for v in ("default", "pgr", "gold"):
            wd, se = metrics(pool_for(fx, v))
            data[fx][v] = (wd, se)
            print(f"{fx:<20}{v:<9}{wd:>11.2f}{se:>11.1f}")
        print("-" * 51)

    print("\nBAR 1 — gold <= ours-default per fixture (worst_dens / sum_excess):")
    g_wd = g_se = 0
    for fx in FIXTURES:
        okwd = data[fx]["gold"][0] <= data[fx]["default"][0] + 1e-6
        okse = data[fx]["gold"][1] <= data[fx]["default"][1] + 1e-6
        g_wd += okwd; g_se += okse
        print(f"  {fx:<20} dens {'OK' if okwd else 'FAIL'}  excess {'OK' if okse else 'FAIL'}")
    print(f"  -> gold<=ours on worst_dens {g_wd}/8 ; on sum_excess {g_se}/8")

    print("\nBAR 2 — four_sided knot separated from mcu (fine), worst_dens:")
    f4 = data["four_sided_chip"]; mc = data["mcu_quad_decoupling"]
    print(f"  four_sided default {f4['default'][0]:.2f} / pgr {f4['pgr'][0]:.2f}  vs  "
          f"mcu default {mc['default'][0]:.2f}  vs  four_sided gold {f4['gold'][0]:.2f}")
    print(f"  [{'PASS' if f4['pgr'][0] > mc['default'][0]*1.3 and f4['pgr'][0] > f4['gold'][0]*1.3 else 'FAIL'}] "
          f"four_sided(knot) dens >> mcu(fine) AND >> four_sided gold")


if __name__ == "__main__":
    main()
