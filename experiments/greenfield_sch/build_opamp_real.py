"""Corpus-growth probe #7: opamp_inverter with a REAL named op-amp symbol (LM358).

The spec stubs U1 as a Conn_01x08 (value "LM358"). Here we build it with the REAL
`Amplifier_Operational:LM358` symbol. LM358 is a DERIVED symbol (`(extends "LM2904")`)
and a multi-UNIT one: unit 1 = amp A (1=OUT, 2=−/NINV, 3=+/PINV), unit 2 = amp B
(5,6,7 — unused), unit 3 = the shared power pins (4=V−, 8=V+).

The catalog now resolves `(extends …)` natively — it embeds the LM2904 parent into the
sheet's `(lib_symbols)` and inherits the parent's per-unit pins — and the emitter is
multi-unit aware (`PartSpec.unit` → `(unit N)` + only that unit's pins). So the op-amp
recogniser places the SHARED SUPPLY unit (unit 3) as its OWN `(symbol …)` carrying U1's
reference and bypasses V± there, with a PWR_FLAG driving each supply rail. No
experiment-layer symbol surgery.

Before this fix the emitter hard-coded `(unit 1)`, dropping V± entirely
(`power_pin_not_driven` + a truncated netlist); the historical workaround folded the
symbol to a single unit (`fold_to_single_unit`, recorded in git history).

    cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_opamp_real.py [label]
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
from kicad_mcp.authoring.sch_gd.ir import Geometry
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.verification import golden

from harness import measure, electrical, CORPUS
from motifs import snap_parts_to_grid, destack_pwr_flags

RENDERS = Path(__file__).resolve().parent / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

REAL_OPAMP = "Amplifier_Operational:LM358"


def load_real_spec():
    """opamp_inverter spec with U1 swapped to the real, multi-unit LM358 symbol."""
    spec = copy.deepcopy(golden.load_spec("opamp_inverter"))
    for p in spec["parts"]:
        if p["ref"] == "U1":
            p["symbol"] = REAL_OPAMP
    return spec


def build():
    from auto import auto_build
    spec = load_real_spec()
    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circ.parts}
    snap_parts_to_grid(parts)
    geom = Geometry(sheet="/")
    for r in parts:
        geom.part_poses[r] = (tuple(parts[r].at_mm), parts[r].rotation_deg)
    unhandled = auto_build(spec, parts, cat, geom)
    destack_pwr_flags(geom, parts, cat)
    return geom, parts, cat, spec, unhandled


def run(label):
    geom, parts, cat, spec, unhandled = build()
    out = RENDERS / label
    out.mkdir(parents=True, exist_ok=True)
    sch = out / "p.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **SER_KW))
    m = measure(sch, parse_spec(spec, strict=False), out, "p")
    e = electrical(sch, spec, out, "p")
    gold_src = CORPUS / "opamp_inverter" / "hand_wired.kicad_sch"
    if gold_src.exists():
        shutil.copyfile(gold_src, out / "gold.kicad_sch")
    print(f"\n=== {label}  (REAL LM358, auto recogniser)")
    print(f"  CONSTRUCTIVE lex={m['lex']}  n_defects={m['n_defects']}")
    for k, n in sorted(m["defects"].items()):
        mark = " <<<" if k.split(":")[0] in ("lethal", "hard") else ""
        print(f"        {k} x{n}{mark}")
    print(f"  ELEC ok={e['ok']}  shorts={e['shorts']} unconnected={e['unconnected']} "
          f"offgrid={e['offgrid']} netlist_ok={e['netlist_ok']}")
    if not e["netlist_ok"]:
        print(f"        netlist_diff={e['netlist_diff']}")
    print(f"  UNHANDLED by recogniser: {unhandled or 'none'}")
    print(f"  PNG:  {m['png']}")
    return m, e, unhandled


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(f"{lbl}-opamp-real")
