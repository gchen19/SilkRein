"""Corpus-growth probe #4: crystal_load_caps (Conn_01x08 MCU stand-in).

The first fixture that needs the NEW `crystal_load_caps` motif — a crystal between
two adjacent OSC pins with a load cap on each leg to GND, drawn as the conventional
balanced oscillator block. Cvcc decouples the VCC pin separately (it must NOT read as
part of the tight oscillator cluster — README taste rule #4).

    cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_crystal.py [label]
"""
from __future__ import annotations

import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.ir import Geometry
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.verification import golden

from kicad_mcp.authoring.sch.geometry import pin_world_position, pin_outward_unit

from harness import measure, electrical, CORPUS
from motifs import (snap_parts_to_grid, crystal_load_caps, rail_marker,
                    no_connects, gnd_pin_glyph, destack_pwr_flags, _snap, _snap_pt)
from placer import _bulk_cap

RENDERS = Path(__file__).resolve().parent / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

# U1 = Conn_01x08 MCU stand-in. Pin 1=VCC, 5=OSC_IN (XTAL1), 6=OSC_OUT (XTAL2), 8=GND.
# Pins 2,3,4,7 unused (no-connects). The oscillator cluster (Y1 + Cl1 + Cl2) is tight on
# pins 5/6; Cvcc decouples pin 1 separately, above the cluster.


def assemble(geom, parts, cat):
    # spread=12.7 lifts the top load cap (Cl1) just ABOVE pin 1: pin 1 (VCC) is the
    # topmost pin, so without a cap body above it, pin 1's VCC glyph would sit at the
    # subsystem box's top edge and poke into the auto-drawn title strip
    # (label_over_annotation). A cap body topping the box gives the title its headroom.
    crystal_load_caps(geom, parts, cat, "Y1", "Cl1", "Cl2", "U1",
                      "5", "6", "XTAL1", "XTAL2", "GND", spread=12.7)
    # Cvcc decouples VCC (pin 1). Force-wiring it onto pin 1 drops it right on top of
    # the oscillator cluster; the gold instead separates it (README rule #4) — a VCC
    # rail marker on pin 1 + a standalone Cvcc far left, tied by net name. Place it well
    # left of the load caps so the oscillator's tight grouping reads as intentional.
    p1 = _snap_pt(pin_world_position(parts["U1"], "1", cat))
    o = pin_outward_unit(parts["U1"], "1", cat)
    # VCC glyph on pin 1 points OUTWARD (left), NOT up: pin 1 is the topmost pin, so an
    # up-pointing glyph pokes into the subsystem box's top title strip (label_over_annotation).
    from motifs import _glyph_rotation_along
    from kicad_mcp.authoring.sch_gd.ir import PowerSym
    geom.power_symbols.append(PowerSym(at=p1, net="VCC", outward=o,
                                       rotation=_glyph_rotation_along("VCC", o)))
    # Cvcc sits LOWER than pin 1 (cluster mid-height): it's the leftmost part, so its
    # up-pointing VCC glyph would clip the box's top title strip if placed level with pin 1.
    cv = (_snap(p1[0] + o[0] * 31.75), _snap(p1[1] + 13.97))
    _bulk_cap(geom, parts, cat, "Cvcc", cv, "VCC", "GND")
    no_connects(geom, parts, cat, "U1", ["2", "3", "4", "7"])
    gnd_pin_glyph(geom, parts, cat, "U1", "8", "GND")         # pin 8 GND glyph, down


def build():
    spec = golden.load_spec("crystal_load_caps")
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
    gold_src = CORPUS / "crystal_load_caps" / "hand_wired.kicad_sch"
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
    run(f"{lbl}-crystal")
