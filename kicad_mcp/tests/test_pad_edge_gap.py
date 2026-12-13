"""Edge-based pad-to-pad distance — the trace-length metric (kickoff
``design/_archive/trace_distance_metric_kickoff_2026-06-15.md``).

A connecting trace runs *edge to edge*, not centre to centre. Centre-to-centre
overstates the trace by ~half each pad's span and mis-ranks orientations: a wide
pad has a far centre but a near edge, so the centre is an artifact of pad size.
These tests pin the rect-to-rect helpers on the cases where centre and edge
diverge most: a wide pad facing vs. broadside, and a 1206 at 0° vs 90°.
"""
from __future__ import annotations

import math

import pytest

from kicad_mcp.authoring.pcb import footprint_geom as geom


# --- rect_gap: the axis-aligned rect-to-rect minimum distance -----------------

def test_rect_gap_horizontal_separation():
    # inner edges 2 mm apart on x, aligned on y
    a = (0.0, 0.0, 1.0, 1.0)
    b = (3.0, 0.0, 4.0, 1.0)
    assert geom.rect_gap(a, b) == pytest.approx(2.0)


def test_rect_gap_diagonal_is_corner_to_corner():
    # nearest corners (1,1) and (4,5): a 3-4-5 triangle
    a = (0.0, 0.0, 1.0, 1.0)
    b = (4.0, 5.0, 6.0, 7.0)
    assert geom.rect_gap(a, b) == pytest.approx(5.0)


def test_rect_gap_overlap_and_touch_are_zero():
    a = (0.0, 0.0, 2.0, 2.0)
    assert geom.rect_gap(a, (1.0, 1.0, 3.0, 3.0)) == 0.0   # overlap
    assert geom.rect_gap(a, (2.0, 0.0, 4.0, 2.0)) == 0.0   # edge-touch


# --- pad_rect_world: rotation-aware world AABB --------------------------------

def test_pad_rect_world_grid_rotations_are_exact():
    # 1206 pad 1 is 1.25 (x) × 1.8 (y), local centre (-1.5, 0). Placed centre at
    # the origin: at 0° the world rect is 1.25 wide × 1.8 tall; at 90° they swap.
    r0 = geom.pad_rect_world("1206", "1", (0.0, 0.0), 0.0)
    assert (r0[2] - r0[0]) == pytest.approx(1.25)
    assert (r0[3] - r0[1]) == pytest.approx(1.8)
    r90 = geom.pad_rect_world("1206", "1", (0.0, 0.0), 90.0)
    assert (r90[2] - r90[0]) == pytest.approx(1.8)
    assert (r90[3] - r90[1]) == pytest.approx(1.25)


def test_pad_rect_world_unknown_pad_is_none():
    assert geom.pad_rect_world("1206", "99", (0.0, 0.0), 0.0) is None
    assert geom.pad_rect_world("NO_SUCH_FP", "1", (0.0, 0.0), 0.0) is None


# --- pad_edge_gap on a real footprint -----------------------------------------

def test_pad_edge_gap_1206_rotation_changes_the_gap():
    """Two 1206 pads whose CENTRES are a fixed 3.0 mm apart. The edge gap depends
    on each pad's facing dimension — centre-to-centre is blind to it."""
    fp, ca, cb = "1206", (0.0, 0.0), (3.0, 0.0)
    # both pads 0°: each is 1.25 wide → edge gap 3.0 − 1.25/2 − 1.25/2 = 1.75
    g0 = geom.pad_edge_gap(fp, "1", ca, 0.0, fp, "2", cb, 0.0)
    assert g0 == pytest.approx(3.0 - 1.25)
    # both pads 90°: each presents its 1.8 face → edge gap 3.0 − 1.8 = 1.2
    g90 = geom.pad_edge_gap(fp, "1", ca, 90.0, fp, "2", cb, 90.0)
    assert g90 == pytest.approx(3.0 - 1.8)
    # the centre distance is identical (3.0) in BOTH — edge tells them apart
    assert g0 != pytest.approx(g90)


def test_wide_pad_edge_gap_facing_beats_broadside():
    """The crux of the kickoff: a WIDE pad has a far centre but a near edge. The
    rotation that points the wide pad's long side at the target has the SHORTER
    edge gap, while centre-to-centre cannot see the difference. Modelled with
    explicit rects (rect_gap is the orientation objective)."""
    target = (4.0, -0.25, 4.5, 0.25)           # small fixed pad, centre at (4.25, 0)
    centre = (0.0, 0.0)
    # wide pad 3.0 (x) × 0.5 (y), centre at origin:
    facing = geom._rect_aabb(*centre, 3.0, 0.5, 0.0)     # long side toward target
    broadside = geom._rect_aabb(*centre, 3.0, 0.5, 90.0)  # turned 90° away
    gap_facing = geom.rect_gap(facing, target)
    gap_broadside = geom.rect_gap(broadside, target)
    assert gap_facing < gap_broadside
    # facing edge: 4.0 − 1.5 = 2.5 ; broadside edge: 4.0 − 0.25 = 3.75
    assert gap_facing == pytest.approx(2.5)
    assert gap_broadside == pytest.approx(3.75)
    # centre-to-centre is 4.25 for BOTH — blind to the orientation
    cc = math.hypot(target[0] + 0.25 - centre[0], 0.0)
    assert cc == pytest.approx(4.25)


def test_pad_edge_gap_unknown_pad_falls_back_to_centre():
    g = geom.pad_edge_gap("1206", "99", (0.0, 0.0), 0.0, "1206", "1", (3.0, 0.0), 0.0)
    assert g == pytest.approx(3.0)   # centre-to-centre fallback
