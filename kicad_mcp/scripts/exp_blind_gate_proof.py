#!/usr/bin/env python3
"""EXP-B2: prove the blind gate CANNOT distinguish the better layout.

For each fixture where a lever produced an honest win, compare:
  - res.score (the BLIND light-pool gate the pipeline actually uses) lever off vs on
  - the HONEST serialized score lever off vs on
If the blind gate is identical while the honest score differs, the gate is
provably incapable of selecting the better layout -> the lever was disabled for a
defect the gate can't see. That is the mechanism behind 'hit or miss'.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kicad_mcp.authoring.pcb_writer import parse_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_schematic  # noqa: E402

FX = REPO / "tests" / "datasets" / "hand_authored_references"
CASES = [
    ("bq25622_charger", "power_avoid_wires"),
    ("dual_ldo_power_tree", "power_avoid_wires"),
    ("mcu_quad_decoupling", "decap_anchor"),
    ("opamp_inverter", "align_decaps"),
]


def honest(res, circuit):
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "c.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                          driven_power_nets=res.driven_power_nets)
        return score_schematic(out, spec=circuit, detect_net_merge=True).lex_tuple()


print(f"{'fixture':<22} {'lever':<22} {'BLIND gate off/on':<28} {'HONEST off/on':<24} verdict")
print("-" * 110)
for name, lever in CASES:
    spec = json.loads((FX / name / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    off = run_on_spec(spec, **{lever: False})
    on = run_on_spec(spec, **{lever: True})
    blind_off = off.score.lex_tuple()
    blind_on = on.score.lex_tuple()
    h_off = honest(off, circuit)
    h_on = honest(on, circuit)
    blind_same = blind_off == blind_on
    honest_better = (h_on[0], h_on[1], h_on[2] + h_on[3]) < (h_off[0], h_off[1], h_off[2] + h_off[3])
    verdict = ("GATE BLIND TO WIN" if blind_same and honest_better
               else "gate sees a diff" if not blind_same
               else "no honest win")
    print(f"{name:<22} {lever:<22} {str(blind_off)+' / '+str(blind_on):<28} "
          f"{str(h_off)+' / '+str(h_on):<24} {verdict}")
