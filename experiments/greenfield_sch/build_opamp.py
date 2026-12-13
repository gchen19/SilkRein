"""Corpus-growth probe #5: opamp_inverter (LM358 as Conn_01x08).

The second corpus-growth target — needs the NEW `opamp_inv_feedback` motif (Rin in
series to the inverting node, Rf feeding OUT back to NINV — the classic inverting-amp
feedback loop), a topology none of the existing motifs cover. Plus V+/V- decouplers and
the V_IN / PINV / OUT ports.

    cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_opamp.py [label]
"""
from __future__ import annotations

import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch.geometry import pin_world_position, pin_outward_unit

from harness import measure, electrical, CORPUS
from motifs import (snap_parts_to_grid, opamp_inv_feedback, decap_vertical,
                    no_connects, destack_pwr_flags, _snap_pt)

RENDERS = Path(__file__).resolve().parent / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

# U1 = LM358 (Conn_01x08): 1=OUT, 2=NINV(−), 3=PINV(+), 4=V−, 8=V+. Pins 5,6,7 unused.
# Inverting amp: V_IN → Rin → NINV node ← Rf ← OUT; PINV is a port; V+/V− decoupled.


def assemble(geom, parts, cat):
    opamp_inv_feedback(geom, parts, cat, "U1", "1", "2", "Rin", "Rf",
                       "V_IN", "NINV", "OUT")
    # Supply decouplers hang DOWN off the supply pins (vertical, rail up / GND down) so
    # they clear the feedback-resistor rows above (a radial cap sits on the NINV row and
    # its GND glyph collides with Rin's value text).
    # Cvn (V−, pin 4) has the NC pins 5-7 BELOW it, so it hangs in a far-left column to
    # clear them (the gold's 12.7 mm gap); Cvp (V+, pin 8) is the bottom pin with nothing
    # below, so it tucks in tighter.
    decap_vertical(geom, parts, cat, "Cvn", "U1", "4", "V-", "GND", gap=11.43)
    decap_vertical(geom, parts, cat, "Cvp", "U1", "8", "V+", "GND", gap=7.62)
    # PINV (non-inverting input) exits as a port off pin 3.
    T3 = _snap_pt(pin_world_position(parts["U1"], "3", cat))
    o = pin_outward_unit(parts["U1"], "3", cat)
    pinv = (_snap_pt((T3[0] + o[0] * 5.08, T3[1])))
    from kicad_mcp.authoring.sch_gd.ir import WireSeg
    geom.wires.append(WireSeg(a=T3, b=pinv, net="PINV"))
    geom.labels.append(LabelGlyph(at=pinv, net="PINV"))
    no_connects(geom, parts, cat, "U1", ["5", "6", "7"])


def build():
    spec = golden.load_spec("opamp_inverter")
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
    gold_src = CORPUS / "opamp_inverter" / "hand_wired.kicad_sch"
    shutil.copyfile(gold_src, out / "gold.kicad_sch")
    gm = measure(out / "gold.kicad_sch", parse_spec(spec, strict=False), out, "gold")
    print(f"\n=== {label}")
    print(f"  CONSTRUCTIVE lex={m['lex']}  n_defects={m['n_defects']}")
    for k, n in sorted(m["defects"].items()):
        mark = " <<<" if k.split(":")[0] in ("lethal", "hard") else ""
        print(f"        {k} x{n}{mark}")
    print(f"  ELEC ok={e['ok']}  shorts={e['shorts']} unconnected={e['unconnected']} "
          f"offgrid={e['offgrid']} netlist_ok={e['netlist_ok']}")
    if not e["netlist_ok"]:
        print(f"        netlist_diff={e['netlist_diff']}")
    print(f"  GOLD lex={gm['lex']}")
    print(f"  PNG:  {m['png']}\n  GOLD: {gm['png']}")
    return m, e, gm


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(f"{lbl}-opamp")
