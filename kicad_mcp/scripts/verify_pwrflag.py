#!/usr/bin/env python3
"""Verify the PWR_FLAG de-stack: ERC errors (must stay 0) + honest area cost
(must drop, ideally by ~36.8/fixture) vs the pre-change baseline and gold."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kicad_mcp.authoring.pcb_writer import parse_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_pool  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch  # noqa: E402
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (  # noqa: E402
    area_weighted_legibility_cost,
)
from kicad_mcp.cli import KiCadCli  # noqa: E402
from kicad_mcp.scratch_dir import scratch_dir  # noqa: E402

FX = REPO / "tests" / "datasets" / "hand_authored_references"
FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]
# pre-change ours area-cost totals (from exp_area_cost.py, BEFORE this edit)
BEFORE = {
    "bq25622_charger": 81.2, "crystal_load_caps": 47.2, "crystal_rotated": 78.0,
    "dual_ldo_power_tree": 62.1, "four_sided_chip": 92.6, "mcu_quad_decoupling": 37.2,
    "opamp_inverter": 19.6, "signal_bus_crossing": 89.2,
}

cli = KiCadCli()


def area_of(pool):
    return area_weighted_legibility_cost(score_pool(pool, detect_net_merge=True), pool)


def erc_errors(sch):
    d = cli.erc(sch).to_dict()
    return [v for sh in d.get("report", {}).get("sheets", [])
            for v in sh.get("violations", []) if v.get("severity") == "error"]


def lex_of(pool):
    return score_pool(pool, detect_net_merge=True).lex_tuple()


print(f"{'fixture':<22} {'ERC err':>7} {'lex (L,H,S,C)':<16} {'area before':>11} "
      f"{'area after':>10} {'delta':>8} {'gold':>6}")
print("-" * 95)
tot_before = tot_after = tot_gold = 0.0
any_erc = False
for name in FIXTURES:
    spec = json.loads((FX / name / "spec.json").read_text())
    res = run_on_spec(spec)
    td = scratch_dir(prefix="verify_pwrflag_")
    out = td / f"{name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    errs = erc_errors(out)
    pool = build_pool_from_sch(out)
    after = area_of(pool).total
    lex = lex_of(pool)
    gold = area_of(build_pool_from_sch(FX / name / "hand_wired.kicad_sch")).total
    before = BEFORE[name]
    tot_before += before; tot_after += after; tot_gold += gold
    if errs:
        any_erc = True
    etypes = ",".join(sorted({v.get("type", "?") for v in errs})) if errs else ""
    print(f"{name:<22} {len(errs):>7} {str(lex):<16} {before:>11.1f} {after:>10.1f} "
          f"{after - before:>+8.1f} {gold:>6.1f}  {etypes}")
print("-" * 95)
print(f"{'TOTAL':<22} {'':>7} {'':<16} {tot_before:>11.1f} {tot_after:>10.1f} "
      f"{tot_after - tot_before:>+8.1f} {tot_gold:>6.1f}")
print(f"\nArea gap to gold: before={tot_before - tot_gold:+.1f}  after={tot_after - tot_gold:+.1f}  "
      f"(closed {tot_before - tot_after:.1f})")
print(f"ERC: {'SOME ERRORS (see above)' if any_erc else 'all 8 clean (0 errors)'}")
