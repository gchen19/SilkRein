"""SR-1050 — the placer keeps every movable part (and its snapped decouplers)
inside an explicit board outline.

The repro is toy T4 of SR-1045 (``which_edge``): a 36×24 mm outline, two
connectors locked at the left/right edges through the constraints sidecar,
an SOIC-8 with a decoupler on pin 1 and one on pin 8. Before the fix:

* the cluster packed at the top-left margin, the decap snapped OUTWARD of
  pin 1 and landed centred on the board edge (``off_board_parts: 1``, and 2×
  ``copper_edge_clearance`` + 2 unconnected after routing);
* holding only the cap let the legalizer carry the IC off instead (U1 at
  y = −3), and holding both wedged the IC between the outline and the locked
  connector — ``_escape_wedged`` threw it 12 mm sideways, leaving the cap
  behind at 12.9 mm from the pin it decouples.

After: every movable part carries the outline as a keep-in region, a push
that would escape goes to the free partner, and a wedged IC gets its
decouplers re-snapped. The gold corpus (9 default builds) is byte-identical
— the change only fires on boards that used to escape.
"""
from __future__ import annotations

import json
import math

from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.footprint_geom import pad_world_positions
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.constraints import load_constraints

_HDR2 = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"

SPEC = {
    "board": {"layers": 2, "size_mm": [36.0, 24.0]},
    "parts": [
        {"ref": "J1", "value": "VIN_IN", "footprint": _HDR2, "role": "connector"},
        {"ref": "J2", "value": "VOUT_OUT", "footprint": _HDR2, "role": "connector"},
        {"ref": "U1", "value": "TOYREG", "footprint": "SOIC-8"},
        {"ref": "C1", "value": "10u", "footprint": "0805", "decouples": "U1.1"},
        {"ref": "C2", "value": "10u", "footprint": "0805", "decouples": "U1.8"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["J1", "1"], ["U1", "1"], ["C1", "1"]],
         "direction": "in", "driver": "J1/1"},
        {"name": "VOUT", "nodes": [["U1", "8"], ["C2", "1"], ["J2", "1"]],
         "direction": "out", "driver": "U1/8"},
        {"name": "GND", "nodes": [["J1", "2"], ["J2", "2"], ["U1", "4"], ["U1", "5"],
                                  ["C1", "2"], ["C2", "2"]]},
    ],
}
LOCKS = [{"ref": "J1", "x_mm": 3.0, "y_mm": 12.0, "rotation_deg": 0.0, "lock": True},
         {"ref": "J2", "x_mm": 33.0, "y_mm": 12.0, "rotation_deg": 0.0, "lock": True}]


def _place(tmp_path):
    side = tmp_path / "t4.constraints.json"
    side.write_text(json.dumps({"version": 1, "fixed": LOCKS}))
    circuit = parse_spec(SPEC, strict=True)
    return circuit, place_board(circuit, constraints=load_constraints(side))


def test_decoupler_and_ic_stay_inside_the_explicit_outline(tmp_path):
    _, res = _place(tmp_path)
    assert res.score.lex_tuple() == (0, 0, 0, 0), res.score.to_dict()["violations"]
    x0, y0, x1, y1 = res.outline_bbox
    for ref, (x, y) in res.positions.items():
        assert x0 <= x <= x1 and y0 <= y <= y1, f"{ref} centre {x, y} outside {res.outline_bbox}"
    # the locks held
    assert res.positions["J1"] == (3.0, 12.0) and res.positions["J2"] == (33.0, 12.0)


def test_decouplers_follow_a_wedged_ic(tmp_path):
    """The IC is wedged (top edge above, locked J1 below) and thrown clear;
    its decouplers must be re-snapped to it, not left at the old edge."""
    circuit, res = _place(tmp_path)
    by = {p.ref: p for p in circuit.parts}

    def pad(ref, num):
        p = by[ref]
        return pad_world_positions(p, at=res.positions[ref],
                                   rot_deg=res.rotations.get(ref, p.rotation_deg))[num]

    d1 = math.dist(pad("C1", "1"), pad("U1", "1"))
    d2 = math.dist(pad("C2", "1"), pad("U1", "8"))
    assert d1 < 7.0 and d2 < 7.0, \
        f"decouplers left behind: C1→pin1 {d1:.2f} mm, C2→pin8 {d2:.2f} mm"
