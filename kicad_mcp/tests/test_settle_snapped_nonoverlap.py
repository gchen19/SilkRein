"""SR-951 — ``settle_snapped_nonoverlap``: the post-``pin_anchor`` body repair.

``solve_layout`` ends on "non-overlap is a hard constraint, it wins last", but
``_snap_signal_resistors`` runs AFTER the solve and re-places anchored
resistors without re-projecting — on i2c_bidir_ports R2's anchor row still
held Cdec and the two bodies shipped fused (a 1.16 mm² ``body_overlap`` HARD).

Contract (measured, not designed — see the function docstring): only pairs
where a snapped ref's REAL body bbox overlaps another part's are touched; a
part merely inside the solver's keepout pad stays byte-identical (an earlier
keepout-pad draft regressed lt8640/lt8640s HARDs). Snapped refs are pinned,
pre-fixed nodes never move, the movable body is pushed just clear plus a grid
cell, grid-snapped away from the anchor. The fixture-level outcome is locked
by test_sch_gd_ship_annotation_repair's pinned row.

These tests drive the geometry through the ``bbox_of`` seam — square bodies
of known half-extent centred on ``at_mm`` — so they are hermetic (no symbol
catalog / stock libraries).
"""
from __future__ import annotations

from dataclasses import dataclass

from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import (
    PlaceNode,
    settle_snapped_nonoverlap,
)

_GRID = 1.27


@dataclass(frozen=True)
class _Part:
    at_mm: tuple
    half: tuple   # body half-extents, consumed by the injected bbox_of


def _bbox_of(p: _Part):
    (x, y), (hx, hy) = p.at_mm, p.half
    return (x - hx, y - hy, x + hx, y + hy)


def _mk(parts_def: dict, fixed=(), snapped=()):
    parts = {r: _Part(at_mm=xy, half=h) for r, (xy, h) in parts_def.items()}
    nodes = {r: PlaceNode(pos=p.at_mm, half=p.half, fixed=r in fixed)
             for r, p in parts.items()}
    return parts, nodes, set(snapped)


def _clear(parts, a, b):
    ax0, ay0, ax1, ay1 = _bbox_of(parts[a])
    bx0, by0, bx1, by1 = _bbox_of(parts[b])
    return min(ax1, bx1) <= max(ax0, bx0) or min(ay1, by1) <= max(ay0, by0)


def test_true_body_overlap_yields_and_anchor_stays():
    """The i2c_bidir_ports shape: a snapped R's body overlaps a movable C by
    a fraction of a mm — the C moves clear (plus a grid of daylight), the
    anchor does not budge, and the result is grid-aligned."""
    parts, nodes, snapped = _mk(
        {"R2": ((140.97, 110.49), (2.286, 1.27)),
         "Cdec": ((144.78, 110.49), (1.905, 1.27))},
        snapped=("R2",))
    moved = settle_snapped_nonoverlap(parts, nodes, snapped, None,
                                      bbox_of=_bbox_of)
    assert moved == 1
    assert parts["R2"].at_mm == (140.97, 110.49)
    assert _clear(parts, "R2", "Cdec")
    cx, cy = parts["Cdec"].at_mm
    for c in (cx, cy):
        m = c % _GRID
        assert min(m, _GRID - m) < 1e-6, f"{c} not on the {_GRID} grid"
    assert cx > 144.78   # pushed away from the anchor, not through it


def test_pad_squeeze_is_byte_identical():
    """Bodies CLOSE but not overlapping (inside what the solver's keepout pad
    would flag) are not touched — the lt8640/lt8640s lesson."""
    parts, nodes, snapped = _mk(
        {"R2": ((0.0, 0.0), (2.286, 1.27)),
         "C1": ((4.5, 0.0), (1.905, 1.27))},   # 0.31 mm daylight
        snapped=("R2",))
    before = {r: p.at_mm for r, p in parts.items()}
    assert settle_snapped_nonoverlap(parts, nodes, snapped, None,
                                     bbox_of=_bbox_of) == 0
    assert {r: p.at_mm for r, p in parts.items()} == before


def test_prefixed_node_never_moves():
    """A template-pinned part (fixed=True) overlapping a snapped anchor is
    left standing — moving either side would break a stronger contract."""
    parts, nodes, snapped = _mk(
        {"R2": ((0.0, 0.0), (2.286, 1.27)),
         "U1": ((3.0, 0.0), (5.0, 5.0))},
        fixed=("U1",), snapped=("R2",))
    assert settle_snapped_nonoverlap(parts, nodes, snapped, None,
                                     bbox_of=_bbox_of) == 0
    assert parts["R2"].at_mm == (0.0, 0.0)
    assert parts["U1"].at_mm == (3.0, 0.0)


def test_cascade_between_snapped_refs_settles():
    """A body pushed off one anchor onto ANOTHER anchor is pushed again on the
    next pass — the loop runs to convergence against every snapped ref."""
    parts, nodes, snapped = _mk(
        {"Ra": ((0.0, 0.0), (2.286, 1.27)),
         "Rb": ((6.35, 0.0), (2.286, 1.27)),
         "C1": ((2.54, 0.0), (1.905, 1.27))},   # overlaps Ra; pushed right into Rb
        snapped=("Ra", "Rb"))
    settle_snapped_nonoverlap(parts, nodes, snapped, None, bbox_of=_bbox_of)
    assert parts["Ra"].at_mm == (0.0, 0.0)
    assert parts["Rb"].at_mm == (6.35, 0.0)
    assert _clear(parts, "Ra", "C1") and _clear(parts, "Rb", "C1")
