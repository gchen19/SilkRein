"""A/B the power_avoid_pin_text fix across all 8: OFF vs ON.
Measure lex (catch cascades), foreign-pin-text-crowd (target gold=0), cost.

NOTE: power_avoid_pin_text was a NO-OP (byte-identical OFF vs ON) and was
REVERTED — this script needs that parameter on run_on_spec to run. Kept as the
record of HOW the no-op was measured. See design/sch_gd_placement_scout."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.boundary_score import score_pool, _overlap_area
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (
    area_weighted_legibility_cost, _PIN_TEXT_CROWD_KINDS, _symbol_owner,
)
from kicad_mcp.scratch_dir import scratch_dir

BASE = ROOT / "tests/datasets/hand_authored_references"
FIXTURES = ["bq25622_charger", "crystal_load_caps", "crystal_rotated",
            "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
            "opamp_inverter", "signal_bus_crossing"]


def crowd(pool):
    pts = list(pool.iter_kind(Kind.PIN_TEXT))
    gl = [o for o in pool.iter_obstacles() if o.kind in _PIN_TEXT_CROWD_KINDS]
    t = 0.0
    for pt in pts:
        po = _symbol_owner(pt)
        for g in gl:
            go = _symbol_owner(g)
            if go is not None and go == po:
                continue
            a = _overlap_area(pt.bbox, g.bbox)
            if a >= 0.5:
                t += a
    return round(t, 2)


def measure(res):
    out = scratch_dir(prefix="power_pintext_ab_") / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    pool = build_pool_from_sch(out)
    sc = score_pool(pool, detect_net_merge=True)
    return list(sc.lex_tuple()), crowd(pool), round(area_weighted_legibility_cost(sc, pool).total, 2)


print(f"{'fixture':22s} {'OFF lex':>15s} {'crowd':>6s} {'cost':>7s}  | "
      f"{'ON lex':>15s} {'crowd':>6s} {'cost':>7s}  cascade?")
res = {}
for fx in FIXTURES:
    spec = json.loads((BASE / fx / "spec.json").read_text())
    o_lex, o_cr, o_co = measure(run_on_spec(spec, power_avoid_pin_text=False))
    n_lex, n_cr, n_co = measure(run_on_spec(spec, power_avoid_pin_text=True))
    casc = "LETHAL/HARD!" if (n_lex[0] > o_lex[0] or n_lex[1] > o_lex[1]) else (
        "soft+" if n_lex[2] > o_lex[2] else "")
    res[fx] = {"off": [o_lex, o_cr, o_co], "on": [n_lex, n_cr, n_co]}
    print(f"{fx:22s} {str(o_lex):>15s} {o_cr:6.2f} {o_co:7.2f}  | "
          f"{str(n_lex):>15s} {n_cr:6.2f} {n_co:7.2f}  {casc}")

(ROOT / "exp_results").mkdir(exist_ok=True)
(ROOT / "exp_results/power_pintext_ab.json").write_text(json.dumps(res, indent=2))
