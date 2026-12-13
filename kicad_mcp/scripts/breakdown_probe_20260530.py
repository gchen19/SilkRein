"""Dump the full area-cost contributor breakdown for a fixture {default,
refine, gold} — what kinds/areas does the metric count, and what visible
crowding does it MISS? Also a raw all-pairs pin_text overlap scan that ignores
the production exemptions, to see what's truly overlapping."""
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.boundary_score import score_pool, _overlap_area
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (
    area_weighted_legibility_cost,
)
from kicad_mcp.scratch_dir import scratch_dir

BASE = ROOT / "tests/datasets/hand_authored_references"
FX = sys.argv[1] if len(sys.argv) > 1 else "four_sided_chip"


def emit(res):
    out = scratch_dir(prefix="breakdown_probe_") / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return out


def analyze(label, sch_path):
    pool = build_pool_from_sch(sch_path)
    sc = score_pool(pool, detect_net_merge=True)
    cost = area_weighted_legibility_cost(sc, pool)
    print(f"\n========== {label}  (total cost {cost.total:.2f}) ==========")
    by_kind = defaultdict(lambda: [0.0, 0.0, 0])  # cost, area, n
    for c in cost.contributors:
        k = by_kind[c["kind"]]
        k[0] += c["cost"]; k[1] += c["area_mm2"]; k[2] += 1
    print("  -- counted contributors by kind (cost, area, n) --")
    for kind, (cst, area, n) in sorted(by_kind.items(), key=lambda kv: -kv[1][0]):
        print(f"    {kind:36s} cost={cst:8.2f} area={area:7.2f} n={n}")

    pin_texts = [o for o in pool.iter_obstacles() if o.kind == Kind.PIN_TEXT]
    others = [o for o in pool.iter_obstacles()
              if o.kind in (Kind.BODY, Kind.POWER_SYMBOL, Kind.LABEL,
                            Kind.FREE_TEXT, Kind.WIRE_SEGMENT)]
    n_pt_overlap = 0
    pt_overlap_area = 0.0
    for pt in pin_texts:
        for o in others:
            a = _overlap_area(pt.bbox, o.bbox)
            if a > 0.1:
                n_pt_overlap += 1
                pt_overlap_area += a
    print(f"  -- RAW pin_text × (body/power/label/text/wire) overlaps: "
          f"n={n_pt_overlap} total_area={pt_overlap_area:.2f} mm² "
          f"(over {len(pin_texts)} pin_texts) --")

    n_pp = 0; pp_area = 0.0
    for i, a in enumerate(pin_texts):
        for b in pin_texts[i + 1:]:
            ar = _overlap_area(a.bbox, b.bbox)
            if ar > 0.1:
                n_pp += 1; pp_area += ar
    print(f"  -- RAW pin_text × pin_text overlaps: n={n_pp} area={pp_area:.2f} mm² --")
    return cost.total


spec = json.loads((BASE / FX / "spec.json").read_text())
analyze("DEFAULT", emit(run_on_spec(spec)))
analyze("REFINE", emit(run_on_spec(spec, power_glyph_refine=True)))
gold = BASE / FX / "hand_wired.kicad_sch"
if gold.exists():
    analyze("GOLD", gold)
