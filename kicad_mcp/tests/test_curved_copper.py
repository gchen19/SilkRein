"""Curved copper reaches the solver: arcs, circles and rectangles drawn as
graphics, an arc inside a polygon's points, and a track arc."""
from __future__ import annotations

import math

import pytest
from silkroute.core import sexpr
from silkroute.core.analysis.pdn_graphics import outline_points, shape_outlines
from silkroute.core.analysis.pdn_parse import _parse_graphic_polys, _parse_pcb

CU = ["F.Cu", "B.Cu"]


def node(text):
    return sexpr.loads(text)


def area(ring):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, [*ring[1:], ring[0]],
                                                             strict=True))) / 2


def test_a_polygon_keeps_the_arc_in_its_points():
    # A 10 x 4 slot shape: two straight sides joined by one 180 degree end.
    pts = node("(pts (xy 0 0) (xy 10 0) (arc (start 10 0) (mid 12 2) (end 10 4)) (xy 0 4))")
    ring = outline_points(pts)
    assert ring[0] == (0, 0) and ring[-1] == (0, 4)
    assert area(ring) == pytest.approx(40 + math.pi * 4 / 2, rel=2e-3)
    assert len(ring) == len(set(ring))


def test_points_without_an_arc_come_back_as_written():
    pts = node("(pts (xy 0 0) (xy 0 0) (xy 1 0) (xy 1 1))")
    assert outline_points(pts) == [(0, 0), (0, 0), (1, 0), (1, 1)]


@pytest.mark.parametrize(("text", "strokes", "length"), [
    ("(gr_arc (start 5 0) (mid 0 5) (end -5 0))", None, math.pi * 5),
    ("(gr_circle (center 0 0) (end 5 0) (fill no))", None, math.tau * 5),
    ("(gr_rect (start 0 0) (end 4 3) (fill no))", 4, 14),
])
def test_an_open_shape_is_its_strokes(text, strokes, length):
    segs = shape_outlines(node(text))
    assert all(len(s) == 2 for s in segs)
    assert strokes is None or len(segs) == strokes
    assert sum(math.dist(*s) for s in segs) == pytest.approx(length, rel=2e-3)


def test_a_filled_circle_and_rectangle_are_one_polygon():
    [disc] = shape_outlines(node("(fp_circle (center 1 1) (end 4 1) (fill yes))"))
    assert area(disc) == pytest.approx(math.pi * 9, rel=5e-3)
    assert shape_outlines(node("(gr_rect (start 0 0) (end 4 3) (fill solid))")) == [
        [(0, 0), (4, 0), (4, 3), (0, 3)]]
    assert shape_outlines(node("(gr_arc (start 5 0) (end -5 0))")) == []


def test_the_board_reader_returns_them_in_the_footprints_frame():
    doc = node('(kicad_pcb (footprint "L" (layer "F.Cu") (at 100 50 90) '
               '(property "Reference" "L1") '
               '(fp_circle (center 10 0) (end 11 0) (stroke (width 0.2)) (fill yes)'
               ' (layer "F.Cu")))'
               '(gr_arc (start 0 0) (mid 1 1) (end 2 0) (stroke (width 0.3)) (layer "B.Cu"))'
               '(gr_circle (center 0 0) (end 1 0) (stroke (width 0.1)) (layer "F.SilkS")))')
    got = _parse_graphic_polys(doc, CU)
    disc = [g for g in got if g.source == "fp_circle"]
    assert len(disc) == 1 and disc[0].owner == "L1"
    xs, ys = zip(*disc[0].outline, strict=True)
    # +x in a footprint turned 90 degrees points to -y on the board
    assert (sum(xs) / len(xs), sum(ys) / len(ys)) == pytest.approx((100, 40))
    assert {g.source for g in got} == {"fp_circle", "gr_arc"}
    assert all(g.width_mm == 0.3 for g in got if g.source == "gr_arc")


def test_a_track_arc_is_drawn_along_its_curve(tmp_path):
    from silkroute.em.openems.export_stages import _straight_tracks
    pcb = tmp_path / "a.kicad_pcb"
    pcb.write_text('(kicad_pcb (version 20241229) (layers (0 "F.Cu" signal)) (net 0 "") (net 1 "A")'
                   '(arc (start 0 0) (mid 5 5) (end 10 0) (width 0.5) (layer "F.Cu") (net 1))'
                   '(segment (start 10 0) (end 20 0) (width 0.5) (layer "F.Cu") (net 1)))')
    out = _straight_tracks(_parse_pcb(pcb)["tracks"])
    assert sum(math.dist(t.start, t.end) for t in out) == pytest.approx(math.pi * 5 + 10, rel=1e-3)
    assert max(-t.start[1] for t in out) == pytest.approx(5, abs=0.02) or \
        max(t.start[1] for t in out) == pytest.approx(5, abs=0.02)
