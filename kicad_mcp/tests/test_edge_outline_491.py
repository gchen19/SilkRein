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
from silkrein.route.autorouter.edge_keepout import (
    BAND_SAFETY_MM,
    board_rings,
    edge_keepout_areas_from_dsn,
)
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
            d, within = edge_distance([ring], x, y)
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
    to = clear_point([r], *at, inset)
    assert to is not None
    d, within = edge_distance([r], *to)
    assert within and d >= inset - 1e-6
    assert math.dist(at, to) < 1.0


def test_a_point_already_clear_does_not_move_and_a_narrow_board_has_no_room():
    assert clear_point([outline_ring(NOTCHED)], 7.0, 7.0, 0.6) == (7.0, 7.0)
    strip = outline_ring([(0, 0), (30, 0), (30, 1), (0, 1.0001)])
    assert clear_point([strip], 15, 0.2, 0.6) is None


_TRACK = """(kicad_pcb
\t(segment (start 46.137 42.3087) (end 44.3994 44.0463) (width 0.25)
\t\t(layer "F.Cu") (net "A") (uuid "aaaa0001"))
\t(segment (start 46.137 41.341) (end 46.137 42.3087) (width 0.25)
\t\t(layer "F.Cu") (net "A") (uuid "aaaa0002"))
)"""


def test_the_track_beside_the_chamfer_is_nudged_off_it():
    ring = outline_ring(ADAPTER)
    text, info = nudge_off_edge(_TRACK, ["aaaa0001", "aaaa0002"],
                                (37.084, 35.306, 46.99, 48.26), 0.5, rings=[ring])
    assert info["n_items"] == 2 and not info["skipped"]
    for m in info["moved"]:
        d, within = edge_distance([ring], *m["to"])
        assert within and d >= 0.5 + 0.125
        assert m["shift_mm"] < 0.05
    assert text.count("46.137 42.3087") == 0          # both ends that met there moved together


def test_an_outline_without_area_has_no_ring():
    assert outline_ring([(0, 0), (10, 0), (0, 0)]) is None
    assert outline_ring([]) is None
    # one that crosses itself has no inside to wall
    assert outline_ring([(0, 0), (10, 10), (10, 0), (0, 10)]) is None


@pytest.mark.parametrize("degrees", [15, 30, 36, 60, 90])
def test_a_point_in_a_sharp_corner_finds_the_spot_clear_of_both_edges(degrees):
    half = math.radians(degrees / 2)
    tip = [(0, 0), (60 * math.cos(half), 60 * math.sin(half)),
           (60 * math.cos(half), -60 * math.sin(half))]
    ring = outline_ring(tip)
    want = 0.602 / math.sin(half)              # the clear spot on the corner's middle line
    to = clear_point([ring], want - 0.2, 0.1, 0.602)
    assert to is not None
    d, within = edge_distance([ring], *to)
    assert within and d >= 0.602 - 1e-6 and math.dist(to, (want, 0)) < 0.4


# --- cut-outs ----------------------------------------------------------------

def _slot_dsn(x0, y0, x1, y1, outline=((0, 0), (40, 0), (40, 30), (0, 30))) -> str:
    """KiCad's own shape for a cut-out: a keep-out on layer ``signal``. The unplated hole
    beside it names a copper layer and is no edge."""
    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    path = "  ".join(f"{x * 1000:.0f} {-y * 1000:.0f}" for x, y in ring)
    return _dsn(list(outline)).replace(
        "    (rule (width",
        f'    (keepout "" (polygon signal 0  {path}))\n'
        '    (keepout "" (polygon F.Cu 0'
        '  30000 -20000  31000 -20000  31000 -21000  30000 -20000))\n'
        "    (rule (width")


CHAMFERED = ((0, 0), (40, 0), (40, 30), (4, 30), (0, 26))


@pytest.mark.parametrize("outline", [CHAMFERED, ((0, 0), (40, 0), (40, 30), (0, 30))],
                         ids=["chamfered", "rectangle"])
def test_a_cut_out_is_an_edge_like_the_outline(outline):
    dsn = _slot_dsn(10, 10, 30, 12, outline)
    rings = board_rings(dsn)
    assert len(rings) == 2
    assert edge_distance(rings, 20, 9.7) == (pytest.approx(0.3), True)
    assert edge_distance(rings, 20, 11) == (pytest.approx(1.0), False)      # in the slot
    ek = edge_keepout_areas_from_dsn(dsn, 0.5)
    assert ek["applied"] and "1 more edge loop" in ek["reason"]
    polys = [a["polygon"] for a in ek["areas"]]
    assert any(_in_convex(p, 20, 9.8) for p in polys)                       # above the slot
    assert not any(_in_convex(p, 20, 9.0) or _in_convex(p, 20, 11.0) for p in polys)
    assert len({a["name"] for a in ek["areas"]}) == len(polys)


def test_a_second_outline_gets_its_wall():
    two = _dsn([(0, 0), (10, 0), (10, 10), (0, 10)]).replace(
        "))\n    (rule", ")\n      (path pcb 0  20000 0  30000 0  30000 -10000  20000 -10000"
        "  20000 0))\n    (rule")
    assert len(board_rings(two)) == 2
    polys = [a["polygon"] for a in edge_keepout_areas_from_dsn(two, 0.5)["areas"]]
    assert any(_in_convex(p, 0.1, 5) for p in polys) and any(_in_convex(p, 20.1, 5) for p in polys)


def _run(y) -> str:
    return "(kicad_pcb\n" + "".join(
        f'\t(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.2)\n'
        f'\t\t(layer "F.Cu") (net "A") (uuid "aaaa000{i}"))\n'
        for i, (a, b) in enumerate([((5, 5), (8, y)), ((8, y), (32, y)), ((32, y), (35, 5))])) + ")"


def test_a_track_between_the_edge_and_a_slot_is_not_pushed_onto_the_slot():
    """The track runs in a 0.6 mm strip, 0.2 mm clear of both sides. Its ends are 2 mm from
    the slot, so each has room to move down, and the copper between them would lie on it.
    KiCad counts fewer errors for that board: the count cannot be what refuses it."""
    rings = board_rings(_slot_dsn(10, 0.6, 30, 2.6, CHAMFERED))
    board = _run(0.3)
    text, info = nudge_off_edge(board, ["aaaa0000", "aaaa0001", "aaaa0002"],
                                (0, 0, 40, 30), 0.5, rings=rings)
    assert text == board and info["moved"] == [] and info["n_items"] == 0
    assert any("nearer another edge" in s["why"] for s in info["skipped"])


def test_the_same_track_with_the_slot_further_down_is_moved():
    rings = board_rings(_slot_dsn(10, 3, 30, 5, CHAMFERED))
    _, info = nudge_off_edge(_run(0.3), ["aaaa0001"], (0, 0, 40, 30), 0.5, rings=rings)
    assert len(info["moved"]) == 2 and not info["skipped"]
    assert all(edge_distance(rings, *m["to"])[0] >= 0.6 for m in info["moved"])


# --- shapes that fooled a first version, which stepped off the nearest edge --------

TAB = [(0, 0), (20, 0), (20, 20), (10.5, 20), (10.5, 23), (9.5, 23), (9.5, 20), (0, 20)]


@pytest.mark.parametrize("at", [(10.2, 20.1), (10, 20.05), (10.3, 20.0), (10.2, 20.3)])
def test_a_point_at_the_mouth_of_a_narrow_tab_comes_back_to_the_board(at):
    ring = outline_ring(TAB)
    to = clear_point([ring], *at, 0.632)
    d, within = edge_distance([ring], *to)
    assert within and d >= 0.632 - 1e-6 and math.dist(at, to) < 0.75


def test_a_point_on_a_finger_is_not_carried_over_the_slot_beside_it():
    ring = outline_ring([(0, 0), (20, 0), (20, 20), (10.7, 20), (10.7, 5), (10.4, 5),
                         (10.4, 20), (10, 20), (10, 5), (9, 5), (9, 20), (0, 20)])
    assert clear_point([ring], 10.38, 15, 0.632) is None


@pytest.mark.parametrize("points", [NOTCHED, TAB, ROUND, CHAMFERED],
                         ids=["notched", "tab", "round", "chamfered"])
def test_the_spot_found_is_the_nearest_one_there_is(points):
    """A second source: a 0.02 mm grid around the point, searched whole."""
    ring = outline_ring(points)
    rings = [ring]
    for k, (a, b) in enumerate(list(zip(ring, [*ring[1:], ring[0]], strict=True))[::3]):
        t, off = (0.13 + 0.37 * k) % 1, 0.1 + 0.07 * (k % 5)
        n = math.dist(a, b)
        x = a[0] + t * (b[0] - a[0]) - (b[1] - a[1]) / n * off
        y = a[1] + t * (b[1] - a[1]) + (b[0] - a[0]) / n * off
        grid = [math.hypot(i, j) * 0.02 for i in range(-50, 51) for j in range(-50, 51)
                if math.hypot(i, j) <= 50
                and (c := edge_distance(rings, x + i * 0.02, y + j * 0.02))[1] and c[0] >= 0.6]
        to = clear_point(rings, x, y, 0.6)
        if not grid:
            continue
        assert to is not None and math.dist((x, y), to) <= min(grid) + 1e-6, (x, y)


def test_a_pad_well_inside_the_board_opens_no_window_in_a_slanted_wall():
    ring = outline_ring([(0, 0), (30, 0), (30, 10), (20, 10), (15, 20), (0, 20)])
    whole, _ = band_areas(ring, 0.355, 0.505, 0.35, [])
    for pad in [("EP", 16, 4, 21, 9), ("EP", 12, 3, 21, 9)]:
        assert band_areas(ring, 0.355, 0.505, 0.35, [pad]) == (whole, [])
    _, spared = band_areas(ring, 0.355, 0.505, 0.35, [("EP", 16, 4, 21, 9.6)])
    assert spared == ["EP"]                                # 0.4 mm from an edge does


def test_an_outline_that_runs_back_along_itself_is_reported():
    spur = [(0, 0), (20, 0), (20, 10), (12, 10), (20, 10), (20, 20), (0, 20)]
    assert outline_ring(spur) is None
    ek = edge_keepout_areas_from_dsn(_dsn(spur), 0.5)
    assert not ek["applied"] and ek["reason"]
