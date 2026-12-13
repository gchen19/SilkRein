#!/usr/bin/env python3
"""EXP-B sweep harness — legibility-relaxed placement refinement.

For each candidate config (LegibilityWeights + refinement-pass flags), over all
8 hand-authored fixtures:
  - serialize the pipeline's OWN geometry (the authoritative artifact),
  - parse+score it (production lex tuple),
  - compute area_weighted_legibility_cost on the SAME real pool,
  - compare against the gold reference (fixed) and the OFF baseline.

Confirms lethal & HARD never rise above the post-Round-2 floor. Optionally
renders the 3 flagged fixtures.

Usage:
  python scripts/exp_b_sweep.py                 # full sweep, json to stdout
  python scripts/exp_b_sweep.py --render NAME OUTDIR   # render one config's PNGs
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_PKG = _REPO / "kicad_mcp"
if str(_PKG) not in sys.path:
    sys.path.insert(0, str(_PKG))

from kicad_mcp.authoring.pcb_writer import parse_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file, serialize  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_schematic  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_pool  # noqa: E402
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (  # noqa: E402
    area_weighted_legibility_cost,
    LegibilityWeights,
)

FIXTURES = _PKG / "tests" / "datasets" / "hand_authored_references"
NAMES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]
FLAGGED = {"crystal_rotated", "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling"}

FLOOR = {
    "bq25622_charger":     (0, 0, 18, 10),
    "crystal_load_caps":   (0, 1, 12, 5),
    "crystal_rotated":     (0, 2, 10, 8),
    "dual_ldo_power_tree": (0, 0, 7, 8),
    "four_sided_chip":     (0, 0, 13, 8),
    "mcu_quad_decoupling": (0, 0, 15, 9),
    "opamp_inverter":      (0, 0, 8, 3),
    "signal_bus_crossing": (0, 1, 14, 5),
}


def _score_serialized(res, spec_circuit):
    """Serialize the pipeline geometry, score it, and compute the area-weighted
    cost on the SAME real pool. Returns (lex_tuple, cost_total, cost_breakdown)."""
    with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False) as fh:
        fh.write(serialize(res.geometry, res.parts, res.catalog,
                           driven_power_nets=res.driven_power_nets))
        path = fh.name
    try:
        pool = build_pool_from_sch(path)
        score = score_pool(pool, detect_net_merge=True)
        lex = score.lex_tuple()
        cost = area_weighted_legibility_cost(score, pool)
        return lex, cost
    finally:
        import os
        try:
            os.unlink(path)
        except OSError:
            pass


def _gold_cost(name):
    """Area-weighted cost of the hand reference (fixed reference)."""
    hand = FIXTURES / name / "hand_wired.kicad_sch"
    if not hand.exists():
        return None, None
    pool = build_pool_from_sch(hand)
    score = score_pool(pool, detect_net_merge=True)
    return score.lex_tuple(), area_weighted_legibility_cost(score, pool).total


# --- candidate configs ------------------------------------------------------
def _configs():
    """Return [(label, dict_of_run_kwargs)]. The OFF baseline disables the pass."""
    d = LegibilityWeights()  # validated EXP-A defaults
    return [
        ("OFF_baseline", dict(legibility_refine=False)),
        # C1: conservative — default weights, moderate clearance + spread
        ("C1_default", dict(
            legibility_refine=True,
            legibility_weights=LegibilityWeights(),
            refine_cap_clearance_mm=2.54, refine_spread_mm=2.54)),
        # C2: bigger cap clearance, more spread
        ("C2_big_clearance", dict(
            legibility_refine=True,
            legibility_weights=LegibilityWeights(),
            refine_cap_clearance_mm=3.81, refine_spread_mm=3.81)),
        # C3: heavier same-net/label weights so the metric pushes harder on the
        #     flagged straddle/overlaps; default geometry
        ("C3_heavy_samenet", dict(
            legibility_refine=True,
            legibility_weights=LegibilityWeights(
                same_net_power_symbol_overlap=8.0, same_net_label_overlap=8.0,
                inter_net_label_overlap=8.0, label_over_pin_text=4.0,
                structural_pin_label=4.0),
            refine_cap_clearance_mm=2.54, refine_spread_mm=2.54)),
        # C4: aggressive — big clearance + big spread + heavy weights
        ("C4_aggressive", dict(
            legibility_refine=True,
            legibility_weights=LegibilityWeights(
                same_net_power_symbol_overlap=8.0, same_net_label_overlap=8.0,
                inter_net_label_overlap=8.0, label_over_pin_text=4.0,
                structural_pin_label=4.0),
            refine_cap_clearance_mm=5.08, refine_spread_mm=5.08)),
    ]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--render", nargs=2, metavar=("CONFIG_LABEL", "OUTDIR"))
    ap.add_argument("--out", default=None, help="write json results here")
    args = ap.parse_args()

    configs = dict(_configs())
    gold = {n: _gold_cost(n) for n in NAMES}

    if args.render:
        label, outdir = args.render
        from kicad_mcp import rendering
        kwargs = configs[label]
        outp = Path(outdir)
        outp.mkdir(parents=True, exist_ok=True)
        for name in FLAGGED:
            spec = json.loads((FIXTURES / name / "spec.json").read_text())
            res = run_on_spec(spec, **{k: v for k, v in kwargs.items()})
            out_sch = outp / f"{name}.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out_sch,
                              paper="A4", driven_power_nets=res.driven_power_nets)
            out_png = outp / f"{name}.png"
            r = rendering.render_schematic(out_sch, out_png, dpi=150)
            circuit = parse_spec(spec, strict=False)
            lex, cost = _score_serialized(res, circuit)
            print(f"{name:22} lex={lex} cost={cost.total:.2f} -> "
                  f"{'OK' if r.get('ok') else r.get('reason')}")
        return

    results = {}
    for label, kwargs in _configs():
        per = {}
        for name in NAMES:
            spec = json.loads((FIXTURES / name / "spec.json").read_text())
            circuit = parse_spec(spec, strict=False)
            res = run_on_spec(spec, **kwargs)
            lex, cost = _score_serialized(res, circuit)
            gl, gc = gold[name]
            floor = FLOOR[name]
            lethal_hard_ok = lex[0] <= floor[0] and lex[1] <= floor[1]
            per[name] = {
                "lex": list(lex), "cost": round(cost.total, 2),
                "gold_lex": list(gl) if gl else None,
                "gold_cost": round(gc, 2) if gc is not None else None,
                "floor": list(floor),
                "lethal_hard_ok": lethal_hard_ok,
                "full_lex_le_floor": list(lex) <= list(floor),
            }
        results[label] = per
        print(f"=== {label} ===", file=sys.stderr)
        for name in NAMES:
            p = per[name]
            flag = "*" if name in FLAGGED else " "
            ok = "OK" if p["lethal_hard_ok"] else "!!LETHAL/HARD ROSE!!"
            print(f"{flag}{name:22} lex={tuple(p['lex'])} cost={p['cost']:>7} "
                  f"(gold {tuple(p['gold_lex']) if p['gold_lex'] else '-'} "
                  f"{p['gold_cost']}) {ok}", file=sys.stderr)

    out = json.dumps(results, indent=2)
    if args.out:
        Path(args.out).write_text(out)
        print(f"wrote {args.out}", file=sys.stderr)
    else:
        print(out)


if __name__ == "__main__":
    main()
