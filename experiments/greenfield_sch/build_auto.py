"""Run the AUTOMATED builder (auto.py) on a corpus fixture — no hand-coded build script.

    cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_auto.py <fixture> [label] [radial|vertical]

Recognises motifs from the spec graph, places them, gates on netlist == spec + ERC + geometry,
and renders. Prints the recogniser's unhandled list so coverage is explicit.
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
from motifs import snap_parts_to_grid, destack_pwr_flags
from auto import auto_build, auto_build_best

RENDERS = Path(__file__).resolve().parent / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)


def _load_spec(fixture):
    """Corpus fixtures load from the gold registry; AUTHORED specs (no gold) expose a
    make_spec() in their build_<name>.py — e.g. the multi-IC power tree."""
    if fixture == "powertree":
        from build_powertree import make_spec
        return make_spec()
    if fixture == "rail_anode_led":
        from build_rail_anode import make_spec
        return make_spec()
    return golden.load_spec(fixture)


def run(fixture, label, orientation):
    spec = _load_spec(fixture)
    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, spec.get("_lib_symbols", {}))
    # auto_build_best does the single-anchor fold + the spread/no-spread MEASURE-AND-CHOOSE
    # internally (it builds both ways and keeps the lower production lex), so the density
    # spread is used only where it is measured to win.
    geom, parts, unhandled, used_spread = auto_build_best(
        spec, cat, orientation=orientation, ser_kw=SER_KW)

    out = RENDERS / label
    out.mkdir(parents=True, exist_ok=True)
    sch = out / "p.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **SER_KW))
    m = measure(sch, parse_spec(spec, strict=False), out, "p")
    e = electrical(sch, spec, out, "p")
    print(f"\n=== {fixture}  ({orientation})  -> {label}")
    print(f"  AUTO lex={m['lex']}  n_defects={m['n_defects']}")
    for k, n in sorted(m["defects"].items()):
        mark = " <<<" if k.split(":")[0] in ("lethal", "hard") else ""
        print(f"        {k} x{n}{mark}")
    print(f"  ELEC ok={e['ok']}  shorts={e['shorts']} unconnected={e['unconnected']} "
          f"offgrid={e['offgrid']} netlist_ok={e['netlist_ok']}")
    if not e["netlist_ok"]:
        print(f"        netlist_diff={e['netlist_diff']}")
    print(f"  UNHANDLED by recogniser: {unhandled or 'none'}")
    print(f"  density spread chosen: {used_spread}")
    # SEMANTIC / convention oracle — the checks the geometric lex + ERC are BLIND to
    # (a decap on a feedback/control pin, a doubled wire). Reported on EVERY build so a
    # convention defect can't hide behind a clean lex (see oracle.py).
    from oracle import semantic_check
    from auto import analyze
    sem = semantic_check(analyze(spec, parts, cat)[0], geom, parts, cat)
    print(f"  SEMANTIC (convention oracle): {sem['n']} violation(s){'  <<<' if sem['n'] else ''}")
    for v in sem["violations"]:
        print(f"        {v['rule']}: {v['detail']}")
    m["semantic"] = sem
    print(f"  PNG:  {m['png']}")
    return m, e, unhandled


if __name__ == "__main__":
    fx = sys.argv[1] if len(sys.argv) > 1 else "i2c_bidir_ports"
    lbl = sys.argv[2] if len(sys.argv) > 2 else datetime.now().strftime("%Y%m%d-%H%M%S")
    orient = sys.argv[3] if len(sys.argv) > 3 else "radial"
    run(fx, f"{lbl}-auto-{fx}", orient)
