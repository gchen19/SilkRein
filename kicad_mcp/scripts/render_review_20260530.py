#!/usr/bin/env python3
"""Run the default sch_gd algorithm on all 8 hand-wired fixtures + render for review.

For each fixture: run_on_spec(spec) [DEFAULT pipeline] -> serialize -> render PNG,
plus render the hand-wired gold for side-by-side comparison, and print the honest
score (ours vs gold). Renders land in a date-stamped folder per CLAUDE.md.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.rendering import render_schematic  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_pool  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch  # noqa: E402
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (  # noqa: E402
    area_weighted_legibility_cost,
)

FX = REPO / "tests" / "datasets" / "hand_authored_references"
OUT = REPO.parent / "renders" / "sch_gd_review_2026-05-30"
FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]


def cost(pool):
    sc = score_pool(pool, detect_net_merge=True)
    return sc.lex_tuple(), area_weighted_legibility_cost(sc, pool).total


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"{'fixture':<22} {'ours lex':>14} {'ours area':>9}  {'gold lex':>14} {'gold area':>9}  render")
    print("-" * 100)
    for name in FIXTURES:
        d = OUT / name
        d.mkdir(parents=True, exist_ok=True)
        spec = json.loads((FX / name / "spec.json").read_text())
        res = run_on_spec(spec)
        ours_sch = d / "ours.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, ours_sch, paper="A4",
                          driven_power_nets=res.driven_power_nets)
        ours_pool = build_pool_from_sch(ours_sch)
        olex, oarea = cost(ours_pool)
        r1 = render_schematic(ours_sch, d / "ours.png", dpi=150)

        gold_src = FX / name / "hand_wired.kicad_sch"
        glex = garea = None
        r2 = {"ok": False}
        if gold_src.exists():
            gold_pool = build_pool_from_sch(gold_src)
            glex, garea = cost(gold_pool)
            r2 = render_schematic(gold_src, d / "gold.png", dpi=150)

        rok = ("ours" if r1.get("ok") else "ours:FAIL") + (
            " + gold" if r2.get("ok") else (" gold:FAIL" if gold_src.exists() else ""))
        gl = f"{glex}" if glex else "n/a"
        ga = f"{garea:.1f}" if garea is not None else "n/a"
        print(f"{name:<22} {str(olex):>14} {oarea:>9.1f}  {gl:>14} {ga:>9}  {rok}")
        if not r1.get("ok"):
            print(f"    ours render reason: {r1.get('reason')}")
    print("-" * 100)
    print(f"renders -> {OUT}")


if __name__ == "__main__":
    main()
