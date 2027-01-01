"""#383: the last three readers of a custom pad's box read its copper.

* the thermal envelope of a footprint and of a part on a board: the box was drawn without the
  pad's angle, and a board part turned by 90 degrees read another area than the same part at 0;
* a hot-loop pin stub: laid from the box's centre it left a comb pad through a notch;
* the ground-truth runner's courtyard: the box of a turned comb reaches past its copper.

#183's comb and the bundled VQFN-HR-10 (pad 8 is a comb), at 0, 90 and 33 degrees (#310's
boards). Front and back where the reader takes both: pin stubs are laid on F.Cu only.
"""
from __future__ import annotations

import math
from types import SimpleNamespace

import pytest
from silkrein.analysis.analysis import thermal, thermal_geometry
from silkrein.core.analysis.pdn_parse import _iter_pads
from silkrein.core.pad_copper import copper_box, file_pad_box, iter_file_pad_copper, pad_node_copper
from silkrein.core.pad_outline import copper_polygons, inside
from silkrein.core.pad_rect import PadRect
from silkrein.layout.authoring.recipes import comb_escape, hot_loop_stubs
from silkrein.layout.authoring.recipes import ground_truth_runner as gtr

from kicad_mcp import sexpr
from tests import test_board_pad_readers_custom_310 as _t310
from tests.test_board_pad_readers_custom_310 import CASES, ROTS, _build

footprints = _t310.footprints
_restore_catalog = _t310._restore_catalog


def _area(points) -> float:
    xs, ys = zip(*points, strict=True)
    return (max(xs) - min(xs)) * (max(ys) - min(ys))


def _points(cu) -> list[tuple[float, float]]:
    return [pt for poly in copper_polygons(cu) for pt in poly]


# --- the thermal envelope ------------------------------------------------------------

def test_the_envelope_of_turned_pads_is_round_their_copper(footprints, tmp_path):
    """#183's comb has pads at 90 and 30 degrees: 8.73 mm² from the boxes, 9.70 of copper."""
    doc = sexpr.load(tmp_path / "libs/T310.pretty/Comb183.kicad_mod")
    want = _area([pt for pad in sexpr.find_all(doc, "pad")
                  for pt in _points(pad_node_copper((0.0, 0.0, 0.0), pad))])
    got = thermal_geometry.pad_bbox_area_mm2(thermal_geometry._iter_pads(doc))
    assert got == pytest.approx(want, abs=1e-6)
    assert round(got, 2) == 9.70


@pytest.mark.parametrize(("path", "rot", "side"), CASES)
def test_a_part_has_one_envelope_however_it_is_turned(footprints, tmp_path, path, rot, side):
    """The board's reading, and the footprint file's, are one number (SR-669): the envelope of
    the comb footprint, the copper of the exposed pad 8 of the VQFN."""
    mod = {"vqfn": "VQFN-HR-10_RPA.kicad_mod"}.get(path, "libs/T310.pretty/Comb183.kicad_mod")
    want = thermal_geometry.thermal_geometry_from_footprint(tmp_path / mod)
    assert want.source == ("exposed_pad" if path == "vqfn" else "lead_frame")
    board = _build(tmp_path, footprints[path], rot, side)
    pads = [p for p in _iter_pads(sexpr.load(board), None) if p.ref == "U1"]
    source = thermal._heat_source("U1", pads, [])
    assert source["verdict"]["source"] == want.source
    assert source["area_mm2"] == pytest.approx(want.source_area_mm2, abs=1e-3)


def test_a_round_pad_reaches_as_far_at_any_angle():
    """A circle has no corners to turn; a rectangle has."""
    rect = PadRect(3.0, 0.0, 1.0, 1.0, 45.0)
    circle = thermal_geometry.pad_outline_points(rect, shape="circle")
    assert max(x for x, _y in circle) == pytest.approx(3.5)
    square = thermal_geometry.pad_outline_points(rect, shape="rect")
    assert max(x for x, _y in square) == pytest.approx(3.0 + math.sqrt(0.5))


# --- pin escape stubs ----------------------------------------------------------------

def _clean_cli():
    report = SimpleNamespace(report={"violations": [], "unconnected_items": []}, stderr="",
                             stdout="", returncode=0, parity_skipped=None)
    return SimpleNamespace(refill_zones=lambda *_a, **_k: report)


def _stubs(board) -> dict:
    """``{pad number: (stub, its copper, its box)}`` of U1's custom pads."""
    wires = {w.net: w for w in hot_loop_stubs.generate_pin_escape_stubs(
        SimpleNamespace(ic_ref="U1"), None, board, cli=_clean_cli())}
    return {str(pad[1]): (wires[f"N{pad[1]}"], cu, copper_box(cu).aabb())
            for _fp, pad, cu in iter_file_pad_copper(sexpr.load(board)) if cu.is_custom}


def _bare(wire, cu, box, half: float, n: int = 200) -> float:
    """Share of the stub (its middle and its two edges, at ``half``) that is off the copper from
    its start to the end of the pad's box: points, and no reading of ``comb_escape``."""
    (x0, y0), (x1, y1) = wire.points
    along = math.dist((x0, y0), (x1, y1))
    ux, uy = (x1 - x0) / along, (y1 - y0) / along
    reach = max((c[0] - x0) * ux + (c[1] - y0) * uy
                for c in ((box[0], box[1]), (box[2], box[3])))
    polys = copper_polygons(cu)
    off = [not inside(polys, x0 + ux * t - uy * s, y0 + uy * t + ux * s)
           for t in (reach * (k + 0.5) / n for k in range(n))
           for s in (half - 1e-3, 0.0, 1e-3 - half)]
    return sum(off) / len(off)


@pytest.mark.parametrize("rot", [0.0, 90.0])
def test_a_stub_leaves_a_comb_along_its_spine(footprints, tmp_path, rot):
    """From the box's centre it ran 0.2 mm beside pad 8's spine, past a tooth and through a
    notch: half of it on bare board inside the pad's box."""
    wire, cu, box = _stubs(_build(tmp_path, footprints["vqfn"], rot, "F"))["8"]
    assert wire.width_mm == 0.25
    assert _bare(wire, cu, box, 0.125) == 0.0


@pytest.mark.parametrize("path", ["library", "catalog"])
@pytest.mark.parametrize("rot", ROTS)
def test_a_stub_is_never_further_off_the_copper_than_from_the_box(footprints, tmp_path, path, rot):
    for num, (wire, cu, box) in _stubs(_build(tmp_path, footprints[path], rot, "F")).items():
        assert cu.distance(*wire.points[0]) == 0.0, num
        middle = copper_box(cu)
        (x0, y0), (x1, y1) = wire.points
        centred = ([(x0, middle.cy), (x1, middle.cy)] if abs(x1 - x0) > abs(y1 - y0)
                   else [(middle.cx, y0), (middle.cx, y1)])
        before = _bare(SimpleNamespace(points=centred), cu, box, 0.125)
        assert _bare(wire, cu, box, wire.width_mm / 2) <= before + 1e-9, num


def test_an_ordinary_pad_keeps_its_centre(footprints, tmp_path):
    board = _build(tmp_path, footprints["vqfn"], 0.0, "F")
    wires = {w.net: w for w in hot_loop_stubs.generate_pin_escape_stubs(
        SimpleNamespace(ic_ref="U1"), None, board, cli=_clean_cli())}
    for _fp, pad, cu in iter_file_pad_copper(sexpr.load(board)):
        if not cu.is_custom:
            box = file_pad_box((100.0, 80.0, 0.0), pad)
            assert wires[f"N{pad[1]}"].points[0] == (box.cx, box.cy)


def _pad(*polys) -> SimpleNamespace:
    """A custom pad of polygons round a 0.1 mm anchor inside the first."""
    def rect(x0, y0, x1, y1):
        return SimpleNamespace(op="poly", args=([(x0, y0), (x1, y0), (x1, y1), (x0, y1)],))
    return SimpleNamespace(outline=None, is_custom=True, anchor_circle=False,
                           rect=PadRect(0.05, 0.05, 0.1, 0.1, 0.0),
                           primitives=[rect(*p) for p in polys])


def test_a_stub_is_no_wider_than_the_tooth_and_not_in_the_notch():
    """Spine on the left, two teeth 0.15 wide out to the right, the box's centre between them."""
    comb = _pad((0.0, 0.0, 0.2, 0.55), (0.2, 0.0, 1.0, 0.15), (0.2, 0.4, 1.0, 0.55))
    (x, y), width = comb_escape.escape_root(comb, (0.5, 0.275), 0, 1.0, 0.25)
    assert (x, width) == (0.5, 0.15)
    assert y == pytest.approx(0.075)


def test_a_centre_past_the_teeth_looks_for_copper_outward():
    """Nothing at the centre's depth: the start moves toward the end that has copper."""
    gap = _pad((0.0, 0.0, 0.2, 0.3), (0.8, 0.0, 1.0, 0.3))
    (x, y), width = comb_escape.escape_root(gap, (0.5, 0.15), 0, 1.0, 0.25)
    assert 0.8 <= x < 1.0
    assert (y, width) == (0.15, 0.25)


# --- the ground-truth courtyard --------------------------------------------------------

@pytest.mark.parametrize(("path", "rot", "side"), CASES)
def test_the_runner_s_courtyard_is_round_the_copper(footprints, tmp_path, path, rot, side):
    """The VQFN at 33 degrees read 20.20 mm², and its copper with the clearance is 18.94."""
    board = _build(tmp_path, footprints[path], rot, side)
    xs, ys = zip(*(pt for _fp, _pad, cu in iter_file_pad_copper(sexpr.load(board))
                   for pt in _points(cu)), strict=True)
    got = gtr.courtyard_bbox(gtr.parse_pcb(board.read_text())["footprints"]["U1"])
    assert got == pytest.approx((min(xs) - 0.25, min(ys) - 0.25, max(xs) + 0.25, max(ys) + 0.25),
                                abs=1e-6)
