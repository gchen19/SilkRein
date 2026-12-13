#!/usr/bin/env python3
"""Reconciliation baseline on origin/schematic-gd (65598af).

Q1 (floating-pin): does the pre-existing ERC bug still fire on their HEAD?
Q2 (de-stack vs power_glyph_refine): does power_glyph_refine remove the
    same_net_power_symbol_overlap term the de-stack targets, or does that term
    survive their refine (=> de-stack is COMPLEMENTARY)?
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kicad_mcp.authoring.pcb_writer import parse_spec  # noqa: E402,F401
from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_pool  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch  # noqa: E402
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (  # noqa: E402
    area_weighted_legibility_cost,
)
from kicad_mcp.scratch_dir import scratch_dir  # noqa: E402

FX = REPO / "tests" / "datasets" / "hand_authored_references"
FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]
PWR = "same_net_power_symbol_overlap"


def emit_pool(res):
    td = scratch_dir(prefix="recon_baseline_")
    out = Path(td) / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return out, build_pool_from_sch(out)


def cost_and_pwr(pool):
    sc = score_pool(pool, detect_net_merge=True)
    cost = area_weighted_legibility_cost(sc, pool)
    pwr = sum(c["cost"] for c in cost.contributors if c["kind"] == PWR)
    return cost.total, pwr, sc.lex_tuple()


def erc_errcount(path):
    try:
        from kicad_mcp.cli import KiCadCli
        d = KiCadCli().erc(str(path)).to_dict()
        return sum(1 for sh in d.get("report", {}).get("sheets", [])
                   for v in sh.get("violations", [])
                   if v.get("severity") == "error")
    except Exception as e:  # noqa
        return f"ERR:{e}"


def main():
    print("=" * 108)
    print("default vs power_glyph_refine — honest AREA cost + same_net_power_symbol_overlap term + ERC")
    print(f"{'fixture':<22} {'def.area':>9} {'def.pwr':>8} {'def.ERC':>7}   "
          f"{'pgr.area':>9} {'pgr.pwr':>8} {'pgr.ERC':>7}")
    print("-" * 108)
    for name in FIXTURES:
        spec = json.loads((FX / name / "spec.json").read_text())
        rd = run_on_spec(spec)
        pd_path, pd_pool = emit_pool(rd)
        da, dp, dl = cost_and_pwr(pd_pool)
        de = erc_errcount(pd_path)

        rr = run_on_spec(spec, power_glyph_refine=True)
        pr_path, pr_pool = emit_pool(rr)
        ra, rp, rl = cost_and_pwr(pr_pool)
        re_ = erc_errcount(pr_path)

        print(f"{name:<22} {da:>9.1f} {dp:>8.1f} {str(de):>7}   "
              f"{ra:>9.1f} {rp:>8.1f} {str(re_):>7}")
    print("-" * 108)
    print("def.pwr = same_net_power_symbol_overlap cost on the DEFAULT build (the flag-on-glyph term).")
    print("pgr.pwr = same term AFTER power_glyph_refine. If pgr.pwr ~ def.pwr, refine does NOT")
    print("          remove the flag overlap => the de-stack is complementary.")


if __name__ == "__main__":
    main()
