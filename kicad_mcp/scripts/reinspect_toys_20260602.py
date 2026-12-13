"""Re-inspect the toy-problem emissions (the 8 fixtures with hand-wired gold)
via the production run_on_spec path. Renders current + gold and reports, per
fixture: lex tuple, wire-hygiene counts, diff-net crossings, AND a page-boundary
check (content bbox vs the A4 drawable area) — the concern the user flagged on
solar_charger."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.registry import (
    select_lever_combo_registry as _select_lever_combo)
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (
    detect_wire_hygiene, wire_cross_different_net)
from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import parse_wire_segments
from kicad_mcp.rendering import render_schematic
from kicad_mcp.scratch_dir import scratch_dir

BASE = ROOT / "tests/datasets/hand_authored_references"
OUT = ROOT / "renders/toy-reinspect-20260602"
OUT.mkdir(parents=True, exist_ok=True)

# A4 landscape page + KiCad default border inset (~10 mm frame, title block).
PAGE_W, PAGE_H = 297.0, 210.0
MARGIN = 10.0     # content inside this is "safe"; outside = boundary risk

FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]


def content_bbox(sch_path):
    """Union bbox of all bodies / pin tips / wires (proxy for page extent)."""
    pool = build_pool_from_sch(sch_path)
    xs, ys = [], []
    for kind in (Kind.BODY, Kind.PIN_TIP, Kind.PIN_STUB):
        for ob in pool.iter_kind(kind):
            x0, y0, x1, y1 = ob.bbox
            xs += [x0, x1]; ys += [y0, y1]
    for (a, b) in parse_wire_segments(sch_path):
        xs += [a[0], b[0]]; ys += [a[1], b[1]]
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def boundary_flags(bb):
    if bb is None:
        return "no-geometry"
    x0, y0, x1, y1 = bb
    flags = []
    if x0 < 0 or y0 < 0 or x1 > PAGE_W or y1 > PAGE_H:
        flags.append("OFF-PAGE")
    elif x0 < MARGIN or y0 < MARGIN or x1 > PAGE_W - MARGIN or y1 > PAGE_H - MARGIN:
        flags.append("in-margin")
    return ",".join(flags) if flags else "ok"


print(f"{'fixture':<22} {'lex':<20} rake wwx xnet thru on_b coll  "
      f"{'bbox(x0,y0,x1,y1)':<34} bound")
print("-" * 120)
for fx in FIXTURES:
    spec = json.loads((BASE / fx / "spec.json").read_text())
    pick = _select_lever_combo(spec)
    res = run_on_spec(spec)
    out = scratch_dir(prefix="reinspect_toys_") / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    rep = detect_wire_hygiene(out)
    xnet = wire_cross_different_net([(w.a, w.b, w.net) for w in res.geometry.wires])
    lex = score_schematic(out).lex_tuple()
    bb = content_bbox(out)
    bbs = (f"({bb[0]:.0f},{bb[1]:.0f},{bb[2]:.0f},{bb[3]:.0f})"
           if bb else "n/a")
    render_schematic(str(out), str(OUT / f"{fx}_current.png"), dpi=150)
    gold = BASE / fx / "hand_wired.kicad_sch"
    gbb = None
    if gold.exists():
        render_schematic(str(gold), str(OUT / f"{fx}_gold.png"), dpi=150)
        gbb = content_bbox(gold)
    gbs = (f"g({gbb[0]:.0f},{gbb[1]:.0f},{gbb[2]:.0f},{gbb[3]:.0f}) {boundary_flags(gbb)}"
           if gbb else "")
    print(f"{fx:<22} {str(list(lex)):<20} {rep.wire_over_pin_stub:>4} "
          f"{rep.wire_wire_crossing:>3} {xnet:>4} {rep.wire_through_body:>4} "
          f"{rep.wire_on_body:>4} {rep.collinear_wire_overlap:>4}  "
          f"{bbs:<34} {boundary_flags(bb)}   {gbs}", flush=True)

print(f"\nPAGE: A4 landscape {PAGE_W}x{PAGE_H} mm, safe margin {MARGIN} mm")
print(f"WROTE {OUT}")
