"""#1320: ``check_placement`` reads a round pad turned off a right angle as the circle it is,
and ``_round_poly`` covers both ends of a slot's long sides."""

from __future__ import annotations

import math

import pytest
from silkrein.core.authoring.outline_shape import point_in_polygon
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.layout.authoring.pcb.placement_check import _round_poly, check_placement

from .placement_1892_boards import chip, toy_board


def hole(x, y, rot=0, *, drill="3.2", size=(3.2, 3.2), crt=None):
    return {"ref": "MH1", "at": (x, y, rot), "crt": crt, "pads": [("", 0, 0, *size, "", drill)]}


def test_a_circle_pad_turned_45_keeps_its_diameter(tmp_path):
    pcb = tmp_path / "toy.kicad_pcb"
    pcb.write_text(toy_board([hole(10, 10, 45), chip("R1", 25, 18)]))
    pad = next(p for p in read_placed_board(pcb).pads if p.ref == "MH1")
    assert pad.radius == pytest.approx(1.6)
    assert pad.core == pytest.approx((10.0, 10.0, 10.0, 10.0))
    assert pad.rect == pytest.approx((8.4, 8.4, 11.6, 11.6))
    assert pad.local_size == pytest.approx((3.2, 3.2))


def test_a_resistor_clear_of_a_turned_round_hole_is_not_a_short(tmp_path):
    """The board from #1320: 3.2 mm round hole at (10, 10) turned 45 deg, 0603 resistor
    at (7.75, 12.97) turned 270 deg."""
    pcb = tmp_path / "toy.kicad_pcb"
    pcb.write_text(toy_board([hole(10, 10, 45), chip("R1", 7.75, 12.97, 270)]))
    got = check_placement(pcb, run_drc=False)
    assert got["pad_conflicts"] == []


def test_a_turned_round_hole_still_reports_a_real_short(tmp_path):
    pcb = tmp_path / "toy.kicad_pcb"
    pcb.write_text(toy_board([hole(10, 10, 45), chip("R1", 12.5, 10, 0)]))
    got = check_placement(pcb, run_drc=False)
    assert [sorted(r["pads"]) for r in got["pad_conflicts"]] == [["MH1.", "R1.1"]]


@pytest.mark.parametrize("angle", [0.0, 20.0, 45.0, 90.0])
def test_a_slot_polygon_holds_both_ends_of_each_long_side(angle):
    ca, sa = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    half, r = 2.0, 0.6
    poly = _round_poly((-half * ca, -half * sa), (half * ca, half * sa), r)
    for s in (-1, 1):
        for side in (-1, 1):
            point = (s * half * ca - side * r * sa, s * half * sa + side * r * ca)
            assert point_in_polygon(point, poly), (angle, s, side, point)


@pytest.mark.parametrize("angle", [0.0, 20.0, 45.0, 90.0])
def test_a_round_polygon_keeps_its_winding(angle):
    ca, sa = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    for a, b in (((0.0, 0.0), (0.0, 0.0)), ((-2.0 * ca, -2.0 * sa), (2.0 * ca, 2.0 * sa))):
        poly = _round_poly(a, b, 0.6)
        signs = {
            ((poly[(i + 1) % len(poly)][0] - poly[i][0])
             * (poly[(i + 2) % len(poly)][1] - poly[(i + 1) % len(poly)][1])
             - (poly[(i + 1) % len(poly)][1] - poly[i][1])
             * (poly[(i + 2) % len(poly)][0] - poly[(i + 1) % len(poly)][0])) > 0
            for i in range(len(poly))
        }
        assert signs == {True}, (angle, a, b)
