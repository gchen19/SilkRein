"""Generalization PROBE: assemble mcu_quad_decoupling from the existing motif
library, to test whether the constructive approach (built/proven on bq's QFN)
transfers to a DIFFERENT part class — a tall single-row Conn_01x33 "MCU" with
all 33 pins on one side, 4 spread-out VDD decaps, a net-level bulk cap (no IC
pin), and two far-apart pull-ups.

    cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_mcu.py [label]

Reports the constructive lex + ELEC vs the hand-wired GOLD. Findings, not a
commitment to clean it — the point is to learn which motifs cover this and
where the gaps are.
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

from harness import measure, electrical, CORPUS
from motifs import snap_parts_to_grid, destack_pwr_flags
from placer import place_bridge_decoupling, place_pull_resistors

RENDERS = Path(__file__).resolve().parent / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

# Connector decoupling: each cap BRIDGES its VDD pin and the nearest IC GND pin
# (place_bridge_decoupling auto-pairs). Cbulk has NO IC pin → power_pin=None parks
# it on the first VDD pin, where it claims the next-nearest free GND pin. The GND
# pins are consumed by the bridges, so no separate per-pin GND glyph is needed.
DECAPS = [("C1", "4", "VDD"), ("Cbulk", None, "VDD"), ("C2", "12", "VDD"),
          ("C3", "20", "VDD"), ("C4", "28", "VDD")]
GND_PINS = ["1", "3", "11", "19", "27"]
# Pull resistors on the end signal pins (nRESET pin 2, BOOT0 pin 32 — both pull UP to
# VDD here; a pull-DOWN would just name GND as the rail). Drawn VERTICALLY (rail up),
# the conventional orientation; place_pull_resistors derives each shift direction from
# the nearest decap, so no hand-set offsets.
PULLUPS = [("R1", "2", "VDD", "nRESET"), ("R2", "32", "VDD", "BOOT0")]
CAPS = [c[0] for c in DECAPS]


def assemble(geom, parts, cat):
    place_bridge_decoupling(geom, parts, cat, "U1", DECAPS, GND_PINS)
    # Vertical pull-ups (rail UP) — the conventional drawing the hand-ref + i2c bank
    # use, and what the user asked for. The auto-shift moves nRESET (near the top) up
    # and BOOT0 (near the bottom) down, off their neighbouring decaps' rail glyphs.
    place_pull_resistors(geom, parts, cat, "U1", PULLUPS, CAPS, orientation="vertical")


def build():
    spec = golden.load_spec("mcu_quad_decoupling")
    ls = spec.get("_lib_symbols", {})
    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, ls)
    parts = {p.ref: p for p in circ.parts}
    snap_parts_to_grid(parts)
    geom = Geometry(sheet="/")
    for r in parts:
        geom.part_poses[r] = (tuple(parts[r].at_mm), parts[r].rotation_deg)
    assemble(geom, parts, cat)
    destack_pwr_flags(geom, parts, cat)   # offset each net's PWR_FLAG off its glyph
    return geom, parts, cat, spec


def run(label):
    geom, parts, cat, spec = build()
    out = RENDERS / label
    out.mkdir(parents=True, exist_ok=True)
    sch = out / "p.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **SER_KW))
    m = measure(sch, parse_spec(spec, strict=False), out, "p")
    e = electrical(sch, spec, out, "p")

    # Gold for comparison.
    gold_src = CORPUS / "mcu_quad_decoupling" / "hand_wired.kicad_sch"
    gold_sch = out / "gold.kicad_sch"
    shutil.copyfile(gold_src, gold_sch)
    gm = measure(gold_sch, parse_spec(spec, strict=False), out, "gold")

    print(f"\n=== {label}")
    print(f"  CONSTRUCTIVE lex={m['lex']}  n_defects={m['n_defects']}")
    for k, n in sorted(m["defects"].items()):
        mark = " <<<" if k.split(":")[0] in ("lethal", "hard") else ""
        print(f"        {k} x{n}{mark}")
    print(f"  ELEC ok={e['ok']}  shorts={e['shorts']} unconnected={e['unconnected']} "
          f"offgrid={e['offgrid']} netlist_ok={e['netlist_ok']}")
    if not e["netlist_ok"]:
        print(f"        netlist_diff={e['netlist_diff']}")
    print(f"  GOLD lex={gm['lex']}  n_defects={gm['n_defects']}")
    print(f"  PNG:  {m['png']}\n  GOLD: {gm['png']}")
    return m, e, gm


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(f"{lbl}-MCU")
