"""Reproducible full-bq assembly from the constructive motif library.

Prior bq builds were ephemeral heredocs (see CONCLUSIONS) — this captures the
assembly so the dense-edge work has a fixed baseline to measure against.

    cd kicad_mcp && .venv/bin/python ../experiments/greenfield_sch/build_bq.py [label]

Emits the schematic, runs BOTH gates (geometry + ERC/netlist), prints the
scorecard, and points at the PNG to open.
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.ir import Geometry
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.verification import golden

from harness import measure, electrical
from motifs import (snap_parts_to_grid, twin_pullup, indicator_chain, gnd_pin_glyph,
                    no_connects, destack_pwr_flags)
from placer import place_decoupling

RENDERS = Path(__file__).resolve().parent / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

# bq right/left edge appendage map (from the spec nets).
DECAPS = [("C1", "18", "VBUS"), ("C2", "18", "VBUS"), ("C3", "17", "PMID"),
          ("C4", "9", "SYS"), ("C5", "2", "REGN")]
TWIN = [("R1", "13", "SCL"), ("R2", "12", "SDA")]          # I2C pull-ups -> +3V3
INDIC = ("R3", "D1", "U1", "10", "STAT_DRV")               # r, led, ic, stat_pin, mid_net
GND_PIN = "15"
NC_PINS = ["1", "3", "4", "5", "6", "7", "8", "11", "14", "16"]


def build(assemble):
    """assemble(geom, parts, catalog) places every appendage; returns geom/parts/catalog."""
    spec = golden.load_spec("bq25622_charger")
    ls = spec.get("_lib_symbols", {})
    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, ls)
    parts = {p.ref: p for p in circ.parts}
    # Single-IC subsystem: fold the spec's separate "led" group (D1/R3 STAT
    # indicator) into the charger so serialize draws ONE box, not two overlapping
    # ones. The indicator is functionally part of the charger.
    from dataclasses import replace as _replace
    sub = parts["U1"].subsystem
    for r in list(parts):
        if parts[r].subsystem != sub:
            parts[r] = _replace(parts[r], subsystem=sub)
    snap_parts_to_grid(parts)
    geom = Geometry(sheet="/")
    for r in parts:
        geom.part_poses[r] = (tuple(parts[r].at_mm), parts[r].rotation_deg)
    assemble(geom, parts, cat)
    destack_pwr_flags(geom, parts, cat)
    return geom, parts, cat, spec


def assemble_baseline(geom, parts, cat):
    """The all-wired baseline: decaps fan-out, twin pull-up rises above I2C pins,
    indicator dropped below STAT — every appendage at its own pin's edge."""
    place_decoupling(geom, parts, cat, "U1", DECAPS)
    twin_pullup(geom, parts, cat, "U1", TWIN, "+3V3")
    r, led, ic, pin, mid = INDIC
    indicator_chain(geom, parts, cat, r, led, ic, pin, "+3V3", "GND", mid, tap_drop=10.16)
    gnd_pin_glyph(geom, parts, cat, "U1", GND_PIN, "GND")
    no_connects(geom, parts, cat, "U1", NC_PINS)


def assemble_spread(geom, parts, cat):
    """Wired 2D spreader: power decaps stay AT their pins (near lane); the I2C twin
    pull-up moves to an OUTER x-lane at its own pin height (no climbing into the
    decap band); the STAT indicator drops below the IC. Everything force-wired."""
    # min_spacing DERIVED (placer.motif_footprint): each cap's measured radial
    # footprint + one-grid clearance fans the 3 caps on adjacent power pins
    # (VBUS pin18 x2, PMID pin17) so their rail labels / GND glyphs don't land on
    # neighbours. Was a hand-swept 8.89 magic constant; now first-principles.
    place_decoupling(geom, parts, cat, "U1", DECAPS)
    # outer lane: DERIVED from the placed power-decap fan extent (no magic gap), so
    # the signal column clears the decaps on any IC. small rise keeps Rs at I2C band.
    from spreader import signal_lane_x
    from kicad_mcp.authoring.sch.geometry import pin_outward_unit
    o = pin_outward_unit(parts["U1"], TWIN[0][1], cat)
    lane = signal_lane_x(parts, cat, "U1", o, consider=[c[0] for c in DECAPS])
    twin_pullup(geom, parts, cat, "U1", TWIN, "+3V3", base_x=lane, rise=5.08)
    r, led, ic, pin, mid = INDIC
    indicator_chain(geom, parts, cat, r, led, ic, pin, "+3V3", "GND", mid, tap_drop=12.7)
    gnd_pin_glyph(geom, parts, cat, "U1", GND_PIN, "GND")
    no_connects(geom, parts, cat, "U1", NC_PINS)


def run(assemble, label):
    geom, parts, cat, spec = build(assemble)
    out = RENDERS / label
    out.mkdir(parents=True, exist_ok=True)
    sch = out / "p.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **SER_KW))
    m = measure(sch, parse_spec(spec, strict=False), out, "p")
    e = electrical(sch, spec, out, "p")
    print(f"\n=== {label}")
    print(f"  GEOM lex={m['lex']}  n_defects={m['n_defects']}")
    for k, n in sorted(m["defects"].items()):
        tier = k.split(":")[0]
        mark = " <<<" if tier in ("lethal", "hard") else ""
        print(f"        {k} x{n}{mark}")
    print(f"  ELEC ok={e['ok']}  shorts={e['shorts']} unconnected={e['unconnected']} "
          f"offgrid={e['offgrid']} netlist_ok={e['netlist_ok']}")
    if e["real_bridges"]:
        print(f"        real_bridges={e['real_bridges']}")
    if not e["netlist_ok"]:
        print(f"        netlist_diff={e['netlist_diff']}")
    print(f"  PNG: {m['png']}")
    return m, e


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    mode = sys.argv[2] if len(sys.argv) > 2 else "spread"
    fn = {"baseline": assemble_baseline, "spread": assemble_spread}[mode]
    run(fn, f"{lbl}-BQ-{mode}")
