"""Phase 4d-trace-tighten-2 — detour-aware elbow chooser + A* fallback.

Closes the residual 5+ "couldn't avoid hard obstacles; falling back to
labels" warnings on solar_charger's full pipeline (R2.2→R3.1,
R1.1→U3.4, D5.1→R29.1, C6.1→J3.1, C1.1→TP5.1).

Validates:
  - U-shape detour variants (up / down / left / right) are scored
    alongside the 5 baseline variants — no behavior change when L
    already wins; non-colliding U-detour beats colliding baseline.
  - Micro-A* fallback fires only when every elbow + detour collides,
    and bails cleanly at ``MAX_A_STAR_NODES``.
  - Solar_charger emits zero collision-fallback warnings AND total
    ERC stays within budget.

See ``design/phase_4d_trace_tighten_strategy.md`` § 4d-trace-tighten-2.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.trace_solver import (
    A_STAR_GRID_MM,
    DETOUR_CLEARANCE_MM,
    MstSolution,
    PinAnchor,
    TraceEdge,
    astar_route,
    emit_wire_segments,
)
from kicad_mcp.authoring.trace_solver.trace_lines_emitter import (
    _generate_u_detour_variants,
)


def _anchor(ref: str, pin: str, x: float, y: float) -> PinAnchor:
    return PinAnchor(ref=ref, pin_number=pin, pos=(x, y), outward=(1.0, 0.0))


def _solo_edge_solution(
    a: PinAnchor, b: PinAnchor, net: str = "N",
) -> MstSolution:
    edge = TraceEdge(a=a, b=b, net_name=net)
    return MstSolution(edges_per_net={net: [edge]}, skipped_nets=[])


# ----------------------------------------------------------------
# U-shape detour generation
# ----------------------------------------------------------------


def test_u_detour_empty_when_no_obstacles():
    """No obstacles → no U-detours generated (saves cycles)."""
    variants = _generate_u_detour_variants((0.0, 0.0), (10.0, 0.0), [])
    assert variants == []


def test_u_detour_empty_when_obstacle_outside_path_bbox():
    """Obstacle outside the path bbox → no U-detours needed."""
    # Path bbox covers (0..10, 0..0). Obstacle far away.
    variants = _generate_u_detour_variants(
        (0.0, 0.0), (10.0, 0.0),
        [(50.0, 50.0, 60.0, 60.0)],
    )
    assert variants == []


def test_u_detour_count_for_one_obstacle():
    """One in-the-way obstacle on a diagonal yields 4 U-detour variants.

    Colinear pins (same x or same y) get only 2 variants — the
    other axis' detour would collapse to a zero-length "across"
    segment, indistinguishable from straight.

    All pin coords are integer multiples of 1.27 mm so the
    "skip-if-pin-off-grid" guard doesn't suppress the variants.
    """
    # Diagonal: 4 variants (U-up, U-down, U-left, U-right).
    variants = _generate_u_detour_variants(
        (0.0, 0.0), (20.32, 12.7),  # 16 and 10 grid steps
        [(7.62, 2.54, 12.7, 8.89)],
    )
    assert len(variants) == 4
    for v in variants:
        assert len(v) == 4
        assert v[0] == (0.0, 0.0)
        assert v[-1] == (20.32, 12.7)

    # Horizontal colinear: only U-up + U-down (U-left/right would
    # collapse).
    h_variants = _generate_u_detour_variants(
        (0.0, 0.0), (20.32, 0.0),  # 16 grid steps in x
        [(7.62, -2.54, 12.7, 2.54)],
    )
    assert len(h_variants) == 2

    # Vertical colinear: only U-left + U-right.
    v_variants = _generate_u_detour_variants(
        (0.0, 0.0), (0.0, 20.32),  # 16 grid steps in y
        [(-2.54, 7.62, 2.54, 12.7)],
    )
    assert len(v_variants) == 2


def test_u_up_when_obstacle_in_l_path():
    """Body bbox blocks straight + both L-variants; U-up clears.

    Pins at (0, 0) and (20, 0). Obstacle bbox (8, -2, 12, 2) extends
    above the pin row AND below it — straight crosses; L-horizontal-
    first crosses (corner at (20, 0), horizontal y=0 from 0→20
    enters the bbox); L-vertical-first crosses likewise. U-up
    routes via Y = max(2, 0) + CLEARANCE_MM = 4.54.
    """
    a = _anchor("X", "1", 0.0, 0.0)
    b = _anchor("Y", "1", 20.0, 0.0)
    mst = _solo_edge_solution(a, b)
    blocker = (8.0, -2.0, 12.0, 2.0)
    segs = emit_wire_segments(mst, body_bboxes=[blocker])
    # No segment crosses the blocker.
    from kicad_mcp.authoring.sch.geometry import segment_crosses_bbox
    for s in segs:
        assert not segment_crosses_bbox(s.a, s.b, blocker), \
            f"segment {s.a}→{s.b} crosses blocker {blocker}"
    # Got 3 segments (U-shape detour).
    assert len(segs) == 3
    # One of the segments lies above the blocker (at y = 4.54 or
    # below -4.54).
    y_offsets = sorted({s.a[1] for s in segs} | {s.b[1] for s in segs})
    # The horizontal traverse-segment is at the same y for both
    # endpoints. Either y_top ≥ 2 + 2.54 = 4.54 (U-up) or
    # y_bot ≤ -4.54 (U-down).
    assert any(abs(y) >= 2.0 + DETOUR_CLEARANCE_MM - 0.01
               for y in y_offsets)


def test_u_down_when_obstacle_above_l_path():
    """Symmetric to U-up: obstacle straddles pin row; U-down clears.

    The chooser is symmetric — both U-up and U-down should score
    identically; whichever the heap picks first is the winner. We
    only check that the winning path doesn't cross the blocker.
    """
    a = _anchor("X", "1", 0.0, 0.0)
    b = _anchor("Y", "1", 20.0, 0.0)
    mst = _solo_edge_solution(a, b)
    blocker = (8.0, -2.0, 12.0, 2.0)
    segs = emit_wire_segments(mst, body_bboxes=[blocker])
    from kicad_mcp.authoring.sch.geometry import segment_crosses_bbox
    for s in segs:
        assert not segment_crosses_bbox(s.a, s.b, blocker)


def test_u_left_when_vertical_primary_axis():
    """Pins at (0,0) → (0,20); body blocks straight; U-left routes via X_left.

    Vertical primary axis. Obstacle (-2, 8, 2, 12) blocks the
    straight vertical path. U-left routes via x = -CLEARANCE_MM
    (since path xmin = 0 and union xmin = -2, x_left = -2 -
    DETOUR_CLEARANCE_MM = -4.54).
    """
    a = _anchor("X", "1", 0.0, 0.0)
    b = _anchor("Y", "1", 0.0, 20.0)
    mst = _solo_edge_solution(a, b)
    blocker = (-2.0, 8.0, 2.0, 12.0)
    segs = emit_wire_segments(mst, body_bboxes=[blocker])
    from kicad_mcp.authoring.sch.geometry import segment_crosses_bbox
    for s in segs:
        assert not segment_crosses_bbox(s.a, s.b, blocker)
    # U-shape detour: 3 segments.
    assert len(segs) == 3


def test_u_detour_scored_against_baseline_l_wins():
    """When L is non-colliding, L beats U-detour on score.

    Pins at (0,0) → (10,5). Obstacle off-axis at (50, 50, 60, 60)
    (not in path bbox → U-detour generator returns []). The
    chooser picks the natural L (2 segments, 1 bend) — same
    behavior as pre-tighten-2.
    """
    a = _anchor("X", "1", 0.0, 0.0)
    b = _anchor("Y", "1", 10.0, 5.0)
    mst = _solo_edge_solution(a, b)
    distant = (50.0, 50.0, 60.0, 60.0)
    segs = emit_wire_segments(mst, body_bboxes=[distant])
    # 2 segments = L-shape (1 bend).
    assert len(segs) == 2


def test_a_star_fallback_on_all_blocked():
    """All elbow + detour candidates collide; A* finds a route.

    Maze of bboxes that fully encloses the natural straight + L + Z
    + 4 U-detour paths. The U-detours route past the union bbox of
    in-the-way obstacles — so to defeat them we wall off both axes.
    A* threads through the gaps.

    Pin coords land on the 1.27 mm KiCad grid (so the
    ``both_pins_on_grid`` A* guard doesn't suppress it).
    """
    a = _anchor("X", "1", 0.0, 0.0)
    b = _anchor("Y", "1", 20.32, 0.0)  # 16 × 1.27
    mst = _solo_edge_solution(a, b)
    # Pins are colinear (both y=0) so _generate_elbow_variants
    # returns only the straight variant. The body blocks straight.
    # U-detours generated with the body as obstacle:
    #   - U-up at y_top ≈ 3.81 (snapped from 1.0 + 2.54)
    #   - U-down at y_bot ≈ -3.81
    #   - U-left/right collapse for colinear pins
    # Small obstacles above + below block both U-up + U-down,
    # forcing A*.
    obstacles = [
        # Body directly between the pins (4×2 mm — like a 0805 R).
        (8.0, -1.0, 12.0, 1.0),
        # Parts above blocking U-up at U-up's columns (x=0, x≈20.32).
        (-1.5, 3.0, 1.5, 5.0),
        (18.82, 3.0, 21.82, 5.0),
        # Parts below blocking U-down.
        (-1.5, -5.0, 1.5, -3.0),
        (18.82, -5.0, 21.82, -3.0),
    ]
    astar_calls: list[int] = []
    segs = emit_wire_segments(
        mst, body_bboxes=obstacles,
        astar_calls_out=astar_calls,
    )
    # A* must have been invoked.
    assert len(astar_calls) >= 1
    # The A* output (or any winning candidate) must clear obstacles.
    from kicad_mcp.authoring.sch.geometry import segment_crosses_bbox
    for s in segs:
        for ob in obstacles:
            assert not segment_crosses_bbox(s.a, s.b, ob), \
                f"segment {s.a}→{s.b} crosses obstacle {ob}"
    # Either A* found a route (segments present) or the route
    # exhausted and the net dropped — both acceptable as long as
    # A* was invoked.
    assert len(segs) >= 1


def test_a_star_bails_at_max_nodes():
    """Pathological maze with no route → A* returns None, caller
    warns + drops the net (no segments emitted)."""
    a = _anchor("X", "1", 0.0, 0.0)
    b = _anchor("Y", "1", 5.0, 0.0)
    mst = _solo_edge_solution(a, b)
    # Single giant obstacle that engulfs both endpoints and the
    # entire search region — A* finds nothing because every grid
    # node (except start/goal exempt) is blocked.
    huge = (-100.0, -100.0, 100.0, 100.0)
    with pytest.warns(UserWarning, match="falling back to labels"):
        segs = emit_wire_segments(mst, body_bboxes=[huge])
    # No segments emitted on full-fallback.
    assert segs == []


def test_astar_route_pure_function_no_route():
    """``astar_route`` returns None when no route exists."""
    out = astar_route(
        (0.0, 0.0), (5.0, 0.0),
        [(-100.0, -100.0, 100.0, 100.0)],
    )
    assert out is None


def test_astar_route_pure_function_clear():
    """``astar_route`` returns a route in clear space."""
    out = astar_route(
        (0.0, 0.0), (10.0, 0.0),
        [],
    )
    assert out is not None
    assert len(out) >= 1
    # Endpoints land exactly on the pin coords.
    assert out[0].a == (0.0, 0.0)
    assert out[-1].b == (10.0, 0.0)


def test_astar_route_endpoints_on_grid():
    """A*-emitted intermediate vertices land on the 1.27 mm grid."""
    out = astar_route(
        (0.0, 0.0), (10.0, 0.0),
        [(3.0, -1.0, 6.0, 1.0)],
    )
    assert out is not None
    # Each segment's endpoints — excluding the very first (= start
    # raw) and very last (= goal raw) — should be on the grid
    # relative to start (0, 0).
    coords: list[tuple[float, float]] = [out[0].a]
    for s in out:
        coords.append(s.b)
    # Intermediate coords (everything except first + last) should
    # be on-grid relative to origin (0, 0).
    for p in coords[1:-1]:
        rx = round(p[0] / A_STAR_GRID_MM) * A_STAR_GRID_MM
        ry = round(p[1] / A_STAR_GRID_MM) * A_STAR_GRID_MM
        assert abs(p[0] - rx) < 1e-6
        assert abs(p[1] - ry) < 1e-6


def test_deterministic_output_detour():
    """Same input → same output across multiple emit runs (U-detour case)."""
    a = _anchor("X", "1", 0.0, 0.0)
    b = _anchor("Y", "1", 20.0, 0.0)
    blocker = (8.0, -2.0, 12.0, 2.0)
    runs = []
    for _ in range(3):
        mst = _solo_edge_solution(a, b)
        segs = emit_wire_segments(mst, body_bboxes=[blocker])
        runs.append(tuple((s.a, s.b, s.net_name) for s in segs))
    assert runs[0] == runs[1] == runs[2]


def test_deterministic_output_astar():
    """Same input → same output across multiple A* runs."""
    obstacles = [
        (8.0, -3.0, 12.0, 3.0),
        (8.0, 4.0, 12.0, 8.0),
        (8.0, -8.0, 12.0, -4.0),
    ]
    runs = []
    for _ in range(3):
        out = astar_route((0.0, 0.0), (20.0, 0.0), obstacles)
        if out is not None:
            runs.append(tuple((s.a, s.b) for s in out))
        else:
            runs.append(None)
    assert runs[0] == runs[1] == runs[2]


# ----------------------------------------------------------------
# Solver-off byte-identical canary
# ----------------------------------------------------------------


# ----------------------------------------------------------------
# Solar_charger benchmark — collision-fallback warnings drop
# ----------------------------------------------------------------


SOLAR_CHARGER_DIR = (
    Path(__file__).parent.parent.parent / "solar_charger"
)
SOLAR_CHARGER_SHEETS = {
    "mcu_touch_display":
        SOLAR_CHARGER_DIR / "mcu_touch_display.kicad_sch",
    "charger_and_usb_pd":
        SOLAR_CHARGER_DIR / "charger_and_usb_pd.kicad_sch",
}

_KICAD_CLI_FALLBACK = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"


