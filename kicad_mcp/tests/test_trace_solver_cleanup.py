"""Phase 4d-trace-5 — cleanup pass tests.

Pure-function tests for ``cleanup_segments`` + ``count_turns``.
Verifies:
  - Z-shape recentering when both leg endpoints are free
  - Z-shape recentering blocked by a body bbox
  - co-linear segment merging
  - duplicate dropping (same direction + reverse direction)
  - per-net bend counting
  - already-clean input passes through
  - deterministic output across runs
"""
from __future__ import annotations

from kicad_mcp.authoring.trace_solver import (
    MAX_CLEANUP_ITERS,
    WireSegment,
    cleanup_segments,
    count_turns,
)


def _h(net: str, x0: float, x1: float, y: float) -> WireSegment:
    return WireSegment(a=(x0, y), b=(x1, y), net_name=net)


def _v(net: str, x: float, y0: float, y1: float) -> WireSegment:
    return WireSegment(a=(x, y0), b=(x, y1), net_name=net)


# ---------------------------------------------------------------------------
# Z-shape balancing
# ---------------------------------------------------------------------------


def test_z_shape_balance():
    """Off-center H-V-H Z recenters to the leg-X midpoint.

    Fixture:
        A: (0,0) → (7,0)        # horizontal
        B: (7,0) → (7,5)        # vertical leg at x=7 (off-center)
        C: (7,5) → (10,5)       # horizontal

    Free endpoints are A.left=0 and C.right=10. Midpoint = 5.

    Expected post-cleanup (no body collision):
        A: (0,0) → (5,0)
        B: (5,0) → (5,5)
        C: (5,5) → (10,5)
    """
    segs = [
        _h("N", 0.0, 7.0, 0.0),
        _v("N", 7.0, 0.0, 5.0),
        _h("N", 7.0, 10.0, 5.0),
    ]
    out = cleanup_segments(segs, body_bboxes=[])
    assert len(out) == 3
    # Locate by axis — the cleanup pass keeps each segment in its
    # input slot but rewrites endpoints, so we look up by geometry.
    leg = next(s for s in out if abs(s.a[0] - s.b[0]) < 1e-6)
    h_at_y0 = next(
        s for s in out
        if abs(s.a[1] - s.b[1]) < 1e-6 and abs(s.a[1] - 0.0) < 1e-6
    )
    h_at_y5 = next(
        s for s in out
        if abs(s.a[1] - s.b[1]) < 1e-6 and abs(s.a[1] - 5.0) < 1e-6
    )
    # Leg X must be at midpoint=5.
    assert abs(leg.a[0] - 5.0) < 1e-6
    assert abs(leg.b[0] - 5.0) < 1e-6
    # Bottom horizontal: anchored at (0,0) free, joins leg at (5,0).
    assert {h_at_y0.a, h_at_y0.b} == {(0.0, 0.0), (5.0, 0.0)}
    # Top horizontal: joins leg at (5,5), free at (10,5).
    assert {h_at_y5.a, h_at_y5.b} == {(5.0, 5.0), (10.0, 5.0)}


def test_z_shape_balance_blocked_by_body():
    """Body sitting at the midpoint X blocks the Z balance — leg stays."""
    segs = [
        _h("N", 0.0, 7.0, 0.0),
        _v("N", 7.0, 0.0, 5.0),
        _h("N", 7.0, 10.0, 5.0),
    ]
    # Body straddling x=5 between y=0 and y=5 — any midpoint move
    # would push the new vertical leg through this bbox.
    body = (4.5, 0.5, 5.5, 4.5)
    out = cleanup_segments(segs, body_bboxes=[body])
    # Leg must stay at x=7 (not move to midpoint x=5).
    assert len(out) == 3
    leg = next(s for s in out if abs(s.a[0] - s.b[0]) < 1e-6)
    assert abs(leg.a[0] - 7.0) < 1e-6


def test_z_shape_balance_v_h_v():
    """Off-center V-H-V Z (90° rotation of the H-V-H case).

    A: (0,0) → (0,7)        # vertical
    B: (0,7) → (5,7)        # horizontal leg at y=7
    C: (5,7) → (5,10)       # vertical
    """
    segs = [
        _v("N", 0.0, 0.0, 7.0),
        _h("N", 0.0, 5.0, 7.0),
        _v("N", 5.0, 7.0, 10.0),
    ]
    out = cleanup_segments(segs, body_bboxes=[])
    leg = next(s for s in out if abs(s.a[1] - s.b[1]) < 1e-6)
    # Leg Y must be at midpoint of free endpoints (y=0 and y=10) = 5.
    assert abs(leg.a[1] - 5.0) < 1e-6
    assert abs(leg.b[1] - 5.0) < 1e-6


# ---------------------------------------------------------------------------
# Co-linear merge
# ---------------------------------------------------------------------------


def test_collinear_merge():
    """Two head-to-tail same-axis segments merge into one."""
    segs = [
        _h("N", 0.0, 5.0, 0.0),
        _h("N", 5.0, 10.0, 0.0),
    ]
    out = cleanup_segments(segs, body_bboxes=[])
    assert len(out) == 1
    s = out[0]
    assert {s.a, s.b} == {(0.0, 0.0), (10.0, 0.0)}
    assert s.net_name == "N"


def test_collinear_merge_reverse_order():
    """Order-independent: second segment first."""
    segs = [
        _h("N", 5.0, 10.0, 0.0),
        _h("N", 0.0, 5.0, 0.0),
    ]
    out = cleanup_segments(segs, body_bboxes=[])
    assert len(out) == 1


def test_collinear_merge_does_not_cross_nets():
    """Same line, different nets — must NOT merge."""
    segs = [
        _h("A", 0.0, 5.0, 0.0),
        _h("B", 5.0, 10.0, 0.0),
    ]
    out = cleanup_segments(segs, body_bboxes=[])
    assert len(out) == 2


def test_collinear_merge_chains():
    """Three head-to-tail segments collapse to one."""
    segs = [
        _h("N", 0.0, 3.0, 0.0),
        _h("N", 3.0, 6.0, 0.0),
        _h("N", 6.0, 10.0, 0.0),
    ]
    out = cleanup_segments(segs, body_bboxes=[])
    assert len(out) == 1
    s = out[0]
    assert {s.a, s.b} == {(0.0, 0.0), (10.0, 0.0)}


def test_z_balance_skips_pin_at_leg_endpoint():
    """Pin tip sitting at the leg's old endpoint must NOT be moved.

    Same Z-fixture as ``test_z_shape_balance`` but the leg's
    bottom (7, 0) coincides with a pin. Moving the leg to x=5
    would orphan the pin since KiCad wires bond at endpoints.
    """
    segs = [
        _h("N", 0.0, 7.0, 0.0),
        _v("N", 7.0, 0.0, 5.0),
        _h("N", 7.0, 10.0, 5.0),
    ]
    pins = frozenset({(7.0, 0.0)})
    out = cleanup_segments(segs, body_bboxes=[], pin_positions=pins)
    leg = next(s for s in out if abs(s.a[0] - s.b[0]) < 1e-6)
    # Leg X stays at 7 (NOT moved to midpoint=5).
    assert abs(leg.a[0] - 7.0) < 1e-6


def test_collinear_merge_skips_pin_at_joint():
    """Pin tip at the merge joint must block the merge.

    H1=(0,0)→(5,0), H2=(5,0)→(10,0), pin at (5,0). Merging into
    (0,0)→(10,0) would drop the pin tip from any segment endpoint.
    """
    segs = [
        _h("N", 0.0, 5.0, 0.0),
        _h("N", 5.0, 10.0, 0.0),
    ]
    pins = frozenset({(5.0, 0.0)})
    out = cleanup_segments(segs, body_bboxes=[], pin_positions=pins)
    # Merge skipped — both segments preserved.
    assert len(out) == 2


def test_collinear_merge_skips_t_junction():
    """T-junction at the shared endpoint must NOT be merged.

    H1 = (0,0)→(5,0), H2 = (5,0)→(10,0), V = (5,0)→(5,5).
    Merging H1+H2 into (0,0)→(10,0) would orphan V at (5,0) —
    KiCad wires only connect at endpoints, so the vertical's
    bottom would no longer be electrically tied. The merge has
    to be skipped to keep ERC clean.
    """
    segs = [
        _h("N", 0.0, 5.0, 0.0),
        _h("N", 5.0, 10.0, 0.0),
        _v("N", 5.0, 0.0, 5.0),
    ]
    out = cleanup_segments(segs, body_bboxes=[])
    # All 3 segments preserved (the T-junction blocks the merge).
    assert len(out) == 3


# ---------------------------------------------------------------------------
# Duplicate dropping
# ---------------------------------------------------------------------------


def test_duplicate_dropped():
    """Two segments with same endpoints + same net → 1 segment."""
    segs = [
        _h("N", 0.0, 5.0, 0.0),
        _h("N", 0.0, 5.0, 0.0),
    ]
    out = cleanup_segments(segs, body_bboxes=[])
    assert len(out) == 1


def test_reverse_endpoint_duplicate():
    """(0,0)→(5,0) and (5,0)→(0,0): same line, opposite direction. → 1."""
    segs = [
        WireSegment(a=(0.0, 0.0), b=(5.0, 0.0), net_name="N"),
        WireSegment(a=(5.0, 0.0), b=(0.0, 0.0), net_name="N"),
    ]
    out = cleanup_segments(segs, body_bboxes=[])
    assert len(out) == 1


def test_duplicate_keeps_first():
    """Drop-duplicates is order-stable: first occurrence wins."""
    s1 = WireSegment(a=(0.0, 0.0), b=(5.0, 0.0), net_name="N", is_crossing=False)
    s2 = WireSegment(a=(0.0, 0.0), b=(5.0, 0.0), net_name="N", is_crossing=True)
    out = cleanup_segments([s1, s2], body_bboxes=[])
    assert len(out) == 1
    # First occurrence (no crossing flag) is the one preserved.
    assert out[0].is_crossing is False


# ---------------------------------------------------------------------------
# Bend counting
# ---------------------------------------------------------------------------


def test_count_turns_per_net():
    """3-pin net forming an L-shape + a Z-shape branch.

    L-shape: 1 H + 1 V meeting at one corner = 1 bend.
    Z-shape: 1 H + 1 V + 1 H meeting at two corners = 2 bends.
    Total: 3 bends.
    """
    segs = [
        # L-shape branch on net "N":
        _h("N", 0.0, 5.0, 0.0),    # ends at (5,0)
        _v("N", 5.0, 0.0, 5.0),    # bend at (5,0); ends at (5,5)
        # Z-shape branch on the same net, sharing (5,5):
        _h("N", 5.0, 7.0, 5.0),    # bend at (5,5); ends at (7,5)
        _v("N", 7.0, 5.0, 8.0),    # bend at (7,5); ends at (7,8)
    ]
    turns = count_turns(segs)
    assert turns == {"N": 3}


def test_count_turns_zero_bend_net():
    """A single straight wire has zero bends."""
    segs = [_h("N", 0.0, 10.0, 0.0)]
    turns = count_turns(segs)
    assert turns == {"N": 0}


def test_count_turns_per_net_isolation():
    """Bends on net A don't leak into net B's count."""
    segs = [
        _h("A", 0.0, 5.0, 0.0),
        _v("A", 5.0, 0.0, 5.0),
        _h("B", 0.0, 10.0, 10.0),
    ]
    turns = count_turns(segs)
    assert turns == {"A": 1, "B": 0}


# ---------------------------------------------------------------------------
# Pass-through + determinism
# ---------------------------------------------------------------------------


def test_no_cleanup_needed_passthrough():
    """Already-clean input — output equals input."""
    segs = [
        _h("N1", 0.0, 5.0, 0.0),
        _v("N2", 10.0, 0.0, 5.0),
        _h("N3", 0.0, 5.0, 10.0),
    ]
    out = cleanup_segments(segs, body_bboxes=[])
    assert len(out) == 3
    # Same coords + net names.
    in_keys = {(s.net_name, s.a, s.b) for s in segs}
    out_keys = {(s.net_name, s.a, s.b) for s in out}
    assert in_keys == out_keys


def test_deterministic_output():
    """Same input twice → same output (Decision #6: pure)."""
    segs = [
        _h("N", 0.0, 7.0, 0.0),
        _v("N", 7.0, 0.0, 5.0),
        _h("N", 7.0, 10.0, 5.0),
        _h("M", 0.0, 5.0, 0.0),
        _h("M", 0.0, 5.0, 0.0),  # dup
    ]
    out_1 = cleanup_segments(segs, body_bboxes=[])
    out_2 = cleanup_segments(segs, body_bboxes=[])
    assert out_1 == out_2


def test_input_not_mutated():
    """Pure function — input list and segments are unchanged."""
    segs = [
        _h("N", 0.0, 5.0, 0.0),
        _h("N", 0.0, 5.0, 0.0),  # dup
    ]
    snapshot = list(segs)
    _ = cleanup_segments(segs, body_bboxes=[])
    assert segs == snapshot
    assert len(segs) == 2


def test_max_iters_constant_exposed():
    """The iteration cap is exported for callers that want to log it."""
    assert MAX_CLEANUP_ITERS >= 1


# ---------------------------------------------------------------------------
# Combined: dedupe + merge + balance in one call
# ---------------------------------------------------------------------------


def test_combined_dedupe_merge_balance():
    """Cleanup composes: dup + collinear pair + off-center Z."""
    segs = [
        # Z-shape (off-center leg at x=7).
        _h("N", 0.0, 7.0, 0.0),
        _v("N", 7.0, 0.0, 5.0),
        _h("N", 7.0, 10.0, 5.0),
        # Co-linear pair on a different net.
        _h("M", 0.0, 5.0, 20.0),
        _h("M", 5.0, 10.0, 20.0),
        # Duplicate of the first horizontal.
        _h("N", 0.0, 7.0, 0.0),
    ]
    out = cleanup_segments(segs, body_bboxes=[])
    # Dedup: 6 → 5; collinear merge: 5 → 4; balance Z: stays 4.
    assert len(out) == 4
    # Net N has 3 segments, net M has 1 (merged).
    n_count = sum(1 for s in out if s.net_name == "N")
    m_count = sum(1 for s in out if s.net_name == "M")
    assert n_count == 3
    assert m_count == 1
    # Z is balanced — leg X should be at midpoint=5.
    leg = next(
        s for s in out
        if s.net_name == "N" and abs(s.a[0] - s.b[0]) < 1e-6
    )
    assert abs(leg.a[0] - 5.0) < 1e-6
