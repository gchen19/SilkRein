"""#1267 — a mounting hole given as a part goes to a corner of the board.

No net pulls it anywhere, so the floorplan left four of them in the middle of the circuit."""

from __future__ import annotations

import math
from dataclasses import replace

import pytest
from silkrein.layout.authoring.pcb.floorplan import solve
from silkrein.layout.authoring.pcb.floorplan.brief import Brief
from silkrein.layout.authoring.pcb.floorplan.mounting import is_mounting_hole
from silkrein.layout.authoring.pcb.floorplan.problem import Pad, Part, Problem
from silkrein.layout.authoring.pcb.floorplan.solve import Annealer

W, H = 50, 40
#: The middle of a hole of 6 mm is this far from both edges: 3 mm, the edge's room, and up to 0.5.
IN = 3.5


def hole(ref, footprint="MountingHole:MountingHole_3.2mm_M3_Pad", half=3):
    pads = [Pad("1", "GND", 0, 0, 5.5, 5.5, True)]
    return Part(ref, footprint, pads, (-half, -half, half, half), (25, 20), 0.0)


def two(ref, a, b):
    pads = [Pad("1", a, -0.8, 0, 0.8, 0.9, False), Pad("2", b, 0.8, 0, 0.8, 0.9, False)]
    return Part(ref, "R_0603", pads, (-1.5, -0.75, 1.5, 0.75), (25, 20), 0.0)


def header(ref, long):
    pads = [Pad(str(n), f"N{n}", 0, n * 2.54 - 1.27, 1.7, 1.7, True) for n in (0, 1)]
    return Part(ref, "PinHeader", pads, (-1.5, -long / 2, 1.5, long / 2), (25, 20), 0.0)


def board(*parts, outline=None, keepouts=()):
    outline = outline or [(0, 0), (W, 0), (W, H), (0, H)]
    return Problem(list(parts), outline, [], [list(k) for k in keepouts], frozenset({"GND"}), 2)


def square(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def placed(problem, brief=None, moves=200):
    got = solve(problem, brief, moves=moves)
    assert got.legal, got.report
    return got


HOLES = [hole(f"H{n}") for n in (1, 2, 3, 4)]
CIRCUIT = [two(f"R{n}", f"N{n}", f"N{n + 1}") for n in range(4)]


@pytest.mark.parametrize(
    ("name", "is_one"),
    [
        ("MountingHole:MountingHole_3.2mm_M3", True),
        ("MountingHole:MountingHole_2.7mm_M2.5_Pad_Via", True),
        ("Footprints:MountingHole_3.2mm_M3_DIN965_Pad", True),
        ("MountingHole_3.2mm_M3", True),
        ("Connector_USB:USB_A_With_MountingHole", False),
        ("Resistor_SMD:R_0603_1608Metric", False),
    ],
)
def test_a_hole_is_known_by_its_footprint(name, is_one):
    assert is_mounting_hole(hole("H1", name)) is is_one


def test_four_holes_take_the_four_corners():
    got = placed(board(*HOLES, *CIRCUIT))
    assert {r: got.positions[r] for r in ("H1", "H2", "H3", "H4")} == {
        "H1": (IN, IN),
        "H2": (W - IN, IN),
        "H3": (IN, H - IN),
        "H4": (W - IN, H - IN),
    }
    assert got.report["corner_holes"] == ["H1", "H2", "H3", "H4"]


def test_two_holes_stand_across_and_three_take_three_corners():
    got = placed(board(*HOLES[:2], *CIRCUIT))
    assert (got.positions["H1"], got.positions["H2"]) == ((IN, IN), (W - IN, H - IN))
    assert len({placed(board(*HOLES[:3], *CIRCUIT)).positions[f"H{n}"] for n in (1, 2, 3)}) == 3


def test_a_fifth_hole_is_a_part_like_any_other():
    got = placed(board(*HOLES, hole("H5"), *CIRCUIT))
    assert got.report["corner_holes"] == ["H1", "H2", "H3", "H4"]


@pytest.mark.parametrize(
    "said",
    [
        {"fixed": {"H1": {"at_mm": [25, 20]}}},
        {"regions": [{"refs": ["H1"], "rect_mm": [15, 10, 35, 30]}]},
        {"near": [{"a": "H1", "b": "R1", "max_mm": 8}]},
        {"edges": {"H1": "top"}},
    ],
)
def test_a_hole_somebody_said_something_about_is_left_to_that(said):
    got = placed(board(*HOLES, *CIRCUIT), Brief.from_dict(said))
    assert got.report["corner_holes"] == ["H2", "H3", "H4"]


def test_where_a_corner_is_taken_the_hole_is_beside_what_is_there():
    got = placed(board(*HOLES, *CIRCUIT, keepouts=[square(0, 0, 5, 5)]))
    x, y = got.positions["H1"]
    assert (x, y) != (IN, IN) and math.dist((x, y), (IN, IN)) <= 6
    assert got.positions["H4"] == (W - IN, H - IN)


def test_a_corner_that_is_off_the_board_or_full_is_passed_over():
    """An L: its upper right quarter is no board, and nothing near it is."""
    shape = [(0, 0), (25, 0), (25, 20), (W, 20), (W, H), (0, H)]
    got = placed(board(*HOLES, *CIRCUIT, outline=shape))
    assert got.report["corner_holes"] == ["H1", "H2", "H3"]
    assert got.positions["H3"] == (W - IN, H - IN)


def test_a_hole_gives_its_corner_up_when_the_board_does_not_work_out_with_it():
    """The header has to be on the left edge and takes all of it."""
    got = solve(
        board(*HOLES, *CIRCUIT, header("J1", H - 2)),
        Brief.from_dict({"edges": {"J1": "left"}}),
        moves=2000,
    )
    assert got.legal and got.report["corner_holes"] == []


def chip(ref, size=8.0, at=(25, 20), footprint="SO-8"):
    half = size / 2
    pads = [Pad("1", "N0", -half + 1, 0, 1, 1, False), Pad("2", "N1", half - 1, 0, 1, 1, False)]
    return Part(ref, footprint, pads, (-half, -half, half, half), at, 0.0)


@pytest.mark.parametrize("moves", [400, 2000])
@pytest.mark.parametrize(
    "said",
    [
        {"regions": [{"refs": ["U1"], "rect_mm": [0, 0, 10, 10]}]},
        {
            "fixed": {"U1": {"at_mm": [11.5, 4]}},
            "near": [{"a": "R1", "b": "U1.1", "max_mm": 2.5}],
        },
    ],
)
def test_a_rule_that_needs_a_corner_has_it(said, moves):
    """The part kept clear of the hole and out of its region, and that was taken for a result."""
    got = solve(board(*HOLES, *CIRCUIT, chip("U1")), Brief.from_dict(said), moves=moves)
    assert got.legal, got.report


def test_a_long_connector_keeps_its_edge_and_the_holes_give_way():
    outline = square(0, 0, 50, 50)
    long = solve(board(*HOLES, *CIRCUIT, header("J1", 40), outline=outline), moves=400)
    assert long.legal and set(long.report["edge_parts"]) == {"J1"}
    short = solve(board(*HOLES, *CIRCUIT, header("J1", 30), outline=outline), moves=400)
    assert short.legal and set(short.report["edge_parts"]) == {"J1"}
    assert len(short.report["corner_holes"]) == 4


def test_where_the_corners_do_not_work_out_the_result_is_the_one_without_them(monkeypatch):
    problem = board(*HOLES, *CIRCUIT, header("J1", H - 2))
    brief = Brief.from_dict({"edges": {"J1": "left"}})
    got = solve(problem, brief, moves=400)
    monkeypatch.setattr(Annealer, "_corners", lambda _self: set())
    assert got.positions == solve(problem, brief, moves=400).positions


@pytest.mark.parametrize("cut", [1, 2, 3, 5])
def test_the_holes_of_a_board_with_cut_corners_make_a_rectangle(cut):
    shape = [(cut, 0), (W - cut, 0), (W, cut), (W, H - cut)]
    shape += [(W - cut, H), (cut, H), (0, H - cut), (0, cut)]
    at = placed(board(*HOLES, *CIRCUIT, outline=shape)).positions
    (x, y) = at["H1"]
    assert (at["H2"], at["H3"], at["H4"]) == ((W - x, y), (x, H - y), (W - x, H - y))


def test_two_holes_take_the_other_diagonal_when_a_corner_is_taken():
    said = Brief.from_dict({"fixed": {"U1": {"at_mm": [8, 8]}}})
    at = placed(board(*HOLES[:2], *CIRCUIT, chip("U1", 14)), said).positions
    assert (at["H1"], at["H2"]) == ((W - IN, IN), (IN, H - IN))


@pytest.mark.parametrize("count", [2, 4])
def test_a_corner_that_has_a_hole_gets_no_second_one(count):
    said = Brief.from_dict({"fixed": {"H1": {"at_mm": [4, 4]}}})
    at = placed(board(*HOLES[:count], *CIRCUIT), said).positions
    assert at["H2"] == (W - IN, H - IN)
    assert {at[f"H{n}"] for n in range(3, count + 1)} <= {(W - IN, IN), (IN, H - IN)}
    assert len(set(at.values())) == len(at)


def test_the_boards_own_holes_have_their_corners_too():
    screws = [(4, 4), (W - 4, 4)]
    keep = [square(x - 3, y - 3, x + 3, y + 3) for x, y in screws]
    problem = board(*HOLES[:2], *CIRCUIT, keepouts=keep)
    problem.screws = [(*at, 3) for at in screws]
    at = placed(problem).positions
    assert {at["H1"], at["H2"]} == {(IN, H - IN), (W - IN, H - IN)}


def test_a_hole_that_has_to_be_in_a_corner_by_its_region_has_that_corner():
    said = Brief.from_dict({"regions": [{"refs": ["H1"], "rect_mm": [0, 0, 12, 12]}]})
    got = placed(board(*HOLES, *CIRCUIT), said, moves=1000)
    assert got.report["corner_holes"] == ["H2", "H3", "H4"]
    assert max(got.positions["H1"]) <= 9 and got.positions["H2"] == (W - IN, H - IN)


def test_on_a_narrow_board_the_second_hole_is_across_from_the_first():
    """A quarter of 13 mm is less than the hole is from the edges."""
    said = Brief.from_dict({"fixed": {"H1": {"at_mm": [IN, IN]}}})
    got = placed(board(*HOLES[:2], *CIRCUIT, outline=square(0, 0, 60, 13)), said)
    assert got.positions["H2"] == (60 - IN, 13 - IN)


def test_a_rule_that_is_out_of_reach_is_broken_by_no_more_than_without_the_corners():
    """The region leaves no room for the edge's clearance: both searches break the one rule."""
    said = Brief.from_dict({"regions": [{"refs": ["U1"], "rect_mm": [0, 0, 7.6, 7.6]}]})
    got = solve(board(*HOLES, *CIRCUIT, chip("U1", 7.5)), said, moves=1000)
    (row,) = [r for r in got.report["constraints"] if not r["met"]]
    assert row["broken_by_mm"] <= 1


def mains(width, height, long):
    """A terminal on the mains side of a relay, which is as long as its edge has room between
    two holes, and a circuit on 5 V on the other side."""

    def part(ref, footprint, w, h, *pads):
        pads = [Pad(str(n), net, x, y, 1, 1, False) for n, (net, x, y) in enumerate(pads, 1)]
        return Part(ref, footprint, pads, (-w / 2, -h / 2, w / 2, h / 2), (20, 15), 0.0)

    end = long / 2 - 1.5
    relay = [("5V", -6, -3), ("DRV", -6, 3), ("LINE", 6, -3), ("LOAD", 6, 3)]
    circuit = [("5V", -2, -1.5), ("GND", -2, 1.5), ("DRV", 2, -1.5), ("IO", 2, 1.5)]
    return board(
        part("J1", "TerminalBlock", 5, long, ("LINE", 0, -end), ("LOAD", 0, end)),
        part("K1", "Relay", 15, 10, *relay),
        part("U1", "X", 5, 5, *circuit),
        part("J2", "PinHeader", 3, 8, ("5V", 0, -2.5), ("GND", 0, 0), ("IO", 0, 2.5)),
        two("C1", "5V", "GND"),
        two("R1", "IO", "5V"),
        *HOLES,
        outline=square(0, 0, width, height),
    )


@pytest.mark.parametrize("size", [(45, 45, 24), (40, 40, 18), (45, 38, 22)])
def test_holes_on_ground_keep_away_from_the_mains(size):
    got = solve(mains(*size), moves=1000)
    assert got.legal and got.report["isolation"]["met"], got.report["isolation"]
    assert {"J1", "J2"} <= set(got.report["edge_parts"])


def test_a_hole_too_big_for_a_corner_does_not_keep_the_others_out():
    bars = [square(2, y - 1.5, 58, y + 1.5) for y in (10, 30)]
    shape = square(0, 0, 60, H)
    got = placed(board(hole("H1", half=8.25), *HOLES[1:], *CIRCUIT, outline=shape, keepouts=bars))
    assert got.report["corner_holes"] == ["H2", "H3", "H4"]


def test_a_hole_on_the_edge_by_its_prefix_goes_to_a_corner():
    """``P5`` reads as a plug, and a plug goes to an edge."""
    got = placed(board(*(replace(h, ref=f"P{n}") for n, h in enumerate(HOLES)), *CIRCUIT))
    assert len(got.report["corner_holes"]) == 4 and got.report["edge_parts"] == {}


def test_a_warm_start_leaves_the_holes_where_they_are():
    there = placed(board(*HOLES, *CIRCUIT))
    parts = [replace(p, at=there.positions[p.ref]) for p in (*HOLES, *CIRCUIT)]
    parts[0] = replace(parts[0], at=(25.0, 20.0))
    got = solve(board(*parts), moves=50, warm=True)
    assert got.report["corner_holes"] == []
    assert got.positions["H1"] != (IN, IN)
