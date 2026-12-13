#!/usr/bin/env python3
"""Diagnose the pre-existing pin_not_connected ERC errors on crystal_rotated +
dual_ldo: which pin floats, its net, its world coord, and what geometry is there."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kicad_mcp.authoring.pcb_writer import parse_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.cli import KiCadCli  # noqa: E402
from kicad_mcp.scratch_dir import scratch_dir  # noqa: E402

FX = REPO / "tests" / "datasets" / "hand_authored_references"
cli = KiCadCli()


def _near(a, b, tol=0.05):
    return abs(a[0] - b[0]) < tol and abs(a[1] - b[1]) < tol


def pin_world(part, pad, catalog):
    from kicad_mcp.authoring.sch_gd.glue import pin_world_position
    try:
        return pin_world_position(part, pad, catalog)
    except Exception as e:
        return f"ERR {e}"


for name in ("crystal_rotated", "dual_ldo_power_tree"):
    spec = json.loads((FX / name / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    res = run_on_spec(spec)
    parts = res.parts
    catalog = res.catalog
    # net membership
    net_of = {}
    for n in circuit.nets:
        for r, pad in n.nodes:
            net_of[(r, pad)] = n.name
    out = scratch_dir(prefix="diag_floating_") / f"{name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    d = cli.erc(out).to_dict()
    print("=" * 90)
    print(f"FIXTURE {name}")
    we = [(w.a, w.b, w.net) for w in res.geometry.wires]
    labels = [(l.at, l.net) for l in res.geometry.labels]
    psyms = [(p.sym_at or p.at, p.net, p.stub) for p in res.geometry.power_symbols]
    for sh in d.get("report", {}).get("sheets", []):
        for v in sh.get("violations", []):
            if v.get("severity") != "error":
                continue
            it = v.get("items", [{}])[0]
            desc = it.get("description", "")
            print(f"\n  ERC {v.get('type')}: {desc}")
            # parse "Symbol <REF> Pin <N>"
            toks = desc.split()
            ref = toks[1] if len(toks) > 1 else None
            part = parts.get(ref)
            if part is None:
                print("    (no part for ref)"); continue
            # which pads of this ref + their nets + world coords + nearby geometry
            for (r, pad), net in sorted(net_of.items()):
                if r != ref:
                    continue
                wp = pin_world(part, pad, catalog)
                # geometry touching this pin coord
                touch = []
                if isinstance(wp, tuple):
                    for a, b, nn in we:
                        if _near(a, wp) or _near(b, wp):
                            touch.append(f"wire[{nn}]")
                    for at, nn in labels:
                        if _near(at, wp):
                            touch.append(f"label[{nn}]")
                    for at, nn, stub in psyms:
                        if _near(at, wp) or any(_near(s, wp) for s in stub):
                            touch.append(f"pwr[{nn}]")
                print(f"    {ref}.{pad} net={net:<8} world={wp} touched_by={touch or 'NOTHING'}")
