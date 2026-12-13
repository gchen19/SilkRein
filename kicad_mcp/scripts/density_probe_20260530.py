"""Density-term probe (2026-05-30): does a POST-serialize crowding signal
separate crammed (four_sided/mcu after refine) from spread (gold)?

The metric-eyeball gap doc claims: four_sided AFTER power_glyph_refine scores
area-cost ~3.31 (illegible, crammed) while GOLD four_sided scores ~0.32
(legible, spread). Two near-zero overlap-costs, opposite legibility. The missing
axis is region DENSITY.

This script reproduces those overlap-costs AND computes a battery of candidate
density signals over the emitted pool, for each fixture × {default, refine,
gold}. Goal: find a signal where crammed > spread reliably across all 8.

FINDING (recorded): NONE works — gold packs bodies TIGHTER than ours. The
density hypothesis is REFUTED. See design/sch_gd_pintext_crowd_metric.

Writes exp_results/density_probe.json + prints a table. No production code touched.
"""
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.boundary_score import score_pool
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (
    area_weighted_legibility_cost,
    _RAW_SOLID_KINDS,
)
from kicad_mcp.scratch_dir import scratch_dir

BASE = ROOT / "tests/datasets/hand_authored_references"
FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]
TARGET = 5.08  # WHITESPACE_TARGET_MM


def _bbox_edge_gap(a, b):
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    dx = max(ax0 - bx1, bx0 - ax1, 0.0)
    dy = max(ay0 - by1, by0 - ay1, 0.0)
    return math.hypot(dx, dy)


def _bbox_area(b):
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def density_signals(pool):
    """A battery of candidate crowding signals over the emitted pool."""
    bodies = [(ob.bbox, ob.anchor) for ob in pool.iter_kind(Kind.BODY)]
    solids = [ob.bbox for ob in pool.iter_obstacles() if ob.kind in _RAW_SOLID_KINDS]

    out = {"n_bodies": len(bodies), "n_solids": len(solids)}

    # --- A) global packing ratio over bodies: Σ body area / extent area ---
    if bodies:
        bbs = [b for b, _ in bodies]
        x0 = min(b[0] for b in bbs); y0 = min(b[1] for b in bbs)
        x1 = max(b[2] for b in bbs); y1 = max(b[3] for b in bbs)
        extent = max(1e-9, (x1 - x0) * (y1 - y0))
        body_area = sum(_bbox_area(b) for b in bbs)
        out["extent_mm2"] = round(extent, 1)
        out["body_pack_ratio"] = round(body_area / extent, 4)
        out["body_area_mm2"] = round(body_area, 1)

    # --- B) nearest-neighbour body gaps (crammed = small) ---
    if len(bodies) >= 2:
        nn = []
        for i, (ba, _) in enumerate(bodies):
            g = min(_bbox_edge_gap(ba, bb) for j, (bb, _) in enumerate(bodies) if j != i)
            nn.append(g)
        out["body_nn_gap_mean"] = round(sum(nn) / len(nn), 3)
        out["body_nn_gap_min"] = round(min(nn), 3)
        out["body_nn_crowd"] = round(
            sum(max(0.0, TARGET - g) / TARGET for g in nn), 3)

    # --- C) all-pairs whitespace penalty over bodies (the gated term, global) ---
    if len(bodies) >= 2:
        bbs = [b for b, _ in bodies]
        pen = 0.0
        for i in range(len(bbs)):
            for j in range(i + 1, len(bbs)):
                g = _bbox_edge_gap(bbs[i], bbs[j])
                if g < TARGET:
                    pen += (TARGET - g) / TARGET
        out["body_pairs_whitespace"] = round(pen, 3)

    # --- D) all-solids packing ratio (bodies+power+labels+text+wires) ---
    if solids:
        x0 = min(b[0] for b in solids); y0 = min(b[1] for b in solids)
        x1 = max(b[2] for b in solids); y1 = max(b[3] for b in solids)
        extent = max(1e-9, (x1 - x0) * (y1 - y0))
        solid_area = sum(_bbox_area(b) for b in solids)
        out["solid_extent_mm2"] = round(extent, 1)
        out["solid_pack_ratio"] = round(solid_area / extent, 4)

    # --- E) all-solids nearest-neighbour crowding ---
    if len(solids) >= 2:
        nn = []
        for i, ba in enumerate(solids):
            g = min(_bbox_edge_gap(ba, bb) for j, bb in enumerate(solids) if j != i)
            nn.append(g)
        out["solid_nn_gap_mean"] = round(sum(nn) / len(nn), 3)
        out["solid_nn_crowd"] = round(
            sum(max(0.0, TARGET - g) / TARGET for g in nn), 3)

    return out


def cost_and_density(sch_path):
    pool = build_pool_from_sch(sch_path)
    sc = score_pool(pool, detect_net_merge=True)
    cost = area_weighted_legibility_cost(sc, pool).total
    return round(cost, 2), density_signals(pool)


def emit(res):
    out = scratch_dir(prefix="density_probe_") / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return out


results = {}
for fx in FIXTURES:
    spec = json.loads((BASE / fx / "spec.json").read_text())
    row = {}

    res_off = run_on_spec(spec)
    row["default_cost"], row["default_density"] = cost_and_density(emit(res_off))

    res_on = run_on_spec(spec, power_glyph_refine=True)
    row["refine_cost"], row["refine_density"] = cost_and_density(emit(res_on))

    gold = BASE / fx / "hand_wired.kicad_sch"
    if gold.exists():
        row["gold_cost"], row["gold_density"] = cost_and_density(gold)
    else:
        row["gold_cost"], row["gold_density"] = None, None

    results[fx] = row

(ROOT / "exp_results").mkdir(exist_ok=True)
(ROOT / "exp_results/density_probe.json").write_text(json.dumps(results, indent=2))
print("WROTE exp_results/density_probe.json\n")

print(f"{'fixture':24s} {'def_cost':>9s} {'ref_cost':>9s} {'gold_cost':>9s}")
for fx, r in results.items():
    g = r["gold_cost"]
    print(f"{fx:24s} {r['default_cost']:9.2f} {r['refine_cost']:9.2f} "
          f"{(g if g is not None else float('nan')):9.2f}")

SIGNALS = ["body_pack_ratio", "body_nn_gap_mean", "body_nn_crowd",
           "body_pairs_whitespace", "solid_pack_ratio", "solid_nn_gap_mean",
           "solid_nn_crowd"]
for sig in SIGNALS:
    print(f"\n=== {sig} (refine vs gold; crammed should be > spread) ===")
    print(f"{'fixture':24s} {'default':>10s} {'refine':>10s} {'gold':>10s}  refine>gold?")
    for fx, r in results.items():
        dv = r["default_density"].get(sig)
        rv = r["refine_density"].get(sig)
        gv = (r["gold_density"] or {}).get(sig)
        flag = ""
        if rv is not None and gv is not None:
            flag = "CRAMMED" if rv > gv else "ok"
        def f(x):
            return f"{x:10.3f}" if isinstance(x, (int, float)) else f"{'--':>10s}"
        print(f"{fx:24s} {f(dv)} {f(rv)} {f(gv)}  {flag}")
