"""The copper reader draws a ``gr_curve`` / ``fp_curve`` on a copper layer (SR-3426).

A cubic bezier with a pen width is copper KiCad plots. Before SR-3426 the shared
reader (:mod:`silkroute.core.copper_geometry`) counted it in ``not_counted`` and
drew nothing, so the copper-balance report and every other consumer of
``read_board_copper`` left it out. It is now the pen along the flattened cubic,
never a fill.

The expected area is derived here, not read back: a pen of width ``w`` swept along
a curve of length ``L`` whose radius of curvature never falls below ``w / 2`` covers
``L·w + π·w²/4`` (the strip plus its two round ends). ``L`` is integrated from the
cubic's own derivative, independently of the reader's flattening.
"""
from __future__ import annotations

import importlib.util
import math
import shutil

import pytest

from kicad_mcp.copper_balance import copper_balance_report
from kicad_mcp.copper_geometry import read_board_copper
from kicad_mcp.copper_raster import shoelace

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
  (gr_rect (start 100 100) (end 120 120) (stroke (width 0.1) (type default))
    (fill no) (layer "Edge.Cuts"))
"""

#: Footprint-local control points; the board-level curve is these shifted to (110, 110).
_LOCAL = [(-6.0, 0.0), (-4.0, -6.0), (4.0, -6.0), (6.0, 0.0)]
_PEN = 0.5


def _arc_length(pts, n=20000) -> float:
    p0, c1, c2, p3 = pts

    def speed(t: float) -> float:
        u = 1.0 - t
        dx = 3 * u * u * (c1[0] - p0[0]) + 6 * u * t * (c2[0] - c1[0]) + 3 * t * t * (p3[0] - c2[0])
        dy = 3 * u * u * (c1[1] - p0[1]) + 6 * u * t * (c2[1] - c1[1]) + 3 * t * t * (p3[1] - c2[1])
        return math.hypot(dx, dy)

    h = 1.0 / n                                   # Simpson's rule
    s = speed(0.0) + speed(1.0)
    s += sum((4 if k % 2 else 2) * speed(k * h) for k in range(1, n))
    return s * h / 3.0


_LENGTH = _arc_length(_LOCAL)
_AREA = _LENGTH * _PEN + math.pi * _PEN ** 2 / 4.0


def _xy(pts) -> str:
    return " ".join(f"(xy {x} {y})" for x, y in pts)


def _gr_curve(pts=None, layer="F.Cu", w=_PEN) -> str:
    pts = pts or [(110 + x, 110 + y) for x, y in _LOCAL]
    return (f'(gr_curve (pts {_xy(pts)}) (stroke (width {w}) (type solid)) '
            f'(layer "{layer}"))')


def _fp_curve(layer="B.Cu", angle=30) -> str:
    return (f'(footprint "t:t" (layer "{layer}") (at 110 110 {angle})\n'
            f'  (fp_curve (pts {_xy(_LOCAL)}) (stroke (width {_PEN}) (type solid)) '
            f'(layer "{layer}"))\n)')


def _board(tmp_path, body: str, name: str = "curve"):
    p = tmp_path / f"{name}.kicad_pcb"
    p.write_text(_HEAD + body + "\n)\n")
    return p


def test_the_expected_area_is_a_sweep_without_self_overlap():
    """The closed form holds only while the pen's half width is under the curve's
    smallest radius of curvature; check that for the probe curve."""
    p0, c1, c2, p3 = _LOCAL

    def radius(t: float) -> float:
        u = 1.0 - t
        d1 = [3 * u * u * (c1[i] - p0[i]) + 6 * u * t * (c2[i] - c1[i])
              + 3 * t * t * (p3[i] - c2[i]) for i in (0, 1)]
        d2 = [6 * u * (c2[i] - 2 * c1[i] + p0[i]) + 6 * t * (p3[i] - 2 * c2[i] + c1[i])
              for i in (0, 1)]
        cross = abs(d1[0] * d2[1] - d1[1] * d2[0])
        return math.inf if cross == 0 else math.hypot(*d1) ** 3 / cross

    assert min(radius(k / 1000) for k in range(1001)) > 10 * _PEN / 2


def test_a_board_gr_curve_and_a_footprint_fp_curve_are_counted(tmp_path):
    pcb = _board(tmp_path, _gr_curve() + "\n" + _fp_curve())
    bc = read_board_copper(pcb)
    assert bc.not_counted == {}
    for layer in ("F.Cu", "B.Cu"):
        shapes = bc.shapes[layer]["graphics"]
        assert len(shapes) > 10 and {s.op for s in shapes} == {"capsule"}
        # a stroke, not a fill: no polygon is drawn for the curve's hull
        assert all(s.args[2] == _PEN for s in shapes)
        # its curved boundary is its two sides and one pen's ends (a bent stroke),
        # not a pair of round ends per chord; the chords sit inside the curve by
        # at most 0.001 mm, so their sum is a hair short of the true length
        assert bc.curved_edge_mm[layer] == pytest.approx(
            2 * _LENGTH + math.pi * _PEN, rel=1e-4)

    r = copper_balance_report(pcb, zone_fill="stored", cross_check=False,
                              resolution_mm=0.01)
    assert r["not_counted"] == {}
    for layer in ("F.Cu", "B.Cu"):
        lay = r["layers"][layer]
        # 0.01 mm pixels under a 0.5 mm pen: 50 across the stroke
        assert lay["by_kind_mm2"]["graphics"] == pytest.approx(_AREA, rel=5e-3)
        assert lay["copper_mm2"] == pytest.approx(_AREA, rel=5e-3)


def test_a_curve_off_copper_draws_nothing_and_one_without_a_pen_has_kicads(tmp_path):
    bc = read_board_copper(_board(tmp_path, _gr_curve(layer="F.SilkS")))
    assert bc.not_counted == {}                 # not copper: neither drawn nor counted
    assert all(not bc.shapes[c]["graphics"] for c in ("F.Cu", "B.Cu"))
    # stroke width 0 is plotted with a 0.1 mm pen (SR-3479; it was read as nothing)
    bc = read_board_copper(_board(tmp_path, _gr_curve(w=0)))
    assert bc.not_counted == {}
    assert {s.args[2] for s in bc.shapes["F.Cu"]["graphics"]} == {0.1}


def test_a_curve_without_four_points_is_named_not_drawn(tmp_path):
    three = [(104, 110), (106, 104), (114, 104)]
    bc = read_board_copper(_board(tmp_path, _gr_curve(pts=three)))
    assert bc.not_counted == {"copper_curve": 1}
    assert not bc.shapes["F.Cu"]["graphics"]


def test_an_edge_cuts_curve_closes_the_outline(tmp_path):
    """Three straight sides and a bezier top: the bezier is a run of the outline,
    so the loop closes and its area is the rectangle plus the cubic's bulge."""
    edge = "\n".join(
        f'(gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) '
        f'(stroke (width 0.1) (type default)) (layer "Edge.Cuts"))'
        for a, b in (((116, 110), (116, 118)), ((116, 118), (104, 118)),
                     ((104, 118), (104, 110))))
    curve = _gr_curve(layer="Edge.Cuts", w=0.1)
    p = tmp_path / "edge.kicad_pcb"
    p.write_text(_HEAD.split("  (gr_rect")[0] + edge + "\n" + curve + "\n)\n")
    bc = read_board_copper(p)
    assert bc.outline_closed and len(bc.outline_loops) == 1
    # the bulge over the chord is the integral of |y| dx along the cubic: with
    # y = -18·u·t and dx/dt = 6u² + 48ut + 6t² (u = 1 - t) it is
    # 108/20 + 864/30 + 108/20 = 39.6 mm²
    assert abs(shoelace(bc.outline_loops[0])) == pytest.approx(12 * 8 + 39.6, rel=1e-4)


@needs_cli
@needs_gerbonara
def test_the_gerber_route_agrees_with_the_drawn_curve(tmp_path):
    """kicad-cli's plot of the same board: the cross-check compares the gerber's
    copper with the reader's, so a curve the reader skipped would disagree by the
    whole curve (~6.5 mm², 1.6 % of the 400 mm² board)."""
    pcb = _board(tmp_path, _gr_curve() + "\n" + _fp_curve(), name="gerber")
    r = copper_balance_report(pcb, zone_fill="stored", resolution_mm=0.02)
    g = r["cross_check"]["gerber"]
    assert g["checked"], g
    for layer in ("F.Cu", "B.Cu"):
        gerber_mm2 = g["layers"][layer]["gerber_copper_pct"] * 400.0 / 100.0
        assert gerber_mm2 == pytest.approx(_AREA, rel=1e-2, abs=0.01), g["layers"][layer]
        assert r["layers"][layer]["copper_mm2"] == pytest.approx(gerber_mm2, rel=1e-2)
    assert g["agrees"], g
