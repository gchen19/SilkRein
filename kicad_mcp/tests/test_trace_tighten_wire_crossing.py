"""Phase 4d-trace-tighten-10 — wire-crossing-aware elbow scoring.

When the elbow chooser picks among several variants for an MST edge, a
soft penalty (``WIRE_CROSSING_PENALTY_MM``) on perpendicular crossings
with already-emitted segments of OTHER nets makes the chooser prefer
non-crossing routes when an alternative exists. KiCad treats
unjunctioned crossings as electrically separate, so the penalty exists
to clean up the rendered schematic, not to fix ERC.

See the kickoff brief and § 4d-trace-tighten-10 in the strategy doc.
"""
from __future__ import annotations



from kicad_mcp.authoring.trace_solver import (
    MstSolution,
    PinAnchor,
    TraceEdge,
    WIRE_CROSSING_PENALTY_MM,
    emit_wire_segments,
)
from kicad_mcp.authoring.trace_solver.trace_lines_emitter import (
    DEFAULT_BEND_PENALTY_MM,
    _perpendicular_crosses,
    _score_variant,
)


def _anchor(ref: str, pin: str, x: float, y: float,
            outward: tuple[float, float] = (1.0, 0.0)) -> PinAnchor:
    return PinAnchor(ref=ref, pin_number=pin, pos=(x, y), outward=outward)


# ----------------------------------------------------------------
# direct _score_variant tests
# ----------------------------------------------------------------


def test_score_includes_crossing_penalty():
    """Unit test: same variant, two obstacle pools (one with
    crossings, one without). Score delta equals exactly
    ``WIRE_CROSSING_PENALTY_MM * crossing_count``.
    """
    # L-shape variant from (0,0) to (10,5), corner at (10,0).
    variant = [(0.0, 0.0), (10.0, 0.0), (10.0, 5.0)]
    # An obstacle wire that crosses the vertical segment (x=10,
    # y∈[0,5]) at right angles: horizontal segment from (8,3) → (12,3).
    crossing_obstacle = [((8.0, 3.0), (12.0, 3.0))]
    # An obstacle wire well away from the variant — no crossing.
    no_crossing_obstacle = [((50.0, 50.0), (60.0, 50.0))]

    score_with, _, n_cross_with = _score_variant(
        variant, [], DEFAULT_BEND_PENALTY_MM,
        other_net_segments=crossing_obstacle,
    )
    score_without, _, n_cross_without = _score_variant(
        variant, [], DEFAULT_BEND_PENALTY_MM,
        other_net_segments=no_crossing_obstacle,
    )
    assert n_cross_with == 1
    assert n_cross_without == 0
    assert abs(
        (score_with - score_without) - WIRE_CROSSING_PENALTY_MM
    ) < 1e-9


def test_perpendicular_crosses_predicate():
    """Direct check on the geometric predicate.

      - Perpendicular interior crossing → True.
      - Perpendicular crossing at a segment endpoint → False
        (legitimate T-junction).
      - Parallel segments → False.
      - Non-intersecting perpendicular pair → False.
    """
    h = ((0.0, 5.0), (10.0, 5.0))  # horizontal y=5
    v_interior = ((5.0, 0.0), (5.0, 10.0))  # crosses interior at (5,5)
    v_endpoint = ((0.0, 0.0), (0.0, 10.0))  # crosses h's endpoint (0,5)
    v_apart = ((20.0, 0.0), (20.0, 10.0))  # away
    h_parallel = ((0.0, 7.0), (10.0, 7.0))  # parallel to h

    assert _perpendicular_crosses(h, v_interior)
    assert not _perpendicular_crosses(h, v_endpoint)
    assert not _perpendicular_crosses(h, v_apart)
    assert not _perpendicular_crosses(h, h_parallel)


# ----------------------------------------------------------------
# emit_wire_segments end-to-end tests
# ----------------------------------------------------------------


def test_2_pin_route_prefers_no_crossing():
    """A 2-pin edge with two viable L variants: L-horizontal-first
    crosses an already-emitted obstacle, L-vertical-first does not.
    The chooser must pick L-vertical-first.

    SIG from (0,0) to (10,5). L-horizontal-first has vertical
    segment x=10 from y=0 to y=5; L-vertical-first has horizontal
    segment y=5 from x=0 to x=10. Obstacle: horizontal at y=2
    from x=8 to x=12 — crosses L-horizontal-first's vertical
    segment at (10, 2) but doesn't reach L-vertical-first's y=5.
    """
    a = _anchor("A1", "1", 0.0, 0.0)
    b = _anchor("A2", "1", 10.0, 5.0)
    # Pre-emit an obstacle segment on a different net.
    obstacle_a = _anchor("X1", "1", 8.0, 2.0)
    obstacle_b = _anchor("X2", "1", 12.0, 2.0)
    mst = MstSolution(edges_per_net={
        "OBS": [TraceEdge(a=obstacle_a, b=obstacle_b, net_name="OBS")],
        "SIG": [TraceEdge(a=a, b=b, net_name="SIG")],
    })
    segs = emit_wire_segments(mst, body_bboxes=[])

    sig_segs = [s for s in segs if s.net_name == "SIG"]
    # Expect SIG to take the L-vertical-first variant — its
    # horizontal segment is at y=5 (above the obstacle).
    # L-horizontal-first would have a vertical segment at x=10
    # crossing the y=2 obstacle.
    assert len(sig_segs) == 2
    has_y5_horiz = any(
        abs(s.a[1] - 5.0) < 1e-6 and abs(s.b[1] - 5.0) < 1e-6
        and abs(s.a[0] - s.b[0]) > 1e-6
        for s in sig_segs
    )
    has_x10_vert = any(
        abs(s.a[0] - 10.0) < 1e-6 and abs(s.b[0] - 10.0) < 1e-6
        and abs(s.a[1] - s.b[1]) > 1e-6
        for s in sig_segs
    )
    assert has_y5_horiz and not has_x10_vert, \
        f"chooser picked the crossing variant; segs={sig_segs}"


def test_crossing_marking_logic_directly():
    """The ``is_crossing=True`` flag is set on emitted segments
    that perpendicularly cross other-net segments at the moment of
    emission. Verify the marking pathway by constructing the per-
    segment crossing check on a polyline directly.

    Architectural note: in the current emit pipeline, the existing
    tighten-6 hard-obstacle treatment (``_segment_to_obstacle_bbox``)
    catches every perpendicular crossing BEFORE the chooser can
    pick a crossing variant — the colliding net falls back to
    labels rather than emitting a crossing wire. So the
    ``is_crossing`` flag is mostly forward-looking documentation;
    it would fire if the hard-obstacle treatment were ever relaxed
    OR if a downstream pass (e.g. ``shift_parallel_overlaps``)
    grew the ability to mark crossings it introduces.

    What this test verifies: the helper logic that DETECTS whether
    a given polyline crosses an other-net segment is correct in
    isolation. If/when a future change relaxes the hard-obstacle
    treatment, the marking pathway is in place.
    """
    # Two-vertex polyline: horizontal at y=5 from x=0 to x=10.
    polyline_horizontal = [(0.0, 5.0), (10.0, 5.0)]
    # Other-net segment: vertical at x=5 from y=0 to y=10 — crosses
    # interior of the horizontal polyline at (5, 5).
    other_net = [((5.0, 0.0), (5.0, 10.0))]
    # Per-segment perpendicular-crossing check matches what
    # emit_wire_segments runs to decide is_crossing on each
    # emitted WireSegment.
    crosses_first_seg = _perpendicular_crosses(
        ((0.0, 5.0), (10.0, 5.0)), other_net[0],
    )
    assert crosses_first_seg

    # And the score function returns n_cross > 0 for this case:
    _, _, n_cross = _score_variant(
        polyline_horizontal, [], DEFAULT_BEND_PENALTY_MM,
        other_net_segments=other_net,
    )
    assert n_cross == 1

    # An away segment doesn't trigger.
    away = [((20.0, 20.0), (30.0, 20.0))]
    _, _, n_cross_away = _score_variant(
        polyline_horizontal, [], DEFAULT_BEND_PENALTY_MM,
        other_net_segments=away,
    )
    assert n_cross_away == 0


def test_no_self_crossing_penalty():
    """A 3-pin MST whose two edges share an endpoint must not
    penalize itself. The shared endpoint is a legitimate junction.

    Setup: three collinear pins at (0,0), (10,0), (20,0). MST emits
    two adjacent edges; second edge's start is the first edge's end.
    No crossing penalty should fire — and `_perpendicular_crosses`
    must return False because the second edge's segments touch the
    first only at its endpoint.
    """
    p1 = _anchor("R1", "1", 0.0, 0.0)
    p2 = _anchor("R2", "1", 10.0, 0.0)
    p3 = _anchor("R3", "1", 20.0, 0.0)
    mst = MstSolution(edges_per_net={
        "SIG": [
            TraceEdge(a=p1, b=p2, net_name="SIG"),
            TraceEdge(a=p2, b=p3, net_name="SIG"),
        ],
    })
    segs = emit_wire_segments(mst, body_bboxes=[])
    # No segment should be marked as crossing — adjacent MST edges
    # legitimately share their endpoint at p2.
    assert not any(s.is_crossing for s in segs)
    # And the route should be the natural straight line in both
    # cases (no detour caused by spurious crossing penalty).
    assert all(abs(s.a[1] - s.b[1]) < 1e-6 for s in segs)


def test_iteration_order_deterministic():
    """Same input twice → same output. The brief specifies alphabetic
    net ordering; rerunning the emitter must reproduce identical
    output across runs.
    """
    a = _anchor("A1", "1", 0.0, 0.0)
    b = _anchor("A2", "1", 10.0, 5.0)
    c = _anchor("C1", "1", 0.0, 8.0)
    d = _anchor("C2", "1", 10.0, 8.0)
    e = _anchor("B1", "1", 5.0, -3.0)
    f = _anchor("B2", "1", 15.0, -3.0)
    mst = MstSolution(edges_per_net={
        "BBB": [TraceEdge(a=e, b=f, net_name="BBB")],
        "AAA": [TraceEdge(a=a, b=b, net_name="AAA")],
        "CCC": [TraceEdge(a=c, b=d, net_name="CCC")],
    })
    runs = []
    for _ in range(3):
        segs = emit_wire_segments(mst, body_bboxes=[])
        runs.append(tuple(
            (s.a, s.b, s.net_name, s.is_crossing) for s in segs
        ))
    assert runs[0] == runs[1] == runs[2]


# ----------------------------------------------------------------
# byte-identical canary
# ----------------------------------------------------------------


# ----------------------------------------------------------------
# solar_charger benchmark
# ----------------------------------------------------------------


