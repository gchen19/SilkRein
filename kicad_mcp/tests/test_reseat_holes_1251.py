"""#1251: the decoupler re-seat knows what the last guard keeps parts out of.

It put a capacitor on a mounting hole; the guard after it moved the capacitor off, to
wherever was free, and the report kept the distance the re-seat had measured.
"""
from __future__ import annotations

import math

import pytest
from silkrein.layout.authoring.pcb import placer_cascade
from silkrein.layout.authoring.pcb.keepout_field import HOLE
from silkrein.layout.authoring.pcb.placer_function_groups import reseat_far_decouplers
from silkrein.layout.authoring.pcb.placer_keepouts import keepout_field

from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from tests.test_stepped_courtyard_1152 import _spec

BOUND_MM = 3.0


def _place(size, hole=None, **board):
    if hole is not None:
        board["mounting_holes"] = [{"at_mm": list(hole), "diameter_mm": 2.2}]
    circuit = parse_spec(_spec(size_mm=list(size), **board))
    return circuit, place_board(circuit)


def _said(placed) -> float:
    return placed.report["decoupler_reseat"]["reseated"]["C1"]["distance_mm"]


def _is(placed) -> float:
    return placed.report["decoupler_distances"]["C1"]["distance_mm"]


def test_a_hole_on_the_nearest_seat_leaves_the_next_one():
    """The issue's board: 4.73 mm away, and 2.236 mm in the report."""
    _circuit, placed = _place((31, 30), (5.0, 18.0))
    assert _is(placed) <= BOUND_MM
    assert _said(placed) == pytest.approx(_is(placed), abs=1e-3)
    assert placed.report["decouplers_far"] == {}
    assert placed.score.lex_tuple() == (0, 0, 0, 0)


@pytest.mark.parametrize("size", [(31, 30), (30, 26)])
def test_wherever_the_hole_is_the_seat_is_the_one_reported(size):
    """A hole at every whole millimetre up to 3 mm round the free seat. Of the 98 boards 29
    reported another distance; a seat past the bound is one that says what is in the way."""
    _circuit, free = _place(size)
    x0, y0 = free.positions["C1"]
    wrong, silent, on_hole = [], [], []
    for dx in range(-3, 4):
        for dy in range(-3, 4):
            circuit, placed = _place(size, (x0 + dx, y0 + dy))
            done = placed.report.get("decoupler_reseat") or {"reseated": {}, "blocked": {}}
            row = done["reseated"].get("C1") or done["blocked"].get("C1")
            if row is not None and row["distance_mm"] != _is(placed):
                wrong.append((dx, dy, row["distance_mm"], _is(placed)))
            if _is(placed) > BOUND_MM and "mounting hole" not in row["reason"]:
                silent.append((dx, dy, row))
            field = keepout_field(circuit.parts, circuit.board)
            by_ref = {p.ref: p for p in circuit.parts}
            on_hole += [(dx, dy) for r in field.intrusions(
                by_ref, placed.positions, placed.rotations)
                if r.get("kind") == HOLE and r["ref"] == "C1"]
    assert (wrong, silent, on_hole) == ([], [], [])


def test_the_reseat_itself_stays_off_the_hole(monkeypatch):
    """Not only what the guard after it makes of the pose."""
    seen = {}
    real = placer_cascade.cascade_reseat

    def spy(p):
        real(p)
        seen.update(p.positions)
    monkeypatch.setattr(placer_cascade, "cascade_reseat", spy)
    _circuit, placed = _place((31, 30), (5.0, 18.0))
    assert math.dist(seen["C1"], (5.0, 18.0)) > 1.1
    # nothing was left for the guard: the capacitor stands where the re-seat put it, against
    # the module (a rigid move of the whole layout may follow)
    for axis in (0, 1):
        assert (seen["C1"][axis] - seen["U1"][axis]
                == pytest.approx(placed.positions["C1"][axis] - placed.positions["U1"][axis]))


def test_a_cap_whose_last_seat_the_hole_takes_goes_to_the_nearest_past_it():
    """The hole covers every seat inside 3 mm: the capacitor is not left 15 mm away."""
    _circuit, placed = _place((31, 30), (4.0, 17.0))
    row = placed.report["decoupler_reseat"]["reseated"]["C1"]
    assert BOUND_MM < row["distance_mm"] == _is(placed) < 5.0 < 14.0 < row["from_mm"]
    assert "within 3 mm of U1.1: in the way: " in row["reason"]
    assert "mounting hole MH1" in row["reason"]
    assert list(placed.report["decouplers_far"]) == ["C1"]
    assert placed.score.lex_tuple() == (0, 0, 0, 0)


def test_a_cap_with_nothing_nearer_stays_and_says_so():
    """The same board asked again: the capacitor is at the nearest pose the hole leaves."""
    circuit, placed = _place((31, 30), (4.0, 17.0))
    before = dict(placed.positions)
    done = reseat_far_decouplers(
        circuit.parts, placed.positions, placed.rotations, circuit.nets,
        outline=(0.0, 0.0, 31.0, 30.0), cfg=BoardPlacerConfig(),
        keepouts=keepout_field(circuit.parts, circuit.board))
    assert done["reseated"] == {} and placed.positions == before
    assert "mounting hole MH1" in done["blocked"]["C1"]["reason"]
    assert done["blocked"]["C1"]["distance_mm"] == _is(placed)


def test_the_report_follows_a_part_a_later_pass_moves(monkeypatch):
    """Whatever moves the capacitor after the re-seat: the distance is the final one."""
    real = placer_cascade.clear_the_edge

    def nudge(p):
        real(p)
        x, y = p.positions["C1"]
        p.positions["C1"] = (x, y + 1.0)
    before = _said(_place((80, 60))[1])
    monkeypatch.setattr(placer_cascade, "clear_the_edge", nudge)
    placed = _place((80, 60))[1]
    assert _said(placed) == pytest.approx(_is(placed), abs=1e-3)
    assert _said(placed) != pytest.approx(before, abs=1e-3)


def test_a_board_without_a_hole_is_placed_as_before():
    placed = _place((80, 60))[1]
    assert _said(placed) == _is(placed) < BOUND_MM
