"""Render all 8 hand-authored fixtures × {default, refine, gold} to a
date-stamped folder for eyeballing (session-3, post honest-metric commit)."""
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
OUT = ROOT / "renders/sch-gd-session3-20260530"
OUT.mkdir(parents=True, exist_ok=True)

FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]


def emit(res):
    out = scratch_dir(prefix="render_all8_session3_") / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return out


for fx in FIXTURES:
    spec = json.loads((BASE / fx / "spec.json").read_text())
    render_schematic(str(emit(run_on_spec(spec))),
                     str(OUT / f"{fx}_default.png"), dpi=150)
    render_schematic(str(emit(run_on_spec(spec, power_glyph_refine=True))),
                     str(OUT / f"{fx}_refine.png"), dpi=150)
    gold = BASE / fx / "hand_wired.kicad_sch"
    if gold.exists():
        render_schematic(str(gold), str(OUT / f"{fx}_gold.png"), dpi=150)
    print(f"rendered {fx}")
print(f"\nWROTE {OUT}")
