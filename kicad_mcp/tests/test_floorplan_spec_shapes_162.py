"""#162 — a library part of a spec with a ``placement`` block is placed, refused and judged in the
shape its footprint draws, not in one box with room for its reference."""

from __future__ import annotations

import math

import pytest
from silkrein.layout.authoring.pcb.board_emit import build_pcb
from silkrein.layout.authoring.pcb.floorplan.brief import BriefError
from silkrein.layout.authoring.pcb.floorplan.spec_part import part_of
from silkrein.layout.authoring.pcb.floorplan.verdict import Placed, by_shape
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

LAND = '(pad "{}" smd {} (at {} {}) (size {} {}) (layers "F.Cu" "F.Mask" "F.Paste"))'
LEAD = '(pad "{}" thru_hole circle (at {} 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu" "*.Mask"))'
PEG = '(pad "" np_thru_hole circle (at {} {}) (size 2 2) (drill 2) (layers "*.Cu" "*.Mask"))'
RECT = '(fp_rect (start {} {}) (end {} {}) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))'
ROUND = '(fp_circle (center 0 0) (end {} 0) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))'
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
    assert plug.drawn.drills == [(-1, 5, 1, 7)]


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
    ],
)
def test_fixed_parts_are_refused_where_kicad_reports_them(tmp_path, parts, nets, at, said):
    raw = spec(parts, nets, {"C1": (10, 10), "C2": at})
    if said is None:
        assert build(raw, tmp_path)["ok"] is True
        return
    with pytest.raises(BriefError, match=said):
        build(raw, tmp_path)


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
    raw = spec({"C1": "Can", "C2": "Can"}, {"A": "C1.1 C2.1"}, {})
    parts = parse_spec(raw).parts
    at = {"C1": (10, 10), "C2": (18, 18)}
    assert Placed(parts, at).apart("C1", "C2")
    assert not Placed(parts, at, overlaps=[("C2", "C1", 0.1)]).apart("C1", "C2")
    # two the user fixed are looked at
    assert Placed(parts, at, locked=("C1", "C2")).apart("C1", "C2")
    assert not Placed(parts, {**at, "C2": (17, 17)}, locked=("C1", "C2")).apart("C1", "C2")


def test_only_a_board_the_floorplan_placed_is_judged_by_shape():
    circuit = parse_spec(spec({"C1": "Can"}, {"A": "C1.1"}, {}))
    assert by_shape(circuit, None) is None
    assert by_shape(circuit, {"strategy": "cascade"}) is None
    assert by_shape(circuit, {"strategy": "floorplan"}) is not None
