"""#311 — the board readers #310 left on a ``custom`` pad's anchor read its copper.

A custom pad's ``(size …)`` is only its ANCHOR (0.4 mm on the VQFN-HR-10 comb
pad 8). These readers took it, or could not take the shape at all: the stencil
area ratio, the DFT probe disc, the openEMS pad drawing, the mask openings, the
anchor canon's connectivity, the regex readers (hot-loop stubs, ground-truth
runner) and the footprint-file thermal reader. Plus a non-custom one: the
thermal via-under-pad test built a trapezoid's box from the file's size.

The oracle is :mod:`silkrein.core.pad_copper` (SR-3462, DRC-measured) reading
the same emitted board, and where a number is asked for, a value worked out by
hand (#183's comb footprint) or an independent raster of the oracle's shapes
(VQFN-HR-10). #183's comb and the bundled VQFN-HR-10, library and catalog
paths, front and back, at 0°, 90° and 33° (#310's boards).
"""
from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
from silkrein.analysis.analysis import stencil, thermal_geometry
from silkrein.analysis.analysis.thermal import vias_under_pad
from silkrein.core import drc_anchor_canon as canon
from silkrein.core.analysis.mask_openings import read_mask_openings
from silkrein.core.analysis.pdn_parse import _Pad, _Via, pad_rect_of
from silkrein.core.authoring.board_spec import get_fab_profile
from silkrein.core.copper_geometry import trapezoid_corners
from silkrein.core.copper_raster import Raster
from silkrein.core.pad_copper import (
    PadCopper,
    copper_box,
    iter_file_pad_copper,
    pad_node_copper,
)
from silkrein.core.pad_outline import copper_polygons
from silkrein.core.pad_rect import PadRect, parse_at
from silkrein.layout.authoring.pcb.dft import read_probe_geometry
from silkrein.layout.authoring.recipes import ground_truth_runner as gtr
from silkrein.layout.authoring.recipes import hot_loop_stubs

from kicad_mcp import sexpr
from tests import test_board_pad_readers_custom_310 as _t310
from tests.conftest import requires_openems_bindings
from tests.test_board_pad_readers_custom_310 import CASES, _build

# #310's fixtures: the comb and VQFN-HR-10 footprints, and the catalog restore
footprints = _t310.footprints
_restore_catalog = _t310._restore_catalog

requires_openems = requires_openems_bindings

# --- the oracle ---------------------------------------------------------------

#: #183's comb, worked out by hand in the pad's own frame (a rigid motion or a
#: mirror keeps both): ``{pad: (area mm², perimeter mm)}``.
#:  2 — L-shaped poly (0.6) + tab (0.12) + the anchor's half below the bar
#:      (0.02) + the circle outside the poly (π·0.01 less a 0.05-high cap);
#:      perimeter edge by edge, the circle's 240° arc included.
#:  3 — the triangle (-0.5,0) (0,0.4) (0.5,0) stroked 0.05 wide: grown by
#:      0.025, A + P·r + π·r², P + 2π·r.
#:  4 — a 0.6 x 0.2 rectangle round a 0.1 anchor.
_CAP = 0.01 * math.acos(0.5) - 0.05 * math.sqrt(0.0075)
_TRI_P = 2.0 * math.hypot(0.5, 0.4) + 1.0
COMB = {
    "2": (0.6 + 0.12 + 0.02 + (math.pi * 0.01 - _CAP),
          1.2 + 1.0 + 0.3 + 0.6 + (0.4 - 2.0 * math.sqrt(0.0075))
          + 0.1 * (2.0 * math.pi - 2.0 * math.acos(0.5)) + 0.3 + 1.0 + 0.4),
    "3": (0.2 + _TRI_P * 0.025 + math.pi * 0.025 ** 2, _TRI_P + 2.0 * math.pi * 0.025),
    "4": (0.12, 1.6),
}
#: the polygonised curves sit inside them, within 0.5 µm
AREA_TOL, PERIM_TOL = 5e-4, 2e-3


def _custom(board) -> dict[str, tuple[list, PadCopper]]:
    """``{number: (pad node, copper)}`` for every custom pad on the board."""
    return {str(pad[1]): (pad, cu) for _fp, pad, cu in iter_file_pad_copper(sexpr.load(board))
            if cu.is_custom}


def _raster(cu: PadCopper, grow: float = 0.0, px: float = 0.001) -> float:
    """The oracle's copper (anchor ∪ primitives) grown by ``grow``, rasterised
    — an area that does not go through :mod:`silkrein.core.pad_outline`."""
    x0, y0, x1, y1 = copper_box(cu).aabb()
    pad = grow + 0.01
    r = Raster(x0 - pad, y0 - pad, x1 - x0 + 2 * pad, y1 - y0 + 2 * pad, px)
    m = r.new()
    anchor = cu.rect.corners()
    if cu.anchor_circle:
        r.circle(m, cu.rect.cx, cu.rect.cy, cu.rect.w / 2.0 + grow)
    else:
        r.polygon(m, anchor)
        for a, b in zip(anchor, anchor[1:] + anchor[:1], strict=True):
            r.capsule(m, a, b, 2 * grow)
    for s in cu.primitives:
        if s.op == "circle":
            r.circle(m, s.args[0], s.args[1], s.args[2] + grow)
        elif s.op == "capsule":
            r.capsule(m, s.args[0], s.args[1], s.args[2] + 2 * grow)
        else:
            pts = list(s.args[0])
            r.polygon(m, pts)
            for a, b in zip(pts, pts[1:] + pts[:1], strict=True):
                r.capsule(m, a, b, 2 * grow)
    return float(m.sum()) * r.pixel_area


def _expected(path: str, num: str, cu: PadCopper) -> tuple[float, float, float]:
    """``(area, perimeter, tolerance on the perimeter)``: by hand on the comb;
    for the VQFN, the raster's area and the Steiner slope of its area under a
    small growth (``dA/dm`` at 0 is the perimeter, ``π·m`` the corner term)."""
    if path != "vqfn":
        a, p = COMB[num]
        return a, p, PERIM_TOL
    m = 0.004
    a0 = _raster(cu)
    return a0, (_raster(cu, m) - a0) / m - math.pi * m, 0.01 * 8.4


def _far_tooth(cu: PadCopper) -> tuple[float, float]:
    """A point on the copper as far from the anchor as the copper goes."""
    pts = [p for s in cu.primitives if s.op == "poly" for p in s.args[0]]
    pts += [(s.args[0], s.args[1]) for s in cu.primitives if s.op == "circle"]
    return max(pts, key=lambda q: math.dist(q, (cu.rect.cx, cu.rect.cy)))


def _in_tooth(cu: PadCopper) -> tuple[float, float]:
    """A point 0.02 mm in from the far tooth's corner, with copper all round
    it (a vertex itself is on the edge)."""
    x, y = _far_tooth(cu)
    for k in range(32):
        a = 2 * math.pi * k / 32
        px, py = x + 0.02 * math.cos(a), y + 0.02 * math.sin(a)
        if all(cu.distance(px + 0.005 * math.cos(2 * math.pi * j / 8),
                           py + 0.005 * math.sin(2 * math.pi * j / 8)) == 0.0
               for j in range(8)):
            return px, py
    pytest.fail("no copper next to the far tooth")


def _flat(pts) -> list[float]:
    return [v for p in pts for v in p]


def _off_copper(cu: PadCopper, gap: float) -> tuple[float, float]:
    """A point inside the copper's box at least ``gap`` from the copper."""
    box = copper_box(cu)
    for fu in np.linspace(-0.5, 0.5, 21):
        for fv in np.linspace(-0.5, 0.5, 21):
            c = math.cos(math.radians(box.angle_deg))
            s = math.sin(math.radians(box.angle_deg))
            u, v = fu * box.w, fv * box.h
            x, y = box.cx + u * c + v * s, box.cy - u * s + v * c
            if cu.distance(x, y) > gap:
                return x, y
    pytest.skip("no notch in this pad's box")


# --- stencil -------------------------------------------------------------------


@pytest.mark.parametrize(("path", "rot", "side"), CASES)
def test_stencil_grades_the_real_aperture(footprints, tmp_path, path, rot, side):
    """Every custom pad's area ratio is its copper's area over its perimeter
    times the foil, and its aspect ratio the largest inscribed disc over the
    foil — not the anchor's (0.4 mm on the VQFN) nor the box's."""
    board = _build(tmp_path, footprints[path], rot, side)
    pads = _custom(board)
    assert pads
    prof = dataclasses.replace(get_fab_profile(None), min_stencil_area_ratio=100.0,
                               min_stencil_aspect_ratio=100.0)
    rep = stencil.review_stencil_paste(board, profile=prof)
    by = {(f["kind"], f["pads"][0]): f["detail"] for f in rep["findings"] if f["pads"]}
    t = prof.stencil_thickness_mm
    for num, (_pad, cu) in pads.items():
        area, perim, ptol = _expected(path, num, cu)
        d = by[("stencil_area_ratio_low", num)]
        assert d["aperture_area_mm2"] == pytest.approx(area, abs=AREA_TOL), num
        assert d["aperture_perimeter_mm"] == pytest.approx(perim, abs=ptol), num
        assert d["area_ratio"] == pytest.approx(area / (perim * t), rel=5e-3), num
        narrow = by[("stencil_aspect_ratio_low", num)]["narrow_mm"]
        assert narrow > 4 * cu.rect.w or narrow > 0.15, num


def test_a_paste_margin_grows_the_custom_aperture(footprints, tmp_path):
    """A positive pad paste margin opens the aperture past the copper: the
    area is the copper grown by it (rasterised independently)."""
    board = _build(tmp_path, footprints["vqfn"], 33.0, "F")
    text = board.read_text().replace(
        '(pad "8" smd custom', '(pad "8" smd custom (solder_paste_margin 0.03)', 1)
    board.write_text(text)
    pad = next(p for fp in stencil._parse_board(board).footprints for p in fp.pads
               if p.number == "8")
    assert pad.copper is not None and pad.paste_margin_mm == pytest.approx(0.03)
    ap = stencil.stencil_custom.custom_aperture(pad.copper, 0.03, None)
    assert ap.area_mm2 == pytest.approx(_raster(pad.copper, 0.03), abs=2e-3)


def test_window_pane_segments_sit_on_the_copper(footprints, tmp_path):
    """A window-pane grid laid over a comb keeps only segments on its copper."""
    board = _build(tmp_path, footprints["vqfn"], 33.0, "B")
    prof = dataclasses.replace(get_fab_profile(None), window_pane_min_area_mm2=0.5,
                               window_pane_max_aperture_mm=0.3)
    rep = stencil.review_stencil_paste(board, profile=prof)
    (f,) = [f for f in rep["findings"] if f["kind"] == "window_pane_suggested"
            and f["pads"] == ["8"]]
    _pad, cu = _custom(board)["8"]
    assert f["detail"]["aperture_area_mm2"] == pytest.approx(_raster(cu), abs=AREA_TOL)
    for s in f["detail"]["segments"]:
        assert cu.distance(s["x"], s["y"]) == 0.0


# --- DFT probe disc ---------------------------------------------------------------


def _disc_inside(cu: PadCopper, x: float, y: float, r: float, n: int = 120) -> bool:
    return all(cu.distance(x + r * math.cos(2 * math.pi * k / n),
                           y + r * math.sin(2 * math.pi * k / n)) <= 1e-6
               for k in range(n))


@pytest.mark.parametrize(("path", "rot", "side"), CASES)
def test_dft_probe_is_the_largest_disc_in_the_copper(footprints, tmp_path, path, rot, side):
    """A custom pad's probe target is a disc inside its copper, centred where
    the probe lands — and no disc 0.01 mm larger fits anywhere on it."""
    board = _build(tmp_path, footprints[path], rot, side)
    pts = {p.pad: p for p in read_probe_geometry(board).points if p.ref == "U1"}
    for num, (_pad, cu) in _custom(board).items():
        p = pts[num]
        r = p.diameter_mm / 2.0
        # Not the anchor. The VQFN's disc touches the bar's far edge and both corners of
        # a finger's root: r = (0.4² + 0.125²) / 0.8 = 0.2195 round a 0.2 anchor.
        assert r > cu.rect.w / 2.0 + (0.015 if path == "vqfn" else 0.04), num
        assert _disc_inside(cu, *p.at_mm, r - 1e-4), num
        if rot != 33.0:
            continue
        box = copper_box(cu)
        x0, y0, x1, y1 = box.aabb()
        for x in np.arange(x0, x1, 0.04):
            for y in np.arange(y0, y1, 0.04):
                if cu.distance(x, y) == 0.0:
                    assert not _disc_inside(cu, x, y, r + 0.01, 36), (num, x, y)


# --- thermal -----------------------------------------------------------------------


def test_trapezoid_via_test_reads_its_corners():
    """``vias_under_pad`` on a trapezoid: a via in a corner of the wide side
    (outside ``(size …)``) is under it, one beside the narrow side's corner
    (inside ``(size …)``) is not — at an odd angle, off its position."""
    w, h, delta = 2.0, 1.0, (0.0, 0.8)
    pad = _Pad(ref="U1", number="1", world_at=(10.0, 20.0), net_id=1, layers=["F.Cu"],
               size_mm=(w, h), rot_deg=33.0, shape_offset_mm=(0.2, 0.0),
               rect_delta_mm=delta)
    rect = pad_rect_of(pad)
    corners = trapezoid_corners(rect.cx, rect.cy, w, h, delta, 33.0)
    trap = PadCopper(rect, "trapezoid", outline=tuple(corners))
    wide = max(corners, key=lambda c: math.dist(c, (rect.cx, rect.cy)))
    inward = (rect.cx - wide[0], rect.cy - wide[1])
    k = 0.02 / math.hypot(*inward)
    on = (wide[0] + inward[0] * k, wide[1] + inward[1] * k)
    assert trap.distance(*on) == 0.0
    box = PadRect(rect.cx, rect.cy, w, h, 33.0)        # the file's (size …)
    assert not box.within_reach(*on, 0.0)
    narrow = next(c for c in box.corners() if trap.distance(*c) > 0.1)
    vias = [_Via(at=on, layers=["F.Cu", "B.Cu"], net_id=1),
            _Via(at=narrow, layers=["F.Cu", "B.Cu"], net_id=1)]
    assert vias_under_pad(pad, vias) == [vias[0]]


_MODS = {"library": "libs/T310.pretty/Comb183.kicad_mod", "vqfn": "VQFN-HR-10_RPA.kicad_mod"}


@pytest.mark.parametrize("path", ["library", "vqfn"])
def test_footprint_thermal_reader_reads_the_copper(footprints, tmp_path, path):
    """``thermal_geometry._iter_pads`` on a ``.kicad_mod``: a custom pad's box
    is the box round its copper and its area is the copper's (rasterised), not
    the anchor's ``w · h``."""
    from silkrein.core.pad_copper import file_pad_copper
    from silkrein.core.pad_rect import file_pad_rect, pad_shape_offset

    def pad_node_copper(fp_at, pad):
        size = sexpr.first(pad, "size")
        rect = file_pad_rect(fp_at, parse_at(pad), (float(size[1]), float(size[2])),
                             pad_shape_offset(pad))
        return file_pad_copper(fp_at, pad, rect)

    doc = sexpr.load(tmp_path / _MODS[path])
    nodes = {str(p[1]): p for p in sexpr.find_all(doc, "pad")}
    rows = {r[0]: r for r in thermal_geometry._iter_pads(doc)}
    seen = 0
    for num, pad in nodes.items():
        cu = pad_node_copper((0.0, 0.0, 0.0), pad)
        if not cu.is_custom:
            continue
        seen += 1
        row = rows[num]
        w, h, x, y = row[1:5]
        area = row[6] if len(row) > 6 else w * h      # the tuple before #311: w · h
        assert area == pytest.approx(_raster(cu), abs=AREA_TOL), num
        assert area > 4 * cu.rect.w * cu.rect.h, num
        want = copper_box(cu)
        got = PadRect(x, y, w, h, parse_at(pad)[2])
        assert _flat(got.corners()) == pytest.approx(_flat(want.corners()), abs=1e-9), num
    assert seen


def _rect_area(points) -> float:
    xs, ys = zip(*points, strict=True)
    return (max(xs) - min(xs)) * (max(ys) - min(ys))


@pytest.mark.parametrize("only", [None, "8"], ids=["package", "comb pad 8"])
def test_the_heat_rectangle_of_unturned_pads_is_the_copper_s(footprints, tmp_path, only):
    """#1040: the rectangle a lead-frame heat source is spread over, drawn round the pads'
    boxes, is the one round their copper. A comb's notches do not move it. Pads that are not
    turned only: ``pad_bbox_area_mm2`` ignores a pad's own angle."""
    doc = sexpr.load(tmp_path / _MODS["vqfn"])
    nodes = [p for p in sexpr.find_all(doc, "pad") if only in (None, str(p[1]))]
    rows = [r for r in thermal_geometry._iter_pads(doc) if only in (None, r[0])]
    assert len(rows) == len(nodes) > 0
    assert {parse_at(p)[2] for p in nodes} == {0.0}
    copper = [pad_node_copper((0.0, 0.0, 0.0), p) for p in nodes]
    assert any(cu.is_custom for cu in copper)
    want = _rect_area([pt for cu in copper for poly in copper_polygons(cu) for pt in poly])
    assert thermal_geometry.pad_bbox_area_mm2(rows) == pytest.approx(want, abs=1e-6)


# --- regex readers -------------------------------------------------------------------


@pytest.mark.parametrize(("path", "rot", "side"), CASES)
def test_regex_readers_take_the_copper(footprints, tmp_path, path, rot, side):
    """The hot-loop stub geometry is the copper's box; the ground-truth runner
    reads the copper's box, its metal area and a via on a far tooth."""
    board = _build(tmp_path, footprints[path], rot, side)
    pads = _custom(board)
    geo = {p["num"]: p for p in hot_loop_stubs._ic_pad_geometry(board, "U1")}
    parsed = gtr.parse_pcb(board.read_text())
    fp = parsed["footprints"]["U1"]
    for num, (_pad, cu) in pads.items():
        box = copper_box(cu)
        if side == "F":
            assert geo[num]["w"] == pytest.approx((box.cx, box.cy), abs=1e-6), num
            assert geo[num]["half"] == pytest.approx(box.aabb_half(), abs=1e-6), num
        gp = next(p for p in fp["pads"] if p["num"] == num)
        assert gtr.pad_area(gp) == pytest.approx(_raster(cu), abs=AREA_TOL), num
        corners = gtr.pad_world_poly(fp, gp)
        assert _flat(corners) == pytest.approx(_flat(box.corners()), abs=1e-6), num
        assert gtr.pad_holds(fp, gp, _far_tooth(cu), 0.0), num


# --- mask openings and the anchor canon ---------------------------------------------


@pytest.mark.parametrize(("path", "rot", "side"), CASES)
def test_mask_opening_is_the_grown_copper(footprints, tmp_path, path, rot, side):
    """A custom pad's mask aperture is its copper grown by the margin: a far
    tooth is open, a notch point farther than the margin is not, and the pad
    is no longer counted as approximated."""
    board = _build(tmp_path, footprints[path], rot, side)
    doc = sexpr.load(board)
    op = read_mask_openings(doc)
    assert not any(k == "pad_custom" for k in op.approximated)
    mine = [o for o in op.by_side[f"{side}.Mask"] if o.source == "pad"]
    for num, (_pad, cu) in _custom(board).items():
        hw = next(o.hw for o in mine if o.contains(cu.rect.cx, cu.rect.cy))
        assert any(o.contains(*_in_tooth(cu)) for o in mine), num
        if path == "vqfn":
            gap = _off_copper(cu, hw + 0.02)
            assert not any(o.contains(*gap) and o.contains(cu.rect.cx, cu.rect.cy)
                           for o in mine), num


@pytest.mark.parametrize(("path", "rot", "side"), CASES)
def test_anchor_canon_connects_on_the_copper(footprints, tmp_path, path, rot, side):
    """The canon's connectivity reads a custom pad's copper: a track ending on
    a far tooth touches it; its ratsnest anchor stays the pad's position."""
    board = _build(tmp_path, footprints[path], rot, side)
    items = {(it.desc.split()[1]): it for it in canon.read_items(board) if it.kind == "pad"}
    for num, (_pad, cu) in _custom(board).items():
        it = items[num]
        assert it.anchors() == [(it.cx, it.cy)]
        tooth = _far_tooth(cu)
        track = canon.Item("track", it.net, it.layers, "t", pts=[tooth, (tooth[0] + 3.0, tooth[1])],
                           radius=0.1, bbox=(tooth[0] - 0.1, tooth[1] - 0.1,
                                             tooth[0] + 3.1, tooth[1] + 0.1))
        assert canon._touch(it, track), num


# --- openEMS ------------------------------------------------------------------------


@requires_openems
@pytest.mark.parametrize(("path", "rot", "side"),
                         [("vqfn", 0.0, "F"), ("vqfn", 33.0, "B"), ("library", 90.0, "F")])
def test_openems_draws_the_comb(footprints, tmp_path, path, rot, side):
    """``export_to_csxcad(draw_pads=True)`` draws a custom pad as its copper:
    no "custom pad skipped" warning, the pad counted as drawn, and every vertex
    of its far tooth a mesh line (the comb's copper is in the model)."""
    from kicad_mcp.openems import export_to_csxcad
    board = _build(tmp_path, footprints[path], rot, side)
    # a track off each custom pad, so the board has copper to model
    segs = []
    for pad, cu in _custom(board).values():
        x, y = _in_tooth(cu)
        net = sexpr.first(pad, "net")
        uuid = f"00000000-0000-0000-0000-{len(segs):012d}"
        segs.append(f'(segment (start {x:.6f} {y:.6f}) (end {x + 3.0:.6f} {y:.6f}) (width 0.2) '
                    f'(layer "{side}.Cu") (net {net[1]}) (uuid "{uuid}"))')
    text = board.read_text().rstrip()
    board.write_text(text[:-1] + "\n" + "\n".join(segs) + "\n)\n")
    m = export_to_csxcad(board, draw_pads=True)
    assert not any("custom" in w for w in m.warnings)
    xs = {round(x, 4) for x in m.metal_edges_x}
    ys = {round(y, 4) for y in m.metal_edges_y}
    for num, (_pad, cu) in _custom(board).items():
        poly = next(s for s in cu.primitives if s.op == "poly")
        for x, y in poly.args[0]:
            assert round(x, 4) in xs and round(y, 4) in ys, (num, x, y)
