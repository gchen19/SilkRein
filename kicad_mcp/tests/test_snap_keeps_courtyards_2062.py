"""SR-2062 — the final grid snap must not round two legal parts into each other.

``place_board`` legalizes courtyards and then rounds every part to the grid on
its own. Two parts left in contact can each round toward the other. A pair that
carries the routing-channel ring loses ring; a bare-packed pair (a tight IC and
its tucked cap) comes out with overlapping courtyards. On the 2-layer TPS61235
board that put the CC cap 0.23 mm under the IC's pin row and left FB and a GND
pad unroutable (four router tests, floor 0 -> 3).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import (
    BoardPlacerConfig,
    _penetration,
    _snap_to_grid_keeping_courtyards,
    _undoes_forced_rotation,
)
from kicad_mcp.authoring.pcb_writer import parse_spec
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))

GRID = 0.5


def _parts(*footprints):
    spec = {"parts": [{"ref": f"X{i + 1}", "value": "x", "footprint": fp}
                      for i, fp in enumerate(footprints)], "nets": []}
    return parse_spec(spec).parts


def _snap(before):
    return {r: (round(x / GRID) * GRID, round(y / GRID) * GRID)
            for r, (x, y) in before.items()}


def _overlaps(parts, positions):
    rects = {p.ref: geom.courtyard_rect_world(p, at=positions[p.ref], rot_deg=0.0)
             for p in parts}
    refs = sorted(rects)
    return [(a, b) for i, a in enumerate(refs) for b in refs[i + 1:]
            if _penetration(rects[a], rects[b]) > 1e-3]


def _run(parts, before, snapped=None, **kw):
    positions = _snap(before)
    rot = {p.ref: 0.0 for p in parts}
    report = _snap_to_grid_keeping_courtyards(
        parts, before, positions, rot, GRID,
        set(before) if snapped is None else snapped, **kw)
    return positions, report


def _column(parts, x=0.0):
    """``parts`` stacked down +y in courtyard contact (4 um of air between
    each), at the first phase of the grid where rounding makes X1/X2 collide."""
    boxes = [geom.courtyard_rect_world(p, at=(0.0, 0.0), rot_deg=0.0) for p in parts]
    for k in range(50):
        y = 0.01 * k
        before = {parts[0].ref: (x, y)}
        for prev, cur, p in zip(boxes[:-1], boxes[1:], parts[1:], strict=True):
            y += prev[3] - cur[1] + 0.004
            before[p.ref] = (x, y)
        if not _overlaps(parts, before) and ("X1", "X2") in _overlaps(parts, _snap(before)):
            return before
    pytest.fail("no grid phase makes this column collide")


def test_a_cap_rounded_into_its_ic_steps_back_out():
    parts = _parts("SOIC-8", "0402")
    before = _column(parts)

    positions, report = _run(parts, before)

    assert not _overlaps(parts, positions)
    assert [(r["pair"], r["moved"]) for r in report] == [(("X1", "X2"), "X2")]
    assert positions["X1"] == _snap(before)["X1"], "the IC stays; the cap steps off it"
    assert positions["X2"][1] == _snap(before)["X2"][1] + GRID
    for x, y in positions.values():                      # still on the grid
        assert abs(x / GRID - round(x / GRID)) < 1e-9
        assert abs(y / GRID - round(y / GRID)) < 1e-9


def test_a_board_the_snap_did_not_make_worse_is_untouched():
    parts = _parts("SOIC-8", "0402", "0603")
    ic_bot = geom.courtyard_rect_world(parts[0], at=(0.0, 0.0), rot_deg=0.0)[3]
    # X2 overlaps the IC going in (a deliberate tuck); X3 is clear before and after.
    before = {"X1": (0.0, 0.0), "X2": (0.0, ic_bot + 0.3), "X3": (9.1, 0.2)}
    assert _overlaps(parts, before) == [("X1", "X2")]
    positions, report = _run(parts, before)
    assert report == []
    assert positions == _snap(before)


def test_two_two_pad_parts_are_left_as_main_leaves_them():
    """Scope: only a pair with a multi-pin part is repaired. bq25622's input
    caps and test_board_autoroute's channel-0 fixture round into each other on
    main, and placement floors are calibrated on that."""
    parts = _parts("0402", "0402")
    before = {"X1": (0.0, 0.26), "X2": (0.0, 1.405)}       # 1.145 apart: legal by 5 um
    assert not _overlaps(parts, before)
    assert _overlaps(parts, _snap(before)) == [("X1", "X2")]
    positions, report = _run(parts, before)
    assert report == []
    assert positions == _snap(before)


def test_a_column_shifts_outward_from_its_ic():
    parts = _parts("SOIC-8", "0402", "0603")
    before = _column(parts)

    positions, report = _run(parts, before)

    assert not _overlaps(parts, positions)
    assert positions["X1"] == _snap(before)["X1"]
    assert report[0]["moved"] == "X2"
    assert {r["moved"] for r in report} <= {"X2", "X3"}


def test_a_part_the_snap_did_not_move_is_never_moved():
    parts = _parts("SOIC-8", "0402")
    before = _column(parts)
    pinned = _snap(before)["X2"]
    before["X2"] = pinned                                  # held: not snapped
    assert _overlaps(parts, _snap(before)) == [("X1", "X2")]
    positions, report = _run(parts, before, snapped={"X1"})
    assert positions["X2"] == pinned
    # the pair overlapped going in once X2 is held there, so nothing is "created"
    assert report == [] and positions["X1"] == _snap(before)["X1"]


def test_a_cap_held_by_its_keep_in_region_leaves_the_step_to_the_ic():
    parts = _parts("SOIC-8", "0402")
    before = _column(parts)
    cap = _snap(before)["X2"]
    # the cap may not go further down, and stepping sideways out from under the
    # IC is far more than a snap's worth: the IC takes the one step instead
    regions = {"X2": ((-20.0, cap[1] - 0.57, 20.0, cap[1] + 0.57), (1.05, 0.57))}
    positions, report = _run(parts, before, clamp_regions=regions)
    assert not _overlaps(parts, positions)
    assert [r["moved"] for r in report] == ["X1"]
    assert positions["X2"] == cap
    assert positions["X1"][1] == _snap(before)["X1"][1] - GRID


def test_a_pair_with_nowhere_to_go_is_reported_not_looped_on():
    parts = _parts("SOIC-8", "0402")
    before = _column(parts)
    snapped = _snap(before)
    regions = {}
    for p in parts:                                        # each boxed in where it is
        x0, y0, x1, y1 = geom.courtyard_rect_world(p, at=snapped[p.ref], rot_deg=0.0)
        regions[p.ref] = ((x0, y0, x1, y1), ((x1 - x0) / 2, (y1 - y0) / 2))
    positions, report = _run(parts, before, clamp_regions=regions)
    assert positions == snapped
    assert report == [{"pair": ("X1", "X2"), "moved": None, "from": None, "to": None}]


# --- the board that found it ------------------------------------------------

def _footprint_origins(pcb_text: str) -> dict[str, tuple[float, float]]:
    out = {}
    for blk in pcb_text.split("\n\t(footprint ")[1:]:
        at = re.search(r"\(at ([-\d.]+) ([-\d.]+)", blk)
        ref = re.search(r'\(property "Reference" "([^"]+)"', blk)
        out[ref.group(1)] = (float(at.group(1)), float(at.group(2)))
    return out


def test_tps61235_2layer_cc_cap_clears_the_ic_pin_row(tmp_path):
    """The CC cap sits a routing track below the IC's signal-pin row, not
    0.23 mm under it with its GND pad beneath the FB pin."""
    import test_tps61235_2layer as t2

    with seeded_footprints(t2._FP):
        t2._register()
        spec = t2._spec()
        res = build_project(spec, tmp_path / "p", project_name="t", place_board=True,
                            layout_recipes=["tps61235_2layer"],
                            extra_lib_symbols=t2.LIB_SYMBOLS)
        at = _footprint_origins(Path(res["files"]["pcb"]).read_text())
        by_ref = {p.ref: p for p in parse_spec(spec, strict=True).parts}
        u1 = geom.courtyard_rect_world(by_ref["U1"], at=at["U1"], rot_deg=0.0)
        c5 = geom.courtyard_rect_world(by_ref["C5"], at=at["C5"], rot_deg=0.0)
    assert _penetration(u1, c5) <= 1e-3, (u1, c5)
    # pin row bottom = courtyard bottom - 0.25; cap pad top = courtyard top + 0.25
    gap = (c5[1] + geom.COURTYARD_CLEARANCE_MM) - (u1[3] - geom.COURTYARD_CLEARANCE_MM)
    assert gap >= 0.5, f"CC cap pads {gap:.3f} mm below the pin row"


@pytest.mark.parametrize("grid", [0.0, -1.0])
def test_no_grid_is_a_no_op(grid):
    parts = _parts("SOIC-8", "0402")
    before = _column(parts)
    positions = _snap(before)
    assert _snap_to_grid_keeping_courtyards(
        parts, before, positions, {}, grid, set(before)) == []
    assert positions == _snap(before)


# --- the refine may not turn a forced part back ------------------------------
# Found by this change: moving one cap a grid step sent the tps56a37 hill-climb
# down a path that rotated C1 off its ``loop_orient_force`` angle, so
# test_1404's "forced rotation reaches the placement" read 0 for a forced 90.

@pytest.mark.parametrize("rot_ovr,undoes", [
    ({"C1": 0.0}, True),          # forced 90, proposed 0
    ({"C1": 90.0}, False),        # the forced angle itself
    ({"C1": 450.0}, False),       # ... modulo a turn
    ({"C2": 0.0}, True),          # the other force table
    ({"C9": 180.0}, False),       # not forced: free to rotate
    ({}, False),                  # a shift carries no rotation
])
def test_a_refine_move_off_a_forced_angle_is_recognised(rot_ovr, undoes):
    cfg = BoardPlacerConfig(loop_orient_force={"C1": 90.0},
                            cluster_rot_force={"C2": 270.0})
    assert _undoes_forced_rotation(rot_ovr, cfg) is undoes


def test_nothing_forced_means_nothing_is_refused():
    assert not _undoes_forced_rotation({"C1": 0.0}, BoardPlacerConfig())
    assert not _undoes_forced_rotation(
        {"C1": 0.0}, BoardPlacerConfig(loop_orient_force={}, cluster_rot_force={}))
