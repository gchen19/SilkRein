"""SR-1636 — MazeRouter + MST hop ordering.

The 12-shape candidate fan falls through to a ±15 mm detour the moment HV/VH are
blocked and never sees other nets' wires. These tests pin the maze router's
contract: it routes AROUND a blocking body with the fewest bends the grid allows,
refuses to ride collinear on a foreign track, refuses to bend ON a foreign track
(a vertex on a foreign segment is a touch — SR-249), and falls back to the
bend-min fan when the endpoints are off-grid. ``hop_pairs_mst`` turns a spec-order
chain into a Manhattan spanning tree.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.layer1_geometry.maze_router import MazeRouter, hop_pairs_mst
from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import (
    BendMinRouter,
    _bends,
    make_router,
    segments_touch_foreign,
)

G = 1.27


def _g(ix, iy):
    return (ix * G, iy * G)


def test_make_router_knows_maze():
    assert isinstance(make_router("maze"), MazeRouter)
    assert make_router("maze").tracks_aware is True


def test_straight_line_when_clear():
    r = MazeRouter().route(_g(0, 0), _g(10, 0), [])
    assert r.clear and r.bends == 0 and r.points == [_g(0, 0), _g(10, 0)]


def test_routes_around_a_blocking_body_with_two_bends():
    # Body spans x∈[3,7] cells, y∈[-3,3] cells — every 0/1-bend shape is blocked.
    body = (3 * G, -3 * G, 7 * G, 3 * G)
    maze = MazeRouter().route(_g(0, 0), _g(10, 0), [body])
    fan = BendMinRouter().route(_g(0, 0), _g(10, 0), [body])
    assert maze.clear
    assert maze.bends == 2
    # The fan's only clear shapes are the ±15 mm (11.8-cell) detours; the maze
    # hugs the body at 4 cells: strictly shorter.
    assert maze.length < fan.length


def test_refuses_collinear_ride_on_foreign_track():
    # A foreign wire lies ON our straight line (interior span, its own ends).
    foreign = [(_g(3, 0), _g(7, 0), "OTHER")]
    r = MazeRouter().route(_g(0, 0), _g(10, 0), [], foreign_segs=foreign, net="ME")
    assert r.clear
    assert not segments_touch_foreign(r.points, foreign, net="ME")
    assert r.bends >= 2  # had to leave the line and come back


def test_crossing_a_foreign_track_is_allowed_but_not_a_vertex_on_it():
    # Vertical foreign wire at x=5 from y=-10..10; our a→b must cross it.
    foreign = [(_g(5, -10), _g(5, 10), "OTHER")]
    r = MazeRouter().route(_g(0, 0), _g(10, 0), [], foreign_segs=foreign, net="ME")
    assert r.clear and r.bends == 0
    assert not segments_touch_foreign(r.points, foreign, net="ME")
    # Now force a turn near x=5: goal is diagonal; the bend may NOT land on x=5.
    r2 = MazeRouter().route(_g(0, 0), _g(10, 4), [], foreign_segs=foreign, net="ME")
    assert not segments_touch_foreign(r2.points, foreign, net="ME")
    for p in r2.points[1:-1]:
        assert abs(p[0] - 5 * G) > 1e-6


def test_own_net_track_is_free():
    own = [(_g(0, 0), _g(10, 0), "ME")]
    r = MazeRouter().route(_g(0, 0), _g(10, 0), [], foreign_segs=own, net="ME")
    assert r.bends == 0


def test_offgrid_endpoint_falls_back_to_bendmin():
    a, b = (0.5, 0.0), _g(10, 0)
    r = MazeRouter().route(a, b, [])
    fb = BendMinRouter().route(a, b, [])
    assert r.points == fb.points


def test_hop_pairs_mst_reorders_a_far_middle_node():
    # Spec order A, C, B with C far away: the chain routes A→C→B (two long
    # hops); the MST routes A→B and B→C.
    pins = [_g(0, 0), _g(40, 0), _g(4, 0)]
    pairs = hop_pairs_mst(pins)
    assert len(pairs) == 2
    assert (0, 2) in pairs or (2, 0) in pairs
    assert (1, 2) in pairs or (2, 1) in pairs
    assert hop_pairs_mst(pins[:2]) == [(0, 1)]
    assert hop_pairs_mst(pins[:1]) == []


def test_polyline_is_axis_aligned_and_minimal():
    body = (3 * G, -3 * G, 7 * G, 3 * G)
    r = MazeRouter().route(_g(0, 0), _g(10, 0), [body])
    for p, q in zip(r.points, r.points[1:], strict=False):
        assert abs(p[0] - q[0]) < 1e-9 or abs(p[1] - q[1]) < 1e-9
    assert _bends(r.points) == r.bends
