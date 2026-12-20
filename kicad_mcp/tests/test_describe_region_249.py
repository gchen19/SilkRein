"""#249 — ``describe_region`` returns all copper in the rectangle.

It tested a track's two endpoints only, skipped arcs and left zones out, so the
usual long run through a small window read as "no copper here". The board is a
stand-in holding real kipy items, so the item API is the one KiCad serves.
"""
from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

pytest.importorskip("kipy")

from kipy.board_types import ArcTrack, BoardLayer, Net, Track, Via, Zone, ZoneType
from kipy.geometry import ArcStartMidEnd, PolygonWithHoles, PolyLine, PolyLineNode, Vector2
from silkroute.core import ipc, queries
from silkroute.core import region_geometry as rg

RECT = (8, 4, 4, 2)     # x 8..12, y 4..6


def _v(x, y) -> Vector2:
    return Vector2.from_xy(round(x * 1e6), round(y * 1e6))


def _net(name="SIG") -> Net:
    net = Net()
    net.name = name
    return net


def _track(a, b, width=0.2):
    t = Track()
    t.start, t.end, t.width = _v(*a), _v(*b), round(width * 1e6)
    t.layer, t.net = BoardLayer.BL_F_Cu, _net()
    return t


def _arc(a, mid, b, width=0.2):
    t = ArcTrack()
    t.start, t.mid, t.end, t.width = _v(*a), _v(*mid), _v(*b), round(width * 1e6)
    t.layer, t.net = BoardLayer.BL_F_Cu, _net()
    return t


def _ring(points) -> PolyLine:
    line = PolyLine()
    for p in points:
        line.append(PolyLineNode.from_point(_v(*p)))
    line.closed = True
    return line


def _box(x0, y0, x1, y1) -> list:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _poly(outline, *holes) -> PolygonWithHoles:
    poly = PolygonWithHoles()
    poly.outline = _ring(outline)
    for hole in holes:
        poly.add_hole(_ring(hole))
    return poly


def _zone(outline, fills=(), net="GND", rule_area=False) -> Zone:
    z = Zone()
    z.layers = [BoardLayer.BL_F_Cu, BoardLayer.BL_B_Cu]
    z.outline = _poly(outline)
    if rule_area:
        z.type = ZoneType.ZT_RULE_AREA
    else:
        z.net = _net(net)
    for layer, poly in fills:
        fill = z.proto.filled_polygons.add()
        fill.layer = layer
        fill.shapes.polygons.add().CopyFrom(poly.proto)
    return z


@pytest.fixture()
def region(monkeypatch):
    def run(tracks=(), vias=(), zones=(), rect=RECT) -> dict:
        board = SimpleNamespace(
            get_footprints=list, get_tracks=lambda: list(tracks),
            get_vias=lambda: list(vias), get_zones=lambda: list(zones))
        monkeypatch.setattr(ipc, "_connect_board", lambda: (board, None))
        res = queries.describe_region(*rect)
        assert res["ok"]
        for kind in ("tracks", "vias", "zones"):
            assert res["counts"][kind] == len(res[kind])
        return res
    return run


# --- tracks --------------------------------------------------------------------


def test_a_track_passing_through_is_returned_as_crosses(region):
    tracks = region(tracks=[_track((0, 5), (20, 5))])["tracks"]
    assert [(t["kind"], t["relation"], t["net"]) for t in tracks] == [
        ("segment", "crosses", "SIG")]


@pytest.mark.parametrize(("a", "b", "want"), [
    ((9, 5), (11, 5), ["inside"]),
    ((9, 5), (20, 5), ["crosses"]),            # one endpoint in
    ((7, 5.5), (11, 9.5), []),                     # diagonal past the corner
    ((7, 3), (11, 7), ["crosses"]),            # diagonal over the corner
    ((0, 3.85), (20, 3.85), []),               # 0.2 mm track, edge 0.05 mm off
    ((0, 3.95), (20, 3.95), ["crosses"]),      # centre line out, copper in
    ((0, 3), (7, 3), []),
])
def test_track_relation(region, a, b, want):
    assert [t["relation"] for t in region(tracks=[_track(a, b)])["tracks"]] == want


def test_an_arc_bulging_into_the_rect_is_returned(region):
    # Endpoints below the rect, midpoint in it.
    tracks = region(tracks=[_arc((7, 8), (10, 5), (13, 8))])["tracks"]
    assert [(t["kind"], t["relation"]) for t in tracks] == [("arc", "crosses")]
    assert tracks[0]["mid_mm"] == [10.0, 5.0]


def test_an_arc_bulging_away_is_not(region):
    assert region(tracks=[_arc((7, 8), (10, 11), (13, 8))])["tracks"] == []


def test_arc_points_stay_on_the_arc_either_way_round():
    for start, mid, end in (((7, 8), (10, 5), (13, 8)), ((13, 8), (10, 5), (7, 8))):
        pts = rg.arc_points(start, mid, end)
        assert (pts[0], pts[-1]) == (start, end)
        assert all(math.dist(p, (10, 8)) == pytest.approx(3) for p in pts)
        assert min(p[1] for p in pts) == pytest.approx(5, abs=rg.ARC_SAGITTA_MM)
        assert max(p[1] for p in pts) <= 8 + 1e-9


# --- vias ----------------------------------------------------------------------


def test_a_via_whose_pad_reaches_in_is_returned(region):
    def via(x, y):
        v = Via()
        v.position, v.diameter, v.drill_diameter = _v(x, y), 600_000, 300_000
        return v
    vias = region(vias=[via(10, 5), via(12.2, 5), via(12.4, 5)])["vias"]
    assert [(v["position_mm"][0], v["relation"]) for v in vias] == [
        (10.0, "inside"), (12.2, "crosses")]


# --- zones ---------------------------------------------------------------------


def test_a_zone_over_the_rect_is_listed_and_one_outside_is_not(region):
    around = _box(0, 0, 20, 20)
    zones = region(zones=[
        _zone(around, [(BoardLayer.BL_F_Cu, _poly(around))]),
        _zone(_box(30, 0, 40, 20), net="FAR"),
    ])["zones"]
    assert [(z["net"], z["layers"], z["filled_layers_in_region"], z["rule_area"])
            for z in zones] == [
        ("GND", ["BL_F_Cu", "BL_B_Cu"], ["BL_F_Cu"], False)]


def test_a_gap_in_the_pour_is_not_copper(region):
    """The rect lies in a hole of the fill: the zone is there, its copper is not."""
    around = _box(0, 0, 20, 20)
    fill = _poly(around, _box(7, 3, 13, 7))
    zones = region(zones=[_zone(around, [(BoardLayer.BL_F_Cu, fill)])])["zones"]
    assert [z["filled_layers_in_region"] for z in zones] == [[]]


def test_a_rule_area_is_listed_without_a_net(region):
    zones = region(zones=[_zone(_box(9, 0, 10, 20), rule_area=True)])["zones"]
    assert [(z["rule_area"], z["net"]) for z in zones] == [(True, None)]


def test_a_zone_whose_concave_outline_misses_the_rect_is_not_listed(region):
    # A U around the rect: the boxes overlap, the areas do not.
    u = [(0, 0), (20, 0), (20, 20), (15, 20), (15, 2), (5, 2), (5, 20), (0, 20)]
    assert region(zones=[_zone(u)])["zones"] == []


def test_a_zone_outline_with_an_arc_corner(region):
    zone = _zone(_box(0, 8, 20, 20))
    assert region(zones=[zone])["zones"] == []
    bump = PolyLineNode()
    arc = ArcStartMidEnd()
    arc.start, arc.mid, arc.end = _v(7, 8), _v(10, 5), _v(13, 8)
    bump.arc = arc
    line = _ring([])
    for node in (PolyLineNode.from_point(_v(0, 8)), bump,
                 PolyLineNode.from_point(_v(20, 8)), PolyLineNode.from_point(_v(20, 20)),
                 PolyLineNode.from_point(_v(0, 20))):
        line.append(node)
    poly = PolygonWithHoles()
    poly.outline = line
    zone.outline = poly
    assert len(region(zones=[zone])["zones"]) == 1
