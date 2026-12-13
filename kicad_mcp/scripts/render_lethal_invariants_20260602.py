"""Render all 8 hand-authored fixtures {current-emit (Pareto wire-hygiene guard),
gold} to a date-stamped folder for eyeballing the LETHAL wire-invariants work
(session-10): detector scoped to multi-pin ICs + per-pass Pareto hygiene guard
(commit 189e28f). Focus: bq25622 (9 residual IC-column rakes = SDA bus) and
opamp_inverter (3) vs the otherwise-clean corpus, vs the gold references."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import detect_wire_hygiene
from kicad_mcp.rendering import render_schematic
from kicad_mcp.scratch_dir import scratch_dir

BASE = ROOT / "tests/datasets/hand_authored_references"
OUT = ROOT / "renders/sch-gd-lethal-invariants-20260602"
OUT.mkdir(parents=True, exist_ok=True)

FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]


def emit(res):
    out = scratch_dir(prefix="render_lethal_invariants_") / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return out


for fx in FIXTURES:
    spec = json.loads((BASE / fx / "spec.json").read_text())
    sch = emit(run_on_spec(spec))
    rep = detect_wire_hygiene(sch)
    render_schematic(str(sch), str(OUT / f"{fx}_current.png"), dpi=150)
    gold = BASE / fx / "hand_wired.kicad_sch"
    if gold.exists():
        grep = detect_wire_hygiene(gold)
        render_schematic(str(gold), str(OUT / f"{fx}_gold.png"), dpi=150)
        gtxt = f"  gold pin_stub={grep.wire_over_pin_stub} cross={grep.wire_cross}"
    else:
        gtxt = ""
    print(f"rendered {fx}: current pin_stub={rep.wire_over_pin_stub} "
          f"wire_cross={rep.wire_cross} through_body={rep.wire_through_body} "
          f"on_body={rep.wire_on_body}{gtxt}", flush=True)
print(f"\nWROTE {OUT}")
