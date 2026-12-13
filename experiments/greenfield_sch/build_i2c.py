"""Generalization probe #2: i2c_bidir_ports (Conn_01x05) from the connector motifs.

Bridge decap on +3V3/GND (adjacent pins 1/2) + three pull-ups (SDA/SCL/INT on pins
3/4/5 -> +3V3). Tests whether the connector decap + auto-shifted pull-resistor placers
transfer to a SECOND connector fixture with no new code.

    cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_i2c.py [label]
"""
from __future__ import annotations

import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.ir import Geometry, PowerSym
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch.geometry import pin_world_position, pin_outward_unit

from harness import measure, electrical, CORPUS
from motifs import snap_parts_to_grid, destack_pwr_flags, _snap_pt
from placer import place_bridge_decoupling, place_pullup_bank

RENDERS = Path(__file__).resolve().parent / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

# Cdec sits on the +3V3/GND SUPPLY pins (1/2). Those two pins are adjacent to the I2C
# signal pins (3/4/5), so bridging the decap there hangs its GND glyph into the pull-up
# bank's signal lane. Instead: tuck Cdec standalone above the connector (power_pin=None),
# mark the supply pins with their own rail glyphs (+3V3 on pin 1; pin 2's GND comes from
# the bridge placer's leftover-GND pass), and fan the pull-ups below.
DECAPS = [("Cdec", None, "+3V3")]
GND_PINS = ["2"]
SUPPLY = [("1", "+3V3")]
PULLUPS = [("R1", "3", "+3V3", "SDA"), ("R2", "4", "+3V3", "SCL"),
           ("R3", "5", "+3V3", "INT")]


def assemble(geom, parts, cat):
    place_bridge_decoupling(geom, parts, cat, "U1", DECAPS, GND_PINS)
    for pin, net in SUPPLY:                       # rail glyph on the supply input pin(s)
        T = _snap_pt(pin_world_position(parts["U1"], pin, cat))
        geom.power_symbols.append(
            PowerSym(at=T, net=net, outward=pin_outward_unit(parts["U1"], pin, cat)))
    # SDA/SCL/INT pull-ups on consecutive pins 3/4/5 → fan into an outward lane.
    place_pullup_bank(geom, parts, cat, "U1",
                      [(r, p, n) for r, p, _, n in PULLUPS], "+3V3")


def build():
    spec = golden.load_spec("i2c_bidir_ports")
    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circ.parts}
    snap_parts_to_grid(parts)
    geom = Geometry(sheet="/")
    for r in parts:
        geom.part_poses[r] = (tuple(parts[r].at_mm), parts[r].rotation_deg)
    assemble(geom, parts, cat)
    destack_pwr_flags(geom, parts, cat)
    return geom, parts, cat, spec


def run(label):
    geom, parts, cat, spec = build()
    out = RENDERS / label
    out.mkdir(parents=True, exist_ok=True)
    sch = out / "p.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **SER_KW))
    m = measure(sch, parse_spec(spec, strict=False), out, "p")
    e = electrical(sch, spec, out, "p")
    gold_src = CORPUS / "i2c_bidir_ports" / "hand_wired.kicad_sch"
    shutil.copyfile(gold_src, out / "gold.kicad_sch")
    gm = measure(out / "gold.kicad_sch", parse_spec(spec, strict=False), out, "gold")
    print(f"\n=== {label}")
    print(f"  CONSTRUCTIVE lex={m['lex']}  n_defects={m['n_defects']}")
    for k, n in sorted(m["defects"].items()):
        mark = " <<<" if k.split(":")[0] in ("lethal", "hard") else ""
        print(f"        {k} x{n}{mark}")
    print(f"  ELEC ok={e['ok']}  netlist_ok={e['netlist_ok']}")
    if not e["netlist_ok"]:
        print(f"        netlist_diff={e['netlist_diff']}")
    print(f"  GOLD lex={gm['lex']}")
    print(f"  PNG:  {m['png']}\n  GOLD: {gm['png']}")
    return m, e, gm


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(f"{lbl}-i2c")
