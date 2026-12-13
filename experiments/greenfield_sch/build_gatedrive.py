"""Corpus-growth probe #6: mosfet_gate_drive — with a REAL MOSFET symbol.

The gate-driver target. The corpus spec stubs Q1 (a 2N7002) as a generic Conn_01x03; here
we build it with the REAL `Transistor_FET:Q_NMOS_GSD` symbol (gate←left, drain↑, source↓,
value 2N7002) — pin-compatible with the spec (1=G/GATE, 2=S/GND, 3=D/DRAIN). Two subsystems:
"mcu" (U1 + Cmcu decoupler) and "drive" (the low-side switch stage). Passives are already real
Device:R/C/LED.

Because Q1's symbol differs from the hand gold (which uses the connector stub), this is gated
GOLD-FREE — the Class-1 gate (netlist == spec + ERC + geometry detectors) validates correctness
without a reference. The gold is still rendered for topology eyeballing.

    cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_gatedrive.py [label]
"""
from __future__ import annotations

import copy
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch.geometry import pin_world_position, pin_outward_unit

from kicad_mcp.authoring.sch_gd.ir import PowerSym

from harness import measure, electrical, CORPUS
from motifs import (snap_parts_to_grid, nmos_low_side_switch, _vert_2pin,
                    rail_marker, destack_pwr_flags, _snap, _snap_pt)

RENDERS = Path(__file__).resolve().parent / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

REAL_MOSFET = "Transistor_FET:Q_NMOS_GSD"   # real generic N-MOSFET (value 2N7002)


def load_real_spec():
    """Spec with Q1 swapped from the Conn_01x03 stub to the real MOSFET symbol."""
    spec = copy.deepcopy(golden.load_spec("mosfet_gate_drive"))
    for p in spec["parts"]:
        if p["ref"] == "Q1":
            p["symbol"] = REAL_MOSFET
    return spec


def assemble(geom, parts, cat):
    # --- mcu subsystem: U1 + Cmcu decoupler force-wired across VCC(pin1)/GND(pin2) -------
    # Cmcu vertical to the left; its GND pin is held at pin 2's row (a cap is 7.62 mm tall but
    # the pins are 2.54 mm apart — letting the GND pin fall to its natural depth lands it on
    # pin 3 = GPIO and merges GND↔GPIO). VCC pin sits above; L-wire to pin 1, horizontal to pin 2.
    T1 = _snap_pt(pin_world_position(parts["U1"], "1", cat))   # VCC
    T2 = _snap_pt(pin_world_position(parts["U1"], "2", cat))   # GND
    cx = _snap(T2[0] - 12.7)   # well left of U1 so the cap's ref/value text clears pin 1
    c1, c2 = _vert_2pin(geom, parts, cat, "Cmcu", cx, _snap(T2[1] - 3.81), pin1_top=True)
    geom.wires.append(WireSeg(a=T1, b=(cx, T1[1]), net="VCC"))  # VCC: out then up to cap.1
    if (cx, T1[1]) != c1:
        geom.wires.append(WireSeg(a=(cx, T1[1]), b=c1, net="VCC"))
    geom.wires.append(WireSeg(a=T2, b=c2, net="GND"))          # GND: horizontal to cap.2
    geom.power_symbols.append(PowerSym(at=c1, net="VCC", outward=(0.0, -1.0)))   # VCC up
    geom.power_symbols.append(PowerSym(at=c2, net="GND", outward=(0.0, 1.0)))    # GND down
    for pin, net in (("3", "GPIO"), ("4", "SENSE")):     # GPIO/SENSE exit as ports
        T = _snap_pt(pin_world_position(parts["U1"], pin, cat))
        o = pin_outward_unit(parts["U1"], pin, cat)
        stub = (_snap(T[0] + o[0] * 8.89), T[1])         # long enough to clear the pin name
        geom.wires.append(WireSeg(a=T, b=stub, net=net))
        geom.labels.append(LabelGlyph(at=stub, net=net))
    # --- drive subsystem: low-side N-MOSFET switch stage --------------------------------
    nmos_low_side_switch(geom, parts, cat, "Q1", "Rg", "Rpd", "Rs", "D1",
                         q_center=(137.16, 101.6),
                         gpio_net="GPIO", gate_net="GATE", drain_net="DRAIN",
                         load_net="LOAD", supply_net="+12V", gnd_net="GND")


def build():
    spec = load_real_spec()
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
    gold_src = CORPUS / "mosfet_gate_drive" / "hand_wired.kicad_sch"
    shutil.copyfile(gold_src, out / "gold.kicad_sch")
    print(f"\n=== {label}")
    print(f"  CONSTRUCTIVE lex={m['lex']}  n_defects={m['n_defects']}")
    for k, n in sorted(m["defects"].items()):
        mark = " <<<" if k.split(":")[0] in ("lethal", "hard") else ""
        print(f"        {k} x{n}{mark}")
    print(f"  ELEC ok={e['ok']}  shorts={e['shorts']} unconnected={e['unconnected']} "
          f"offgrid={e['offgrid']} netlist_ok={e['netlist_ok']}")
    if not e["netlist_ok"]:
        print(f"        netlist_diff={e['netlist_diff']}")
    print(f"  (gold uses the Conn_01x03 stub — different symbol, gated gold-free)")
    print(f"  PNG:  {m['png']}")
    return m, e


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(f"{lbl}-gatedrive")
