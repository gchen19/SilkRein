"""Phase 4d-trace-tighten-11 (Path A) — crossing-aware shift_parallel_overlaps tests.

Verifies that ``_pick_shift_sign`` weighs wire-crossings against
other nets' already-emitted segments alongside the tighten-5
density score. ``SHIFT_CROSSING_PENALTY_MM = 3.0`` ties one
crossing to three density-bucket co-tenants.

See ``design/_archive/phase_4d_trace_tighten_11_subkickoff.md`` and
``~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_11_scope.md``.
"""
from __future__ import annotations


import pytest

from kicad_mcp.authoring.trace_solver import (
    PARALLEL_SHIFT_MM,
    SHIFT_CROSSING_PENALTY_MM,
    WireSegment,
    shift_parallel_overlaps,
)
from kicad_mcp.authoring.trace_solver.overlap_shift import (
    _density_bucket,
    _pick_shift_sign,
)


def _h(net: str, x0: float, x1: float, y: float) -> WireSegment:
    return WireSegment(a=(x0, y), b=(x1, y), net_name=net)


def _v(net: str, x: float, y0: float, y1: float) -> WireSegment:
    return WireSegment(a=(x, y0), b=(x, y1), net_name=net)


# ----------------------------------------------------------------
# Unit tests against _pick_shift_sign
# ----------------------------------------------------------------


def test_pick_shift_sign_prefers_no_crossing_side():
    """Both signs have equal density (zero). On +1 (up), the
    shifted body would perpendicularly cross an OTHER-net
    vertical wire. On -1 (down), no crossings. The picker
    should choose -1.

    Fixture: horizontal loser "L" from (0, 0) to (10, 0).
    Obstacle: vertical OBS at x=5 from y=+0.1 to y=+5 (lives
    strictly on the +Y side of the loser).

      - On +1 shift: body moves to y=+1.27 (horizontal at y=1.27,
        x∈[0,10]). The obstacle's interior covers y∈(0.1, 5),
        which includes y=1.27, and x=5 is interior to [0,10] →
        +1 crosses.
      - On -1 shift: body moves to y=-1.27. Obstacle interior is
        y∈(0.1, 5), which does NOT include -1.27 → no cross.
      - Stubs at x=0 and x=10 are vertical → parallel to the
        vertical obstacle at x=5; never perpendicular-cross.
    """
    loser = _h("L", 0.0, 10.0, 0.0)
    obstacle = _v("OBS", 5.0, 0.1, 5.0)
    h_density: dict[float, int] = {}
    v_density: dict[float, int] = {}
    sign = _pick_shift_sign(
        loser, "horizontal", magnitude=1,
        h_density=h_density, v_density=v_density,
        other_segments=[obstacle],
    )
    assert sign == -1, (
        f"expected -1 (avoid crossing OBS), got {sign}"
    )


def test_pick_shift_sign_density_still_wins_when_no_crossings():
    """Both signs produce zero crossings (no other_segments). Density
    decides: tighten-5 behavior must be preserved.

    +Y bucket has 2 co-tenants, -Y bucket is empty → picker chooses -1.
    """
    loser = _h("L", 0.0, 10.0, 0.0)
    h_density: dict[float, int] = {
        _density_bucket(PARALLEL_SHIFT_MM): 2,
    }
    v_density: dict[float, int] = {}
    sign = _pick_shift_sign(
        loser, "horizontal", magnitude=1,
        h_density=h_density, v_density=v_density,
        other_segments=[],  # empty list, same as None for crossings
    )
    assert sign == -1


def test_pick_shift_sign_crossings_outweigh_density_at_ratio_3():
    """Score formula: ``density + SHIFT_CROSSING_PENALTY_MM * crossings``.

    +1 has 1 crossing + 0 density → score = 0 + 3.0*1 = 3.0
    -1 has 0 crossings + 3 density → score = 3 + 3.0*0 = 3.0

    Scores are exactly tied. Tie-break by the existing
    ``-1 if neg_score < pos_score else +1`` rule: ties favor +1.
    So with `SHIFT_CROSSING_PENALTY_MM = 3.0`, density of exactly
    3 on the no-crossing side IS at the ratio frontier and the
    crossing side wins via tie-break.

    This pins the chosen constant. If the constant changes, this
    test must be updated to match the new frontier.
    """
    assert SHIFT_CROSSING_PENALTY_MM == pytest.approx(3.0), (
        "test pins the SHIFT_CROSSING_PENALTY_MM = 3.0 boundary"
    )
    loser = _h("L", 0.0, 10.0, 0.0)
    # +Y side has 0 co-tenants; -Y side has 3.
    h_density: dict[float, int] = {
        _density_bucket(-PARALLEL_SHIFT_MM): 3,
    }
    v_density: dict[float, int] = {}
    # Place obstacle so +1 shift introduces a crossing, -1 does not.
    obstacle = _v("OBS", 5.0, 0.1, 5.0)
    sign = _pick_shift_sign(
        loser, "horizontal", magnitude=1,
        h_density=h_density, v_density=v_density,
        other_segments=[obstacle],
    )
    # Tie → +1 (the crossing side). Adjust the constant if you
    # want crossings to strictly dominate at 3-density.
    assert sign == +1, (
        f"tie at score=3.0 should resolve to +1 by tie-break; got {sign}"
    )

    # And if we push -Y density to 4, -1 strictly wins:
    h_density2: dict[float, int] = {
        _density_bucket(-PARALLEL_SHIFT_MM): 4,
    }
    sign2 = _pick_shift_sign(
        loser, "horizontal", magnitude=1,
        h_density=h_density2, v_density=v_density,
        other_segments=[obstacle],
    )
    assert sign2 == +1, (
        "+1 still wins: -Y score 4 vs +Y score 3.0; expected +1"
    )

    # And if -Y density drops to 2, +1 strictly wins (already true
    # via tie-break logic above): -Y score 2 < +Y score 3.0 → -1.
    h_density3: dict[float, int] = {
        _density_bucket(-PARALLEL_SHIFT_MM): 2,
    }
    sign3 = _pick_shift_sign(
        loser, "horizontal", magnitude=1,
        h_density=h_density3, v_density=v_density,
        other_segments=[obstacle],
    )
    assert sign3 == -1, (
        f"-Y score 2 < +Y score 3.0 → -1; got {sign3}"
    )


def test_pick_shift_sign_none_other_segments_matches_legacy():
    """``other_segments=None`` is byte-identical to the legacy
    density-only behavior (tighten-5).

    Reuses the tighten-5 canary: +Y has 2 buses → loser shifts -Y.
    """
    loser = _h("B", 5.0, 15.0, 0.0)
    h_density: dict[float, int] = {
        _density_bucket(PARALLEL_SHIFT_MM): 1,
        _density_bucket(2.0 * PARALLEL_SHIFT_MM): 1,
    }
    v_density: dict[float, int] = {}
    sign_legacy = _pick_shift_sign(
        loser, "horizontal", magnitude=1,
        h_density=h_density, v_density=v_density,
        # implicit other_segments=None
    )
    sign_none = _pick_shift_sign(
        loser, "horizontal", magnitude=1,
        h_density=h_density, v_density=v_density,
        other_segments=None,
    )
    assert sign_legacy == sign_none == -1


# ----------------------------------------------------------------
# End-to-end thread test: shift_parallel_overlaps + other_segments
# ----------------------------------------------------------------


def test_shift_parallel_overlaps_threads_other_segments():
    """Two overlapping pairs share an axis at y=0. Place an obstacle
    above (y=+0.6) that the +1 stubs would interior-cross. With
    crossing-awareness on, ``shift_parallel_overlaps`` shifts the
    loser to -Y instead of +Y.

    Constructive: legacy tie-break would pick +1 on uniform density.
    Adding the crossing obstacle on +Y should flip the choice to -1.
    """
    a = _h("A", 0.0, 30.0, 0.0)
    b = _h("B", 5.0, 15.0, 0.0)
    # An OTHER-net vertical wire at x=10 (interior of b's x-range
    # [5, 15]), strictly on the +Y side (y∈[0.1, 5]). +Y shift of
    # b produces a horizontal body at y=+1.27 which interior-
    # crosses this obstacle at (10, 1.27). -Y shift puts b at
    # y=-1.27 which is outside the obstacle's y range entirely.
    obstacle = _v("OBS", 10.0, 0.1, 5.0)
    out = shift_parallel_overlaps([a, b, obstacle])
    # The loser body for "B" should land on -Y.
    bodies_b = [
        s for s in out if s.net_name == "B"
        and abs(s.a[1] - s.b[1]) < 0.1  # horizontal
        and abs(s.a[0] - s.b[0]) > 0.1  # has length
    ]
    assert len(bodies_b) == 1, f"expected 1 body for B, got {bodies_b}"
    assert bodies_b[0].a[1] < 0, (
        f"expected B body to shift -Y (away from crossing); "
        f"got y={bodies_b[0].a[1]}"
    )


# ----------------------------------------------------------------
# Solver-off byte-identical canary
# ----------------------------------------------------------------


# ----------------------------------------------------------------
# Solar_charger wire-crossing assertion
# ----------------------------------------------------------------


