#!/usr/bin/env python3
"""Isolated baseline driver for the sch_gd deep-review session (worktree
sch-gd-research). Reproduces the gate floor, quantifies the inert flow-constraint
finding, the gate fidelity gap, and the per-kind soft/cosmetic gap to gold.

Run: /home/user/SilkRoute/kicad_mcp/.venv/bin/python scripts/research_baseline.py
(cwd = repo root /home/user/sch-gd-research/kicad_mcp)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kicad_mcp.authoring.pcb_writer import parse_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.scorecard import (  # noqa: E402
    score_stages, hand_reference_metrics, _count_by_kind,
)
from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import build_layout_plan  # noqa: E402
from kicad_mcp.authoring.sch_gd.ir import NetGraph  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_schematic  # noqa: E402

FX = REPO / "tests" / "datasets" / "hand_authored_references"
FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]


def main() -> None:
    agg_by_kind: dict[str, int] = {}
    tot_soft = tot_cos = 0
    rows = []
    for name in FIXTURES:
        spec = json.loads((FX / name / "spec.json").read_text())
        hand = FX / name / "hand_wired.kicad_sch"
        circuit = parse_spec(spec, strict=False)

        plan = build_layout_plan(NetGraph(spec=circuit))
        res = run_on_spec(spec)
        S = {s.stage: s for s in score_stages(res, spec, hand_sch=hand)}

        ser = S["serialize"].metrics
        ours_lex = tuple(ser["serialized_lex"])
        light_lex = tuple(ser["light_pool_lex"])
        fidelity = ser["fidelity_gap"]
        ours_kind = ser["by_kind"]

        gold_score = score_schematic(hand, spec=circuit, detect_net_merge=True)
        gold_lex = gold_score.lex_tuple()
        gold_kind = _count_by_kind(gold_score)

        gap = tuple(o - g for o, g in zip(ours_lex, gold_lex))
        tot_soft += gap[2]
        tot_cos += gap[3]

        # by-kind gap (ours - gold)
        kinds = set(ours_kind) | set(gold_kind)
        for k in kinds:
            d = ours_kind.get(k, 0) - gold_kind.get(k, 0)
            if d:
                agg_by_kind[k] = agg_by_kind.get(k, 0) + d

        place = S["place"].metrics
        rows.append({
            "name": name,
            "ours": ours_lex, "gold": gold_lex, "gap": gap,
            "light": light_lex, "fidelity": fidelity,
            "n_blocks": len(plan.blocks),
            "n_flow": len(plan.flow_constraints),
            "flow_viol": place.get("flow_violations"),
            "resid_overlap": place.get("residual_overlaps"),
            "hpwl_ours": place.get("hpwl"),
            "hpwl_gold": S["place"].reference.get("hpwl"),
            "legib": getattr(res, "legibility", None),
        })

    print("=" * 100)
    print(f"{'fixture':<22} {'ours(L,H,S,C)':<16} {'gold':<14} {'gap':<14} "
          f"{'blk':>3} {'flow':>4} {'fviol':>5} {'rovlp':>5}")
    print("-" * 100)
    for r in rows:
        print(f"{r['name']:<22} {str(r['ours']):<16} {str(r['gold']):<14} "
              f"{str(r['gap']):<14} {r['n_blocks']:>3} {r['n_flow']:>4} "
              f"{str(r['flow_viol']):>5} {str(r['resid_overlap']):>5}")
    print("-" * 100)
    print(f"TOTAL soft gap (ours-gold): {tot_soft:+d}    cosmetic gap: {tot_cos:+d}")
    print()
    print("=== gate FIDELITY GAP (serialized lex - light-pool lex; >0 means gate is blind) ===")
    for r in rows:
        print(f"  {r['name']:<22} serialized={r['ours']}  light={r['light']}  gap={r['fidelity']}")
    print()
    print("=== HPWL ours vs gold (centroid half-perimeter) ===")
    for r in rows:
        ratio = (r['hpwl_ours'] / r['hpwl_gold']) if r['hpwl_gold'] else float('nan')
        print(f"  {r['name']:<22} ours={r['hpwl_ours']:>8}  gold={r['hpwl_gold']:>8}  ratio={ratio:.2f}")
    print()
    print("=== by-kind SOFT/COSMETIC gap to gold (summed over 8 fixtures, ours-gold) ===")
    for k, v in sorted(agg_by_kind.items(), key=lambda kv: -kv[1]):
        print(f"  {k:<34} {v:+d}")
    print()
    print("=== res.legibility (area-weighted cost breakdown), per fixture ===")
    for r in rows:
        print(f"  {r['name']:<22} {r['legib']}")


if __name__ == "__main__":
    main()
