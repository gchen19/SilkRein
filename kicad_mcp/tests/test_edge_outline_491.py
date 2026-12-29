"""#491 — the board-edge repair works on any outline, not only a rectangle.

Freerouting is not told the board's edge clearance, so the adapter repairs edge
errors after the route: it moves the copper off the edge, then routes again behind
a wall. Both steps used to give up on every outline that is not an axis-aligned
rectangle, which is half of the 50 real two-layer boards. ``0018`` is one of
them: a chamfered adapter whose track passes 0.466 mm from the chamfer under a
0.5 mm rule.
"""
from __future__ import annotations

import math

import pytest
from silkrein.route.autorouter.edge_keepout import BAND_SAFETY_MM, edge_keepout_areas_from_dsn
from silkrein.route.autorouter.edge_nudge import nudge_off_edge
from silkrein.route.autorouter.edge_outline import (
    band_areas,
    clear_point,
    edge_distance,
    outline_ring,
)

# 0018's own boundary: an L whose inner step is cut by a 45 degree chamfer.
ADAPTER = [(46.99, 42.291), (43.942, 45.339), (43.942, 48.26), (37.084, 48.26),
           (37.084, 44.323), (37.084, 35.306), (46.99, 35.306), (46.99, 42.291)]
# A 20 x 20 board with a 6 x 6 notch out of one corner: one inside corner, at (14, 14).
NOTCHED = [(0, 0), (20, 0), (20, 14), (14, 14), (14, 20), (0, 20)]
ROUND = [(10 + 10 * math.cos(math.radians(a)), 10 + 10 * math.sin(math.radians(a)))
         for a in range(0, 360, 6)]
# A straight edge 30 degrees off the axes, which a router that thinks in octagons
# would see as a much thicker wall when it is given as one long piece.
SLANTED = [(0, 0), (40, 0), (40, 40 * math.tan(math.radians(30)) + 10), (0, 10)]


def _dsn(pts, pins="") -> str:
    path = "  ".join(f"{x * 1000:.1f} {-y * 1000:.1f}" for x, y in [*pts, pts[0]])
    return f"""(pcb test
  (parser (string_quote ") (space_in_quoted_tokens on))
  (resolution um 10)
  (unit um)
  (structure
    (layer F.Cu (type signal))
    (boundary (path pcb 0  {path}))
    (rule (width 200) (clearance 150))
  ){pins}
)"""


def _in_convex(poly, x, y) -> bool:
    p = poly[:-1] if poly[0] == poly[-1] else poly
    s = [(bx - ax) * (y - ay) - (by - ay) * (x - ax)
         for (ax, ay), (bx, by) in zip(p, [*p[1:], p[0]], strict=True)]
    return all(v >= -1e-9 for v in s) or all(v <= 1e-9 for v in s)


def _samples(ring, step):
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    x = min(xs) + step / 3
    while x < max(xs):
        y = min(ys) + step / 3
        while y < max(ys):
            d, within = edge_distance(ring, x, y)
            if within:
                yield x, y, d
            y += step
        x += step


@pytest.mark.parametrize("pts", [ADAPTER, NOTCHED, ROUND, SLANTED],
                         ids=["adapter", "notched", "round", "slanted"])
@pytest.mark.parametrize("backwards", [False, True])
def test_the_wall_covers_the_band_and_nothing_much_past_it(pts, backwards):
    ring = outline_ring(pts[::-1] if backwards else pts)
    areas, spared = band_areas(ring, 0.355, 0.5, 0.35, [])
    assert not spared
    polys = [a["polygon"] for a in areas]
    for x, y, d in _samples(ring, 0.31):
        hit = any(_in_convex(p, x, y) for p in polys)
        if d < 0.354:
            assert hit, f"({x:.2f}, {y:.2f}) is {d:.3f} mm from the edge and not walled"
        elif d > 0.355 * math.sqrt(2) + 1e-6:
            assert not hit, f"({x:.2f}, {y:.2f}) is {d:.3f} mm from the edge and walled"


def test_a_slanted_edge_is_cut_into_pieces_an_octagon_can_hold():
    """Freerouting takes a keep-out as its bounding octagon in 45 degree mode; one
    46 mm strip at 30 degrees would read as a wedge several mm deep."""
    areas, _ = band_areas(outline_ring(SLANTED), 0.355, 0.5, 0.35, [])
    slanted = [a["polygon"] for a in areas
               if len({round(p[0], 6) for p in a["polygon"]}) > 2
               and len({round(p[1], 6) for p in a["polygon"]}) > 2]
    assert slanted
    for poly in slanted:
        w = max(p[0] for p in poly) - min(p[0] for p in poly)
        h = max(p[1] for p in poly) - min(p[1] for p in poly)
        assert max(w, h) < 1.0, poly


def test_the_dsn_of_a_chamfered_board_gets_a_wall():
    ek = edge_keepout_areas_from_dsn(_dsn(ADAPTER), 0.5)
    assert ek["applied"], ek["reason"]
    assert ek["band_mm"] == pytest.approx(0.35 + BAND_SAFETY_MM)
    polys = [a["polygon"] for a in ek["areas"]]
    # the track end KiCad flagged on 0018 is 0.466 mm from the chamfer, minus its half width
    assert any(_in_convex(p, 46.99 - 0.1, 42.291 - 0.05) for p in polys)
    assert not any(_in_convex(p, 42.0, 40.0) for p in polys)


def test_a_pad_on_a_slanted_edge_keeps_its_window():
    ring = outline_ring(ADAPTER)
    mid = ((46.99 + 43.942) / 2 - 0.3, (42.291 + 45.339) / 2 - 0.3)
    box = ("J1-1", mid[0] - 0.2, mid[1] - 0.2, mid[0] + 0.2, mid[1] + 0.2)
    areas, spared = band_areas(ring, 0.355, 0.505, 0.35, [box])
    assert spared == ["J1-1"]
    assert not any(_in_convex(a["polygon"], *mid) for a in areas)
    whole, _ = band_areas(ring, 0.355, 0.505, 0.35, [])
    assert areas != whole


def test_a_pad_far_behind_the_edges_line_opens_nothing():
    """A pad in the other arm of an L is past the notch edge's line, not near the edge."""
    ring = outline_ring(NOTCHED)
    arm = ("U1-1", 17.0, 5.0, 17.5, 5.5)
    assert band_areas(ring, 0.355, 0.505, 0.35, [arm]) == band_areas(ring, 0.355, 0.505, 0.35, [])


@pytest.mark.parametrize(("ring", "at", "inset"), [
    (ADAPTER, (46.137, 42.3087), 0.627),          # 0018: beside the chamfer
    (ADAPTER, (46.9, 42.2), 0.627),               # in the corner two edges make
    (NOTCHED, (13.9, 13.9), 0.6),                 # at the inside corner
    (NOTCHED, (14.05, 13.95), 0.6),
    (ROUND, (19.8, 10.3), 0.6),
])
def test_a_point_is_moved_clear_of_every_edge(ring, at, inset):
    r = outline_ring(ring)
    to = clear_point(r, *at, inset)
    assert to is not None
    d, within = edge_distance(r, *to)
    assert within and d >= inset - 1e-6
    assert math.dist(at, to) < 1.0


def test_a_point_already_clear_does_not_move_and_a_narrow_board_has_no_room():
    assert clear_point(outline_ring(NOTCHED), 7.0, 7.0, 0.6) == (7.0, 7.0)
    assert clear_point(outline_ring([(0, 0), (30, 0), (30, 1), (0, 1.0001)]), 15, 0.2, 0.6) is None


_TRACK = """(kicad_pcb
\t(segment (start 46.137 42.3087) (end 44.3994 44.0463) (width 0.25)
\t\t(layer "F.Cu") (net "A") (uuid "aaaa0001"))
\t(segment (start 46.137 41.341) (end 46.137 42.3087) (width 0.25)
\t\t(layer "F.Cu") (net "A") (uuid "aaaa0002"))
)"""


def test_the_track_beside_the_chamfer_is_nudged_off_it():
    ring = outline_ring(ADAPTER)
    text, info = nudge_off_edge(_TRACK, ["aaaa0001", "aaaa0002"],
                                (37.084, 35.306, 46.99, 48.26), 0.5, ring=ring)
    assert info["n_items"] == 2 and not info["skipped"]
    for m in info["moved"]:
        d, within = edge_distance(ring, *m["to"])
        assert within and d >= 0.5 + 0.125
        assert m["shift_mm"] < 0.05
    assert text.count("46.137 42.3087") == 0          # both ends that met there moved together


def test_an_outline_without_area_has_no_ring():
    assert outline_ring([(0, 0), (10, 0), (0, 0)]) is None
    assert outline_ring([]) is None
    # one that crosses itself has no inside to wall
    assert outline_ring([(0, 0), (10, 10), (10, 0), (0, 10)]) is None
