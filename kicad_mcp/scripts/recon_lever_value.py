#!/usr/bin/env python3
"""Does the lever selector still find honest wins on top of schematic-gd + de-stack?

Scores each fixture under each lever combo with the in-memory honest pool
(build_pool_from_geometry — the same oracle the refine passes use), gates
lethal/HARD on the HONEST lex (not the blind light pool), reports best vs default.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_pool  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_from_geometry import (  # noqa: E402
    build_pool_from_geometry,
)
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (  # noqa: E402
    area_weighted_legibility_cost,
)

FX = REPO / "tests" / "datasets" / "hand_authored_references"
FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]
CANDS = [
    {},
    {"power_avoid_wires": True},
    {"decap_anchor": True},
    {"align_decaps": True},
    {"joint_power_annotation": True},
    {"decap_anchor": True, "align_decaps": True},
    {"power_avoid_wires": True, "joint_power_annotation": True},
]


def honest(res):
    pool = build_pool_from_geometry(res.geometry, res.parts, res.catalog,
                                    driven_power_nets=res.driven_power_nets)
    sc = score_pool(pool, detect_net_merge=True)
    return sc.lex_tuple(), area_weighted_legibility_cost(sc, pool).total


def label(combo):
    return "default" if not combo else "+".join(sorted(combo))


def main():
    print(f"{'fixture':<22} {'default lex/area':>22}   {'BEST lever':<28} {'best lex/area':>22}  delta")
    print("-" * 118)
    total_def = total_best = 0.0
    for name in FIXTURES:
        spec = json.loads((FX / name / "spec.json").read_text())
        runs = []
        for combo in CANDS:
            try:
                res = run_on_spec(spec, **combo)
                lex, area = honest(res)
                runs.append((combo, lex, area))
            except Exception as e:  # noqa
                print(f"  {name} {label(combo)}: ERR {e}")
        base = next(r for r in runs if not r[0])
        base_lh = base[1][:2]
        safe = [r for r in runs if r[1][:2] <= base_lh] or runs
        best = min(safe, key=lambda r: (r[1][0], r[1][1], r[2]))
        total_def += base[2]
        total_best += best[2]
        d = best[2] - base[2]
        flag = "  <-- WIN" if d < -0.5 else ""
        print(f"{name:<22} {str(base[1]):>13} {base[2]:>8.1f}   {label(best[0]):<28} "
              f"{str(best[1]):>13} {best[2]:>8.1f}  {d:+7.1f}{flag}")
    print("-" * 118)
    print(f"{'TOTAL':<22} {'':>13} {total_def:>8.1f}   {'':<28} {'':>13} {total_best:>8.1f}  "
          f"{total_best - total_def:+7.1f}")


if __name__ == "__main__":
    main()
