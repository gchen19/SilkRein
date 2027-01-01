"""The copper reader draws three more items the way KiCad's gerber plot does.

* **SR-3479** — a copper graphic with no fill and a stroke width of 0 is drawn with a
  0.1 mm pen: the gerber declares ``%ADD10C,0.100000*%`` and runs it along the item.
  KiCad's DRC sees the same pen (a 0.2 mm track whose edge is 0.2 mm from a width-0
  ``gr_line`` is a clearance violation, "actual 0.1500 mm"), and neither a board's
  ``(pcbplotparams (linewidth …))`` nor the project's default line widths change it.
  So the reader draws it in both modes. A FILLED shape of width 0 has no outline.
* **SR-3480** — an arc whose mid point is its start or its end has no three points to
  put a circle through; KiCad's plot still draws one ``G02`` arc. Start → end parallel
  to an axis gives the HALF circle, broken one way for a track (+π, y down) and the
  other for a graphic (−π); otherwise the centre lies on the vertical line through
  the repeated point (``arc_geometry.plotted_arc_circle``). Only ``as_plotted``: the
  DRC reads such a track arc differently again (a track 0.1 mm below the half circle
  KiCad does NOT plot is the one it flags), and an arc inside a ``gr_poly`` point
  list is plotted as the straight run.
* **SR-3481** — a copper polygon is simplified before it is plotted: a spike
  (``… b, c, b …``) goes with its pen, and a point list that encloses nothing is
  not plotted at all. Only ``as_plotted`` (KiCad's DRC flags a track by the spike), and
  not for a pad primitive, whose spike IS plotted.

``_TRUTH`` is what KiCad 10.0.0 plots for each one-item board (20 × 20 mm, the item on
F.Cu); ``test_kicad_gerber_plot_agrees_with_the_truth_table`` re-measures every row on
a live ``kicad-cli`` plot. Areas are closed forms where the shape has one, else the
measured gerber area (rasterised at 0.01 mm). The arc rows that need a direction put a
filled 20 × 10 mm "cover" over the half of the board one bulge would land in, so the
two directions differ by 1.5π − π/4 mm².

* **#124** — a pad-primitive ``gr_poly`` with ``(fill no)`` is its outline only; it was
  read filled. A pad-primitive ``gr_arc`` whose mid point is one of its ends has the
  centre of SR-3480 but always sweeps the negative way, and is the straight run where
  that would be 240° or more. A ``gr_arc`` / ``fp_arc`` so flat that its centre is out of
  range (2³¹ nm) is plotted before 10.0.9 about a centre that is cut off. Where the plot
  then misses the end, or goes the long way round, no area is read for it and a warning
  says where it is; where it does not (an arc along an axis), it is the straight run.

Later KiCads plot some rows the way their DRC reads them (#132): 10.0.4 no longer
simplifies a polygon (the spike is plotted, and a point list that encloses nothing is
its pen's stroke) and plots a width-0 line of no length as its 0.1 mm dot; 10.0.9 also
plots an arc whose mid point is an end, or whose centre is out of range, as the
straight run. ``_CHANGED_IN`` lists those rows
by the first measured KiCad that plots them so; the reader takes the matching
``PLOT_RULES`` row, and every row of that table is asserted whatever KiCad is installed.
"""
from __future__ import annotations

import importlib.util
import math
import shutil
from pathlib import Path

import pytest
from silkrein.core import sexpr
from silkrein.core.arc_geometry import arc_circle, plotted_arc_circle
from silkrein.core.flat_arc_plot import STRAIGHT, UNDEFINED, flat_arc_plot
from silkrein.core.pad_copper import pad_node_copper

from kicad_mcp.cli import KiCadCli
from kicad_mcp.copper_balance import copper_balance_report
from kicad_mcp.copper_geometry import (
    ARC_CENTRE_OUT_OF_RANGE,
    PLOT_RULES,
    ZERO_WIDTH_PEN_MM,
    PlotRules,
    plot_rules_for,
    read_board_copper,
    simplified_outline,
)

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
needs_gerbonara = pytest.mark.skipif(importlib.util.find_spec("gerbonara") is None,
                                     reason="gerbonara not installed")

_HEAD = """(kicad_pcb (version 20241229) (generator "test") (generator_version "9.0")
  (general (thickness 1.6))
  (paper "A4")
  (layers
    (0 "F.Cu" signal)
    (2 "B.Cu" signal)
    (25 "Edge.Cuts" user)
  )
  (net 0 "")
  (net 1 "GND")
  (gr_rect (start 100 100) (end 120 120) (stroke (width 0.1) (type default))
    (fill no) (layer "Edge.Cuts"))
"""
_Z = "(stroke (width 0) (type solid))"
_PEN05 = "(stroke (width 0.5) (type solid))"
# 20 × 10 mm of copper over y < 110 (or x < 110): a bulge into it adds nothing
_COVER_UP = (f'(gr_rect (start 100 100) (end 120 110) {_Z} (fill yes) (layer "F.Cu"))')
# 8 × 2 mm over y < 110, small enough that the side shows in the area
_COVER_SMALL = f'(gr_rect (start 107 108) (end 115 110) {_Z} (fill yes) (layer "F.Cu"))'
_COVER_LEFT = (f'(gr_rect (start 100 100) (end 110 120) {_Z} (fill yes) (layer "F.Cu"))')


def _board(tmp_path: Path, body: str, name: str = "syn") -> Path:
    p = tmp_path / f"{name}.kicad_pcb"
    p.write_text(_HEAD + body + "\n)\n")
    return p


def _fp(body: str, angle: float = 0) -> str:
    return (f'(footprint "t:t" (layer "F.Cu") (at 110 110 {angle})\n'
            f'  (property "Reference" "U1" (at 0 0) (layer "F.SilkS"))\n  {body}\n)')


def _pad(prims: str, angle: float = 0) -> str:
    return _fp('(pad "1" smd custom (at 0 0) (size 0.5 0.5) (layers "F.Cu") '
               f'(options (clearance outline) (anchor circle)) (primitives {prims}))', angle)


def _pad_triangle(style: str) -> str:
    return f"(gr_poly (pts (xy -2 -2) (xy 2 -2) (xy 0 2)) {style})"


def _pad_arc(s: str, m: str, e: str, width: float = 1) -> str:
    return f"(gr_arc (start {s}) (mid {m}) (end {e}) (width {width}))"


def _fp_arc(s: str, m: str, e: str) -> str:
    return (f'(fp_arc (start {s}) (mid {m}) (end {e}) (stroke (width 1) (type solid)) '
            '(layer "F.Cu"))')


def _fp_arc_on_one_line(angle: float) -> str:
    return _fp(_fp_arc("-1 -1", "0 0", "2 2"), angle)


def _arc(kind: str, s: str, m: str, e: str, width: float = 1) -> str:
    if kind == "track":
        return f'(arc (start {s}) (mid {m}) (end {e}) (width {width}) (layer "F.Cu") (net 1))'
    return (f'(gr_arc (start {s}) (mid {m}) (end {e}) (stroke (width {width}) (type solid)) '
            f'(layer "F.Cu"))')


def _poly(tag: str, pts: str, fill: str = "yes") -> str:
    return f'({tag} (pts {pts}) {_PEN05} (fill {fill}) (layer "F.Cu"))'


_W = ZERO_WIDTH_PEN_MM
_PEN_DOT = math.pi * (_W / 2) ** 2
_SQUARE_05 = 16.0 + 16.0 * 0.25 + math.pi * 0.25 ** 2     # 4 × 4 square, 0.5 mm pen
_HALF_15_PEN2 = 4.0 * math.pi                             # half circle r 1.5, 2 mm pen
_DOWN = 200.0 + 1.5 * math.pi                             # 1 mm pen, r 1.5, past the cover
_UP = 200.0 + math.pi / 4                                 # into the cover: two half dots
_SPIKE = "(xy 108 108) (xy 112 108) (xy 112 112) (xy 116 112) (xy 112 112) (xy 108 112)"


def _diag_arc() -> float:
    """1 mm pen on the arc KiCad plots for start (108, 108), mid = one end, end
    (111, 112): radius 3.125 about (108, 111.125), a 106.26° sweep."""
    r = 3.125
    return r * 2.0 * math.asin(2.5 / r) * 1.0 + math.pi / 4


_FAR = ARC_CENTRE_OUT_OF_RANGE
_TEN = 10.0 + math.pi / 4                                 # 1 mm pen, 10 mm long
#: A slanted line with a mid point on it, rounded to 1 nm.
_SLANTED = ("114.755627 115.755109", "110.660924 116.218664", "102.586105 117.132803")
_SLANTED_MM2 = math.hypot(12.169522, 1.377694) + math.pi / 4
_SLANTED_FP_MM2 = math.hypot(10, 4.285715) + math.pi / 4


#: case → (board body, the ``not_counted`` kind it is left out under or ``None``, the
#: copper area KiCad's gerber plot carries, mm²).
_TRUTH: dict[str, tuple[str, str | None, float]] = {
    # --- SR-3479: no fill, stroke width 0 → a 0.1 mm pen --------------------------
    "w0_gr_line": (f'(gr_line (start 108 110) (end 112 110) {_Z} (layer "F.Cu"))',
                   None, 4 * _W + _PEN_DOT),
    "w0_fp_line_turned_footprint":
        (_fp(f'(fp_line (start -2 0) (end 2 0) {_Z} (layer "F.Cu"))', 30),
         None, 4 * _W + _PEN_DOT),
    "w0_gr_arc_half_turn":
        (f'(gr_arc (start 108 110) (mid 110 108) (end 112 110) {_Z} (layer "F.Cu"))',
         None, 2 * math.pi * _W + _PEN_DOT),
    "w0_gr_rect_no_fill":
        (f'(gr_rect (start 108 108) (end 112 112) {_Z} (fill no) (layer "F.Cu"))',
         None, (16 + 16 * _W / 2 + _PEN_DOT) - (4 - _W) ** 2),
    "w0_gr_circle_no_fill":
        (f'(gr_circle (center 110 110) (end 112 110) {_Z} (fill no) (layer "F.Cu"))',
         None, math.pi * ((2 + _W / 2) ** 2 - (2 - _W / 2) ** 2)),
    "w0_gr_poly_no_fill":       # measured
        ((f'(gr_poly (pts (xy 108 108) (xy 112 108) (xy 110 112)) {_Z} (fill no) '
          f'(layer "F.Cu"))'), None, 1.276),
    "w0_gr_curve":              # measured
        ((f'(gr_curve (pts (xy 108 110) (xy 109 106) (xy 111 114) (xy 112 110)) {_Z} '
          f'(layer "F.Cu"))'), None, 0.652),
    # the line and the ⌀0.5 anchor: 0.552 in the gerber (KiCad's polygon for the
    # anchor is inscribed), 0.556 here
    "w0_pad_primitive_line": (_pad("(gr_line (start -2 0) (end 2 0) (width 0))", 15),
                              None, 0.554),
    "w0_pad_primitive_rect_no_fill":    # measured
        (_pad("(gr_rect (start -2 -2) (end 2 2) (width 0) (fill no))"), None, 1.792),
    # controls: a filled shape of width 0 has no outline; a 0-width track is nothing
    "w0_gr_rect_filled":
        (f'(gr_rect (start 108 108) (end 112 112) {_Z} (fill yes) (layer "F.Cu"))',
         None, 16.0),
    "w0_gr_poly_without_fill_node":
        (f'(gr_poly (pts (xy 108 108) (xy 112 108) (xy 110 112)) {_Z} (layer "F.Cu"))',
         None, 8.0),
    "w0_segment": ('(segment (start 108 110) (end 112 110) (width 0) (layer "F.Cu") (net 1))',
                   None, 0.0),
    # a width-0 line of no length has a pen now, and is still not plotted (SR-3326)
    "w0_gr_line_zero_length":
        (f'(gr_line (start 110 110) (end 110 110) {_Z} (layer "F.Cu"))',
         "copper_line_zero_length", 0.0),
    # --- SR-3480: mid point = start or end ------------------------------------------
    "track_arc_mid_is_start": (_arc("track", "110 110", "110 110", "113 110", 2),
                               None, _HALF_15_PEN2),
    "track_arc_mid_is_end": (_arc("track", "110 110", "113 110", "113 110", 2),
                             None, _HALF_15_PEN2),
    "gr_arc_mid_is_start": (_arc("gr", "110 110", "110 110", "113 110", 2),
                            None, _HALF_15_PEN2),
    # which side the half circle is on: graphic and track break the tie apart
    "gr_arc_mid_is_start_side":
        (_arc("gr", "110 110", "110 110", "113 110") + _COVER_UP, None, _DOWN),
    "gr_arc_mid_is_end_side":
        (_arc("gr", "110 110", "113 110", "113 110") + _COVER_UP, None, _DOWN),
    "gr_arc_reversed_side":
        (_arc("gr", "113 110", "113 110", "110 110") + _COVER_UP, None, _UP),
    "gr_arc_vertical_side":
        (_arc("gr", "110 110", "110 110", "110 113") + _COVER_LEFT, None, _UP),
    "track_arc_mid_is_start_side":
        (_arc("track", "110 110", "110 110", "113 110") + _COVER_UP, None, _UP),
    "track_arc_reversed_side":
        (_arc("track", "113 110", "113 110", "110 110") + _COVER_UP, None, _DOWN),
    "track_arc_vertical_side":
        (_arc("track", "110 110", "110 110", "110 113") + _COVER_LEFT, None, _DOWN),
    "fp_arc_mid_is_start_side":
        (_fp('(fp_arc (start 0 0) (mid 0 0) (end 3 0) (stroke (width 1) (type solid)) '
             '(layer "F.Cu"))') + _COVER_UP, None, _DOWN),
    # a turned footprint keeps its half circle (built in the footprint's frame)
    "fp_arc_mid_is_start_turned_footprint":     # measured: the cover clips part of it
        (_fp('(fp_arc (start 0 0) (mid 0 0) (end 3 0) (stroke (width 1) (type solid)) '
             '(layer "F.Cu"))', 30) + _COVER_UP, None, 203.124),
    # off an axis it is not a half circle: the centre is on x = the repeated point's
    "gr_arc_mid_is_start_diagonal": (_arc("gr", "108 108", "108 108", "111 112"),
                                     None, _diag_arc()),
    "gr_arc_mid_is_end_diagonal": (_arc("gr", "108 108", "111 112", "111 112"),
                                   None, _diag_arc()),
    "track_arc_mid_is_end_diagonal": (_arc("track", "108 108", "111 112", "111 112"),
                                      None, _diag_arc()),
    # controls: 5 nm off the start is a straight run; so is such an arc in a polygon
    "track_arc_mid_5nm_from_start":
        (_arc("track", "110 110", "110.000005 110", "113 110", 2), None, 6.0 + math.pi),
    "gr_poly_arc_mid_is_start":
        (('(gr_poly (pts (xy 108 112) (arc (start 108 108) (mid 108 108) (end 112 108)) '
          f'(xy 112 112)) {_PEN05} (fill yes) (layer "F.Cu"))'), None, _SQUARE_05),
    # --- SR-3481: a polygon is simplified before it is plotted ---------------------
    "gr_poly_spike": (_poly("gr_poly", _SPIKE), None, _SQUARE_05),
    "gr_poly_spike_no_fill": (_poly("gr_poly", _SPIKE, "no"), None, _SQUARE_05 - 3.5 ** 2),
    "fp_poly_spike_turned_footprint":
        (_fp(_poly("fp_poly", "(xy -2 -2) (xy 2 -2) (xy 2 2) (xy 6 2) (xy 2 2) (xy -2 2)"),
             30), None, _SQUARE_05),
    # a → b → c → b encloses nothing without being on one line: nothing at all
    "gr_poly_no_area_off_one_line":
        (_poly("gr_poly", "(xy 108 108) (xy 112 108) (xy 112 112) (xy 112 108)"),
         "copper_poly_zero_area", 0.0),
    # controls: a spike into the fill, a repeated point, a point on a side
    "gr_poly_inward_spike":
        (_poly("gr_poly", "(xy 108 108) (xy 112 108) (xy 112 112) (xy 110 110) "
                          "(xy 112 112) (xy 108 112)"), None, _SQUARE_05),
    "gr_poly_repeated_and_side_points":
        (_poly("gr_poly", "(xy 108 108) (xy 110 108) (xy 112 108) (xy 112 108) "
                          "(xy 112 112) (xy 108 112)"), None, _SQUARE_05),
    # a pad primitive is not simplified: its spike is plotted (measured)
    "pad_primitive_poly_spike":
        (_pad("(gr_poly (pts (xy -2 -2) (xy 2 -2) (xy 2 2) (xy 6 2) (xy 2 2) (xy -2 2)) "
              "(width 0.5) (fill yes))"), None, 22.176),
    # --- #124: a pad-primitive polygon with (fill no) is its outline only (measured;
    # each area holds the ⌀0.5 anchor, which lies clear of the outline) --------------
    "pad_primitive_poly_no_fill":
        (_pad(_pad_triangle("(width 0.5) (fill no)")), None, 6.540),
    "w0_pad_primitive_poly_no_fill":
        (_pad(_pad_triangle("(width 0) (fill no)")), None, 1.468),
    "w0_pad_primitive_poly_no_fill_turned_footprint":
        (_pad(_pad_triangle("(width 0) (fill no)"), 30), None, 1.468),
    # controls: filled, and no fill node at all (filled, as for a board polygon)
    "w0_pad_primitive_poly_filled":
        (_pad(_pad_triangle("(width 0) (fill yes)")), None, 8.0),
    "w0_pad_primitive_poly_without_fill_node":
        (_pad(_pad_triangle("(width 0)")), None, 8.0),
    "pad_primitive_poly_without_fill_node":
        (_pad(_pad_triangle("(width 0.5)")), None, 11.438),
    # --- #124: a pad-primitive arc whose mid point is one of its ends (measured) -------
    "pad_arc_mid_is_start_side":
        (_pad(_pad_arc("0 0", "0 0", "3 0")) + _COVER_SMALL, None, 20.700),
    "pad_arc_mid_is_end_side":
        (_pad(_pad_arc("0 0", "3 0", "3 0")) + _COVER_SMALL, None, 20.700),
    "pad_arc_reversed_side":
        (_pad(_pad_arc("3 0", "3 0", "0 0")) + _COVER_SMALL, None, 16.780),
    "pad_arc_mid_is_end_diagonal":
        (_pad(_pad_arc("-2 -2", "1 2", "1 2")), None, 6.760),
    "pad_arc_mid_is_end_diagonal_turned_footprint":
        (_pad(_pad_arc("-2 -2", "1 2", "1 2"), 30), None, 6.760),
    # the long way round: 208° of the circle, where a board arc takes the other 152°
    "pad_arc_mid_is_start_long_way":
        (_pad(_pad_arc("0 0", "0 0", "1 4")), None, 8.480),
    # 254° would be past the limit: the straight run, as every KiCad plots it
    "pad_arc_mid_is_start_past_240_deg":
        (_pad(_pad_arc("-2 -2", "-2 -2", "1 2")), None, 5.832),
    # --- #124: a graphic arc whose centre is out of range -----------------------------
    "gr_arc_on_one_line": (_arc("gr", "110 110", "111.5 110", "113 110"), _FAR, 0.0),
    "gr_arc_on_one_line_mid_past_the_end":
        (_arc("gr", "110 110", "115 110", "113 110"), _FAR, 0.0),
    "w0_gr_arc_on_one_line": (_arc("gr", "110 110", "111.5 110", "113 110", 0), _FAR, 0.0),
    "fp_arc_on_one_line_turned_footprint": (_fp_arc_on_one_line(30), _FAR, 0.0),
    # the mid point of a slanted line, rounded to 1 nm: not on the line any more
    "gr_arc_slanted_mid_rounded": (_arc("gr", *_SLANTED), _FAR, 0.0),
    "fp_arc_slanted_mid_rounded_turned_footprint":
        (_fp(_fp_arc("-5 -2", "0.333333 0.285714", "5 2.285715"), 15), _FAR, 0.0),
    "gr_arc_mid_is_end_near_an_axis":
        (_arc("gr", "110 110", "113 110.001", "113 110.001"), _FAR, 0.0),
    # past the end: the long way round, as the three points say
    "gr_arc_1nm_off_horizontal_mid_past_the_end":
        (_arc("gr", "110 110", "115 110.000001", "113 110"), _FAR, 0.0),
    # up is the long way round, down is the straight run
    "gr_arc_on_one_line_up": (_arc("gr", "110 113", "110 111.5", "110 110"), _FAR, 0.0),
    "gr_arc_on_one_line_down": (_arc("gr", "110 105", "110 110", "110 115"), None, _TEN),
    # controls: out of range too, but along an axis the cut-off centre still fits
    "gr_arc_1nm_off_horizontal":
        (_arc("gr", "110 110", "111.5 110.000001", "113 110"), None, 3.0 + math.pi / 4),
    "gr_arc_1nm_off_horizontal_10mm":
        (_arc("gr", "105 110", "110 110.000001", "115 110"), None, _TEN),
    "gr_arc_5um_off_horizontal_10mm":
        (_arc("gr", "115 110", "110 110.005", "105 110"), None, _TEN),
    "gr_arc_1nm_off_vertical_10mm":
        (_arc("gr", "110 105", "110.000001 110", "110 115"), None, _TEN),
    # controls: a slanted arc whose centre is in range (1.25 m), a track, a pad primitive
    "gr_arc_slanted_in_range":
        (_arc("gr", "106 107", "109.994 110.008", "114 113"), None, _TEN),
    "track_arc_slanted_mid_rounded": (_arc("track", *_SLANTED), None, _SLANTED_MM2),
    "track_arc_on_one_line": (_arc("track", "110 110", "111.5 110", "113 110"),
                              None, 3.0 + math.pi / 4),
    "pad_arc_on_one_line": (_pad(_pad_arc("0 0", "1.5 0", "3 0")), None, 3.0 + math.pi / 4),
    "pad_arc_slanted_mid_rounded":
        (_pad(_pad_arc("-5 -2", "0.333333 0.285714", "5 2.285715")), None, _SLANTED_FP_MM2),
}


_SPIKE_PLOTTED = 22.184                 # measured: the square, its pen and the spike's
_STRAIGHT = 200.0 + 1.5 + math.pi / 8   # 1 mm pen along the 3 mm run, half under the cover

#: The rows a later KiCad plots differently (#132), by the first measured KiCad that
#: does: ``case`` → (``not_counted`` kind, area). Each is what KiCad's DRC reads.
_CHANGED_IN: dict[str, dict[str, tuple[str | None, float]]] = {
    "10.0.4": {  # and 10.0.8, measured the same
        "w0_gr_line_zero_length": (None, _PEN_DOT),
        "gr_poly_spike": (None, _SPIKE_PLOTTED),
        "fp_poly_spike_turned_footprint": (None, _SPIKE_PLOTTED),
        "gr_poly_spike_no_fill": (None, _SPIKE_PLOTTED - 3.5 ** 2),
        # a → b → c → b: no fill to speak of, and the pen along the two runs (measured)
        "gr_poly_no_area_off_one_line": (None, 4.184),
    },
    "10.0.9": {
        "track_arc_mid_is_start": (None, 6.0 + math.pi),
        "track_arc_mid_is_end": (None, 6.0 + math.pi),
        "gr_arc_mid_is_start": (None, 6.0 + math.pi),
        **dict.fromkeys(("gr_arc_mid_is_start_side", "gr_arc_mid_is_end_side",
                         "gr_arc_reversed_side", "gr_arc_vertical_side",
                         "track_arc_mid_is_start_side", "track_arc_reversed_side",
                         "track_arc_vertical_side", "fp_arc_mid_is_start_side"),
                        (None, _STRAIGHT)),
        "fp_arc_mid_is_start_turned_footprint": (None, 200.48),     # measured
        **dict.fromkeys(("gr_arc_mid_is_start_diagonal", "gr_arc_mid_is_end_diagonal",
                         "track_arc_mid_is_end_diagonal"), (None, 5.0 + math.pi / 4)),
        # #124: the pad primitives too, and every arc whose centre is out of range
        **dict.fromkeys(("pad_arc_mid_is_start_side", "pad_arc_mid_is_end_side",
                         "pad_arc_reversed_side"), (None, 17.893)),
        **dict.fromkeys(("pad_arc_mid_is_end_diagonal",
                         "pad_arc_mid_is_end_diagonal_turned_footprint"), (None, 5.832)),
        "pad_arc_mid_is_start_long_way": (None, 4.903),
        **dict.fromkeys(("gr_arc_on_one_line", "gr_arc_on_one_line_mid_past_the_end"),
                        (None, 3.0 + math.pi / 4)),
        "w0_gr_arc_on_one_line": (None, 3 * _W + _PEN_DOT),
        "fp_arc_on_one_line_turned_footprint": (None, 3.0 * math.sqrt(2) + math.pi / 4),
        "gr_arc_slanted_mid_rounded": (None, _SLANTED_MM2),
        "fp_arc_slanted_mid_rounded_turned_footprint": (None, _SLANTED_FP_MM2),
        **dict.fromkeys(("gr_arc_mid_is_end_near_an_axis", "gr_arc_on_one_line_up",
                         "gr_arc_1nm_off_horizontal_mid_past_the_end"),
                        (None, 3.0 + math.pi / 4)),
    },
}


def _expected(case: str, rules: PlotRules) -> tuple[str | None, float]:
    _body, kind, want = _TRUTH[case]
    for row in PLOT_RULES[:PLOT_RULES.index(rules) + 1]:
        kind, want = _CHANGED_IN.get(row.kicad, {}).get(case, (kind, want))
    return kind, want


def _installed_rules() -> PlotRules:
    """The rules the report picks on this box (the 10.0.0 row without kicad-cli)."""
    try:
        return plot_rules_for(KiCadCli().version())
    except OSError:
        return PLOT_RULES[0]


def test_every_changed_row_is_a_row_and_changes():
    assert set(_CHANGED_IN) <= {r.kicad for r in PLOT_RULES}
    for rows in _CHANGED_IN.values():
        assert set(rows) <= set(_TRUTH)
    for i, rules in enumerate(PLOT_RULES[1:], 1):
        for case in _CHANGED_IN.get(rules.kicad, {}):
            assert _expected(case, rules) != _expected(case, PLOT_RULES[i - 1]), case


@pytest.mark.parametrize("rules", PLOT_RULES, ids=lambda r: r.kicad)
@pytest.mark.parametrize("case", sorted(_TRUTH))
def test_reader_follows_the_truth_table(tmp_path, case, rules):
    """The geometry route alone, for every KiCad in the table, so each reading is
    pinned whatever kicad-cli is installed (or none)."""
    body = _TRUTH[case][0]
    kind, want = _expected(case, rules)
    r = copper_balance_report(_board(tmp_path, body, case), zone_fill="stored",
                              cross_check=False, resolution_mm=0.01, kicad_version=rules.kicad)
    assert r["ok"], r
    assert r["layers"]["F.Cu"]["copper_mm2"] == pytest.approx(want, rel=6e-3, abs=2e-3)
    assert r["not_counted"] == ({kind: 1} if kind else {})


@needs_cli
@needs_gerbonara
@pytest.mark.filterwarnings("ignore:.*zero-size aperture:SyntaxWarning")
@pytest.mark.parametrize("case", sorted(_TRUTH))
def test_kicad_gerber_plot_agrees_with_the_truth_table(tmp_path, case):
    """Every row against a live kicad-cli plot, rasterised on the report's grid.
    Before the fix the width-0 rows read 0 against a gerber of 0.4-1.8 mm², the
    half circles 9.14 against 12.57, and the spike 22.18 against 20.20. The row is the
    installed KiCad's (#132)."""
    rules = _installed_rules()
    body = _TRUTH[case][0]
    kind, want = _expected(case, rules)
    r = copper_balance_report(_board(tmp_path, body, case), zone_fill="stored",
                              resolution_mm=0.01)
    assert r["method"]["plot_rules"]["rules_measured_on"] == rules.kicad
    g = r["cross_check"]["gerber"]
    assert g["checked"], g
    f_cu = g["layers"]["F.Cu"]
    gerber_mm2 = f_cu["gerber_copper_pct"] * 400.0 / 100.0
    if kind == _FAR:     # not the arc in the file: what it reads as is nobody's copper
        straight = _expected(case, PLOT_RULES[-1])[1]
        assert r["layers"]["F.Cu"]["copper_mm2"] == 0.0
        assert not 0.9 < gerber_mm2 / straight < 1.1, f_cu
        return
    assert gerber_mm2 == pytest.approx(want, rel=6e-3, abs=4e-3), f_cu
    report_mm2 = r["layers"]["F.Cu"]["copper_mm2"]
    assert report_mm2 == pytest.approx(gerber_mm2, rel=6e-3, abs=5e-3), f_cu
    assert g["agrees"], g


# --- the rules themselves ------------------------------------------------------------

def test_half_circle_tie_breaks_apart_for_track_and_graphic():
    a, e = (110.0, 110.0), (113.0, 110.0)
    for mid in (a, e):
        trk = plotted_arc_circle(a, mid, e, track=True)
        gr = plotted_arc_circle(a, mid, e)
        assert (trk.cx, trk.cy, trk.r) == pytest.approx((111.5, 110.0, 1.5))
        assert (gr.cx, gr.cy, gr.r) == pytest.approx((111.5, 110.0, 1.5))
        assert trk.sweep == pytest.approx(math.pi)      # through y = 108.5
        assert gr.sweep == pytest.approx(-math.pi)      # through y = 111.5
    # the shared rule is untouched: no circle through two points
    assert arc_circle(a, a, e) is None


@pytest.mark.parametrize(("s", "m", "e", "centre", "sweep"), [
    ((0, 0), (0, 0), (3, 0), (1.5, 0.0), -180.0),
    ((3, 0), (3, 0), (0, 0), (1.5, 0.0), -180.0),
    ((-2, -2), (1, 2), (1, 2), (1.0, -1.125), -106.260),
    ((0, 0), (0, 0), (1, 4), (0.0, 2.125), -208.072),       # a board arc: +151.928
    ((-2, -2), (-2, -2), (1, 2), None, None),               # 253.740: the straight run
])
def test_a_pad_primitive_arc_always_sweeps_the_negative_way(s, m, e, centre, sweep):
    """#124, from the outlines KiCad 10.0.0 and 10.0.4 plot: the centre is a board arc's,
    the direction is not its shorter way."""
    arc = plotted_arc_circle(s, m, e, pad=True)
    if centre is None:
        assert arc is None
        return
    assert (arc.cx, arc.cy) == pytest.approx(centre)
    assert math.degrees(arc.sweep) == pytest.approx(sweep, abs=1e-3)


def test_a_pad_primitive_arc_turns_straight_at_240_degrees():
    """Measured on 10.0.0 in 0.01 deg steps: 239.99 is an arc, 240.01 is the straight run."""
    def end(deg):                      # start (0, 0), centre (0, 3), ``deg`` of sweep
        q = math.radians(-90.0 - deg)
        return 3.0 * math.cos(q), 3.0 + 3.0 * math.sin(q)
    assert plotted_arc_circle((0, 0), (0, 0), end(239.99), pad=True) is not None
    assert plotted_arc_circle((0, 0), (0, 0), end(240.01), pad=True) is None


_GR = (0.0, 0.0, 0.0)
#: ``(start, mid, end)`` in nm, the footprint's ``(x, y, angle)``, and what the older and
#: the newer KiCad plot.
_MEASURED_FLAT_ARCS = [
    # a slanted line, its mid point rounded to 1 nm or exactly on it
    (((114755627, 115755109), (110660924, 116218664), (102586105, 117132803)), _GR,
     UNDEFINED, STRAIGHT),
    (((117466517, 114875781), (117696422, 114926871), (117902342, 114972631)), _GR,
     UNDEFINED, STRAIGHT),
    (((0, 0), (15000001, -15000000), (30000000, -30000000)), (-50, -70, 90),
     UNDEFINED, STRAIGHT),
    (((0, 0), (-100000, -100000), (-400000, -400000)), (110, 70, -37.5),
     UNDEFINED, STRAIGHT),
    # 1 nm off a horizontal line; down a vertical one; up it
    (((100000000, 70000000), (85000000, 69999999), (70000000, 70000000)), _GR,
     STRAIGHT, STRAIGHT),
    (((60000000, 60000000), (60000000, 65000000), (60000000, 70000000)), _GR,
     STRAIGHT, STRAIGHT),
    (((60000000, 70000000), (60000000, 65000000), (60000000, 60000000)), _GR,
     UNDEFINED, STRAIGHT),
    # the mid point is an end, and the two ends are almost level
    (((121932479, 86902150), (124825525, 86904599), (124825525, 86904599)), _GR,
     UNDEFINED, STRAIGHT),
    (((99246869, 165038154), (99246869, 165038154), (106878488, 165050409)), _GR,
     STRAIGHT, STRAIGHT),
    # the centre is in range but its offset from the start is not: 10.0.9 cuts it off too
    (((234091073, 44611905), (234539291, 39128313), (234973761, 33643616)), _GR,
     UNDEFINED, UNDEFINED),
    (((-7405033, 1198036), (-9893528, 159999), (-12380766, -881043)), (-50, -70, 30),
     UNDEFINED, UNDEFINED),
    # all in range: the arc in the file
    (((166857335, 79157768), (165992828, 79866765), (165129070, 80576674)), _GR, None, None),
    (((7167776, 5544855), (1787350, 11720695), (-3621170, 17871946)),
     (53.594, 114.327, 90), None, None),
]


def test_an_arc_the_plot_misdraws_is_named_with_its_place(tmp_path):
    """#124: no area is guessed for it, and the warning says which arc it is. KiCad 10.0.9
    plots it straight, so there it is copper; a reader that mirrors the DRC and the
    board outline keep the straight run on every KiCad."""
    edge = ('(gr_arc (start 102 102) (mid 103 102) (end 104 102) '
            '(stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))')
    fine = _arc("gr", "105 105", "110 105.000001", "115 105")
    pcb = _board(tmp_path, _arc("gr", *_SLANTED) + _fp_arc_on_one_line(30) + fine + edge)
    old = copper_balance_report(pcb, zone_fill="stored", cross_check=False,
                                kicad_version="10.0.4")
    assert old["not_counted"] == {_FAR: 2} and old["not_plotted"] == []
    (warning,) = [w for w in old["warnings"] if "copper arc(s)" in w]
    assert warning.startswith("2 copper arc(s)")
    assert "gr_arc at (114.755627, 115.755109) on F.Cu" in warning
    assert "fp_arc of U1 at (" in warning and "(105" not in warning
    assert not any("drawn exactly" in w for w in old["warnings"])
    new = copper_balance_report(pcb, zone_fill="stored", cross_check=False,
                                kicad_version="10.0.9")
    assert new["not_counted"] == {} and not any("copper arc(s)" in w for w in new["warnings"])
    drc = read_board_copper(pcb, as_plotted=False)
    assert drc.plot_undefined == [] and drc.not_counted == {}
    assert read_board_copper(pcb).outline_bbox == drc.outline_bbox


@pytest.mark.parametrize(("points", "at", "old", "new"), _MEASURED_FLAT_ARCS)
def test_flat_arc_plot_as_measured(points, at, old, new):
    """Each row is one arc of a gerber plot: ``old`` from KiCad 10.0.0 and 10.0.4, ``new``
    from 10.0.9."""
    s, m, e = ((x / 1e6, y / 1e6) for x, y in points)
    assert flat_arc_plot(s, m, e, at, straightens=False) == old
    assert flat_arc_plot(s, m, e, at, straightens=True) == new


def test_off_axis_centre_is_on_the_repeated_points_vertical():
    """The centres KiCad's gerber gave (I/J of the G02): (108, 111.125) for mid =
    start, (111, 108.875) for mid = end; the sweep is the shorter way."""
    s, e = (108.0, 108.0), (111.0, 112.0)
    ms = plotted_arc_circle(s, s, e)
    me = plotted_arc_circle(s, e, e, track=True)
    assert (ms.cx, ms.cy, ms.r) == pytest.approx((108.0, 111.125, 3.125))
    assert (me.cx, me.cy, me.r) == pytest.approx((111.0, 108.875, 3.125))
    assert 0 < ms.sweep < math.pi and -math.pi < me.sweep < 0
    # an ordinary arc and a whole turn read as arc_circle does
    assert plotted_arc_circle((0, 0), (1, 1), (2, 0)) == arc_circle((0, 0), (1, 1), (2, 0))
    assert plotted_arc_circle((2, 0), (0, 0), (2, 0)) == arc_circle((2, 0), (0, 0), (2, 0))


def test_simplified_outline():
    sq = [(108, 108), (112, 108), (112, 112), (108, 112)]
    assert simplified_outline([(108, 108), (112, 108), (112, 112), (116, 112), (112, 112),
                               (108, 112)]) == sq
    assert simplified_outline([(110, 108), (112, 108), (112, 112), (108, 112), (108, 108)]) \
        == [(112, 108), (112, 112), (108, 112), (108, 108)]
    assert simplified_outline([(108, 108), (112, 108), (112, 112), (112, 108)]) == \
        [(108, 108), (112, 108)]
    assert len(simplified_outline([(108, 110), (112, 110), (110, 110)])) < 3
    # 1 nm off the line is not on it (SR-3326: that polygon IS plotted)
    assert len(simplified_outline([(108, 110), (112, 110), (110, 110.000001)])) == 3


def test_as_drc_sees_it(tmp_path):
    """``as_plotted=False`` mirrors KiCad's DRC: it sees the 0.1 mm pen too, and it
    sees the spike; the degenerate arc keeps the straight reading there."""
    body = "\n".join([
        f'(gr_line (start 102 102) (end 106 102) {_Z} (layer "F.Cu"))',
        _poly("gr_poly", _SPIKE),
        _arc("track", "102 116", "102 116", "105 116", 2),
        _pad(_pad_arc("0 0", "0 0", "3 0")),
    ])
    bc = read_board_copper(_board(tmp_path, body), as_plotted=False)
    shapes = bc.shapes["F.Cu"]
    assert next(s.args[2] for s in shapes["graphics"] if s.op == "capsule") == _W
    assert any(s.op == "capsule" and (116.0, 112.0) in s.args[:2]
               for s in shapes["graphics"])
    assert [s.args[:2] for s in shapes["tracks"]] == [((102.0, 116.0), (105.0, 116.0))]
    assert [s.args[:2] for s in shapes["pads"] if s.op == "capsule"] == \
        [((110.0, 110.0), (113.0, 110.0))]


@pytest.mark.parametrize(("style", "gap"), [
    ("(width 0.5) (fill no)", 0.65), ("(width 0) (fill no)", 0.85),
    ("(width 0.5) (fill yes)", 0.0), ("(width 0.5)", 0.0)])
def test_the_inside_of_an_unfilled_pad_polygon_is_not_copper(style, gap):
    """#124: the single-pad reading the via guards use follows the same rule. (0, -1.1)
    is 0.9 mm from the triangle's base and 0.85 mm from the anchor's edge; KiCad 10.0.9's
    DRC reads a track there as dangling for (fill no), as on the pad for the others."""
    pad = sexpr.loads(
        '(pad "1" smd custom (at 0 0) (size 0.5 0.5) (layers "F.Cu") '
        "(options (clearance outline) (anchor circle)) "
        f"(primitives {_pad_triangle(style)}))")
    assert pad_node_copper((0.0, 0.0, 0.0), pad).distance(0.0, -1.1) == pytest.approx(gap)
