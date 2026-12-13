"""Render the FINAL committed enforcement state (513226e): run_on_spec (the
selector-driven production output) vs gold, for all 8 fixtures, to a fresh
date-stamped folder. Reports the scoped wire-on-pin rake + crossing per fixture
so the renders can be reviewed against the LETHAL=0 claim."""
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
from kicad_mcp.rendering import render_schematic
from kicad_mcp.scratch_dir import scratch_dir

BASE = ROOT / "tests/datasets/hand_authored_references"
OUT = ROOT / "renders/sch-gd-final-enforcement-20260602"
OUT.mkdir(parents=True, exist_ok=True)

FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]

for fx in FIXTURES:
    spec = json.loads((BASE / fx / "spec.json").read_text())
    pick = _select_lever_combo(spec)
    res = run_on_spec(spec)
    out = scratch_dir(prefix="render_final_enforcement_") / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    rep = detect_wire_hygiene(out)
    xnet = wire_cross_different_net([(w.a, w.b, w.net) for w in res.geometry.wires])
    render_schematic(str(out), str(OUT / f"{fx}_current.png"), dpi=150)
    gold = BASE / fx / "hand_wired.kicad_sch"
    if gold.exists():
        render_schematic(str(gold), str(OUT / f"{fx}_gold.png"), dpi=150)
    print(f"{fx:<22} pick={str(pick):<40} rake={rep.wire_over_pin_stub} "
          f"wwx={rep.wire_wire_crossing} xnet={xnet}", flush=True)
print(f"\nWROTE {OUT}")
