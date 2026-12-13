"""Render {default, refine, gold} for a few fixtures so I can eyeball what
'illegible' actually means — the density signals refuted the 'gold is spread'
hypothesis, so I need to look at the actual renders."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.rendering import render_schematic
from kicad_mcp.scratch_dir import scratch_dir

BASE = ROOT / "tests/datasets/hand_authored_references"
OUT = ROOT / "renders/density-probe-20260530"
OUT.mkdir(parents=True, exist_ok=True)

FIXTURES = ["four_sided_chip", "bq25622_charger", "mcu_quad_decoupling",
            "signal_bus_crossing"]


def emit(res):
    out = scratch_dir(prefix="render_triples_") / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return out


for fx in FIXTURES:
    spec = json.loads((BASE / fx / "spec.json").read_text())
    render_schematic(str(emit(run_on_spec(spec))), str(OUT / f"{fx}_default.png"), dpi=150)
    render_schematic(str(emit(run_on_spec(spec, power_glyph_refine=True))),
                     str(OUT / f"{fx}_refine.png"), dpi=150)
    gold = BASE / fx / "hand_wired.kicad_sch"
    if gold.exists():
        render_schematic(str(gold), str(OUT / f"{fx}_gold.png"), dpi=150)
    print(f"rendered {fx}")
print(f"\nWROTE {OUT}")
