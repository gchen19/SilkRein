"""Phase 4d-trace-3 — parallel-overlap shift tests.

Pure-function tests for ``shift_parallel_overlaps``. Verifies:
- non-overlapping segments pass through unchanged
- pairs on the same axis-coord with overlapping range get
  resolved by shifting the lower-priority one
- 5-segment same-Y stacks fan out to distinct Y coords
- priority is length-driven (longer wins)
- iteration cap fires a UserWarning + sets ``is_crossing=True``
  on residuals
- output is deterministic across runs
"""
from __future__ import annotations

import warnings

from kicad_mcp.authoring.trace_solver import (
    MAX_OVERLAP_SHIFT_ITERS,
    PARALLEL_SHIFT_MM,
    PARALLEL_SHIFT_TOLERANCE_MM,
    WireSegment,
    shift_parallel_overlaps,
)


def _h(net: str, x0: float, x1: float, y: float) -> WireSegment:
    """Horizontal segment shorthand."""
    return WireSegment(a=(x0, y), b=(x1, y), net_name=net)


def _v(net: str, x: float, y0: float, y1: float) -> WireSegment:
    """Vertical segment shorthand."""
    return WireSegment(a=(x, y0), b=(x, y1), net_name=net)


def _parallel_overlap_count(segs: list[WireSegment]) -> int:
    """Count residual same-axis + same-coord + overlapping-range pairs."""
    count = 0
    n = len(segs)
    for i in range(n):
        si = segs[i]
        for j in range(i + 1, n):
            sj = segs[j]
            # Horizontal both?
            if (
                abs(si.a[1] - si.b[1]) < PARALLEL_SHIFT_TOLERANCE_MM
                and abs(sj.a[1] - sj.b[1]) < PARALLEL_SHIFT_TOLERANCE_MM
                and abs(si.a[1] - sj.a[1]) < PARALLEL_SHIFT_TOLERANCE_MM
            ):
                i_min = min(si.a[0], si.b[0])
                i_max = max(si.a[0], si.b[0])
                j_min = min(sj.a[0], sj.b[0])
                j_max = max(sj.a[0], sj.b[0])
                if i_max > j_min + PARALLEL_SHIFT_TOLERANCE_MM and \
                   j_max > i_min + PARALLEL_SHIFT_TOLERANCE_MM:
                    count += 1
                    continue
            # Vertical both?
            if (
                abs(si.a[0] - si.b[0]) < PARALLEL_SHIFT_TOLERANCE_MM
                and abs(sj.a[0] - sj.b[0]) < PARALLEL_SHIFT_TOLERANCE_MM
                and abs(si.a[0] - sj.a[0]) < PARALLEL_SHIFT_TOLERANCE_MM
            ):
                i_min = min(si.a[1], si.b[1])
                i_max = max(si.a[1], si.b[1])
                j_min = min(sj.a[1], sj.b[1])
                j_max = max(sj.a[1], sj.b[1])
                if i_max > j_min + PARALLEL_SHIFT_TOLERANCE_MM and \
                   j_max > i_min + PARALLEL_SHIFT_TOLERANCE_MM:
                    count += 1
    return count


def test_no_overlap_unchanged():
    """Two segments at different Y. No-op."""
    segs = [
        _h("A", 0.0, 10.0, 0.0),
        _h("B", 0.0, 10.0, 5.0),
    ]
    out = shift_parallel_overlaps(segs)
    assert out == segs
    assert _parallel_overlap_count(out) == 0


def test_2_segment_overlap_shifts_one():
    """Same Y, overlapping X-range. Expect one shifted to a new Y."""
    segs = [
        _h("A", 0.0, 10.0, 5.0),  # length 10 → wins priority
        _h("B", 5.0, 8.0, 5.0),   # length 3 → loses, gets shifted
    ]
    out = shift_parallel_overlaps(segs)
    assert _parallel_overlap_count(out) == 0
    # The longer segment stays put.
    assert out[0].a == (0.0, 10.0) or out[0].b == (0.0, 10.0) or out[0] == segs[0]
    # B should have moved in +Y by PARALLEL_SHIFT_MM (or further).
    moved_y = out[1].a[1]
    assert abs(moved_y - 5.0) >= PARALLEL_SHIFT_MM - 1e-9
    # Neither shifted-to-crossing — small fixture, easy resolve.
    assert all(not s.is_crossing for s in out)


def test_2_segment_overlap_vertical():
    """Vertical analogue: same X, overlapping Y-range."""
    segs = [
        _v("A", 5.0, 0.0, 10.0),  # longer, wins
        _v("B", 5.0, 2.0, 6.0),   # shorter, loses → shifts +X
    ]
    out = shift_parallel_overlaps(segs)
    assert _parallel_overlap_count(out) == 0
    assert abs(out[1].a[0] - 5.0) >= PARALLEL_SHIFT_MM - 1e-9


def test_endpoint_touch_is_not_overlap():
    """Two head-to-tail segments share one X coord but no range
    overlap — they form a continuous line and shouldn't be shifted."""
    segs = [
        _h("A", 0.0, 5.0, 3.0),
        _h("A", 5.0, 10.0, 3.0),
    ]
    out = shift_parallel_overlaps(segs)
    assert out == segs


def test_5_segment_stack_spreads():
    """5 segments all at Y=0, overlapping X-ranges. Expect 5
    distinct Y coords after shift."""
    segs = [
        _h("net_a", 0.0, 10.0, 0.0),
        _h("net_b", 1.0, 11.0, 0.0),
        _h("net_c", 2.0, 12.0, 0.0),
        _h("net_d", 3.0, 13.0, 0.0),
        _h("net_e", 4.0, 14.0, 0.0),
    ]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        out = shift_parallel_overlaps(segs)
    # The longest one keeps Y=0; the others fan out to distinct Y.
    final_ys = sorted({round(s.a[1], 4) for s in out})
    assert len(final_ys) == 5, (
        f"expected 5 distinct Y coords, got {final_ys}"
    )


def test_priority_longer_wins():
    """A: 50mm wide, B: 10mm wide on same Y. Expect B shifts."""
    segs = [
        _h("A", 0.0, 50.0, 7.0),   # length 50
        _h("B", 20.0, 30.0, 7.0),  # length 10 → loses
    ]
    out = shift_parallel_overlaps(segs)
    # A (the longer one) keeps Y=7.0.
    assert out[0].a[1] == 7.0
    assert out[0].b[1] == 7.0
    # B (the shorter one) moved.
    assert abs(out[1].a[1] - 7.0) >= PARALLEL_SHIFT_MM - 1e-9
    assert _parallel_overlap_count(out) == 0


def test_priority_alphabetic_tiebreak():
    """Equal-length segments: alphabetically-later net loses."""
    segs = [
        _h("aaa", 0.0, 10.0, 4.0),  # length 10, name "aaa" — wins
        _h("zzz", 0.0, 10.0, 4.0),  # length 10, name "zzz" — loses
    ]
    out = shift_parallel_overlaps(segs)
    assert out[0].a[1] == 4.0
    assert abs(out[1].a[1] - 4.0) >= PARALLEL_SHIFT_MM - 1e-9


def test_max_iters_warning():
    """Construct a fixture impossible to resolve in 6 passes.

    Strategy: pack the entire shift band solid in BOTH orthogonal
    directions. Place a long "blocker" segment at every grid-step
    Y from -100 up through +100 (well past the outer-pass × inner-
    step reach of the algorithm in either sign). The loser at Y=0
    can't escape no matter which sign the density-aware picker
    (4d-trace-tighten-5) selects.
    """
    segs: list[WireSegment] = []
    # A wide blocker at every grid step well past the reach in
    # both directions. Long → wins priority → never moves. The
    # reach is roughly 6 passes × 8 inner steps = 48 grid steps
    # per sign; we cover ±100 to saturate both.
    for k in range(-100, 101):
        if k == 0:
            continue  # leave Y=0 for the loser
        y = k * 1.27
        segs.append(_h("blocker", -100.0, 100.0, y))
    # A short segment at Y=0 — overlaps no specific blocker on
    # its own Y, so add one collider at Y=0 that wins by length.
    segs.append(_h("blocker", -100.0, 100.0, 0.0))
    # The short loser at Y=0 has to shift; every reachable Y
    # bucket is occupied by a blocker — both signs collide.
    segs.append(_h("loser", 0.0, 5.0, 0.0))

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        out = shift_parallel_overlaps(segs)
    msgs = [str(w.message) for w in caught]
    assert any("could not shift" in m for m in msgs), (
        f"expected 'could not shift' warning, got {msgs}"
    )
    # At least one residual has is_crossing=True.
    assert any(s.is_crossing for s in out), (
        "expected at least one residual with is_crossing=True"
    )


def test_deterministic_output():
    """Same input twice → same output (frozen dataclass equality)."""
    segs = [
        _h("net_a", 0.0, 10.0, 0.0),
        _h("net_b", 1.0, 11.0, 0.0),
        _h("net_c", 2.0, 12.0, 0.0),
        _v("net_d", 5.0, 0.0, 10.0),
        _v("net_e", 5.0, 2.0, 8.0),
    ]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        out1 = shift_parallel_overlaps(segs)
        out2 = shift_parallel_overlaps(segs)
    assert out1 == out2


def test_input_not_mutated():
    """``shift_parallel_overlaps`` is a pure function over the input
    list — the caller's list shouldn't grow extra is_crossing flags."""
    segs = [
        _h("A", 0.0, 10.0, 0.0),
        _h("B", 5.0, 8.0, 0.0),
    ]
    snapshot = list(segs)
    _ = shift_parallel_overlaps(segs)
    assert segs == snapshot


def test_diagonal_passthrough():
    """Diagonal segments (shouldn't exist post-MST, but defensive)
    pass through without shifts or crashes."""
    diag = WireSegment(a=(0.0, 0.0), b=(5.0, 5.0), net_name="diag")
    segs = [diag, _h("A", 0.0, 10.0, 0.0)]
    out = shift_parallel_overlaps(segs)
    # Diagonal unchanged.
    assert out[0] == diag


def test_no_overlap_no_warning():
    """Clean fixtures don't emit a warning."""
    segs = [
        _h("A", 0.0, 10.0, 0.0),
        _h("B", 0.0, 10.0, 5.0),
    ]
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        _ = shift_parallel_overlaps(segs)
    msgs = [str(w.message) for w in caught]
    assert not any("could not shift" in m for m in msgs), msgs


def test_shifted_segment_keeps_endpoints_via_stubs():
    """The shift inserts perpendicular stubs at both endpoints so
    the original anchor coords still appear in the segment list.

    Without the stubs, ERC sees the moved wire as floating —
    ``wire_dangling`` errors fire on any pin-tip-anchored
    segment whose endpoint we moved. The stub-reconnect pattern
    is the contract that lets the shift run on real circuits
    without breaking pin connectivity.
    """
    a = _h("A", 0.0, 50.0, 0.0)
    b = _h("B", 10.0, 20.0, 0.0)
    out = shift_parallel_overlaps([a, b])
    coords = set()
    for s in out:
        coords.add(s.a)
        coords.add(s.b)
    assert (10.0, 0.0) in coords, (
        "B's left endpoint (10,0) lost — wire_dangling will fire"
    )
    assert (20.0, 0.0) in coords, (
        "B's right endpoint (20,0) lost — wire_dangling will fire"
    )


def test_polyline_interior_segment_not_shifted():
    """A middle segment of an L-/Z-shape (both endpoints shared
    with neighboring segments) is skipped by the shift — moving
    it would dangle the polyline.

    Construct an L-shape A-corner-B that shares the corner with
    another L-shape's middle. The middle segment would be
    polyline-interior; the algorithm should leave it alone.
    """
    # Polyline 1: (0,0) → (10,0) → (10,5) — two segments sharing (10,0)
    p1_a = _h("net1", 0.0, 10.0, 0.0)  # horizontal at Y=0
    p1_b = _v("net1", 10.0, 0.0, 5.0)  # vertical at X=10
    # Polyline 2: (5,0) → (15,0) — overlaps p1_a at Y=0
    p2 = _h("net2", 5.0, 15.0, 0.0)
    # p1_a is interior because (10,0) is shared with p1_b.
    # p2 is not interior — its endpoints (5,0) and (15,0) aren't
    # in p1_a/p1_b. So p2 should shift, p1_a should stay.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        out = shift_parallel_overlaps([p1_a, p1_b, p2])
    # p1_a unchanged at Y=0.
    assert out[0].a == p1_a.a and out[0].b == p1_a.b, (
        f"polyline-interior segment shifted: {out[0]}"
    )
    # p1_b unchanged.
    assert out[1].a == p1_b.a and out[1].b == p1_b.b


def test_module_constants_exported():
    """``PARALLEL_SHIFT_MM`` + ``MAX_OVERLAP_SHIFT_ITERS`` are part of
    the module's public surface (referenced from the strategy doc)."""
    assert PARALLEL_SHIFT_MM == 1.27
    assert MAX_OVERLAP_SHIFT_ITERS == 6
    assert PARALLEL_SHIFT_TOLERANCE_MM > 0
