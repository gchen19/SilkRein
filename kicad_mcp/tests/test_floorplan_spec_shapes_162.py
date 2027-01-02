"""#162 — a library part of a spec with a ``placement`` block is placed, refused and judged in the
shape its footprint draws, not in one box with room for its reference."""

from __future__ import annotations

import json
import math
import pathlib
import subprocess
import time
from dataclasses import replace

import pytest
from silkrein.layout.authoring.pcb.board_emit import build_pcb
from silkrein.layout.authoring.pcb.board_placer import place_board
from silkrein.layout.authoring.pcb.clearance_rules import for_board
from silkrein.layout.authoring.pcb.floorplan.brief import Brief, BriefError
from silkrein.layout.authoring.pcb.floorplan.from_circuit import problem_from_circuit
from silkrein.layout.authoring.pcb.floorplan.spec_part import part_of
from silkrein.layout.authoring.pcb.floorplan.verdict import Placed, by_shape
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.layout.authoring.pcb.placement_check import check_placement
from silkrein.layout.authoring.pcb.placement_plan import (
    apply_placement_plan,
    check_placement_plan,
    plan_placement,
)
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

LAND = '(pad "{}" smd {} (at {} {}) (size {} {}) (layers "F.Cu" "F.Mask" "F.Paste"))'
LEAD = '(pad "{}" thru_hole circle (at {} 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu" "*.Mask"))'
TURNED = '(pad "{}" smd rect (at {} 0 45) (size 2 2) (layers "F.Cu" "F.Mask"))'
UNDER = '(pad "{}" smd rect (at {} 0) (size 2 2) (layers "B.Cu" "B.Mask"))'
ASKS = '(pad "{}" smd rect (at {} 0) (size 2 2) (layers "F.Cu" "F.Mask") (clearance 1.5))'
SCREW = (
    '(pad "1" np_thru_hole circle (at 0 0) (size 2.7 2.7) (drill 2.7) (layers "*.Cu" "*.Mask")'
    " (clearance 3))"
)
LINE = '(fp_line (start -1 {0}) (end 1 {0}) (stroke (width 1) (type solid)) (layer "F.Cu"))'
FILLED = (
    '(fp_rect (start 2 -1) (end 4 1) (stroke (width 1) (type solid)) (fill solid) (layer "F.Cu"))'
)
SLOT = '(pad "1" np_thru_hole oval (at 0 0) (size 3 1) (drill oval 3 1) (layers "*.Cu" "*.Mask"))'
THIN = (
    '(pad "1" thru_hole circle (at 0 0) (size 1.2 1.2) (drill 1) (layers "*.Cu" "*.Mask")'
    " (clearance 0.05))"
)
PEG_ASKEW = (
    '(pad "1" np_thru_hole circle (at 0 0 30) (size 2 2) (drill 2) (layers "*.Cu" "*.Mask"))'
)
PEG = '(pad "" np_thru_hole circle (at {} {}) (size 2 2) (drill 2) (layers "*.Cu" "*.Mask"))'
RECT = '(fp_rect (start {} {}) (end {} {}) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))'
ROUND = '(fp_circle (center 0 0) (end {} 0) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))'
ANTENNA = (
    '(zone (net 0) (net_name "") (layer "F.Cu") (name "antenna") (hatch edge 0.5) '
    "(connect_pads (clearance 0)) (min_thickness 0.25) (keepout (tracks allowed) (vias allowed) "
    "(pads allowed) (copperpour allowed) (footprints not_allowed)) "
    "(fill (thermal_gap 0.5) (thermal_bridge_width 0.5)) "
    "(polygon (pts (xy 1 -2) (xy 6 -2) (xy 6 2) (xy 1 2))))"
)
FOOTPRINTS = {
    # a radial capacitor: a round courtyard, 10 mm across
    "Can": [LEAD.format(1, -2.5), LEAD.format(2, 2.5), ROUND.format(5)],
    # a connector with a locating peg 6 mm in front of its courtyard
    "Pegged": [
        LAND.format(1, "rect", -1, 0, 1, 1),
        LAND.format(2, "rect", 1, 0, 1, 1),
        PEG.format(0, 6),
        RECT.format(-2, -1, 2, 1),
    ],
    # a test point that draws no courtyard, its land round or square
    "Dot": [LAND.format(1, "circle", 0, 0, 2, 2)],
    "Square": [LAND.format(1, "rect", 0, 0, 2, 2)],
    "Askew": [TURNED.format(1, 0)],
    "Under": [UNDER.format(1, 0)],
    "Asks": [ASKS.format(1, 0)],
    # a screw hole that asks for room for its head, as KiCad's library has them
    "Screw": [SCREW, RECT.format(-1.6, -1.6, 1.6, 1.6)],
    "Art": [LAND.format(1, "rect", 0, 0, 1, 1), LINE.format(2.5), RECT.format(-2, -1, 2, 1)],
    # a clip on the back that is wider than the part on the front
    "Clip": [
        *(LAND.format(1, "rect", 0, 0, 1, 1), RECT.format(-2, -1, 2, 1)),
        RECT.format(-2, -3, 2, 3).replace("F.CrtYd", "B.CrtYd"),
    ],
    "Rail": [LAND.format(1, "rect", 0, 0, 1, 1), FILLED, RECT.format(-1, -1, 1, 1)],
    "Slot": [SLOT],
    # a shield: its courtyard is a frame, other parts stand in it
    "Shield": [
        *(LAND.format(1, "rect", -6, 0, 1, 1), LAND.format(1, "rect", 6, 0, 1, 1)),
        *(RECT.format(-7, -7, 7, 7), RECT.format(-5, -5, 5, 5)),
    ],
    # a radio with its antenna to the right, where it bars parts
    "Radio": [LAND.format(1, "rect", 0, 0, 1, 1), RECT.format(-2, -2, 2, 2), ANTENNA],
    "Turned": [PEG_ASKEW],
    "Wedge": ['(pad 1 smd trapezoid (at 0 0) (size 2 1) (rect_delta 0 0.8) (layers "F.Cu"))'],
    "Behind": [
        *(LAND.format(1, "rect", 0, 0, 1, 1), RECT.format(-1, -1, 1, 1)),
        '(pad "2" smd rect (at 4 0) (size 1 1) (layers "B.Cu" "B.Mask"))',
    ],
    "Vendor": [LAND.format(1, "circle", 0, 0, 2, 2).replace('"F.Cu"', '"F&B.Cu"')],
    "Thin": [THIN],
    "Ring": [
        LAND.format(1, "rect", 0, 0, 1, 1),
        ROUND.format(3).replace("F.CrtYd", "F.Cu").replace("0.05", "0.3"),
    ],
    "Above": [THIN.replace('"*.Cu" "*.Mask"', '"F.Cu"').replace(" (clearance 0.05)", "")],
    "Below": [LAND.format(1, "rect", 0, 0, 1, 1).replace('"F.Cu"', '"B.Cu"')],
    "Corners": ['(pad "1" np_thru_hole rect (at 0 0) (size 2 2) (drill 2) (layers "*.Cu"))'],
    # courtyards of 5 mm round a land that asks for far more than they leave it
    "Greedy": [
        LAND.format(1, "circle", 0, 0, 8, 8)[:-1] + " (clearance 3))",
        RECT.format(-5, -5, 5, 5),
    ],
    # copper beside the slot of an unplated pad
    "Fat": ['(pad "1" np_thru_hole oval (at 0 0) (size 2 2) (drill oval 1 2) (layers "*.Cu"))'],
    # its courtyard on the back is far wider than the part
    "Wide": [
        *(LAND.format(1, "rect", 0, 0, 1, 1), RECT.format(-1, -1, 1, 1)),
        RECT.format(-3, -3, 3, 3).replace("F.CrtYd", "B.CrtYd"),
    ],
    # a land that comes near to the round courtyard about it
    "Puck": [LAND.format(1, "rect", 0, 0, 4, 4), ROUND.format(3)],
    "Frame": [LAND.format(1, "rect", -3, 0, 1, 6), LAND.format(2, "rect", 3, 0, 1, 6)],
    "Core": [LAND.format(1, "rect", 0, 0, 4.4, 4)],
    "Lead": [LEAD.format(1, 0), RECT.format(-1, -1, 1, 1)],
    "Chip": [
        LAND.format(1, "rect", -0.8, 0, 0.8, 0.9),
        LAND.format(2, "rect", 0.8, 0, 0.8, 0.9),
        RECT.format(-1.5, -0.75, 1.5, 0.75),
    ],
}


@pytest.fixture(autouse=True)
def library(tmp_path, monkeypatch):
    folder = tmp_path / "fp" / "T.pretty"
    folder.mkdir(parents=True)
    for name, body in FOOTPRINTS.items():
        head = f'(footprint "{name}" (version 20240108) (generator "t") (layer "F.Cu")'
        text = '(property "Reference" "REF**" (at 0 -8 0) (layer "F.SilkS"))'
        (folder / f"{name}.kicad_mod").write_text("\n".join([head, text, *body, ")"]))
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(tmp_path / "fp"))


def spec(parts, nets, fixed, size=(40, 30), **more):
    board = more.pop("board", {})
    return {
        "parts": [{"ref": r, "value": "x", "footprint": f"T:{f}"} for r, f in parts.items()],
        "nets": [
            {"name": n, "nodes": [at.split(".") for at in v.split()]} for n, v in nets.items()
        ],
        "board": {"size_mm": list(size), **board},
        "placement": {"fixed": {r: {"at_mm": list(at)} for r, at in fixed.items()}, **more},
    }


def build(raw, tmp_path):
    return build_pcb(raw, tmp_path / "b.kicad_pcb", place_board=True)


def between_parts(board) -> list[str]:
    """What KiCad says of two parts, whatever the rules of the board are."""
    out = board.with_suffix(".json")
    subprocess.run(
        ["kicad-cli", "pcb", "drc", "--format", "json", "--severity-error", "-o", out, board],
        check=True,
        capture_output=True,
    )
    kinds = {"courtyards_overlap", "shorting_items", "hole_clearance", "clearance"}
    kinds |= {"pth_inside_courtyard", "npth_inside_courtyard", "copper_edge_clearance"}
    kinds.add("items_not_allowed")
    return [v["type"] for v in json.loads(out.read_text())["violations"] if v["type"] in kinds]


def one(name):
    nets = [{"name": "A", "nodes": [["X1", "1"]]}]
    raw = {"parts": [{"ref": "X1", "value": "x", "footprint": f"T:{name}"}], "nets": nets}
    return part_of(parse_spec(raw).parts[0])


def test_a_round_part_is_round_and_without_the_room_of_its_reference():
    can = one("Can")
    assert can.box == pytest.approx((-5, -5, 5, 5), abs=0.05)
    assert len(can.solids) > 1
    assert math.pi * 25 < can.taken < 0.95 * can.area


def test_a_hole_without_a_number_is_part_of_the_part():
    plug = one("Pegged")
    assert {p.num for p in plug.pads} == {"1", "2"}
    assert any(r[1] <= 5 and r[3] >= 7 for r in plug.solids)
    assert [d.box for d in plug.drawn.drills] == [(-1, 5, 1, 7)]


def test_nothing_is_placed_on_a_hole_without_a_number(tmp_path):
    # the only room left near the connector's pads is on its peg
    chips = {f"C{n}": "Chip" for n in range(1, 9)}
    nets = {"A": "J1.1 " + " ".join(f"{c}.1" for c in chips), "B": "J1.2 C1.2 C2.2"}
    got = build(spec({"J1": "Pegged", **chips}, nets, {"J1": (8, 3)}, (16, 12)), tmp_path)
    assert got["placement"]["legal"] is True
    board = read_placed_board(tmp_path / "b.kicad_pcb")
    for ref in chips:
        x0, y0, x1, y1 = board.parts[ref].courtyard_rect
        assert math.hypot(max(x0 - 8, 0, 8 - x1), max(y0 - 9, 0, 9 - y1)) > 1.0, ref


def test_fixed_round_parts_whose_boxes_overlap_are_taken_and_legal(tmp_path):
    # 11.3 mm apart on the diagonal, their boxes 2 mm in each other
    raw = spec({"C1": "Can", "C2": "Can"}, {"A": "C1.1 C2.1"}, {"C1": (10, 10), "C2": (18, 18)})
    got = build(raw, tmp_path)
    assert got["placement"]["legal"] is True
    assert got["outline_fit"]["ok"] is True
    assert not [w for w in got.get("warnings", []) if "LEGAL" in w]


@pytest.mark.parametrize(
    ("parts", "nets", "at", "said"),
    [
        # courtyard in courtyard
        ({"C1": "Can", "C2": "Can"}, {"A": "C1.1 C2.1"}, (17, 17), "overlap by"),
        # a chip on the peg, 5 mm from the connector's courtyard
        ({"C1": "Pegged", "C2": "Chip"}, {"A": "C1.1 C2.1"}, (10, 16), "overlap by"),
        # copper of two nets
        ({"C1": "Square", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (11.8, 11.8), "overlap by"),
        # the same copper on one net, as a test point sits on the pad it is for
        ({"C1": "Square", "C2": "Square"}, {"A": "C1.1 C2.1"}, (11.8, 11.8), None),
        # round lands whose boxes overlap at the corners alone
        ({"C1": "Dot", "C2": "Dot"}, {"A": "C1.1", "B": "C2.1"}, (11.8, 11.8), None),
        # courtyards on the back; a lead in one
        ({"C1": "Clip", "C2": "Clip"}, {"A": "C1.1 C2.1"}, (10, 14), "courtyards"),
        ({"C1": "Clip", "C2": "Lead"}, {"A": "C1.1 C2.1"}, (10, 12.5), "a hole in a courtyard"),
        # KiCad reports two courtyards from 0.01 mm on
        ({"C1": "Chip", "C2": "Chip"}, {"A": "C1.1 C2.1"}, (10, 11.49), "overlap by 0.01"),
        ({"C1": "Chip", "C2": "Chip"}, {"A": "C1.1 C2.1"}, (10, 11.495), None),
        # nearer to a hole, and to a pad that asks for it, than KiCad allows
        ({"C1": "Pegged", "C2": "Square"}, {"A": "C1.1 C2.1"}, (10, 18.1), "its clearance"),
        ({"C1": "Pegged", "C2": "Square"}, {"A": "C1.1 C2.1"}, (10, 18.3), None),
        ({"C1": "Asks", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (13.4, 10), "its clearance"),
        ({"C1": "Asks", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (13.6, 10), None),
        # copper drawn as a line, by its width
        ({"C1": "Art", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (10, 13.9), "copper"),
        # a filled shape is wider by the line round it
        ({"C1": "Rail", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (15.4, 10), "copper"),
        ({"C1": "Rail", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (15.8, 10), None),
        # a slot is an edge of the board, a hole is one at any turn of its pad
        ({"C1": "Slot", "C2": "Square"}, {"A": "C2.1"}, (10, 11.9), "its clearance"),
        ({"C1": "Slot", "C2": "Square"}, {"A": "C2.1"}, (10, 12.1), None),
        ({"C1": "Turned", "C2": "Square"}, {"A": "C2.1"}, (10, 12.1), "its clearance"),
        ({"C1": "Turned", "C2": "Square"}, {"A": "C2.1"}, (10, 12.3), None),
        # what a pad asks for is asked of copper, not of a hole; two holes ask for nothing
        ({"C1": "Turned", "C2": "Asks"}, {"A": "C2.1"}, (10, 12.3), None),
        ({"C1": "Turned", "C2": "Turned"}, {}, (10, 12.1), None),
        # one net asks for nothing
        ({"C1": "Asks", "C2": "Square"}, {"A": "C1.1 C2.1"}, (12.5, 10), None),
        # the wide end of a trapezoid
        ({"C1": "Wedge", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (11.7, 10.3), "copper"),
        # both outer layers in one name
        ({"C1": "Vendor", "C2": "Vendor"}, {"A": "C1.1", "B": "C2.1"}, (11.5, 10), "copper"),
        # a ring narrower than what copper keeps from a hole
        ({"C1": "Thin", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (11.66, 10), "its clearance"),
        ({"C1": "Thin", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (11.78, 10), None),
        ({"C1": "Fat", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (11.9, 10), "copper"),
        # a slot is an edge, copper beside it or not
        ({"C1": "Fat", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (10, 12.4), "its clearance"),
        ({"C1": "Fat", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (10, 12.52), None),
        ({"C1": "Above", "C2": "Below"}, {"A": "C1.1", "B": "C2.1"}, (11.24, 10), "its clearance"),
        ({"C1": "Above", "C2": "Below"}, {"A": "C1.1", "B": "C2.1"}, (11.26, 10), None),
        ({"C1": "Corners", "C2": "Square"}, {"B": "C2.1"}, (11.9, 11.9), "clearance|copper"),
        # a land that lies askew is smaller than its box; copper on the back meets none in front
        ({"C1": "Askew", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (12, 12), None),
        ({"C1": "Askew", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (12, 10), "copper"),
        ({"C1": "Under", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, (10, 10), None),
    ],
)
def test_fixed_parts_are_refused_where_kicad_reports_them(tmp_path, parts, nets, at, said):
    raw = spec(parts, nets, {"C1": (10, 10), "C2": at})
    if said:
        with pytest.raises(BriefError, match=said):
            build(raw, tmp_path)
        del raw["placement"]
        for p, there in zip(raw["parts"], ((10, 10), at), strict=True):
            p["pcb_at_mm"] = list(there)
        build_pcb(raw, tmp_path / "b.kicad_pcb", place_board=False)
    else:
        assert build(raw, tmp_path)["ok"] is True
    assert bool(between_parts(tmp_path / "b.kicad_pcb")) is bool(said)


def test_a_keepout_and_a_slanted_edge_are_judged_by_the_shape(tmp_path):
    # both reach into the corner of the can's box, and not into the can
    bar = {"name": "k", "rect_mm": [5, 5, 6, 6], "footprints": "not_allowed"}
    outline = [[0, 0], [40, 0], [40, 22], [32, 30], [0, 30]]
    raw = spec(
        {"C1": "Can", "C2": "Can"},
        {"A": "C1.1 C2.1"},
        {"C1": (10, 10), "C2": (31.5, 21.5)},
        board={"keepouts": [bar], "outline_polygon": outline},
    )
    got = build(raw, tmp_path)
    assert "footprints_in_keepout" not in got["placement"]
    assert got["placement"]["legal"] is True
    assert got["outline_fit"]["refs_courtyard_over_edge"] == []


def test_a_pair_the_placer_could_not_part_is_not_apart():
    circuit = parse_spec(spec({"C1": "Can", "C2": "Can"}, {"A": "C1.1 C2.1"}, {}))
    at = {"C1": (10, 10), "C2": (18, 18)}
    assert Placed(circuit, at).overlap("C1", "C2") == 0
    assert Placed(circuit, at, stuck=[("C2", "C1", 0.1)]).overlap("C1", "C2") == pytest.approx(4)
    assert Placed(circuit, {**at, "C2": (17, 17)}).overlap("C1", "C2") == pytest.approx(9)


def test_only_a_board_with_a_block_is_judged_by_shape():
    raw = spec({"C1": "Can"}, {"A": "C1.1"}, {})
    circuit = parse_spec(raw)
    assert by_shape(circuit) is not None
    done = place_board(circuit).apply_to(circuit)
    assert done.placement is None and by_shape(done) is not None
    del raw["placement"]
    circuit = parse_spec(raw)
    assert by_shape(circuit) is None and by_shape(place_board(circuit).apply_to(circuit)) is None


def test_a_clearance_rule_of_the_board_is_held_against_fixed_parts(tmp_path):
    raw = spec(
        {"C1": "Square", "C2": "Square"},
        {"A": "C1.1", "B": "C2.1"},
        {"C1": (10, 10), "C2": (12.47, 10)},
        board={"design_rules": {"default_clearance_mm": 0.5}},
    )
    got = build(raw, tmp_path)["placement"]
    assert got["legal"] is False
    assert got["locked_collisions"][0]["kind"] == "pads_clearance"
    raw["placement"]["fixed"]["C2"]["at_mm"] = [12.51, 10]
    assert build(raw, tmp_path)["placement"]["legal"] is True


def test_no_lead_is_placed_in_a_courtyard_of_the_back(tmp_path):
    parts = {"J1": "Clip", "C1": "Lead", "C2": "Lead"}
    raw = spec(parts, {"A": "J1.1 C1.1 C2.1"}, {"J1": (5, 5)}, (10, 14))
    assert build(raw, tmp_path)["placement"]["legal"] is True
    assert not between_parts(tmp_path / "b.kicad_pcb")


def test_the_room_a_hole_asks_for_is_of_the_parts_and_not_of_the_board(tmp_path):
    """A screw's 3 mm may hang over the edge, a keepout and a region."""
    bar = {"name": "k", "rect_mm": [5, 0, 6, 6.5], "footprints": "not_allowed"}
    raw = spec(
        {"H1": "Screw", "C1": "Chip", "C2": "Chip"},
        {"A": "C1.1 C2.1"},
        {},
        (30, 6.5),
        board={"keepouts": [bar]},
        keepouts=[{"rect_mm": [4, 0, 5, 6.5]}],
        regions=[{"refs": ["H1"], "rect_mm": [0, 0, 4, 6.5]}],
    )
    got = build(raw, tmp_path)
    assert got["placement"]["legal"] is True and got["outline_fit"]["ok"] is True
    assert all(r["met"] for r in got["placement"]["constraints"])
    assert not between_parts(tmp_path / "b.kicad_pcb")


def test_the_tool_and_the_plan_judge_as_the_build_does(tmp_path):
    from kicad_mcp.server import place_board as tool

    bar = {"name": "k", "rect_mm": [7, 7, 8, 8], "footprints": "not_allowed"}
    raw = spec(
        {"C1": "Can", "C2": "Can"},
        {"A": "C1.1 C2.1"},
        {"C1": (5, 5), "C2": (12, 12)},
        (17, 17),
        board={"keepouts": [bar]},
    )
    # the bar is in the corner of both boxes, and 0.2 mm inside neither can
    bar["rect_mm"] = [8.7, 8.7, 9.2, 9.2]
    raw["placement"]["fixed"]["C2"]["at_mm"] = [12.9, 12.9]
    raw["board"]["size_mm"] = [18, 18]
    got = build(raw, tmp_path)
    assert got["placement"]["legal"] is True and got["outline_fit"]["ok"] is True
    assert got["placement"]["locked_off_board_parts"] == []
    assert not got["placement"]["board_score"]["violations"].get("footprints_in_keepout")
    told = tool(raw, str(tmp_path / "t.kicad_pcb"))
    assert told["legality"]["legal"] is True and told["outline_fit"]["ok"] is True
    assert not [w for w in told.get("warnings", []) if "C1" in w or "C2" in w]
    plan = plan_placement(raw, tmp_path / "b.kicad_pcb", place_board=True)
    again = check_placement_plan(raw, plan, tmp_path / "b.kicad_pcb")
    for one_of in (plan, again):
        assert one_of["rules"]["spacing"]["count"] == 0
        assert one_of["rules"]["courtyard_over_edge"]["count"] == 0


def test_a_mounting_hole_goes_through_the_board(tmp_path):
    """Copper on the back, copper beside the hole, and copper beside the ring of a plated one."""
    ring = {"plated": True, "pad_diameter_mm": 5}
    for name, at, hole, ok in (
        ("Behind", (6, 10), {}, False),
        ("Square", (12.6, 10), {}, False),
        ("Square", (12.8, 10), {}, True),
        ("Square", (13.6, 10), ring, False),
        ("Square", (13.75, 10), ring, True),
    ):
        holes = [{"at_mm": [10, 10], "diameter_mm": 3, **hole}]
        raw = spec({"C1": name}, {"A": "C1.1"}, {"C1": at}, board={"mounting_holes": holes})
        got = build(raw, tmp_path)["placement"]
        assert got["legal"] is ok, (name, at)
        assert bool(between_parts(tmp_path / "b.kicad_pcb")) is not ok, (name, at)


def test_two_mounting_holes_of_one_name_are_both_there(tmp_path):
    holes = [{"at_mm": [10, 10], "diameter_mm": 3, "ref": "MH2"}]
    holes.append({"at_mm": [30, 20], "diameter_mm": 3})
    raw = spec({"C1": "Square"}, {"A": "C1.1"}, {"C1": (12.4, 10)}, board={"mounting_holes": holes})
    assert build(raw, tmp_path)["placement"]["legal"] is False


def test_a_courtyard_on_the_back_may_hang_over_the_edge(tmp_path):
    raw = spec({"C1": "Wide", "C2": "Chip"}, {"A": "C1.1 C2.1"}, {"C1": (1.5, 1.5)}, (14, 10))
    got = build(raw, tmp_path)
    assert got["placement"]["legal"] is True and got["outline_fit"]["ok"] is True
    assert not between_parts(tmp_path / "b.kicad_pcb")


def test_a_free_pair_that_collides_fails_the_build(tmp_path):
    got = build(spec({"C1": "Can", "C2": "Can"}, {"A": "C1.1 C2.1"}, {}, (14, 14)), tmp_path)
    assert got["placement"]["legal"] is False and got["ok"] is False
    assert got["outline_fit"]["placement_collisions"][0]["kind"] == "courtyards_overlap"


def test_a_part_on_the_back_is_not_judged_as_one_in_front(tmp_path):
    raw = spec({"C1": "Chip", "C2": "Chip"}, {"A": "C1.1 C2.1"}, {})
    for p, layer in zip(raw["parts"], ("F.Cu", "B.Cu"), strict=True):
        p.update(pcb_at_mm=[10, 10], layer=layer)
    plan = plan_placement(raw, tmp_path / "b.kicad_pcb", place_board=False)
    assert plan["ok"] is True, plan["rules"]


@pytest.mark.parametrize(
    "parts, at, clear",
    [
        # the front is judged by its shapes whatever is on the back
        ({"C1": "Can", "C2": "Can", "C3": "Chip"}, [(10, 10, "F"), (17, 17, "F")], False),
        ({"C1": "Can", "C2": "Can", "C3": "Chip"}, [(10, 10, "F"), (18, 18, "F")], True),
        ({"C1": "Pegged", "C2": "Square", "C3": "Chip"}, [(10, 10, "F"), (10, 17, "F")], False),
        # on the back a part is mirrored: its peg is on the other side of it
        ({"C1": "Pegged", "C2": "Square", "C3": "Chip"}, [(10, 17, "B"), (10, 10, "B")], False),
        ({"C1": "Pegged", "C2": "Square", "C3": "Chip"}, [(10, 10, "B"), (10, 17, "B")], True),
        # a lead comes out on the other side, and a hole goes through
        ({"C1": "Lead", "C2": "Square", "C3": "Chip"}, [(10, 10, "F"), (10, 10, "B")], False),
        ({"C1": "Pegged", "C2": "Square", "C3": "Chip"}, [(10, 10, "F"), (10, 17, "B")], False),
        ({"C1": "Square", "C2": "Square", "C3": "Chip"}, [(10, 10, "F"), (10, 10, "B")], True),
    ],
)
def test_parts_of_both_sides_are_judged_as_kicad_does(parts, at, clear, tmp_path):
    raw = spec(parts, {"A": "C1.1", "B": "C2.1", "C": "C3.1"}, {})
    for p, (x, y, side) in zip(raw["parts"], [*at, (30, 10, "B")], strict=True):
        p.update(pcb_at_mm=[x, y], layer=f"{side}.Cu")
    plan = plan_placement(raw, tmp_path / "b.kicad_pcb", place_board=False)
    assert (not plan["rules"]["collisions"]["count"]) is clear, plan["rules"]
    build_pcb(parse_spec(raw), tmp_path / "b.kicad_pcb", place_board=False)
    assert (not between_parts(tmp_path / "b.kicad_pcb")) is clear


def test_parts_a_plan_was_edited_to_stack_are_named(tmp_path):
    raw = spec({"C1": "Chip", "C2": "Chip"}, {"A": "C1.1", "B": "C2.1"}, {})
    plan = plan_placement(raw, tmp_path / "b.kicad_pcb", place_board=True)
    plan["parts"]["C2"].update({k: plan["parts"]["C1"][k] for k in ("x_mm", "y_mm")})
    got = build_pcb(apply_placement_plan(raw, plan)[0], tmp_path / "b.kicad_pcb")
    assert any("STACKED" in w and "C1, C2" in w for w in got["warnings"])


def test_one_net_on_both_sides_is_no_pair_on_the_same_lands(tmp_path):
    raw = spec({"C1": "Lead", "C2": "Chip"}, {"A": "C1.1 C2.1"}, {})
    circuit = parse_spec(raw)
    circuit.parts[1] = replace(circuit.parts[1], layer="B.Cu")
    assert Placed(circuit, {"C1": (10, 10), "C2": (11.95, 10)}).apart("C1", "C2")


def test_a_pad_without_a_net_is_not_shorted():
    circuit = parse_spec(spec({"C1": "Lead", "C2": "Square"}, {"B": "C2.1"}, {}))
    circuit.parts[1] = replace(circuit.parts[1], layer="B.Cu")
    placed = Placed(circuit, {"C1": (10, 10), "C2": (11.7, 10)})
    assert placed.collisions([("C1", "C2")])[0]["kind"] == "pads_clearance"


def test_only_the_parts_that_touch_are_named_as_stacked(tmp_path):
    raw = spec({"C1": "Under", "C2": "Square", "C3": "Square"}, {"A": "C2.1", "B": "C3.1"}, {})
    for p in raw["parts"]:
        p["pcb_at_mm"] = [10, 10]
    got = build_pcb(parse_spec(raw), tmp_path / "b.kicad_pcb", place_board=False)
    (said,) = [w for w in got["warnings"] if "STACKED" in w]
    assert "C2, C3" in said and "C1" not in said


def test_a_ring_of_copper_over_the_edge_is_not_off_the_board(tmp_path):
    got = build(spec({"C1": "Ring"}, {"A": "C1.1"}, {"C1": (2, 10)}), tmp_path)
    assert got["ok"] is True and got["placement"]["legal"] is False
    assert not got["placement"]["locked_off_board_parts"][0]["pads_off_board"]


def test_a_plan_with_a_part_turned_to_the_back_is_checked(tmp_path):
    raw = spec({"C1": "Chip", "C2": "Chip"}, {"A": "C1.1 C2.1"}, {})
    plan = plan_placement(raw, tmp_path / "b.kicad_pcb", place_board=True)
    plan["parts"]["C2"]["layer"] = "B.Cu"
    assert check_placement_plan(raw, plan, tmp_path / "b.kicad_pcb")["ok"] is True


def test_a_courtyard_is_named_before_a_clearance():
    circuit = parse_spec(spec({"C1": "Greedy", "C2": "Greedy"}, {"A": "C1.1", "B": "C2.1"}, {}))
    placed = Placed(circuit, {"C1": (10, 10), "C2": (19, 10)})
    assert placed.collisions([("C1", "C2")])[0]["kind"] == "courtyards_overlap"


def test_a_part_the_plan_does_not_have_is_still_placed(tmp_path):
    raw = spec({"C1": "Chip", "C2": "Chip"}, {"A": "C1.1 C2.1"}, {})
    plan = plan_placement(raw, tmp_path / "b.kicad_pcb", place_board=True)
    raw["parts"] += [{**raw["parts"][0], "ref": r} for r in ("C3", "C4")]
    got = build_pcb(apply_placement_plan(raw, plan)[0], tmp_path / "b.kicad_pcb")
    assert got["ok"] is True and any("STACKED" in w for w in got["warnings"])
    assert not between_parts(tmp_path / "b.kicad_pcb")


def test_a_pair_the_rules_forbid_is_named_for_what_it_is(tmp_path):
    raw = spec({"C1": "Pegged", "C2": "Square"}, {"A": "C2.1"}, {})
    circuit = parse_spec(raw)
    placed = Placed(circuit, {"C1": (10, 10), "C2": (10, 17)})
    assert placed.collisions([("C1", "C2")])[0]["kind"] == "pads_clearance"


def test_drawn_copper_over_the_edge_is_not_legal(tmp_path):
    raw = spec({"C1": "Rail"}, {"A": "C1.1"}, {"C1": (6, 5)}, (10, 10))
    got = build(raw, tmp_path)
    assert got["placement"]["legal"] is False
    assert got["placement"]["locked_off_board_parts"][0]["pads_over_edge"] == ["drawn copper"]
    raw["placement"]["fixed"]["C1"]["at_mm"] = [8.9, 5]
    got = build(raw, tmp_path)
    assert got["ok"] is False
    assert got["placement"]["locked_off_board_parts"][0]["pads_off_board"] == ["drawn copper"]
    raw["placement"]["fixed"]["C1"]["at_mm"] = [4.9, 5]
    assert build(raw, tmp_path)["placement"]["legal"] is True


def test_the_rules_of_the_project_beside_the_board_hold(tmp_path):
    raw = spec(
        {"C1": "Square", "C2": "Square"},
        {"A": "C1.1", "B": "C2.1"},
        {"C1": (10, 10), "C2": (12.35, 10)},
    )
    assert build(raw, tmp_path)["placement"]["legal"] is True
    pro = tmp_path / "b.kicad_pro"
    told = json.loads(pro.read_text())
    told["net_settings"]["classes"][0]["clearance"] = 0.5
    pro.write_text(json.dumps(told))
    got = build(raw, tmp_path)["placement"]
    assert got["legal"] is False and between_parts(tmp_path / "b.kicad_pcb") == ["clearance"]


def test_parts_on_both_sides_of_one_point_stay_where_they_are_fixed(tmp_path):
    from kicad_mcp.server import place_board as tool

    raw = spec(
        {"C1": "Under", "C2": "Square"},
        {"A": "C1.1", "B": "C2.1"},
        {"C1": (10, 10), "C2": (10, 10)},
    )
    assert tool(raw, str(tmp_path / "t.kicad_pcb"))["legality"]["legal"] is True
    parts = read_placed_board(tmp_path / "t.kicad_pcb").parts
    assert {tuple(p.at) for p in getattr(parts, "values", lambda: parts)()} == {(10, 10)}


def test_a_board_built_from_a_plan_is_judged_as_the_plan_was(tmp_path):
    raw = spec({"C1": "Can", "C2": "Can"}, {"A": "C1.1 C2.1"}, {}, (22, 11.2))
    plan = plan_placement(raw, tmp_path / "b.kicad_pcb", place_board=True)
    assert plan["ok"] is True
    again = check_placement_plan(raw, plan, tmp_path / "b.kicad_pcb")
    assert not [w for w in again["build_warnings"] if "outline" in w]
    posed, _ = apply_placement_plan(raw, plan)
    assert "placement" in raw and "placement" not in posed
    got = build_pcb(posed, tmp_path / "b.kicad_pcb", place_board=False)
    assert got["outline_fit"]["ok"] is True
    # the plan says who placed it, whatever became of the block since
    del raw["placement"]
    assert apply_placement_plan(raw, plan)[0]["_by_shape"] is True
    plan["placement"]["strategy"] = "cascade"
    assert "_by_shape" not in apply_placement_plan(raw, plan)[0]


def built(raw, tmp_path):
    """The board and its project file, as ``build_project`` writes them."""
    from silkrein.authoring.authoring.project_builder import build_project

    build_project(raw, tmp_path / "p", project_name="b", schematic=False)
    return next((tmp_path / "p").rglob("b.kicad_pcb"))


# #1207: the board's own clearance of a hole


@pytest.mark.parametrize(
    "parts, at, rule, clear",
    [
        # a square land 0.3 and 0.45 mm from a locating peg
        ({"C1": "Pegged", "C2": "Square"}, (10, 18.3), 0.4, False),
        ({"C1": "Pegged", "C2": "Square"}, (10, 18.45), 0.4, True),
        ({"C1": "Pegged", "C2": "Square"}, (10, 18.3), None, True),
        # the drill of a pad whose ring is thin
        ({"C1": "Thin", "C2": "Square"}, (11.85, 10), 0.4, False),
        ({"C1": "Thin", "C2": "Square"}, (11.95, 10), 0.4, True),
        # a slot without a plating is an edge of the board, and keeps the clearance of one
        ({"C1": "Slot", "C2": "Square"}, (10, 12.05), 0.4, True),
        # and the one of a hole, where that is more
        ({"C1": "Slot", "C2": "Square"}, (10, 12.05), 0.7, False),
        ({"C1": "Slot", "C2": "Square"}, (10, 12.25), 0.7, True),
    ],
)
def test_the_clearance_of_a_hole_is_the_one_of_the_board(parts, at, rule, clear, tmp_path):
    rules = {} if rule is None else {"design_rules": {"min_hole_clearance_mm": rule}}
    raw = spec(parts, {"A": "C1.1", "B": "C2.1"}, {"C1": (10, 10), "C2": at}, board=rules)
    assert build(raw, tmp_path)["placement"]["legal"] is clear
    board = built(raw, tmp_path)
    assert (between_parts(board) == []) is clear
    # and by the project file beside the board
    placed = Placed(parse_spec(raw), {"C1": (10, 10), "C2": at}, rules=for_board(board))
    assert placed.apart("C1", "C2") is clear


def test_a_mounting_hole_has_the_clearance_of_the_board(tmp_path):
    board = {
        "mounting_holes": [{"at_mm": [10, 10], "diameter_mm": 3}],
        "design_rules": {"min_hole_clearance_mm": 0.6},
    }
    raw = spec({"C1": "Square"}, {"A": "C1.1"}, {"C1": (13, 10)}, board=board)
    assert build(raw, tmp_path)["placement"]["legal"] is False
    assert between_parts(built(raw, tmp_path)) == ["hole_clearance"]


@pytest.mark.parametrize(
    "peg, rule, board",
    [
        ({"C1": "Pegged"}, 1.2, {}),
        ({}, 0.8, {"mounting_holes": [{"at_mm": [10, 10], "diameter_mm": 2}]}),
    ],
)
def test_a_free_part_is_placed_by_the_clearance_of_a_hole(peg, rule, board, tmp_path):
    # C4 belongs between C2 and C3, where the hole is
    side = 5 if peg else 4
    at = {"C2": (10 - side, 10), "C3": (10 + side, 10), **dict.fromkeys(peg, (10, 4))}
    nets = {"A": "C2.1 C3.1 C4.1", **({"B": "C1.1"} if peg else {})}
    parts = {**peg, **dict.fromkeys(("C2", "C3", "C4"), "Square")}
    board = {**board, "design_rules": {"min_hole_clearance_mm": rule}}
    raw = spec(parts, nets, at, (20, 20), board=board)
    assert build(raw, tmp_path)["placement"]["legal"] is True
    assert between_parts(built(raw, tmp_path)) == []


def test_the_room_of_a_hole_refuses_no_board_kicad_accepts(tmp_path):
    # the courtyard of the part may be nearer to the holes than its copper
    holes = [{"at_mm": [x, y], "diameter_mm": 3} for x in (2, 15.5) for y in (2, 10)]
    board = {"mounting_holes": holes, "design_rules": {"min_hole_clearance_mm": 0.6}}
    raw = spec({"C1": "Can"}, {"A": "C1.1"}, {}, (17.5, 12), board=board)
    assert build(raw, tmp_path)["placement"]["legal"] is True
    assert between_parts(built(raw, tmp_path)) == []


def test_only_the_hole_that_was_too_near_gets_more_room(tmp_path):
    # C4 has to go away from its hole; C1 is as near to its four as it was asked to be
    holes = [{"at_mm": [x, y], "diameter_mm": 3} for x in (2, 15.5) for y in (2, 10)]
    holes.append({"at_mm": [27, 5], "diameter_mm": 2})
    board = {"mounting_holes": holes, "design_rules": {"min_hole_clearance_mm": 0.8}}
    parts = {"C1": "Can", **dict.fromkeys(("C2", "C3", "C4"), "Square")}
    at = {"C2": (23, 5), "C3": (31, 5)}
    more = {"regions": [{"refs": ["C1"], "rect_mm": [0, 0, 17.5, 12]}]}
    nets = {"A": "C2.1 C3.1 C4.1", "B": "C1.1"}
    got = build(spec(parts, nets, at, (34, 24), board=board, **more), tmp_path)["placement"]
    assert got["legal"] is True and all(c["met"] for c in got["constraints"])
    raw = spec(parts, nets, at, (34, 24), board=board, **more)
    assert between_parts(built(raw, tmp_path)) == []


def test_a_second_build_judges_by_the_same_clearance_of_a_hole(tmp_path):
    from kicad_mcp.server import place_board as tool

    at = {"C1": (10, 10), "C2": (10, 18.3)}
    rules = {"design_rules": {"min_hole_clearance_mm": 0.4}}
    raw = spec({"C1": "Pegged", "C2": "Square"}, {"A": "C1.1", "B": "C2.1"}, at, board=rules)
    # the project file of the first build has no such rule
    assert [build(raw, tmp_path)["placement"]["legal"] for _ in "ab"] == [False, False]
    assert tool(raw, str(tmp_path / "t.kicad_pcb"))["legality"]["legal"] is False


def test_the_drill_of_a_catalog_part_has_the_clearance_of_the_board(tmp_path):
    rules = {"design_rules": {"min_hole_clearance_mm": 0.9}}
    at = {"C1": (10, 10), "C2": (10, 12.3)}
    raw = spec({"C1": "Pegged", "C2": "Dot"}, {"A": "C1.2", "B": "C2.1"}, at, board=rules)
    raw["parts"][0]["footprint"] = "TO-220"
    assert build(raw, tmp_path)["placement"]["legal"] is False
    assert between_parts(built(raw, tmp_path)) == ["hole_clearance"]


def test_a_courtyard_overlap_is_not_hidden_by_a_pad_without_a_net(tmp_path):
    raw = spec({"C1": "Puck", "C2": "Puck"}, {"A": "C1.1"}, {}, (8.6, 8.6))
    got = build(raw, tmp_path)
    assert got["ok"] is False and got["placement"]["legal"] is False
    (row,) = got["outline_fit"]["placement_collisions"]
    assert row["kind"] == "courtyards_overlap" and row["pads"] == [["1", "1"]]
    assert "courtyards_overlap" in between_parts(tmp_path / "b.kicad_pcb")


def test_parts_a_plan_was_edited_to_stack_fail_the_build(tmp_path):
    raw = spec({f"C{n}": "Chip" for n in (1, 2, 3)}, {"A": "C1.1 C3.1", "B": "C2.1"}, {})
    raw["placement"]["keepouts"] = [{"rect_mm": [0, 0, 15, 30]}]
    plan = plan_placement(raw, tmp_path / "b.kicad_pcb", place_board=True)
    pose = {k: plan["parts"]["C1"][k] for k in ("x_mm", "y_mm", "rotation_deg")}
    plan["parts"]["C2"].update(pose)
    posed, _ = apply_placement_plan(raw, plan)
    got = build_pcb(posed, tmp_path / "b.kicad_pcb")
    assert got["ok"] is False and "C1/C2" in got["reason"]
    assert got["outline_fit"]["placement_collisions"][0]["refs"] == ["C1", "C2"]
    assert any("STACKED" in w and "C1, C2" in w for w in got["warnings"])
    assert "shorting_items" in between_parts(tmp_path / "b.kicad_pcb")
    # nothing is moved: the placer that would do it does not know the keepout
    at = {r: tuple(round(plan["parts"][r][k], 3) for k in ("x_mm", "y_mm")) for r in plan["parts"]}
    parts = read_placed_board(tmp_path / "b.kicad_pcb").parts
    parts = parts if isinstance(parts, dict) else {p.ref: p for p in parts}
    assert {r: tuple(round(v, 3) for v in p.at) for r, p in parts.items()} == at
    # who asks for these coordinates gets them
    assert build_pcb(posed, tmp_path / "c.kicad_pcb", place_board=False)["ok"] is True


@pytest.mark.parametrize("off, clear", [((0.5, 0), False), ((2.9, 0), False), ((3.1, 0), True)])
def test_parts_a_plan_was_edited_to_overlap_fail_the_build(off, clear, tmp_path):
    # C1 and C2 are 3 mm long, courtyard included
    raw = spec({"C1": "Chip", "C2": "Chip"}, {"A": "C1.1", "B": "C2.1"}, {})
    plan = plan_placement(raw, tmp_path / "b.kicad_pcb", place_board=True)
    at = plan["parts"]["C1"] | {"x_mm": 15, "y_mm": 15, "rotation_deg": 0}
    pose = {k: at[k] for k in ("x_mm", "y_mm", "rotation_deg")}
    plan["parts"]["C1"].update(pose)
    plan["parts"]["C2"].update(pose, x_mm=15 + off[0], y_mm=15 + off[1])
    posed, _ = apply_placement_plan(raw, plan)
    got = build_pcb(posed, tmp_path / "b.kicad_pcb")
    assert got["ok"] is clear and ("C1/C2" in got.get("reason", "")) is not clear
    assert any("in each other" in w for w in got.get("warnings", ())) is not clear
    assert (between_parts(tmp_path / "b.kicad_pcb") == []) is clear
    assert build_pcb(posed, tmp_path / "c.kicad_pcb", place_board=False)["ok"] is True


@pytest.mark.parametrize(
    "x, hole, check, builds, kicad",
    [
        (20, {}, False, False, True),  # on the hole
        (22.9, {}, False, False, True),  # its courtyard is
        (24, {"keepout_diameter_mm": 6.4}, False, True, False),  # in the room of the screw
        (26, {}, True, True, False),
    ],
)
def test_a_plan_with_a_part_on_a_mounting_hole_is_refused(x, hole, check, builds, kicad, tmp_path):
    board = {"mounting_holes": [{"at_mm": [20, 10], "diameter_mm": 3, **hole}]}
    raw = spec({"C1": "Chip", "C2": "Chip"}, {"A": "C1.1", "B": "C2.1"}, {}, (30, 20), board=board)
    out = tmp_path / "b.kicad_pcb"
    plan = plan_placement(raw, out, place_board=True)
    assert plan["ok"] is True and plan["rules"]["mounting_holes"]["count"] == 0
    plan["parts"]["C1"].update(x_mm=5, y_mm=5)
    plan["parts"]["C2"].update(x_mm=x, y_mm=10, rotation_deg=0)
    again = check_placement_plan(raw, plan, out)
    assert again["ok"] is check and again["rules"]["mounting_holes"]["count"] == (not check)
    posed, _ = apply_placement_plan(raw, plan)
    got = build_pcb(posed, out)
    assert got["ok"] is builds and ("C2/MH1" in got.get("reason", "")) is not builds
    assert any("C2 on MH1" in w for w in got.get("warnings", ())) is not builds
    assert ("npth_inside_courtyard" in between_parts(out)) is kicad
    assert build_pcb(posed, tmp_path / "c.kicad_pcb", place_board=False)["ok"] is True


@pytest.mark.parametrize("tool", ["build_pcb", "build_project"])
def test_the_tools_judge_a_plan_file_somebody_has_edited(tool, tmp_path):
    from silkrein.server.tools import authoring
    from silkrein.server.tools import placement_plan as plans

    board = {"mounting_holes": [{"at_mm": [20, 10], "diameter_mm": 3}]}
    raw = spec({"C1": "Chip", "C2": "Chip"}, {"A": "C1.1", "B": "C2.1"}, {}, (30, 20), board=board)
    out = tmp_path / "b" / "b.kicad_pcb"
    out.parent.mkdir()
    path = plans.plan_placement(raw, str(out))["path"]
    plan = json.loads(pathlib.Path(path).read_text())

    def built(c2, **more):
        for ref, (x, y) in {"C1": (5, 5), "C2": c2}.items():
            plan["parts"][ref].update(x_mm=x, y_mm=y, rotation_deg=0)
        pathlib.Path(path).write_text(json.dumps(plan))
        if tool == "build_pcb":
            return authoring.build_pcb(raw, str(out), placement_plan=path, **more)
        return authoring.build_project(
            raw, str(out.parent), project_name="b", placement_plan=path, **more)

    assert built((12, 15))["ok"] is True
    for c2, pair in (((5.5, 5), "C1/C2"), ((20, 10), "C2/MH1")):
        got = built(c2)
        assert got["ok"] is False and pair in got["reason"], got
        assert "is not legal on" in got["reason"] and "does not fit" not in got["reason"]
    assert built((5.5, 5), place_board=False)["ok"] is True


@pytest.mark.parametrize(
    "entry",
    [{}, {"edge": "left"}, {"region": [0, 0, 8, 8]}, {"rotation_deg": 90}, {"x_mm": 8, "y_mm": 9}],
)
@pytest.mark.parametrize("at, others", [((30, 20), 2), ((100, 50), 1), ((100, 50), 2)])
def test_a_planned_part_stays_when_others_are_placed(entry, at, others, tmp_path):
    """``(100, 50)`` is where a part without a position is."""
    from silkrein.core.constraints import constraints_path_for
    from silkrein.server.tools import authoring
    from silkrein.server.tools import placement_plan as plans

    nets, out = {"A": "C1.1", "B": "C2.1"}, tmp_path / "b.kicad_pcb"
    first = spec({"C1": "Chip", "C2": "Chip"}, nets, {}, (130, 80))
    path = plans.plan_placement(first, str(out))["path"]
    plan = json.loads(pathlib.Path(path).read_text())
    for ref, (x, y) in {"C1": at, "C2": (20, 20)}.items():
        plan["parts"][ref].update(x_mm=x, y_mm=y, rotation_deg=0)
    pathlib.Path(path).write_text(json.dumps(plan))
    fixed = [{"ref": "C1", **entry}]
    constraints_path_for(out).write_text(json.dumps({"version": 1, "fixed": fixed}))
    new = ("C8", "C9")[:others]
    more = spec(dict.fromkeys(("C1", "C2", *new), "Chip"), nets, {}, (130, 80))
    assert authoring.build_pcb(more, str(out), placement_plan=path)["ok"] is True
    got = {p.ref: (*p.at, p.rot) for p in read_placed_board(out).parts.values()}
    assert got["C1"] == (*at, 0) and got["C2"] == (20, 20, 0)
    assert len({p[:2] for p in got.values()}) == len(got)


def test_the_place_board_tool_names_a_part_on_a_hole_once(tmp_path):
    from kicad_mcp.server import place_board as tool

    board = {"mounting_holes": [{"at_mm": [10, 5], "diameter_mm": 3}]}
    raw = spec({"C1": "Chip"}, {"A": "C1.1"}, {"C1": (10, 5)}, (15, 10), board=board)
    got = tool(raw, str(tmp_path / "b.kicad_pcb"))
    assert got["ok"] is False and "C1/MH1" in got["reason"]
    assert sum("mounting hole" in w for w in got["warnings"]) == 1


def test_a_part_too_near_to_the_copper_of_a_shield_is_not_in_its_courtyard(tmp_path):
    raw = spec({"C1": "Dot", "U1": "Shield"}, {"A": "C1.1", "B": "U1.1"}, {}, (40, 30))
    out = tmp_path / "b.kicad_pcb"
    plan = plan_placement(raw, out, place_board=True)
    for ref, x in {"C1": 24.4, "U1": 20}.items():
        plan["parts"][ref].update(x_mm=x, y_mm=15, rotation_deg=0)
    posed = apply_placement_plan(raw, plan)[0]
    assert build_pcb(posed, out)["ok"] is True
    assert between_parts(out) == ["clearance"]
    placed = Placed(parse_spec(posed))
    known = [{"refs": ["C1", "U1"], "kind": "courtyards_overlap", "pads": [], "depth_mm": 1}]
    (row,) = placed.collisions([("C1", "U1")], known)
    assert row["kind"] == "pads_clearance"


def test_what_a_build_has_named_stays_when_the_placers_overlaps_are_added():
    from silkrein.layout.authoring.pcb.outline_fit import apply_placement_verdict

    first = {"refs": ["C1", "C2"], "kind": "pads_short", "pads": [], "depth_mm": 1}
    fit = {"ok": False, "severity": "error", "placement_overlap_refs": [["C1", "C2"]]}
    fit |= {"placement_collisions": [first], "placement_courtyard_overlaps": 1}
    over = [{"refs": ["C3", "C4"], "value": 1.0}]
    score = {"violations": {"courtyard_overlaps": over, "off_board_parts": []}}
    apply_placement_verdict(fit, score, [], [])
    assert fit["placement_overlap_refs"] == [["C3", "C4"], ["C1", "C2"]]
    assert fit["placement_collisions"] == [first] and fit["placement_courtyard_overlaps"] == 2


RING = {"plated": True, "pad_diameter_mm": 6}


@pytest.mark.parametrize(
    "c2, u1, hole, ok",
    [
        ((23.3, 10), (20, 10), {}, True),  # a part and a mounting hole under a shield
        ((14.5, 13), (20, 10), {}, False),  # a part on the wall of it
        ((5, 15), (26, 10), {}, False),  # the wall on the hole
        ((24.42, 10), (40, 10), RING, True),  # a courtyard over the ring of a plated hole
        ((23.5, 10), (40, 10), RING, False),  # copper on it
    ],
)
def test_an_edited_plan_builds_when_kicad_has_nothing_to_say(c2, u1, hole, ok, tmp_path):
    board = {"mounting_holes": [{"at_mm": [20, 10], "diameter_mm": 3, **hole}]}
    parts = {"C1": "Chip", "C2": "Chip", "U1": "Shield"}
    raw = spec(parts, {"A": "C1.1", "B": "C2.1"}, {}, (50, 20), board=board)
    out = tmp_path / "b.kicad_pcb"
    plan = plan_placement(raw, out, place_board=True)
    for ref, (x, y) in {"C1": (3, 3), "C2": c2, "U1": u1}.items():
        plan["parts"][ref].update(x_mm=x, y_mm=y, rotation_deg=0)
    got = build_pcb(apply_placement_plan(raw, plan)[0], out)
    assert got["ok"] is ok, got["outline_fit"]
    assert (between_parts(out) == []) is ok


def test_a_part_fixed_on_a_mounting_hole_fails_the_build_and_its_plan(tmp_path):
    board = {"mounting_holes": [{"at_mm": [20, 10], "diameter_mm": 3}]}
    raw = spec({"C1": "Chip"}, {"A": "C1.1"}, {"C1": (20, 10)}, (30, 20), board=board)
    got = build(raw, tmp_path)
    assert got["ok"] is False and got["placement"]["legal"] is False
    assert sum("mounting hole" in w for w in got["warnings"]) == 1
    assert plan_placement(raw, tmp_path / "b.kicad_pcb", place_board=True)["ok"] is False


def test_an_edited_plan_fails_also_when_new_parts_are_placed(tmp_path):
    raw = spec({"C1": "Chip", "C2": "Chip"}, {"A": "C1.1", "B": "C2.1"}, {})
    plan = plan_placement(raw, tmp_path / "b.kicad_pcb", place_board=True)
    plan["parts"]["C2"].update({k: plan["parts"]["C1"][k] for k in ("x_mm", "y_mm")})
    posed, _ = apply_placement_plan(raw, plan)
    posed["parts"] += [{"ref": r, "value": "x", "footprint": "T:Chip"} for r in ("C3", "C4")]
    got = build_pcb(posed, tmp_path / "b.kicad_pcb")
    assert got["placement"]["auto_placed"]["stacked_refs"] == ["C3", "C4"]
    assert got["ok"] is False and "C1/C2" in got["reason"]


def test_parts_on_one_point_with_a_gap_between_are_no_stack(tmp_path):
    at = {"C1": (10, 10), "C2": (10, 10)}
    rules = {"design_rules": {"default_clearance_mm": 0.5}}
    raw = spec({"C1": "Frame", "C2": "Core"}, {"A": "C1.1", "B": "C2.1"}, at, board=rules)
    plan = plan_placement(raw, tmp_path / "b.kicad_pcb", place_board=True)
    got = build_pcb(apply_placement_plan(raw, plan)[0], tmp_path / "b.kicad_pcb")
    # nearer than the clearance, and still two parts side by side
    assert between_parts(tmp_path / "b.kicad_pcb") == ["clearance", "clearance"]
    assert not any("STACKED" in w for w in got.get("warnings", ()))
    rules = plan["rules"]
    assert rules["stacked"]["count"] == 0 and rules["collisions"]["count"] == 1


KEEPOUT = {"name": "k", "footprints": "not_allowed"}
SCREW_HEAD = {"diameter_mm": 3, "keepout_diameter_mm": 6}


@pytest.mark.parametrize(
    "board, clear",
    [
        ({"keepouts": [{**KEEPOUT, "rect_mm": [19, 14, 21, 16]}]}, False),
        ({"keepouts": [{**KEEPOUT, "rect_mm": [1, 1, 3, 3]}]}, True),
        ({"mounting_holes": [{"at_mm": [20, 15], **SCREW_HEAD}]}, False),
        ({"mounting_holes": [{"at_mm": [20, 15], "diameter_mm": 3}]}, True),
    ],
)
def test_a_rule_area_is_held_against_the_opening_of_a_shield_too(board, clear, tmp_path):
    out = tmp_path / "b.kicad_pcb"
    raw = spec({"U1": "Shield"}, {"A": "U1.1"}, {"U1": (20, 15)}, board=board)
    got = build_pcb(raw, out)
    assert got["placement"]["legal"] is clear
    assert plan_placement(raw, out, place_board=True)["ok"] is clear
    assert (check_placement(out)["counts"]["footprints_in_keepout"] == 0) is clear
    assert (between_parts(out) == []) is clear


@pytest.mark.parametrize("brief", [True, False])
@pytest.mark.parametrize(
    "part, at, layer, owner",
    [
        ("Chip", (20, 15), "F.Cu", "k"),  # in the keepout of the board
        ("Shield", (20, 15), "F.Cu", "k"),  # round it
        ("Chip", (20, 15), "B.Cu", None),  # the other side is free
        ("Can", (15, 10), "F.Cu", None),  # only the box round it is in
        ("Chip", (8, 15), "F.Cu", "U9"),  # in the keepout of the radio
        ("Chip", (8, 11.9), "F.Cu", None),
        ("Pegged", (20, 9), "F.Cu", None),  # a hole in front of its courtyard is
        ("Dot", (20, 15), "F.Cu", None),  # it draws no courtyard
        ("Chip", (33, 18), "F.Cu", "MH1"),  # in the room of the screw
        ("Chip", (33, 20.2), "B.Cu", None),
    ],
)
def test_the_plan_names_a_part_in_a_keepout(part, at, layer, owner, brief, tmp_path):
    board = {"keepouts": [{**KEEPOUT, "rect_mm": [19, 14, 21, 16], "layers": ["F.Cu"]}]}
    board["mounting_holes"] = [{"at_mm": [33, 15], **SCREW_HEAD}]
    raw = spec({"U9": "Radio", "C1": part}, {"A": "U9.1", "B": "C1.1"}, {}, board=board)
    if not brief:
        raw.pop("placement")
    out = tmp_path / "b.kicad_pcb"
    plan = plan_placement(raw, out, place_board=False)
    assert "keepouts" in plan["rules"]
    plan["parts"]["U9"].update(x_mm=4, y_mm=15, rotation_deg=0)
    plan["parts"]["C1"].update(x_mm=at[0], y_mm=at[1], rotation_deg=0, layer=layer)
    again = check_placement_plan(raw, plan, out)
    rows = again["rules"]["keepouts"]["rows"]
    named = [(r["ref"], r["keepout_of"] or r["keepout"].split()[0]) for r in rows]
    if owner == "MH1" and brief:
        rows = again["rules"]["mounting_holes"]["rows"]
        named = [(r["ref"], r["hole"]) for r in rows]
    assert named == [("C1", owner)] * (owner is not None)
    assert again["ok"] is (owner is None), again["rules"]
    build_pcb(apply_placement_plan(raw, plan)[0], out)
    assert between_parts(out) == ["items_not_allowed"] * len(rows)


@pytest.mark.parametrize(
    "part, x, found",
    [
        ("Chip", 20, {}),
        ("Lead", 20, {}),
        ("Chip", 25, {"courtyard_overlaps": 1}),
        ("Lead", 26, {"courtyard_overlaps": 1, "pth_in_courtyard": 1}),
    ],
)
def test_check_placement_takes_a_shield_for_a_frame(part, x, found, tmp_path):
    out, at = tmp_path / "b.kicad_pcb", {"U1": (20, 15), "C1": (x, 18)}
    raw = spec({"U1": "Shield", "C1": part}, {"A": "U1.1", "B": "C1.1"}, {}, (40, 30))
    raw.pop("placement")
    for row in raw["parts"]:
        row["pcb_at_mm"] = at[row["ref"]]
    build_pcb(raw, out, place_board=False)
    counts = check_placement(out)["counts"]
    names = ("courtyard_overlaps", "pth_in_courtyard")
    assert {n: counts[n] for n in names if counts[n]} == found
    kicad = {"courtyards_overlap": "courtyard_overlaps", "pth_inside_courtyard": "pth_in_courtyard"}
    assert {kicad[k] for k in between_parts(out)} == set(found)


def test_a_catalog_part_is_the_box_it_is_written_with():
    raw = {"parts": [{"ref": "R1", "value": "x", "footprint": "0603"}], "nets": []}
    chip = part_of(parse_spec(raw, strict=False).parts[0])
    assert chip.solids == [chip.box] and chip.drawn.box == pytest.approx(chip.box)


def test_many_fixed_parts_are_checked_in_no_time(tmp_path):
    parts = {f"C{n}": "Pegged" for n in range(120)}
    at = {f"C{n}": (5 + 6 * (n % 12), 5 + 10 * (n // 12)) for n in range(120)}
    circuit = parse_spec(spec(parts, {"A": "C1.1 C2.1"}, at, (100, 120)))
    problem = problem_from_circuit(circuit)
    start = time.process_time()
    Brief.from_dict(circuit.placement).check(problem)
    assert time.process_time() - start < 3
