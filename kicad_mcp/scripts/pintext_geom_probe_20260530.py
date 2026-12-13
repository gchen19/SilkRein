"""Dump the EXACT geometry of a fixture's power_symbol-over-pin_text overlaps:
which pin name, which power net, the pin_text bbox, the glyph bbox, overlap.
So I can decide how the power placer should avoid the pin-text band."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.boundary_score import _overlap_area
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import _symbol_owner
from kicad_mcp.scratch_dir import scratch_dir

BASE = ROOT / "tests/datasets/hand_authored_references"
FX = sys.argv[1] if len(sys.argv) > 1 else "four_sided_chip"


def emit(res):
    out = scratch_dir(prefix="pintext_geom_probe_") / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return out


def bb(b):
    return f"({b[0]:.1f},{b[1]:.1f})-({b[2]:.1f},{b[3]:.1f})"


spec = json.loads((BASE / FX / "spec.json").read_text())
pool = build_pool_from_sch(emit(run_on_spec(spec)))
pin_texts = list(pool.iter_kind(Kind.PIN_TEXT))
powers = list(pool.iter_kind(Kind.POWER_SYMBOL))
print(f"{FX}: {len(pin_texts)} pin_texts, {len(powers)} power symbols\n")
for pt in pin_texts:
    po = _symbol_owner(pt)
    for g in powers:
        a = _overlap_area(pt.bbox, g.bbox)
        if a >= 0.5:
            print(f"PIN '{pt.name}' (owner {po.split('/')[-1]}) bbox {bb(pt.bbox)} anchor {pt.anchor}")
            print(f"  x POWER '{g.name}' bbox {bb(g.bbox)} anchor {g.anchor}  overlap={a:.2f} mm²")
