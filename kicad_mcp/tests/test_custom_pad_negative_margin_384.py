"""#384 — a NEGATIVE paste or mask margin erodes a ``custom`` pad's copper.

Since #311 the stencil and mask readers grow a custom pad's copper (anchor ∪
every primitive) by a positive margin. A negative one was not applied: the
stencil graded the unshrunk aperture (``margin_applied: false``) and the mask
reader fell back to the anchor rectangle (``approximated``).

What KiCad does, measured on 10.0.9's own ``F.Paste`` / ``F.Mask`` gerbers
(:func:`test_the_apertures_are_kicads_own_gerbers`): a negative margin ERODES
the union by ``|margin|`` — convex corners stay sharp, concave ones become
arcs of radius ``|margin|``. A paste ratio is taken on the anchor's size,
``mx = margin + w · ratio``; the union is eroded by ``mx`` and the anchor
rectangle, shrunk by ``mx`` and ``my = margin + h · ratio`` on its own axes,
is plotted too. A positive margin grows the union with round corners and does
not plot the anchor rectangle on its own.

KiCad does not clamp a negative PASTE margin (-0.15 on a 0.2 mm anchor erodes
the comb by 0.15), but it stops a negative MASK margin at half the anchor's
smaller side, as for any pad: -0.15 on a 0.2 mm anchor erodes it by 0.1 and
-0.25 on a 0.4 mm one by 0.2.

The comb below is worked out by hand: a 2.0 x 0.4 bar with three 0.3-wide
teeth 1.0 mm long. Its erosion by ``m`` is the mitred inward offset plus, at
each of its four concave corners, the ``m²·(1 − π/4)`` the round corner keeps;
the perimeter loses ``2m`` and gains ``π·m/2`` at each.
"""
from __future__ import annotations

import dataclasses
import math
import shutil
import subprocess

import pytest
from silkroute.analysis.analysis import stencil
from silkroute.analysis.analysis.stencil_custom import custom_aperture, keep_inside
from silkroute.core.analysis.mask_openings import read_mask_openings
from silkroute.core.authoring.board_spec import get_fab_profile
from silkroute.core.copper_raster import Raster
from silkroute.core.pad_outline import (
    boundary_rings,
    copper_polygons,
    eroded,
    grown,
    inscribed_disc,
    inside_boundary,
    union_area_perimeter,
)

from kicad_mcp import sexpr
from tests.test_mask_openings_3150 import _board, _kicad_mask

COMB = ("(primitives (gr_poly (pts (xy -1 -0.2) (xy 1 -0.2) (xy 1 1.2) (xy 0.7 1.2) "
        "(xy 0.7 0.2) (xy 0.15 0.2) (xy 0.15 1.2) (xy -0.15 1.2) (xy -0.15 0.2) "
        "(xy -0.7 0.2) (xy -0.7 1.2) (xy -1 1.2)) (width 0) (fill yes)))")
#: the comb's copper (the 0.4 anchor is inside the bar)
COMB_AREA = 0.8 + 3 * 0.3 * 1.0


def _comb_eroded(m: float) -> tuple[float, float]:
    """``(area, perimeter)`` of the comb eroded by ``m`` < 0.15, by hand."""
    corner = 4 * m * m * (1 - math.pi / 4)
    area = (2 - 2 * m) * (0.4 - 2 * m) + 3 * (0.3 - 2 * m) * 1.0 + corner
    perim = 2 * (3.4 - 4 * m) + 4.0 - 4 * (2 * m - math.pi * m / 2)
    return area, perim


#: name: (x, y, rot, anchor size, pad-level margins)
PADS = {
    "PM05": (5, 5, 0, "0.4 0.4", "(solder_paste_margin -0.05) (solder_mask_margin -0.05)"),
    "PM10": (10, 5, 0, "0.4 0.4", "(solder_paste_margin -0.1) (solder_mask_margin -0.1)"),
    "PM20": (15, 5, 0, "0.4 0.4", "(solder_paste_margin -0.2) (solder_mask_margin -0.2)"),
    "PM25": (20, 5, 0, "0.4 0.4", "(solder_paste_margin -0.25) (solder_mask_margin -0.25)"),
    "PR10": (25, 5, 0, "0.4 0.4", "(solder_paste_margin_ratio -0.1)"),
    "PP05": (30, 5, 0, "0.4 0.4", "(solder_paste_margin 0.05) (solder_mask_margin 0.05)"),
    "PM08": (5, 15, 33, "0.4 0.4", "(solder_paste_margin -0.08) (solder_mask_margin -0.08)"),
    "PRW10": (10, 15, 0, "1.0 0.4", "(solder_paste_margin_ratio -0.1)"),
    "PRP10": (15, 15, 0, "0.4 0.4", "(solder_paste_margin_ratio 0.1)"),
    "PA15": (20, 15, 0, "0.2 0.2", "(solder_paste_margin -0.15) (solder_mask_margin -0.15)"),
    # an anchor and no primitive: -0.3 stops at -0.2 and leaves no area
    "ANC": (25, 15, 0, "0.4 0.4", "(solder_mask_margin -0.3)"),
}


def _write(tmp_path):
    items = ""
    for ref, (x, y, rot, size, extra) in PADS.items():
        items += (
            f'\t(footprint "t:{ref}" (layer "F.Cu") (at {x} {y} {rot})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.Fab") (hide yes)\n'
            f'\t\t\t(effects (font (size 0.5 0.5) (thickness 0.08))))\n'
            f'\t\t(pad "1" smd custom (at 0 0 {rot}) (size {size}) '
            f'(layers "F.Cu" "F.Paste" "F.Mask") {extra} (net 4 "OTHER") '
            f'(options (clearance outline) (anchor rect)) '
            f'{"(primitives)" if ref == "ANC" else COMB})\n\t)\n')
    text = _board(items).replace('(1 "F.Mask" user)', '(1 "F.Mask" user)\n\t\t(13 "F.Paste" user)')
    path = tmp_path / "neg.kicad_pcb"
    path.write_text(text)
    return path


@pytest.fixture
def board(tmp_path):
    return _write(tmp_path)


def _pads(board) -> dict:
    return {fp.ref: fp.pads[0] for fp in stencil._parse_board(board).footprints
            if fp.ref != "ANC"}


def _aperture(pad):
    return custom_aperture(pad.copper, pad.paste_margin_mm, pad.paste_margin_ratio)


# --- the stencil -----------------------------------------------------------------


@pytest.mark.parametrize("ref", ["PM05", "PM10", "PM08"])
def test_a_negative_paste_margin_erodes_the_copper(board, ref):
    """Area, perimeter and narrow dimension are the eroded comb's, at 0° and 33°."""
    pad = _pads(board)[ref]
    m = -pad.paste_margin_mm
    ap = _aperture(pad)
    area, perim = _comb_eroded(m)
    assert ap.margin_mm == pytest.approx(-m)
    assert ap.area_mm2 == pytest.approx(area, abs=5e-4)
    assert ap.perimeter_mm == pytest.approx(perim, abs=2e-3)
    _x, _y, r = inscribed_disc(copper_polygons(pad.copper))
    assert ap.narrow_mm == pytest.approx(2 * (r - m), abs=1e-3)
    assert not ap.closed
    assert "margin_applied" not in ap.detail()
    assert "NOT applied" not in stencil.stencil_custom.describe(ap)


def test_a_negative_paste_ratio_erodes_by_it_on_the_anchor_width(board):
    """``-0.1`` on a 0.4 mm anchor is a 0.04 mm erosion."""
    ap = _aperture(_pads(board)["PR10"])
    assert ap.margin_mm == pytest.approx(-0.04)
    assert ap.area_mm2 == pytest.approx(_comb_eroded(0.04)[0], abs=5e-4)


def test_a_ratio_on_an_oblong_anchor_also_opens_the_anchor_shrunk_on_each_axis(board):
    """``-0.1`` on a 1.0 x 0.4 anchor: the comb eroded by 0.1, plus the anchor
    shrunk by 0.1 along its width and 0.04 along its height (0.8 x 0.32),
    which pokes out of the 0.2 mm-high eroded bar above and below."""
    ap = _aperture(_pads(board)["PRW10"])
    assert ap.margin_mm == pytest.approx(-0.1)
    x, y = 10.0, 15.0
    assert inside_boundary(ap.boundary, x + 0.39, y + 0.15)       # the shrunk anchor
    assert not inside_boundary(ap.boundary, x + 0.41, y + 0.15)
    assert not inside_boundary(ap.boundary, x + 0.39, y + 0.17)
    assert ap.area_mm2 > _comb_eroded(0.1)[0] + 0.05


def test_an_aperture_that_erodes_to_nothing_is_closed(board):
    """0.25 mm is deeper than the comb's largest inscribed disc (r ≈ 0.23)."""
    pad = _pads(board)["PM25"]
    _x, _y, r = inscribed_disc(copper_polygons(pad.copper))
    assert r < 0.25
    ap = _aperture(pad)
    assert ap.closed and ap.area_mm2 == 0.0 and ap.boundary == ()
    findings = stencil._check_custom_aperture(pad, get_fab_profile(None))
    assert [f.kind for f in findings] == ["paste_aperture_closed"]


def test_a_margin_short_of_the_widest_disc_leaves_the_t_junctions_open(board):
    """0.2 mm erodes the 0.4 bar and the 0.3 teeth away, but not the two
    junctions of the bar with a tooth, deeper than 0.2 from every edge."""
    ap = _aperture(_pads(board)["PM20"])
    assert not ap.closed
    assert 0.0 < ap.area_mm2 < 0.02


@pytest.mark.parametrize("ref", ["PP05", "PRP10"])
def test_a_positive_margin_is_unchanged(board, ref):
    """The union grown by ``mx`` (#311), as before."""
    pad = _pads(board)[ref]
    ap = _aperture(pad)
    mx = (pad.paste_margin_mm or 0.0) + pad.copper.rect.w * (pad.paste_margin_ratio or 0.0)
    polys = grown(copper_polygons(pad.copper), mx)
    area, perim = union_area_perimeter(polys)
    assert ap.margin_mm == pytest.approx(mx) and mx > 0
    assert ap.area_mm2 == pytest.approx(area, abs=1e-9)
    assert ap.perimeter_mm == pytest.approx(perim, abs=1e-9)
    assert ap.narrow_mm == pytest.approx(2 * inscribed_disc(polys)[2], abs=1e-4)
    assert ap.area_mm2 > COMB_AREA


def test_window_pane_segments_stay_on_the_eroded_opening(board):
    """A window-pane grid over an eroded comb keeps only segments inside it."""
    pad = _pads(board)["PM05"]
    ap = _aperture(pad)
    segs = [{"x": pad.copper.rect.cx + dx, "y": pad.copper.rect.cy + dy, "w": 0.1, "h": 0.1}
            for dx, dy in ((0.0, 0.0), (0.45, 0.17), (0.85, 0.7), (0.45, 0.7))]
    kept = keep_inside(segs, ap, 0.0, lambda u, v, _r: (u, v))
    # the bar's centre and a tooth stay; one across the eroded bar's edge
    # (0.15 mm) and one in a notch go
    assert [(round(s["x"] - pad.copper.rect.cx, 2), round(s["y"] - pad.copper.rect.cy, 2))
            for s in kept] == [(0.0, 0.0), (0.85, 0.7)]


# --- the mask --------------------------------------------------------------------


def _mask_at(board, x: float, y: float) -> list:
    """The F.Mask openings whose box holds ``(x, y + 0.05)`` (a comb's bar)."""
    return [o for o in read_mask_openings(sexpr.load(board)).by_side["F.Mask"]
            if o.bbox[0] <= x <= o.bbox[2] and o.bbox[1] <= y + 0.05 <= o.bbox[3]]


def _mask_area(opening) -> float:
    return sum(union_area_perimeter([r])[0] for r in opening.rings)


def test_a_negative_mask_margin_erodes_the_copper_and_is_not_approximated(board):
    assert "pad_custom" not in read_mask_openings(sexpr.load(board)).approximated
    (pm05,) = _mask_at(board, 5.0, 5.0)
    assert pm05.hw == 0.0 and not pm05.holes
    assert _mask_area(pm05) == pytest.approx(_comb_eroded(0.05)[0], abs=5e-4)
    # a tooth 0.04 in from its side is covered, 0.06 in is open
    assert not pm05.contains(5.0 + 0.7 + 0.04, 5.0 + 0.7)
    assert pm05.contains(5.0 + 0.7 + 0.06, 5.0 + 0.7)


def test_a_negative_mask_margin_stops_at_half_the_anchor(board):
    """-0.15 on a 0.2 mm anchor erodes the mask by 0.1 (the paste by 0.15);
    -0.25 on a 0.4 mm anchor opens what -0.2 does; an anchor alone shrunk to
    nothing opens nothing."""
    (pa15,) = _mask_at(board, 20.0, 15.0)
    assert _mask_area(pa15) == pytest.approx(_comb_eroded(0.1)[0], abs=5e-4)
    paste = _aperture(_pads(board)["PA15"])
    assert paste.area_mm2 < _comb_eroded(0.1)[0] - 0.3
    pm20 = [_mask_area(o) for o in _mask_at(board, 15.0, 5.0)]
    pm25 = [_mask_area(o) for o in _mask_at(board, 20.0, 5.0)]
    assert pm25 == pytest.approx(pm20) and 0.0 < sum(pm25) < 0.02
    assert _mask_at(board, 25.0, 15.0) == []


def test_eroded_rings_chain_into_outlines_and_holes():
    """A square frame (a hole in its copper) eroded by 0.1: one outline, one
    hole, and the even-odd boundary reads the hole as a hole."""
    frame = [[(0, 0), (3, 0), (3, 1), (0, 1)], [(0, 2), (3, 2), (3, 3), (0, 3)],
             [(0, 0), (1, 0), (1, 3), (0, 3)], [(2, 0), (3, 0), (3, 3), (2, 3)]]
    edges = eroded(frame, 0.1)
    rings = boundary_rings(edges)
    areas = sorted(_signed_area(r) for r in rings)
    assert len(rings) == 2
    assert areas[0] == pytest.approx(-(1.2 * 1.2 - 4 * 0.01 * (1 - math.pi / 4)), abs=1e-3)
    assert areas[1] == pytest.approx(2.8 * 2.8, abs=1e-9)
    assert inside_boundary(edges, 0.5, 0.5)
    assert not inside_boundary(edges, 1.5, 1.5)
    assert not inside_boundary(edges, 0.05, 0.5)


def _signed_area(ring) -> float:
    return sum(a[0] * b[1] - b[0] * a[1]
               for a, b in zip(ring, ring[1:] + ring[:1], strict=True)) / 2.0


# --- KiCad's own gerbers -----------------------------------------------------------


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_the_apertures_are_kicads_own_gerbers(board, tmp_path):
    """Plot F.Paste and F.Mask with kicad-cli and rasterise both; each pad's
    opening agrees with this reading except on pixels along its boundary
    (measured on 10.0.9: ≤ 0.003 mm² apart, the comb's copper is 1.7 mm²)."""
    pytest.importorskip("gerbonara")
    np = pytest.importorskip("numpy")
    out = tmp_path / "g"
    out.mkdir()
    res = subprocess.run(["kicad-cli", "pcb", "export", "gerbers", "--layers",
                          "F.Paste,F.Mask", "-o", str(out), str(board)],
                         capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    (paste,) = list(out.glob("*F_Paste*"))
    (mask,) = list(out.glob("*F_Mask*"))
    openings = read_mask_openings(sexpr.load(board)).by_side["F.Mask"]
    px = 0.002
    for ref, pad in _pads(board).items():
        cx, cy = pad.copper.rect.cx, pad.copper.rect.cy
        raster = Raster(cx - 1.8, cy - 1.8, 3.6, 3.6, px)
        ap = _aperture(pad)
        mine = raster.new()
        for ring in boundary_rings(ap.boundary):
            raster.polygon(mine, ring)
        kicad = _kicad_mask(paste, raster)
        _agree(np, kicad, mine, px, ref)

        mine = raster.new()
        for o in openings:
            if math.hypot((o.bbox[0] + o.bbox[2]) / 2 - cx, (o.bbox[1] + o.bbox[3]) / 2 - cy) < 1.5:
                for ring in o.rings:
                    raster.polygon(mine, ring)
                    for a, b in zip(ring, ring[1:] + ring[:1], strict=True):
                        if o.hw > 0:
                            raster.capsule(mine, a, b, 2 * o.hw)
        _agree(np, _kicad_mask(mask, raster), mine, px, ref)


def _agree(np, kicad, mine, px, ref) -> None:
    """Apart only within three pixels (6 µm) of KiCad's boundary: KiCad
    polygonises its arcs to the board's 5 µm max error, this reader to 0.5 µm."""
    edge = np.zeros_like(kicad)
    for dj in range(-3, 4):
        for di in range(-3, 4):
            edge |= np.roll(np.roll(kicad, dj, 0), di, 1) ^ kicad
    differ = kicad ^ mine
    bad = differ & ~edge
    assert not bad.any(), (ref, int(bad.sum()), [tuple(v) for v in np.argwhere(bad)[:5]])
    assert float(differ.sum()) * px * px < 0.01, ref


def test_the_stencil_review_grades_the_eroded_aperture(board):
    """End to end: the area-ratio finding carries the eroded area."""
    prof = dataclasses.replace(get_fab_profile(None), min_stencil_area_ratio=100.0)
    rep = stencil.review_stencil_paste(board, profile=prof)
    by = {(f["kind"], f["ref"]): f["detail"] for f in rep["findings"]}
    d = by[("stencil_area_ratio_low", "PM10")]
    assert d["aperture_area_mm2"] == pytest.approx(_comb_eroded(0.1)[0], abs=5e-4)
    assert ("paste_aperture_closed", "PM25") in by
