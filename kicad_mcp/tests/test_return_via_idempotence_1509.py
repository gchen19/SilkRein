"""SR-1509 — `generate_return_vias` must be idempotent.

It is called by BOTH `recipes/placement_suite.py` (inside the recipe flow) and
`scripts/router_bench.py`. A board built through the flow and then handed to the
bench therefore got every return via TWICE — measured on bq25622's pre-route
board, 14 of 16 vias were 7 exact-duplicate pairs (same position, size, drill and
net). Distance zero, not the near-co-location of SR-1300 (closed).

It surfaced only as `holes_co_located` DRC **warnings**, so `drc_errors` stayed
clean and nothing flagged it — 123 of them across SR-1454's 62 bench reports, which
I initially misread as a Freerouting defect (see SR-1508).
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from kicad_mcp.authoring.recipes.hot_loop import (
    _VIA_SAME_HOLE_MM,
    _drop_vias_already_on_board,
)

_PCB = """(kicad_pcb
  (via (at 152.1625 100.5875) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 11))
  (via (at 143.1325 100.5875) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 11))
)"""


@pytest.fixture()
def board(tmp_path):
    p = tmp_path / "b.kicad_pcb"
    p.write_text(_PCB)
    return p


def _via(x, y):
    return NS(at_mm=(x, y))


def test_a_via_on_an_occupied_point_is_dropped(board):
    kept = _drop_vias_already_on_board([_via(152.1625, 100.5875)], board)
    assert kept == [], "re-applying must not duplicate an existing drill"


def test_a_via_on_a_free_point_survives(board):
    fresh = _via(10.0, 10.0)
    assert _drop_vias_already_on_board([fresh], board) == [fresh]


def test_it_filters_rather_than_all_or_nothing(board):
    fresh = _via(10.0, 10.0)
    kept = _drop_vias_already_on_board([_via(152.1625, 100.5875), fresh], board)
    assert kept == [fresh]


def test_applying_twice_is_the_same_as_once(board):
    """The property the name promises."""
    wanted = [_via(152.1625, 100.5875), _via(10.0, 10.0)]
    once = _drop_vias_already_on_board(wanted, board)
    twice = _drop_vias_already_on_board(once, board)
    assert once == twice


def test_position_match_ignores_net_and_size():
    """Two drills at one point are a duplicate whatever the net — a return via
    landing on an existing hole has nothing to add."""
    import pathlib
    import tempfile
    d = pathlib.Path(tempfile.mkdtemp()) / "x.kicad_pcb"
    d.write_text('(kicad_pcb (via (at 1.0 2.0) (size 0.8) (drill 0.4) (net 99)))')
    assert _drop_vias_already_on_board([_via(1.0, 2.0)], d) == []


def test_within_a_micrometre_is_the_same_hole(board):
    """KiCad writes positions at 1 um, so a sub-um difference is one drill.

    ⚠ This is why the check is a TOLERANCE and not `round(x, 3)`: rounding
    quantises, and 152.1625 -> 152.162 while 152.1626 -> 152.163, so two points
    0.1 nm apart can land in different buckets. Measured while writing this test.
    """
    eps = _VIA_SAME_HOLE_MM / 4
    assert _drop_vias_already_on_board([_via(152.1625 + eps, 100.5875)], board) == []


def test_a_via_further_than_the_tolerance_survives(board):
    """The filter must not swallow a genuinely distinct via."""
    far = _via(152.1625 + 10 * _VIA_SAME_HOLE_MM, 100.5875)
    assert _drop_vias_already_on_board([far], board) == [far]


def test_an_unreadable_board_never_drops_anything(tmp_path):
    """Fail OPEN. This filter must never be able to remove a via the caller
    needs just because the board could not be parsed."""
    wanted = [_via(1.0, 1.0), _via(2.0, 2.0)]
    assert _drop_vias_already_on_board(wanted, tmp_path / "missing.kicad_pcb") == wanted
    bad = tmp_path / "bad.kicad_pcb"
    bad.write_text("(kicad_pcb (via (at NOT_A_NUMBER 1.0)))")
    assert _drop_vias_already_on_board(wanted, bad) == wanted


def test_a_board_with_no_vias_is_a_no_op(tmp_path):
    p = tmp_path / "empty.kicad_pcb"
    p.write_text("(kicad_pcb)")
    wanted = [_via(1.0, 1.0)]
    assert _drop_vias_already_on_board(wanted, p) == wanted
