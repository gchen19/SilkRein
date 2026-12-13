"""SR-2766 — the silk checks test the printed strokes, not their bboxes.

``find_silk_over_pads`` / ``find_silk_over_holes`` used to intersect each silk
graphic's axis-aligned bbox with each pad's, which was wrong both ways:

* **the miss** — a straight horizontal or vertical stroke has a zero-height
  bbox, so it never overlapped anything; an ``fp_line`` drawn straight
  through a pad came back ``[]`` (a false PASS). Stroke width was ignored;
* **the false alarm** — an outline drawn *around* a pad or hole (a body
  rectangle, a circle round a peg hole) has a bbox that covers it, so it was
  reported although no ink touches the copper.

Now each stroke is a segment with half its width, each pad a rounded
rectangle in its own rotated frame (:mod:`kicad_mcp.footprints.silk_geometry`).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.footprints import validate_footprint
from kicad_mcp.footprints.parse import parse_kicad_mod
from kicad_mcp.footprints.silk_geometry import arc_polyline
from kicad_mcp.footprints.validate import (
    find_silk_over_holes,
    find_silk_over_pads,
)

_PAD = '  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask"))\n'


def _fp(tmp_path: Path, body: str, pads: str = _PAD):
    path = tmp_path / "fp.kicad_mod"
    path.write_text(
        '(footprint "fp"\n  (version 20241229)\n  (generator t2766)\n'
        f'  (layer "F.Cu")\n{pads}{body})\n')
    return parse_kicad_mod(path)


def _line(x0, y0, x1, y1, w=0.12, layer="F.SilkS"):
    return (f'  (fp_line (start {x0} {y0}) (end {x1} {y1}) '
            f'(stroke (width {w}) (type solid)) (layer "{layer}"))\n')


# --- the miss: a straight stroke across a pad -----------------------------

def test_horizontal_stroke_through_pad_is_seen(tmp_path):
    """The issue's probe: pad 1 at (0,0) 1x1 mm, a 0.12 mm F.SilkS line from
    (-2,0) to (5,0) straight through it. The bbox check returned []."""
    assert find_silk_over_pads(_fp(tmp_path, _line(-2, 0, 5, 0))) == [
        ("1", "F.SilkS")]


def test_vertical_stroke_through_pad_is_seen(tmp_path):
    assert find_silk_over_pads(_fp(tmp_path, _line(0.3, -3, 0.3, 3, layer="B.SilkS"))) == [
        ("1", "B.SilkS")]


def test_stroke_width_counts(tmp_path):
    """A line whose centre runs 0.05 mm outside the pad edge: a 0.12 mm stroke
    reaches 0.01 mm onto the copper, a 0.08 mm one stays 0.01 mm clear."""
    assert find_silk_over_pads(_fp(tmp_path, _line(-2, 0.55, 2, 0.55, w=0.12))) == [
        ("1", "F.SilkS")]
    assert find_silk_over_pads(_fp(tmp_path, _line(-2, 0.55, 2, 0.55, w=0.08))) == []


def test_stroke_across_an_npth_hole_is_seen(tmp_path):
    hole = ('  (pad "" np_thru_hole circle (at 4 0) (size 1 1) (drill 1) '
            '(layers "*.Cu" "*.Mask"))\n')
    fp = _fp(tmp_path, _line(3, 0, 6, 0), pads=_PAD + hole)
    assert find_silk_over_holes(fp) == [("<npth@4,0>", "F.SilkS")]


def test_validator_reports_the_straight_stroke(tmp_path):
    path = tmp_path / "v.kicad_mod"
    path.write_text('(footprint "v"\n  (version 20241229)\n  (layer "F.Cu")\n'
                    + _PAD + _line(-2, 0, 5, 0) + ')\n')
    rep = validate_footprint(path, include_graphics_checks=True)
    assert [(i.kind, i.pad_a) for i in rep.issues if i.kind == "silk_over_pad"] == [
        ("silk_over_pad", "1")]


# --- the false alarm: an outline that encloses a pad ----------------------

def test_rect_around_pad_is_not_reported(tmp_path):
    rect = ('  (fp_rect (start -2 -2) (end 2 2) (stroke (width 0.12)) '
            '(fill no) (layer "F.SilkS"))\n')
    assert find_silk_over_pads(_fp(tmp_path, rect)) == []


def test_filled_rect_over_pad_is_reported(tmp_path):
    rect = ('  (fp_rect (start -2 -2) (end 2 2) (stroke (width 0.12)) '
            '(fill yes) (layer "F.SilkS"))\n')
    assert find_silk_over_pads(_fp(tmp_path, rect)) == [("1", "F.SilkS")]


def test_open_poly_bracket_around_pad_is_not_reported(tmp_path):
    poly = ('  (fp_poly (pts (xy -2 -2) (xy 2 -2) (xy 2 2) (xy -2 2)) '
            '(stroke (width 0.12)) (fill no) (layer "F.SilkS"))\n')
    assert find_silk_over_pads(_fp(tmp_path, poly)) == []


def test_circle_round_a_peg_hole_is_not_reported(tmp_path):
    """The SR-2742 census shape: a silk circle drawn round an NPTH hole."""
    hole = ('  (pad "" np_thru_hole circle (at 0 0) (size 1.6 1.6) (drill 1.6) '
            '(layers "*.Cu" "*.Mask"))\n')
    circle = ('  (fp_circle (center 0 0) (end 1.2 0) (stroke (width 0.12)) '
              '(fill no) (layer "F.SilkS"))\n')
    assert find_silk_over_holes(_fp(tmp_path, circle, pads=hole)) == []
    assert find_silk_over_holes(_fp(tmp_path, circle, pads=hole),
                                clearance_mm=0.5) == [("<npth@0,0>", "F.SilkS")]


def test_circle_ring_crossing_a_pad_is_reported(tmp_path):
    circle = ('  (fp_circle (center 0 0) (end 0.4 0) (stroke (width 0.12)) '
              '(fill no) (layer "F.SilkS"))\n')
    assert find_silk_over_pads(_fp(tmp_path, circle)) == [("1", "F.SilkS")]


def test_small_circle_inside_a_large_pad_ring_misses_nothing(tmp_path):
    """A ring wholly inside the pad is ink on copper."""
    big = '  (pad "1" smd rect (at 0 0) (size 4 4) (layers "F.Cu" "F.Mask"))\n'
    circle = ('  (fp_circle (center 0 0) (end 0.5 0) (stroke (width 0.12)) '
              '(fill no) (layer "F.SilkS"))\n')
    assert find_silk_over_pads(_fp(tmp_path, circle, pads=big)) == [("1", "F.SilkS")]


# --- shapes and rotation ---------------------------------------------------

def test_round_pad_corner_is_not_copper(tmp_path):
    """A diagonal stroke past the corner of a 1 mm circle pad: it would clip a
    1 mm square there (0.35 mm from centre) but clears the circle (r 0.5)."""
    circ = '  (pad "1" smd circle (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask"))\n'
    stroke = _line(0.0, 0.9, 0.9, 0.0, w=0.02)       # 0.636 mm from centre
    assert find_silk_over_pads(_fp(tmp_path, stroke, pads=circ)) == []
    assert find_silk_over_pads(_fp(tmp_path, stroke)) == [("1", "F.SilkS")]


def test_rotated_pad_uses_its_true_outline(tmp_path):
    """A 3 x 0.4 mm pad turned 45 degrees: its rotated bbox is a 2.4 mm
    square, but a stroke near one of that bbox's corners is a millimetre off
    the copper. KiCad turns pads counter-clockwise on screen (y down), so at
    +45 the pad runs along (1, -1) and at -45 along (1, 1)."""
    pad = ('  (pad "1" smd rect (at 0 0 {rot}) (size 3 0.4) '
           '(layers "F.Cu" "F.Mask"))\n')
    down = _line(0.9, 0.9, 1.1, 1.1, w=0.05)          # on the (1, 1) diagonal
    assert find_silk_over_pads(_fp(tmp_path, down, pads=pad.format(rot=45))) == []
    assert find_silk_over_pads(_fp(tmp_path, down, pads=pad.format(rot=-45))) == [
        ("1", "F.SilkS")]


def test_arc_through_a_pad_is_seen_and_one_around_it_is_not(tmp_path):
    through = ('  (fp_arc (start -1 0.3) (mid 0 0.1) (end 1 0.3) '
               '(stroke (width 0.12)) (layer "F.SilkS"))\n')
    around = ('  (fp_arc (start -1.5 0) (mid 0 -1.5) (end 1.5 0) '
              '(stroke (width 0.12)) (layer "F.SilkS"))\n')
    assert find_silk_over_pads(_fp(tmp_path, through)) == [("1", "F.SilkS")]
    assert find_silk_over_pads(_fp(tmp_path, around)) == []


@pytest.mark.parametrize("mid, inside", [((0, -1), True), ((0, 1), False)])
def test_arc_polyline_follows_the_mid_point(mid, inside):
    pts = arc_polyline((-1, 0), mid, (1, 0))
    assert pts[0] == pytest.approx((-1, 0)) and pts[-1] == pytest.approx((1, 0))
    assert all(abs((x * x + y * y) ** 0.5 - 1) < 1e-9 for x, y in pts)
    assert all((y < 0) == inside for _x, y in pts[1:-1])


# --- a real stock footprint ------------------------------------------------

def _stock(rel: str) -> Path | None:
    from kicad_mcp.footprints.kicad_builtin import _footprint_roots, _symbol_roots
    for root in _footprint_roots(_symbol_roots()):
        if (root / rel).is_file():
            return root / rel
    return None


_LED = _stock("LED_SMD.pretty/LED_0805_2012Metric.kicad_mod")


@pytest.mark.skipif(_LED is None, reason="KiCad 10 stock library absent")
def test_stock_led_bracket_round_its_pads_is_clean():
    """The 0805 LED draws a three-sided bracket whose bbox encloses both pads
    while its strokes clear them; the bbox check reported both."""
    assert find_silk_over_pads(parse_kicad_mod(_LED)) == []


def test_drill_offset_moves_the_copper(tmp_path):
    """KiCad's ``(at)`` is the hole; ``(drill ... (offset X Y))`` moves the
    copper, turning with the pad. Stock ``D_MELF-RM10_Universal_Handsoldering``
    draws silk at x = -6.41, 0.26 mm clear of pad 1's offset copper (-6.15 ..
    -1.65) but inside where the un-offset pad would be (-7.25 .. -2.75)."""
    pads = ('  (pad "1" thru_hole roundrect (at -5 0) (size 4.5 2.7) '
            '(drill 1.2 (offset 1.1 0)) (layers "*.Cu" "*.Mask") '
            '(roundrect_rratio 0.09))\n'
            '  (pad "2" thru_hole roundrect (at 5 0 180) (size 4.5 2.7) '
            '(drill 1.2 (offset 1.1 0)) (layers "*.Cu" "*.Mask") '
            '(roundrect_rratio 0.09))\n')
    assert find_silk_over_pads(_fp(tmp_path, _line(-6.41, -1.61, -6.41, 1.61)
                                   + _line(6.41, -1.61, 6.41, 1.61), pads=pads)) == []
    assert find_silk_over_pads(_fp(tmp_path, _line(2, -1, 2, 1), pads=pads)) == [
        ("2", "F.SilkS")]
