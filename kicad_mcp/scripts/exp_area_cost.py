#!/usr/bin/env python3
"""Reconcile the two rulers: lex-COUNT gap (+49) vs honest AREA-weighted cost.

Part 1: per-fixture ours-vs-gold area_weighted_legibility_cost (+ top kinds for ours).
Part 2: do the EXP-B lever wins (which closed lex-count points) also reduce the
        HONEST area cost? If a lever drops lex-count but NOT area-cost, the lever
        was trading large-area defects for small-area grazes (a mirage on the
        better ruler). If it drops both, it's a real win on the honest ruler too.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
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
FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]
WINNERS = [
    ("bq25622_charger", "power_avoid_wires"),
    ("dual_ldo_power_tree", "power_avoid_wires"),
    ("mcu_quad_decoupling", "decap_anchor"),
    ("opamp_inverter", "align_decaps"),
]


def emit_pool(res):
    td = scratch_dir(prefix="exp_area_cost_")
    out = Path(td) / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return build_pool_from_sch(out)


def area_cost(pool):
    score = score_pool(pool, detect_net_merge=True)
    return area_weighted_legibility_cost(score, pool)


def by_kind(cost):
    d = defaultdict(float)
    for c in cost.contributors:
        d[c["kind"]] += c["cost"]
    return d


def main():
    print("=" * 100)
    print("PART 1 — honest AREA-weighted cost, ours vs gold (lower=better)")
    print(f"{'fixture':<22} {'ours.total':>11} {'gold.total':>11} {'ratio':>7}   top-3 ours kinds (cost)")
    print("-" * 100)
    agg_kind_gap = defaultdict(float)
    for name in FIXTURES:
        spec = json.loads((FX / name / "spec.json").read_text())
        res = run_on_spec(spec)
        ours = area_cost(emit_pool(res))
        gold = area_cost(build_pool_from_sch(FX / name / "hand_wired.kicad_sch"))
        ok, gk = by_kind(ours), by_kind(gold)
        for k in set(ok) | set(gk):
            agg_kind_gap[k] += ok.get(k, 0) - gk.get(k, 0)
        top3 = sorted(ok.items(), key=lambda kv: -kv[1])[:3]
        top3s = ", ".join(f"{k}={v:.1f}" for k, v in top3)
        ratio = ours.total / gold.total if gold.total > 1e-6 else float("inf")
        print(f"{name:<22} {ours.total:>11.1f} {gold.total:>11.1f} {ratio:>7.1f}   {top3s}")
    print("-" * 100)
    print("AREA-cost gap to gold by kind (ours-gold, summed, top 10):")
    for k, v in sorted(agg_kind_gap.items(), key=lambda kv: -kv[1])[:10]:
        print(f"   {k:<40} {v:+.1f}")

    print()
    print("=" * 100)
    print("PART 2 — do EXP-B lever wins reduce the HONEST area cost too?")
    print(f"{'fixture':<22} {'lever':<20} {'area off':>9} {'area on':>9} {'delta':>8}  verdict")
    print("-" * 100)
    for name, lever in WINNERS:
        spec = json.loads((FX / name / "spec.json").read_text())
        off = area_cost(emit_pool(run_on_spec(spec, **{lever: False}))).total
        on = area_cost(emit_pool(run_on_spec(spec, **{lever: True}))).total
        delta = on - off
        verdict = "REAL win (area drops)" if delta < -0.5 else (
            "MIRAGE (area rises)" if delta > 0.5 else "neutral on area")
        print(f"{name:<22} {lever:<20} {off:>9.1f} {on:>9.1f} {delta:>+8.1f}  {verdict}")


if __name__ == "__main__":
    main()
