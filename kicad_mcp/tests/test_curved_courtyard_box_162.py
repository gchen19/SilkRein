"""#162 — the placer's box of a part with a long arc in its courtyard, and the verdict on it.

The box took the start, the middle and the end of an arc, and a long arc reaches far past the three.
So a coin cell holder stood in a keepout, or in another part, and the build called it legal.
"""

import json
import subprocess

import pytest
from silkrein.core import sexpr
from silkrein.layout.authoring.pcb import footprint_geom as geom
from silkrein.layout.authoring.pcb.board_emit import build_pcb
from silkrein.layout.authoring.pcb.board_placer import placer_config
from silkrein.layout.authoring.pcb.floorplan.spec_part import part_of
from silkrein.parts.authoring.pcb.footprint_graphics import _graphic_local_points
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

HOLDER = "Battery:BatteryHolder_Keystone_500"
CAN = "Package_TO_SOT_THT:TO-39-4"
SNAP_IN = "Capacitor_THT:CP_Radial_D40.0mm_P10.00mm_SnapIn"
COIL = "Inductor_SMD:L_12x12mm_H8mm"
RAIL = "MountingEquipment:DINRailAdapter_3xM3_PhoenixContact_1201578"
TIE = "NetTie:NetTie-2_SMD_Pad2.0mm"


def spec(parts, keepouts=(), size=(70, 60)):
    return {
        "parts": [{"ref": r, "value": "x", **p} for r, p in parts.items()],
        "nets": [{"name": "A", "nodes": [[next(iter(parts)), "1"]]}],
        "board": {
            "size_mm": list(size),
            "keepouts": [
                {"name": f"K{i}", "rect_mm": list(r), "footprints": "not_allowed"}
                for i, r in enumerate(keepouts)
            ],
        },
    }


def kicad(board) -> set[str]:
    out = board.with_suffix(".json")
    subprocess.run(
        ["kicad-cli", "pcb", "drc", "--format", "json", "--severity-error", "-o", out, board],
        check=True,
        capture_output=True,
    )
    kinds = {"items_not_allowed", "courtyards_overlap"}
    return {v["type"] for v in json.loads(out.read_text())["violations"]} & kinds


@pytest.mark.parametrize(
    "start, mid, end, past",
    [
        # a quarter, and a half along the axes: nothing is past the three
        ((1, 0), (0.707107, 0.707107), (0, 1), []),
        ((1, 0), (0, 1), (-1, 0), []),
        # three quarters, the gap to the right below
        ((1, 0), (-0.707107, 0.707107), (0, -1), [(0, 1), (-1, 0)]),
        # a straight run
        ((0, 0), (1, 0), (2, 0), []),
    ],
)
def test_an_arc_has_the_points_it_reaches_furthest_at(start, mid, end, past):
    at = "(start {} {}) (mid {} {}) (end {} {})".format(*start, *mid, *end)
    for drawn in (f"(fp_arc {at})", f"(fp_poly (pts (arc {at})))"):
        got, _ = _graphic_local_points(sexpr.loads(drawn))
        assert got[:3] == [start, mid, end]
        assert sorted((round(x, 5), round(y, 5)) for x, y in got[3:]) == sorted(past)


@pytest.mark.parametrize("turn", [0, 90, 30])
@pytest.mark.parametrize("name", [HOLDER, CAN, "Sensor:TGS-5141", "Crystal:Crystal_HC35-U"])
def test_the_box_of_a_part_has_all_of_its_courtyard(name, turn):
    part = parse_spec(spec({"X1": {"footprint": name}})).parts[0]
    x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=(0, 0), rot_deg=turn)
    for shape in part_of(part).drawn.courts:
        a, b, c, d = shape.at(0, 0, turn).box
        assert x0 <= a + 1e-3 and y0 <= b + 1e-3 and x1 >= c - 1e-3 and y1 >= d - 1e-3


@pytest.mark.parametrize(
    "name, turn, area, legal, errors",
    [
        (HOLDER, 0, (20, 30, 40, 31), False, {"items_not_allowed"}),  # the arc is in it
        (HOLDER, 0, (20, 34, 40, 35), True, set()),
        (CAN, 0, (26.8, 15, 30, 35), False, {"items_not_allowed"}),
        (CAN, 0, (26.5, 28.9, 27.4, 29.8), True, set()),  # in a corner of its box
        (TIE, 0, (19, 24, 21, 26), False, set()),  # stricter: its pads are, it has no courtyard
        # by 0.06 mm: between two of the chords its circle is cut into
        (SNAP_IN, 0, (39.276, 39.276, 50, 49), False, {"items_not_allowed"}),
        (COIL, 45, (29.468, 20, 35, 30), False, {"items_not_allowed"}),  # by 0.05 mm, at a corner
        (COIL, 45, (29.6, 20, 35, 30), True, set()),
        # a generated footprint: its courtyard turns with it, 0.87 mm out of the box of its pads
        ("SOT-223", 45, (24.788, 15, 35, 35), False, {"items_not_allowed"}),
        ("SOT-223", 45, (25.7, 15, 35, 35), True, set()),
    ],
)
def test_the_build_judges_a_part_in_a_keepout_as_it_is_drawn(
    name, turn, area, legal, errors, tmp_path
):
    out = tmp_path / "b.kicad_pcb"
    raw = spec({"X1": {"footprint": name, "pcb_at_mm": [20, 25], "pcb_rotation_deg": turn}}, [area])
    got = build_pcb(raw, out, place_board=True)
    assert got["placement"]["legal"] is legal
    assert ("footprints_in_keepout" in got["placement"]) is not legal
    assert kicad(out) == errors


@pytest.mark.parametrize(
    "name, turn, hole, room, legal",
    [
        (COIL, 45, (33.4177, 25), 8, False),  # a corner, by 0.1 mm
        (COIL, 45, (33.7, 25), 8, True),
        (COIL, 11.25, (36.5557, 21.7069), 20, False),  # in the polygon round the circle
        (SNAP_IN, 0, (49.0979, 27.1083), 8, False),  # between two chords
        (RAIL, 0, (41.745, 29.495), 5, False),  # its courtyard on the back
    ],
)
def test_so_it_does_at_the_keep_out_of_a_mounting_hole(name, turn, hole, room, legal, tmp_path):
    out = tmp_path / "b.kicad_pcb"
    raw = spec({"X1": {"footprint": name, "pcb_at_mm": [20, 25], "pcb_rotation_deg": turn}})
    raw["board"] |= {
        "mounting_holes": [{"at_mm": list(hole), "diameter_mm": 3, "keepout_diameter_mm": room}]
    }
    assert build_pcb(raw, out, place_board=True)["placement"]["legal"] is legal
    assert kicad(out) == (set() if legal else {"items_not_allowed"})


def test_the_cascade_keeps_round_parts_apart_and_out_of_a_keepout(tmp_path):
    out = tmp_path / "b.kicad_pcb"
    parts = {"X1": {"footprint": HOLDER}, "X2": {"footprint": HOLDER}, "X3": {"footprint": CAN}}
    raw = spec(parts, [(25, 20, 32, 27)], (70, 55))
    raw["nets"] = [{"name": "A", "nodes": [["X1", "1"], ["X2", "1"], ["X3", "1"]]}]
    got = build_pcb(raw, out, place_board=True, placer=placer_config("cascade"))
    assert got["placement"]["legal"] is True
    assert kicad(out) == set()
