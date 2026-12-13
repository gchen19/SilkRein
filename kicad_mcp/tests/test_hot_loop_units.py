"""Direct unit tests for the helpers the SR-1685 ``recipes/hot_loop.py`` split isolates.

This file was better covered than the others in the batch (15 of 50 definitions
never named by a test), so these concentrate on two things:

1. **A trap the split had to step around.** ``hot_loop.py`` defined
   ``_point_in_poly`` TWICE at top level. In one module the second rebinds the
   first, and Python resolves a global at CALL time — so all eight callers ran
   the second, including the five written next to the first. The two are not
   bit-identical (the first adds 1e-12 to a denominator). Cut along the section
   banners they land in different modules and the stitch callers silently switch
   implementation; no source-identity check notices, every definition is still
   "verbatim". Both lived in ``hot_loop_stitch`` in their original order until
   SR-1737 deleted the dead first one; the tests below pin that the module defines
   it ONCE now, and that the survivor — the one every caller always ran — is the
   live binding in every module that uses it.
2. The pure geometry the generators rest on, checkable by hand.

Helpers are imported from the ``hot_loop_*`` module that OWNS them, which is also
what makes a diff there select this file in ``ci_affected``.
"""
from __future__ import annotations

import ast
import inspect
import math
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.recipes import hot_loop, hot_loop_inner_link, hot_loop_stitch
from kicad_mcp.authoring.recipes.hot_loop_drc import (
    _DRC_BLOCKING_KINDS,
    _VIA_SAME_HOLE_MM,
    _drop_vias_already_on_board,
    _net_key,
)
from kicad_mcp.authoring.recipes.hot_loop_escape import _ground_via_ring
from kicad_mcp.authoring.recipes.hot_loop_inner_link import (
    _boxes_overlap,
    _errors_near,
    _outline_bbox,
)
from kicad_mcp.authoring.recipes.hot_loop_stitch import _point_in_poly, _poly_interior_point
from kicad_mcp.authoring.recipes.hot_loop_thermal import thermal_via_pitch_mm, via_field_window
from kicad_mcp.authoring.recipes.hot_loop_wide_vias import _via_array_positions

SQUARE = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
# a "U": the notch between the arms is outside, though inside the bounding box
U_SHAPE = [(0, 0), (10, 0), (10, 10), (7, 10), (7, 3), (3, 3), (3, 10), (0, 10)]


# --- the duplicate definition ----------------------------------------------------------

def test_point_in_poly_is_defined_once_and_the_survivor_is_the_live_one_everywhere():
    """SR-1737: the dead first definition (locals ``inside`` / ``xi``, the ``+ 1e-12``) is gone;
    a re-introduced duplicate fails the ``ast`` count here, not silently in a caller. The
    survivor's locals are ``c`` / ``x1`` — the one every caller always ran."""
    tree = ast.parse(inspect.getsource(hot_loop_stitch))
    defs = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_point_in_poly"]
    assert len(defs) == 1, [d.lineno for d in defs]
    live = hot_loop_stitch._point_in_poly
    assert "c" in live.__code__.co_varnames and "inside" not in live.__code__.co_varnames
    assert hot_loop._point_in_poly is live                         # the façade
    assert hot_loop_inner_link._point_in_poly is live              # the other user module
    assert _poly_interior_point.__globals__["_point_in_poly"] is live   # a stitch caller


@pytest.mark.parametrize("poly", [SQUARE, SQUARE[::-1], U_SHAPE])
def test_point_in_poly(poly):
    # NB a mutant flipping the ray's ``x <`` to ``x >`` survives this, and should: a horizontal
    # line crosses a closed polygon an even number of times, so odd-to-the-right ⇔
    # odd-to-the-left. Checked on 100,000 random (polygon, point) pairs, self-intersecting
    # polygons included: zero disagreements. Equivalent, not untested.
    assert _point_in_poly((1.5, 1.5), poly)
    assert not _point_in_poly((20.0, 5.0), poly) and not _point_in_poly((5.0, -0.001), poly)
    if poly is U_SHAPE:
        assert not _point_in_poly((5.0, 8.0), poly)                # in the notch
        assert _point_in_poly((1.5, 8.0), poly) and _point_in_poly((8.5, 8.0), poly)


def test_poly_interior_point_handles_a_concave_island():
    assert _poly_interior_point(SQUARE) == (5.0, 5.0)
    # The U's vertex centroid (5.375, 5.75) falls in the notch: a midpoint is used instead.
    pt = _poly_interior_point(U_SHAPE)
    assert _point_in_poly(pt, U_SHAPE) and pt != (5.375, 5.75)


# --- hot_loop_drc ---------------------------------------------------------------------------

@pytest.mark.parametrize("name,key", [
    ("GND", "GND"), ("/GND", "GND"), ("/power/pgnd", "PGND"), ("", None), (None, None),
])
def test_net_key_strips_the_sheet_path_and_folds_case(name, key):
    assert _net_key(name) == key


def test_an_unnetted_key_never_equals_another_unnetted_key_by_accident():
    """``None`` means "genuinely unnetted". Callers compare with ``==``; two Nones ARE equal
    in Python, so the contract is that callers test for None first — pinned here so the
    helper's return type cannot quietly become ``""``."""
    assert _net_key("") is None and _net_key(0) is None


def _via(x, y):
    return SimpleNamespace(at_mm=(x, y))


def test_drop_vias_already_on_board_uses_a_tolerance_not_a_rounding_bucket(tmp_path):
    """SR-1509: ``round(x, 3)`` puts 152.1625 and 152.1626 in different buckets though they are
    0.1 µm apart. Anything inside a micrometre is the same drill."""
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (via (at 152.1625 50.0) (size 0.6) (drill 0.3) (net 1)))')
    same = _via(152.1626, 50.0)                                     # 0.1 µm away: the same hole
    # 2 µm away, as a LITERAL: deriving it from the constant made this test blind to the
    # constant itself (a mutant widening it tenfold survived). SR-1300 measured a real defect
    # at 53.6 µm, so the same-hole tolerance has to stay down in single micrometres.
    near = _via(152.1625 + 0.002, 50.0)
    assert _VIA_SAME_HOLE_MM < 0.002
    far = _via(10.0, 10.0)
    assert _drop_vias_already_on_board([same, near, far], pcb) == [near, far]


def test_drop_vias_already_on_board_fails_open(tmp_path):
    vias = [_via(1.0, 1.0)]
    assert _drop_vias_already_on_board(vias, tmp_path / "missing.kicad_pcb") is vias
    empty = tmp_path / "empty.kicad_pcb"
    empty.write_text("(kicad_pcb)")
    assert _drop_vias_already_on_board(vias, empty) is vias


# --- hot_loop_escape / hot_loop_wide_vias: candidate positions -----------------------------------

def test_ground_via_ring_is_centre_first_then_eight_then_four():
    ring = _ground_via_ring((10.0, 20.0), 3, 0.5)
    assert ring[0] == (10.0, 20.0)                   # centre-first ⇒ the n == 1 path is unchanged
    assert len(ring) == 13 and len(set(ring)) == 13  # over-generated on purpose, no duplicates
    d = [math.dist(p, (10.0, 20.0)) for p in ring]
    assert d[1:5] == pytest.approx([0.5] * 4)                        # axis points of ring 1
    assert d[5:9] == pytest.approx([0.5 * math.sqrt(2)] * 4)         # its diagonals
    assert d[9:] == pytest.approx([1.0] * 4)                         # ring 2: axis only
    # every candidate is at least one pitch from every other: the kept set cannot self-conflict
    assert min(math.dist(a, b) for i, a in enumerate(ring) for b in ring[i + 1:]) >= 0.5 - 1e-9


def test_via_array_lands_on_the_pads_first_then_spreads_along_the_longest_span():
    pads = [(0.0, 0.0), (10.0, 0.0), (4.0, 1.0)]
    assert _via_array_positions(pads, 2) == [(0.0, 0.0), (10.0, 0.0)]
    got = _via_array_positions(pads, 5)
    assert got[:3] == pads                                           # one on each pad first
    assert got[3:] == [pytest.approx((10 / 3, 0.0)), pytest.approx((20 / 3, 0.0))]
    assert _via_array_positions([], 3) == [] and _via_array_positions(pads, 0) == []
    assert _via_array_positions([(1.0, 1.0)], 4) == [(1.0, 1.0)]     # one pad: no span to fill


# --- hot_loop_thermal -------------------------------------------------------------------------

def test_thermal_via_pitch_is_the_larger_of_the_two_floors():
    # no board: KiCad's own floors — 0.25 hole-to-hole, 0.2 clearance
    assert thermal_via_pitch_mm(None) == 0.8                         # max(0.3+0.25, 0.6+0.2)
    assert thermal_via_pitch_mm(None, via_size_mm=0.4, via_drill_mm=0.3) == 0.6
    assert thermal_via_pitch_mm(None, via_size_mm=0.45, via_drill_mm=0.4) == 0.65


def _pad(x, y):
    return SimpleNamespace(world_at=(x, y), size_mm=(0.3, 0.3), number="1", layers=["F.Cu"],
                           rot_deg=0.0, net_id=1, ref="U1")


def test_via_field_window_falls_back_to_the_pad_extent_and_collapses_to_none():
    pads = {("U1", "1"): _pad(0.0, 0.0), ("U1", "2"): _pad(4.0, 2.0), ("C1", "1"): _pad(99.0, 99.0)}
    assert via_field_window(pads, "U1") == (0.0, 0.0, 4.0, 2.0)      # other parts' pads ignored
    assert via_field_window(pads, "U1", inset_mm=0.5) == (0.5, 0.5, 3.5, 1.5)
    assert via_field_window(pads, "U1", inset_mm=1.0) is None        # y collapses: 1.0 .. 1.0
    assert via_field_window(pads, "U9") is None


# --- hot_loop_inner_link ----------------------------------------------------------------------

def test_outline_bbox_and_strict_overlap():
    assert _outline_bbox(U_SHAPE) == (0, 0, 10, 10)
    assert _boxes_overlap((0, 0, 2, 2), (1, 1, 3, 3))
    # a shared edge is NOT an overlap
    assert not _boxes_overlap((0, 0, 2, 2), (2, 0, 4, 2))
    assert not _boxes_overlap((0, 0, 2, 2), (0, 2, 2, 4))
    assert _boxes_overlap((0, 0, 10, 10), (4, 4, 5, 5))              # containment is


def test_errors_near_counts_only_blocking_errors_with_an_item_at_a_spot():
    kind = min(_DRC_BLOCKING_KINDS)
    def v(t, sev, *xy):
        return {"type": t, "severity": sev, "items": [{"pos": {"x": x, "y": y}} for x, y in xy]}
    rep = {"violations": [
        v(kind, "error", (10.2, 10.0), (9.9, 10.1)),     # TWO items near: still one violation
        v(kind, "error", (50.0, 50.0), (10.0, 10.4)),    # second item is near: counted once
        v(kind, "error", (10.6, 10.0)),                  # 0.6 away
        v(kind, "warning", (10.0, 10.0)),                # not an error
        v("silk_over_copper", "error", (10.0, 10.0)),    # not a blocking kind
        {"type": kind, "severity": "error", "items": [{"pos": {}}, {}]},   # no position
    ]}
    assert _errors_near(rep, [(10.0, 10.0)]) == [kind, kind]
    assert _errors_near(rep, [(10.0, 10.0)], tol=0.7) == [kind, kind, kind]
    assert _errors_near({}, [(0, 0)]) == [] and _errors_near(rep, []) == []
