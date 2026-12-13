"""Scout the placement track (de-risk): can a TARGETED cap-clearance/proximity
increase drive foreign-pin-text-crowd toward gold's 0, WITHOUT cascading
lethal/HARD?

Sweep two existing levers and measure per fixture:
  - refine_cap_clearance_mm (run_on_spec param, default 3.81): the outward push
    legibility_refine offers each decap.
  - DECOUPLER_PROXIMITY_MM (module constant, default 6.0): the base cap-center-
    to-pin distance at placement time (monkeypatched).

For each (fixture, setting): lex tuple (lethal/HARD MUST hold vs default),
foreign-pin-text-crowd area (target: -> gold = 0), total honest cost.
FINDING: proximity↑ cascades; clearance↑ helps only bq, regresses crystal.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import kicad_mcp.authoring.sch.placement.decoupler_snap as ds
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
FIXTURES = ["four_sided_chip", "bq25622_charger", "crystal_rotated",
            "mcu_quad_decoupling", "dual_ldo_power_tree", "signal_bus_crossing"]
MIN_AREA = 0.5


def foreign_pintext_crowd(pool):
    pin_texts = list(pool.iter_kind(Kind.PIN_TEXT))
    glyphs = [o for o in pool.iter_obstacles() if o.kind in _PIN_TEXT_CROWD_KINDS]
    total = 0.0
    for pt in pin_texts:
        po = _symbol_owner(pt)
        for g in glyphs:
            go = _symbol_owner(g)
            if go is not None and go == po:
                continue
            a = _overlap_area(pt.bbox, g.bbox)
            if a >= MIN_AREA:
                total += a
    return round(total, 2)


def measure(res):
    out = scratch_dir(prefix="clearance_sweep_") / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    pool = build_pool_from_sch(out)
    sc = score_pool(pool, detect_net_merge=True)
    return (list(sc.lex_tuple()),
            foreign_pintext_crowd(pool),
            round(area_weighted_legibility_cost(sc, pool).total, 2))


# (label, refine_cap_clearance_mm, DECOUPLER_PROXIMITY_MM)
SETTINGS = [
    ("default(3.81/6.0)", 3.81, 6.0),
    ("clear=7.6", 7.62, 6.0),
    ("clear=11.4", 11.43, 6.0),
    ("prox=9", 3.81, 9.0),
    ("prox=12", 3.81, 12.0),
    ("clear=7.6+prox=9", 7.62, 9.0),
]

results = {}
_orig_prox = ds.DECOUPLER_PROXIMITY_MM
for fx in FIXTURES:
    spec = json.loads((BASE / fx / "spec.json").read_text())
    gold = BASE / fx / "hand_wired.kicad_sch"
    gold_crowd = foreign_pintext_crowd(build_pool_from_sch(gold)) if gold.exists() else None
    row = {"gold_crowd": gold_crowd, "settings": {}}
    for label, clear, prox in SETTINGS:
        ds.DECOUPLER_PROXIMITY_MM = prox
        try:
            lex, crowd, cost = measure(run_on_spec(spec, refine_cap_clearance_mm=clear))
        finally:
            ds.DECOUPLER_PROXIMITY_MM = _orig_prox
        row["settings"][label] = {"lex": lex, "crowd": crowd, "cost": cost}
    results[fx] = row

(ROOT / "exp_results").mkdir(exist_ok=True)
(ROOT / "exp_results/clearance_sweep.json").write_text(json.dumps(results, indent=2))
print("WROTE exp_results/clearance_sweep.json\n")

for fx, row in results.items():
    base = row["settings"]["default(3.81/6.0)"]
    print(f"=== {fx}  (gold_crowd={row['gold_crowd']}, default lex={base['lex']}) ===")
    print(f"{'setting':22s} {'lex':>16s} {'crowd':>7s} {'cost':>8s}  cascade?")
    for label, m in row["settings"].items():
        casc = "LETHAL/HARD!" if (m["lex"][0] > base["lex"][0] or m["lex"][1] > base["lex"][1]) else ""
        print(f"{label:22s} {str(m['lex']):>16s} {m['crowd']:7.2f} {m['cost']:8.2f}  {casc}")
    print()
