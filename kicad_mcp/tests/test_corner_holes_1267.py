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


def hole(ref, footprint="MountingHole:MountingHole_3.2mm_M3_Pad", at=(25, 20)):
    return Part(ref, footprint, [Pad("1", "GND", 0, 0, 5.5, 5.5, True)], (-3, -3, 3, 3), at, 0.0)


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


def placed(problem, brief=None):
    got = solve(problem, brief, moves=200)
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


def test_a_start_that_keeps_the_corners_wins_over_a_cheaper_one(monkeypatch):
    """Four starts are made. One in which the holes gave their corners up costs less."""
    run, starts = Annealer.run, []

    def gives_up_first(self, moves, **kw):
        starts.append(self)
        if len(starts) == 1:
            self._let_go(lambda _i: True)
        run(self, moves, **kw)
        cost = float(len(starts))
        monkeypatch.setattr(self.s, "total", lambda: cost)

    monkeypatch.setattr(Annealer, "run", gives_up_first)
    got = placed(board(*HOLES, *CIRCUIT))
    assert len(starts) == 4 and starts[0].corners == set()
    assert len(got.report["corner_holes"]) == 4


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
