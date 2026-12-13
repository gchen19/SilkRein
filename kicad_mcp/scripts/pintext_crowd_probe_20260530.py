"""Validate the REAL root cause: the metric is blind to FOREIGN pin-text
crowding (a body / power-symbol / value-annotation of a DIFFERENT symbol
landing on an IC's pin numbers/names). Measure, for all 8 fixtures ×
{default, refine, gold}, the foreign pin_text overlap area broken down by the
crowding glyph kind — excluding same-symbol (inherent) overlaps.

Hypothesis (CONFIRMED): GOLD = 0 on all 8; ours 4-14 mm². Perfect discriminator.
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.boundary_score import _overlap_area
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.scratch_dir import scratch_dir

BASE = ROOT / "tests/datasets/hand_authored_references"
FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]
CROWD_KINDS = (Kind.BODY, Kind.POWER_SYMBOL, Kind.FREE_TEXT,
               Kind.LABEL, Kind.HIER_LABEL, Kind.GLOBAL_LABEL)
MIN_AREA = 0.5


def _owner(ob):
    u = ob.uuid
    if ob.kind == Kind.PIN_TEXT:
        return u.rsplit("/pin/", 1)[0]
    if ob.kind == Kind.FREE_TEXT and "/prop/" in u:
        return u.rsplit("/prop/", 1)[0]
    if ob.kind == Kind.BODY:
        return u
    return None  # power/label: standalone symbols, never own a foreign pin


def foreign_pintext_crowd(pool):
    pin_texts = list(pool.iter_kind(Kind.PIN_TEXT))
    glyphs = [o for o in pool.iter_obstacles() if o.kind in CROWD_KINDS]
    by_kind = defaultdict(lambda: [0.0, 0])  # area, n
    total = 0.0
    for pt in pin_texts:
        po = _owner(pt)
        for g in glyphs:
            go = _owner(g)
            if go is not None and go == po:
                continue  # same symbol — inherent, exempt
            a = _overlap_area(pt.bbox, g.bbox)
            if a < MIN_AREA:
                continue
            by_kind[g.kind.value][0] += a
            by_kind[g.kind.value][1] += 1
            total += a
    return round(total, 2), {k: (round(v[0], 2), v[1]) for k, v in by_kind.items()}


def emit(res):
    out = scratch_dir(prefix="pintext_crowd_probe_") / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return out


def measure(sch):
    return foreign_pintext_crowd(build_pool_from_sch(sch))


results = {}
for fx in FIXTURES:
    spec = json.loads((BASE / fx / "spec.json").read_text())
    d_tot, d_bk = measure(emit(run_on_spec(spec)))
    r_tot, r_bk = measure(emit(run_on_spec(spec, power_glyph_refine=True)))
    gold = BASE / fx / "hand_wired.kicad_sch"
    g_tot, g_bk = measure(gold) if gold.exists() else (None, {})
    results[fx] = {"default": [d_tot, d_bk], "refine": [r_tot, r_bk],
                   "gold": [g_tot, g_bk]}

(ROOT / "exp_results").mkdir(exist_ok=True)
(ROOT / "exp_results/pintext_crowd_probe.json").write_text(json.dumps(results, indent=2))
print("WROTE exp_results/pintext_crowd_probe.json\n")

print(f"{'fixture':24s} {'default':>9s} {'refine':>9s} {'gold':>9s}  ours>=gold? refine~=def?")
for fx, r in results.items():
    d, rf, g = r["default"][0], r["refine"][0], r["gold"][0]
    ge = (d >= g and rf >= g) if g is not None else None
    rd = abs(rf - d) < 1.0
    print(f"{fx:24s} {d:9.2f} {rf:9.2f} "
          f"{(g if g is not None else float('nan')):9.2f}  "
          f"{str(ge):>10s}  {rd}")

print("\n--- crowding glyph-kind breakdown (default / gold) ---")
for fx, r in results.items():
    print(f"{fx}:")
    print(f"    default: {r['default'][1]}")
    print(f"    gold:    {r['gold'][1]}")
