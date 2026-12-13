#!/usr/bin/env python3
"""Reconcile my area numbers vs the other agent's NEXT-PHASE memory, and probe the
constant same_net_power_symbol_overlap=36.8. Full contributor breakdown per case."""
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
from kicad_mcp.scratch_dir import scratch_dir  # noqa: E402

FX = REPO / "tests" / "datasets" / "hand_authored_references"


def cost_of(spec, **kw):
    res = run_on_spec(spec, **kw)
    td = scratch_dir(prefix="exp_reconcile_")
    out = Path(td) / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    pool = build_pool_from_sch(out)
    score = score_pool(pool, detect_net_merge=True)
    return area_weighted_legibility_cost(score, pool), out


def show(label, cost):
    print(f"\n--- {label}: total={cost.total:.1f} "
          f"(from_violations={cost.from_violations:.1f}, from_raw_scan={cost.from_raw_scan:.1f})")
    for c in cost.top(6):
        items = c.get("items")
        print(f"    {c['kind']:<34} area={c['area_mm2']:>6.1f} w={c['weight']:>4} "
              f"cost={c['cost']:>6.1f} src={c['source']:<9} @{[round(x,0) for x in c['location']]} {items}")


def run(name, levers_list):
    spec = json.loads((FX / name / "spec.json").read_text())
    print("=" * 100)
    print(f"FIXTURE {name}")
    for label, kw in levers_list:
        cost, _ = cost_of(spec, **kw)
        show(f"{name} [{label}]", cost)
    # gold
    gpool = build_pool_from_sch(FX / name / "hand_wired.kicad_sch")
    gcost = area_weighted_legibility_cost(score_pool(gpool, detect_net_merge=True), gpool)
    show(f"{name} [GOLD]", gcost)


run("mcu_quad_decoupling", [("default", {}), ("decap_anchor", {"decap_anchor": True}),
                            ("align_decaps", {"align_decaps": True})])
run("bq25622_charger", [("default", {}), ("align_decaps", {"align_decaps": True}),
                        ("power_avoid_wires", {"power_avoid_wires": True})])
