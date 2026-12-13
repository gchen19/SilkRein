"""Phase 4d-trace-2 — drawn trace-line emitter tests.

Pure-function tests for elbow generation + scoring + body avoidance.
The build_sch wiring tests live alongside (solver-off byte identical
+ solver-on ERC-clean).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.trace_solver import (
    MstSolution, PinAnchor, TraceEdge, emit_wire_segments,
)


def _anchor(ref: str, pin: str, x: float, y: float) -> PinAnchor:
    return PinAnchor(ref=ref, pin_number=pin, pos=(x, y), outward=(1.0, 0.0))


def _solo_edge_solution(a: PinAnchor, b: PinAnchor, net: str = "N") -> MstSolution:
    edge = TraceEdge(a=a, b=b, net_name=net)
    return MstSolution(edges_per_net={net: [edge]}, skipped_nets=[])


def test_2_pin_straight_horizontal():
    """Pins at (0,0)+(10,0): single horizontal wire segment."""
    a = _anchor("X", "1", 0.0, 0.0)
    b = _anchor("Y", "1", 10.0, 0.0)
    mst = _solo_edge_solution(a, b)
    segs = emit_wire_segments(mst, body_bboxes=[])
    assert len(segs) == 1
    s = segs[0]
    assert s.a == (0.0, 0.0)
    assert s.b == (10.0, 0.0)
    assert s.net_name == "N"


def test_2_pin_straight_vertical():
    a = _anchor("X", "1", 5.0, 0.0)
    b = _anchor("Y", "1", 5.0, 7.5)
    mst = _solo_edge_solution(a, b)
    segs = emit_wire_segments(mst, body_bboxes=[])
    assert len(segs) == 1
    assert segs[0].a == (5.0, 0.0)
    assert segs[0].b == (5.0, 7.5)


def test_2_pin_l_shape():
    """Pins at (0,0)+(10,5): L-shape, 2 segments."""
    a = _anchor("X", "1", 0.0, 0.0)
    b = _anchor("Y", "1", 10.0, 5.0)
    mst = _solo_edge_solution(a, b)
    segs = emit_wire_segments(mst, body_bboxes=[])
    assert len(segs) == 2
    # Both L variants are equally short (1 bend, 15 mm). The chooser
    # picks the first (horizontal-first), corner at (b.x, a.y).
    pts = [(segs[0].a, segs[0].b), (segs[1].a, segs[1].b)]
    # Either {(0,0)-(10,0), (10,0)-(10,5)} or {(0,0)-(0,5), (0,5)-(10,5)}.
    valid_paths = [
        [((0.0, 0.0), (10.0, 0.0)), ((10.0, 0.0), (10.0, 5.0))],
        [((0.0, 0.0), (0.0, 5.0)), ((0.0, 5.0), (10.0, 5.0))],
    ]
    assert pts in valid_paths


def test_body_avoidance():
    """A body bbox blocking the natural L-path forces the other elbow.

    Pins at (0,0) and (10,5). Place an obstacle bbox at
    ``(8.5, -2, 11, 2.5)`` — that intersects the horizontal-first L
    (corner at (10, 0), vertical segment x=10 from y=0 to y=5 crosses
    the bbox). The vertical-first L (corner at (0, 5), horizontal
    segment from (0, 5) → (10, 5)) is clear, so the chooser picks it.
    """
    a = _anchor("X", "1", 0.0, 0.0)
    b = _anchor("Y", "1", 10.0, 5.0)
    mst = _solo_edge_solution(a, b)
    blocking = (8.5, -2.0, 11.0, 2.5)
    segs = emit_wire_segments(mst, body_bboxes=[blocking])
    # No segment should cross the blocking bbox.
    from kicad_mcp.authoring.trace_solver.trace_lines_emitter import (
        _segment_crosses_bbox,
    )
    for s in segs:
        assert not _segment_crosses_bbox(s.a, s.b, blocking), \
            f"segment {s.a}-{s.b} crosses bbox {blocking}"


def test_body_collision_emits_warning():
    """Phase 4c-keepout-tighten-7: when all variants collide with a
    hard obstacle, the net falls back to labels — emit no segments,
    record the failed net for the caller, and warn.

    Previously the chooser emitted the least-bad colliding variant,
    which produced a wrong netlist (T-junction through the obstacle).
    Labels are unambiguously correct.
    """
    a = _anchor("X", "1", 0.0, 0.0)
    b = _anchor("Y", "1", 10.0, 5.0)
    mst = _solo_edge_solution(a, b)
    # Box big enough to block every variant.
    blocker = (-5.0, -5.0, 15.0, 10.0)
    failed: set[str] = set()
    with pytest.warns(UserWarning, match="falling back to labels"):
        segs = emit_wire_segments(
            mst, body_bboxes=[blocker], failed_nets_out=failed,
        )
    # No segments emitted on hard collision — caller's responsible
    # for falling through to labels.
    assert segs == []
    # Failed net signaled to caller.
    assert "TestNet" in failed or len(failed) == 1


def test_endpoint_bbox_excluded_from_collision():
    """A wire ending on its own pin shouldn't be flagged as colliding.

    Pin Y is inside its own body bbox; the wire should still emit the
    natural L without warnings.
    """
    a = _anchor("X", "1", 0.0, 0.0)
    b = _anchor("Y", "1", 10.0, 5.0)
    mst = _solo_edge_solution(a, b)
    own_y_bbox = (8.0, 4.0, 12.0, 6.0)  # contains Y's pin tip
    # If we don't pass endpoint_bboxes, this would warn about
    # crossing into Y's bbox. With endpoint_bboxes it should not.
    import warnings
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        segs = emit_wire_segments(
            mst, body_bboxes=[own_y_bbox],
            endpoint_bboxes={"Y": own_y_bbox},
        )
    assert not any(
        "couldn't avoid all bodies" in str(w.message) for w in caught
    )
    assert len(segs) >= 1


def test_zero_length_segment_dropped():
    """If both endpoints coincide (Steiner co-located), no segments."""
    a = _anchor("X", "1", 5.0, 5.0)
    b = _anchor("#PWR_X", "1", 5.0, 5.0)
    mst = _solo_edge_solution(a, b)
    segs = emit_wire_segments(mst, body_bboxes=[])
    assert segs == []


def test_emission_is_stable_across_runs():
    """Same MST input → same WireSegment list."""
    a = _anchor("X", "1", 0.0, 0.0)
    b = _anchor("Y", "1", 10.0, 5.0)
    c = _anchor("Z", "1", 20.0, 0.0)
    mst = MstSolution(edges_per_net={
        "N": [
            TraceEdge(a=a, b=b, net_name="N"),
            TraceEdge(a=b, b=c, net_name="N"),
        ],
    })
    runs = []
    for _ in range(3):
        segs = emit_wire_segments(mst, body_bboxes=[])
        runs.append(tuple((s.a, s.b, s.net_name) for s in segs))
    assert runs[0] == runs[1] == runs[2]


# ------------------------------------------------------------------
# build_sch integration
# ------------------------------------------------------------------


EXAMPLES = Path(__file__).parent.parent / "examples"


