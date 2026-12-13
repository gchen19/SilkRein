"""Generalization probe #3: regulator_with_fb_and_indicator (Conn_01x06).

The composition case — three competing fans on ONE connector edge:
  - VIN decaps C1/C2 (pins 1,3) + VOUT decaps C3/C4 (pin 6)
  - an FB voltage divider Rfb1/Rfb2 tapping FB (pin 4)  [NEW motif: fb_divider]
  - a power-good indicator Rpg + D1 off PG (pin 5)       [NEW motif: series_indicator]

Tests whether the connector motif set + two new functional motifs compose without
shoving each other into a wire crossing (the README's stated problem class).

    cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_regulator.py [label]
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
from motifs import (snap_parts_to_grid, fb_divider, series_indicator,
                    rail_marker, gnd_pin_glyph, destack_pwr_flags, _snap, _snap_pt)
from placer import _bulk_cap

RENDERS = Path(__file__).resolve().parent / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

# U1 = Conn_01x06: 1=VIN 2=GND 3=VIN 4=FB 5=PG 6=VOUT.
# Three blocks compete for the one left edge. The connector is only 6 pins (~13 mm),
# so each block gets its OWN region: VIN caps tucked ABOVE, VOUT caps BELOW, the FB
# divider in a far-left lane spanning pin 4, the PG indicator hanging down off pin 5
# in a column inboard of the FB lane (clear of the VOUT caps).


def assemble(geom, parts, cat):
    ic = parts["U1"]
    p1 = _snap_pt(pin_world_position(ic, "1", cat))
    p6 = _snap_pt(pin_world_position(ic, "6", cat))
    o = pin_outward_unit(ic, "1", cat)            # left edge: outward = (-1, 0)
    # --- VIN (pins 1, 3 = VIN; pin 2 = GND) --------------------------------------
    # Bridging two adjacent VIN pins to the single shared GND pin OVERLAPS the caps
    # (they short). Instead: rail-label the VIN pins + GND-glyph pin 2, and stand C1/C2
    # as standalone caps ABOVE the connector (VIN up / GND down), tied by net name.
    for pin in ("1", "3"):
        rail_marker(geom, _snap_pt(pin_world_position(ic, pin, cat)), "VIN", o)
    gnd_pin_glyph(geom, parts, cat, "U1", "2", "GND")
    for i, cref in enumerate(("C1", "C2")):
        center = (_snap(p1[0] + o[0] * 7.62 - i * 7.62), _snap(p1[1] - 10.16))
        _bulk_cap(geom, parts, cat, cref, center, "VIN", "GND")
    # --- VOUT (pin 6, no adjacent GND) -------------------------------------------
    # Tuck C3/C4 standalone BELOW the connector + VOUT rail-label pin 6 (tie by name);
    # a far GND would force a bridge across the FB/PG signal pins.
    rail_marker(geom, p6, "VOUT", o)
    # C3/C4 SIDE BY SIDE just below pin 6 (stacking them vertically merges C3's GND
    # glyph into C4's VOUT pin). Caps hug pin 6; the FB + PG lanes own the space further
    # left.
    for i, cref in enumerate(("C3", "C4")):
        center = (_snap(p6[0] + o[0] * 5.08 - i * 7.62), _snap(p6[1] + 7.62))
        _bulk_cap(geom, parts, cat, cref, center, "VOUT", "GND")
    # --- PG indicator off pin 5 (PG → Rpg → PGIND → D1 → GND), hanging down -------
    # Its own lane LEFT of the VOUT caps; Rpg's value text needs ~10 mm to C4's body.
    series_indicator(geom, parts, cat, "Rpg", "D1", "U1", "5", "PG", "GND", "PGIND",
                     gap=22.86)
    # --- FB divider on pin 4 (VOUT → FB → GND), far-left lane ---------------------
    fb_divider(geom, parts, cat, "Rfb1", "Rfb2", "U1", "4", "VOUT", "GND", "FB",
               gap=31.75)


def build():
    spec = golden.load_spec("regulator_with_fb_and_indicator")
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
    gold_src = CORPUS / "regulator_with_fb_and_indicator" / "hand_wired.kicad_sch"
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
    run(f"{lbl}-reg")
