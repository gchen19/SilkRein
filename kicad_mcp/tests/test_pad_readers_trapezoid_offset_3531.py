"""SR-3531 items 2 and 3 — the pad readers SR-3503 / SR-3530 left.

**Item 2.** A ``trapezoid`` pad with ``(rect_delta dx dy)`` has one pair of
sides ``delta / 2`` longer at each corner than ``(size w h)`` says. The guard
and the audit read its four corners (``silkroute.core.pad_copper``, SR-3530);
the BOX readers still took the ``(size w h)`` rectangle and so left that copper
outside. They now take :func:`silkroute.core.pad_rect.trapezoid_bound` — the
smallest rectangle at the pad's angle that holds the trapezoid — and the
recipe grader's pad polygon is the four corners themselves.

**Item 3.** The board-file readers that built a box or a centre from
``(at …)`` + ``(size …)`` themselves and never read the drill ``(offset …)``:
stencil, panelize, DFT, the placement reader, the thermal envelope.

The reference for every reader here is the emitted file read through
``silkroute.core.pad_copper`` (SR-3530, DRC-measured in SR-3503);
``test_the_trapezoid_reading_is_what_kicad_plots`` checks that reference, and
the bound, against the polygon ``kicad-cli pcb export svg`` draws.
"""
from __future__ import annotations

import math
import re
import subprocess
from types import SimpleNamespace

import pytest
from silkroute.core import sexpr
from silkroute.core.pad_rect import (
    PadRect,
    file_pad_rect,
    pad_rect_delta,
    pad_shape_offset,
    parse_at,
    trapezoid_bound,
)

from tests.test_pad_offset_trapezoid_3503 import _PADS, _board, _copper, _flat, _tok

_AT = (40.0, 60.0)
#: ``(side, footprint rotation F, the pad's own angle inside the footprint)``
_CASES = [("F", 0, 0), ("F", 90, 0), ("F", 180, 0), ("F", 270, 0), ("F", 45, 0),
          ("B", 0, 0), ("B", 90, 0), ("B", 270, 0), ("B", 45, 0),
          ("F", 0, 90), ("F", 90, 90), ("B", 180, 270), ("F", 0, 30)]
_IDS = [f"{s}-F{f}-own{o}" for s, f, o in _CASES]
_TRAPS = ["trap_dx", "trap_dx_neg", "trap_dy", "trap_off"]
_OFFSETS = ["off_x", "off_xy", "off_smd", "off_oval"]


def _fp(kind: str, side: str = "F", frot: float = 0, own: float = 0, ref: str = "Q1",
        at=_AT) -> str:
    """One footprint with one pad of ``kind``; the pad's file angle is the
    absolute ``F + own``, as KiCad and the emitter write it."""
    body = (_PADS[kind][0].replace("{A}", _tok(frot + own))
            .replace("{L}", f'(layers "{side}.Cu" "{side}.Paste" "{side}.Mask")'))
    return (f'  (footprint "t:{kind}" (layer "{side}.Cu") (at {at[0]} {at[1]}{_tok(frot)})\n'
            f'    (property "Reference" "{ref}" (at 0 0) (layer "{side}.SilkS") (hide yes)\n'
            f'      (effects (font (size 1 1) (thickness 0.15))))\n'
            f'    (pad "1" {body} (net 2 "C")))')


def _text(kind: str, side: str = "F", frot: float = 0, own: float = 0) -> str:
    return _board([_fp(kind, side, frot, own)])


def _aabb(points) -> tuple[float, float, float, float]:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _quarter(angle: float) -> bool:
    return abs(angle / 90.0 - round(angle / 90.0)) < 1e-9


def _want_box(text: str, angle: float):
    """``(outline, box)`` of the one pad: the trapezoid's corners as SR-3530
    reads them, and the box a reader must give — the corners' own bounding box
    when the pad is axis-aligned, the bound's otherwise."""
    copper = _copper(text)["Q1"]
    doc = sexpr.loads(text)
    (fp,) = sexpr.find_all(doc, "footprint")
    (pad,) = sexpr.find_all(fp, "pad")
    bound = file_pad_rect(parse_at(fp), parse_at(pad), (copper.rect.w, copper.rect.h),
                          pad_shape_offset(pad), pad_rect_delta(pad))
    assert copper.outline, "the probe pad is a trapezoid with a delta"
    if _quarter(angle):
        assert bound.aabb() == pytest.approx(_aabb(copper.outline), abs=1e-9)
    return copper, bound


def _holds(box, points, tol=1e-9) -> bool:
    return all(box[0] - tol <= x <= box[2] + tol and box[1] - tol <= y <= box[3] + tol
               for x, y in points)


# ---- item 2: the bound ----------------------------------------------------------

@pytest.mark.parametrize("kind", _TRAPS)
@pytest.mark.parametrize("side, frot, own", _CASES, ids=_IDS)
def test_the_bound_holds_the_trapezoid_and_the_size_rectangle_does_not(kind, side, frot, own):
    text = _text(kind, side, frot, own)
    copper, bound = _want_box(text, frot + own)
    # every corner is on the bound's edge or inside it, in the pad's own frame
    hw, hh = bound.w / 2, bound.h / 2
    locals_ = [bound.to_local(x, y) for x, y in copper.outline]
    assert all(abs(u) <= hw + 1e-9 and abs(v) <= hh + 1e-9 for u, v in locals_)
    # … and it is the SMALLEST such rectangle: corners reach both half-extents
    assert max(abs(u) for u, _ in locals_) == pytest.approx(hw, abs=1e-9)
    assert max(abs(v) for _, v in locals_) == pytest.approx(hh, abs=1e-9)
    # the (size w h) rectangle leaves delta / 2 outside at the wide side
    worst = max(copper.rect.distance(x, y) for x, y in copper.outline)
    assert worst == pytest.approx(0.2, abs=1e-9)
    assert (bound.cx, bound.cy, bound.angle_deg) == (
        copper.rect.cx, copper.rect.cy, copper.rect.angle_deg)


def test_only_a_trapezoid_has_a_delta_and_no_delta_is_the_size():
    rect = sexpr.loads('(pad "1" smd rect (at 0 0) (size 1 2) (rect_delta 0.4 0))')
    trap = sexpr.loads('(pad "1" smd trapezoid (at 0 0) (size 1 2) (rect_delta 0.4 0))')
    flat = sexpr.loads('(pad "1" smd trapezoid (at 0 0) (size 1 2))')
    assert pad_rect_delta(rect) == (0.0, 0.0)
    assert pad_rect_delta(trap) == (0.4, 0.0)
    assert pad_rect_delta(flat) == (0.0, 0.0)
    assert trapezoid_bound((1.0, 2.0), (0.4, 0.0)) == (1.0, 2.4)
    assert trapezoid_bound((1.0, 2.0), (0.0, -0.3)) == (1.3, 2.0)
    assert trapezoid_bound((1.0, 2.0), (0.0, 0.0)) == (1.0, 2.0)
    args = ((3.0, 4.0, 90.0), (1.0, 0.5, 90.0), (0.6, 1.6), (0.3, 0.2))
    assert file_pad_rect(*args, (0.0, 0.0)) == file_pad_rect(*args)


# ---- item 2: the box readers -----------------------------------------------------

@pytest.mark.parametrize("kind", _TRAPS)
@pytest.mark.parametrize("side, frot, own", _CASES, ids=_IDS)
def test_pad_rect_of_is_the_trapezoids_bound(kind, side, frot, own):
    """``pdn_parse.pad_rect_of``: the thermal extent, the antenna radiator and
    keep-out boxes, the openEMS port and region boxes, the escape obstacles."""
    from silkroute.core.analysis.pdn_parse import _parse_pads, pad_rect_of
    text = _text(kind, side, frot, own)
    copper, bound = _want_box(text, frot + own)
    pad = _parse_pads(sexpr.loads(text))[("Q1", "1")]
    assert pad.size_mm == (copper.rect.w, copper.rect.h)        # the file's, untouched
    rect = pad_rect_of(pad)
    assert (rect.cx, rect.cy, rect.w, rect.h, rect.angle_deg) == pytest.approx(
        (bound.cx, bound.cy, bound.w, bound.h, bound.angle_deg), abs=1e-9)
    assert _holds(rect.aabb(), copper.outline)
    assert not _holds(copper.rect.aabb(), copper.outline)


def test_pad_rect_of_without_a_delta_is_the_rectangle_it_was():
    from silkroute.core.analysis.pdn_parse import _parse_pads, pad_rect_of
    pad = _parse_pads(sexpr.loads(_text("off_smd", "F", 90)))[("Q1", "1")]
    assert pad.rect_delta_mm == (0.0, 0.0)
    assert pad_rect_of(pad) == file_pad_rect((*pad.world_at, 0.0), (0.0, 0.0, 90.0),
                                             (0.6, 1.6), (0.3, 0.2))
    double = SimpleNamespace(world_at=(3.0, 4.0), size_mm=(0.6, 1.6), rot_deg=90.0)
    assert pad_rect_of(double) == PadRect(3.0, 4.0, 0.6, 1.6, 90.0)


@pytest.mark.parametrize("kind", _TRAPS)
@pytest.mark.parametrize("side, frot, own", _CASES, ids=_IDS)
def test_the_3d_hull_the_silk_audit_the_panel_and_the_grader_hold_the_trapezoid(
        tmp_path, kind, side, frot, own):
    from silkroute.fab.authoring.panelize import _pad_rects
    from silkroute.layout.authoring.pcb.orientation_audit import _read_parts
    from silkroute.parts.threed.heights import iter_pcb_footprints

    from kicad_mcp.authoring.recipes.ground_truth_runner import pad_world_poly, parse_pcb
    text = _text(kind, side, frot, own)
    copper, bound = _want_box(text, frot + own)
    box = bound.aabb()
    # the silk-over-pad audit's pad box
    (part,) = _read_parts(sexpr, sexpr.loads(text))
    (pad_box,) = part["pads_world"]
    assert pad_box == pytest.approx(box, abs=1e-9)
    # the 3D hull: the pads' box in the footprint frame, turned to the board
    pcb = tmp_path / "t.kicad_pcb"
    pcb.write_text(text)
    (rec,) = iter_pcb_footprints(pcb)
    assert _holds(rec.world_bbox(), copper.outline, 1e-6)
    if _quarter(frot) and _quarter(own):
        assert rec.world_bbox() == pytest.approx(box, abs=1e-6)
    # the recipe grader's pad polygon IS the four corners
    parsed = parse_pcb(text)
    fp = parsed["footprints"]["Q1"]
    assert _flat(pad_world_poly(fp, fp["pads"][0])) == pytest.approx(
        _flat(copper.outline), abs=1e-9)
    # the panel's tab keep-off (SMD pads only)
    rects = _pad_rects(SimpleNamespace(tree=sexpr.loads(text), bbox=(10.0, 20.0, 0.0, 0.0)))
    if "smd" in _PADS[kind][0]:
        (r,) = rects
        assert r.rect == pytest.approx(
            (box[0] - 10, box[1] - 20, box[2] - 10, box[3] - 20), abs=1e-9)
    else:
        assert rects == []


@pytest.mark.parametrize("frot, own", [(0, 0), (90, 0), (45, 0), (0, 90)])
def test_the_stub_generators_ic_pad_box_holds_a_trapezoid(tmp_path, frot, own):
    from silkroute.layout.authoring.recipes.hot_loop_stubs import _ic_pad_geometry
    for kind in ("trap_dx", "trap_dy"):
        text = _text(kind, "F", frot, own)
        bound = _want_box(text, frot + own)[1]
        pcb = tmp_path / "s.kicad_pcb"
        pcb.write_text(text)
        (pad,) = _ic_pad_geometry(pcb, "Q1")
        assert pad["w"] == pytest.approx((bound.cx, bound.cy), abs=1e-6)
        assert pad["half"] == pytest.approx(bound.aabb_half(), abs=1e-9)
    # a rect pad's box is untouched
    pcb.write_text(_text("off_smd", "F", frot, own))
    (pad,) = _ic_pad_geometry(pcb, "Q1")
    assert pad["half"] == pytest.approx(PadRect(0, 0, 0.6, 1.6, frot + own).aabb_half())


_L = '(layers "F.Cu" "F.Paste" "F.Mask")'
_MOD = f'''(footprint "TrapProbe" (version 20241229) (generator "test") (layer "F.Cu")
  (attr smd)
  (pad "1" smd trapezoid (at -1 0) (size 0.6 1.6) (rect_delta 0.4 0) {_L})
  (pad "2" smd trapezoid (at 1 0 90) (size 0.6 1.6) (rect_delta 0.4 0) {_L})
  (pad "3" smd trapezoid (at 0 2) (size 0.6 1.6) (rect_delta 0 -0.3) {_L})
  (pad "4" smd rect (at 0 -2) (size 0.6 1.6) (rect_delta 0.4 0) {_L})
)
'''


def test_the_catalog_model_holds_a_trapezoid(tmp_path):
    """``library_footprint``'s entry — what the placer, the stitcher's via
    rule and the pad-clash test read before a board file exists — carries a
    trapezoid as the box that holds it; the file's pad is emitted verbatim."""
    from silkroute.parts.authoring.library_footprint import build_catalog_entry
    from silkroute.parts.footprints.parse import parse_kicad_mod
    mod = tmp_path / "TrapProbe.kicad_mod"
    mod.write_text(_MOD)
    entry = build_catalog_entry("t:TrapProbe", mod)
    sizes = {num: size for num, _pos, size in entry["pads"]}
    assert sorted(sizes) == ["1", "2", "3", "4"]
    assert [c for n in sorted(sizes) for c in sizes[n]] == pytest.approx(
        [0.6, 2.0, 2.0, 0.6, 0.9, 1.6, 0.6, 1.6], abs=1e-12)
    assert entry["library_source_text"] == _MOD
    parsed = {p.number: p for p in parse_kicad_mod(mod).pads}
    assert parsed["1"].rect_delta_mm == (0.4, 0.0)
    assert parsed["1"].size_mm == (0.6, 1.6)
    assert parsed["4"].rect_delta_mm == (0.0, 0.0)
    # against the same pads placed on a board and read through SR-3530
    board = _board(['  (footprint "t:TrapProbe" (layer "F.Cu") (at 0 0)\n'
                    + "\n".join(_MOD.splitlines()[2:-1]) + ")"])
    from silkroute.core.pad_copper import iter_file_pad_copper
    for _fp_node, pad, copper in iter_file_pad_copper(sexpr.loads(board)):
        num = str(pad[1])
        (pos,) = [p for n, p, _s in entry["pads"] if n == num]
        w, h = sizes[num]
        box = (pos[0] - w / 2, pos[1] - h / 2, pos[0] + w / 2, pos[1] + h / 2)
        want = _aabb(copper.outline) if copper.outline else copper.rect.aabb()
        assert box == pytest.approx(want, abs=1e-9), num


# ---- the oracle: what kicad-cli plots ---------------------------------------------

def test_the_trapezoid_reading_is_what_kicad_plots(tmp_path):
    """``kicad-cli pcb export svg`` draws a trapezoid pad as one four-point
    path in board mm. The corners SR-3530 reads are those points, and the bound
    is their box (pad at a quarter turn) or holds them (any angle). Skips
    without kicad-cli."""
    from kicad_mcp.cli import find_kicad_cli
    try:
        cli = find_kicad_cli()
    except (OSError, RuntimeError):
        pytest.skip("kicad-cli not found — the plot oracle is unavailable")
    seen = 0
    for kind in _TRAPS:
        for n, (side, frot, own) in enumerate(_CASES):
            text = _text(kind, side, frot, own).replace(
                '(net 0 "")', '(layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n  (net 0 "")')
            pcb = tmp_path / f"{kind}{n}.kicad_pcb"
            pcb.write_text(text)
            svg = tmp_path / f"{kind}{n}.svg"
            subprocess.run([str(cli), "pcb", "export", "svg", "--layers", f"{side}.Cu",
                            "--exclude-drawing-sheet", "--page-size-mode", "0",
                            "--drill-shape-opt", "0", "-o", str(svg), str(pcb)],
                           capture_output=True, timeout=120, check=False)
            paths = re.findall(r'<path[^>]*\bd="M([^"]*)Z"', svg.read_text())
            polys = [[tuple(float(v) for v in pt.split(","))
                      for pt in re.findall(r"[-\d.]+,[-\d.]+", d)] for d in paths]
            polys = [p for p in polys if len(p) == 4]
            assert len(polys) == 1, (kind, side, frot, own, paths)
            plotted = polys[0]
            copper, bound = _want_box(text, frot + own)
            # the same four points (the plot starts from a different corner)
            # Point by point, each coordinate within 2e-4 mm, every corner
            # matched once (no nested ``approx``: pytest 9 refuses it).
            left = list(copper.outline)
            for px, py in plotted:
                hit = [c for c in left
                       if abs(c[0] - px) <= 2e-4 and abs(c[1] - py) <= 2e-4]
                assert len(hit) == 1, (kind, side, frot, own, (px, py), left)
                left.remove(hit[0])
            assert not left
            hw, hh = bound.w / 2 + 2e-4, bound.h / 2 + 2e-4
            assert all(abs(u) <= hw and abs(v) <= hh
                       for u, v in (bound.to_local(x, y) for x, y in plotted))
            if _quarter(frot + own):
                assert bound.aabb() == pytest.approx(_aabb(plotted), abs=2e-4)
            assert not _holds(copper.rect.aabb(), plotted, 1e-3)
            seen += 1
    assert seen == len(_TRAPS) * len(_CASES)


# ---- item 3: the board-file readers that ignored the drill offset -----------------

@pytest.mark.parametrize("kind", _OFFSETS)
@pytest.mark.parametrize("side, frot, own", _CASES, ids=_IDS)
def test_the_placement_reader_puts_the_copper_on_the_shape_and_the_node_on_the_hole(
        kind, side, frot, own):
    from silkroute.layout.authoring.pcb.board_craft_copper import in_pad
    from silkroute.layout.authoring.pcb.placement_board import _read_part
    text = _text(kind, side, frot, own)
    copper = _copper(text)["Q1"]
    doc = sexpr.loads(text)
    (fp,) = sexpr.find_all(doc, "footprint")
    part = _read_part(fp, {2: "C"}, {"C": 2})
    (pad,) = part.pads
    hole = file_pad_rect(parse_at(fp), (1.2, 0.3, frot + own), (0.0, 0.0))
    assert pad.at == pytest.approx((hole.cx, hole.cy), abs=1e-9)
    assert pad.local_at == (1.2, 0.3)
    assert pad.rect == pytest.approx(copper.rect.aabb(), abs=1e-9)
    assert part.to_world(*pad.copper_local_at) == pytest.approx(
        (copper.rect.cx, copper.rect.cy), abs=1e-9)
    # the core + radius form is centred on the same point
    assert ((pad.core[0] + pad.core[2]) / 2, (pad.core[1] + pad.core[3]) / 2) == pytest.approx(
        (copper.rect.cx, copper.rect.cy), abs=1e-9)
    # the pad-derived courtyard (no drawn one here) is round the copper
    if _quarter(own):
        x0, y0, x1, y1 = part.courtyard_local
        mid = part.to_world((x0 + x1) / 2, (y0 + y1) / 2)
        assert mid == pytest.approx((copper.rect.cx, copper.rect.cy), abs=1e-9)
        # a point on the copper's far end is in the pad; the mirror image of it
        # about the hole, which the box at the position held, is not
        board = SimpleNamespace(parts={"Q1": part})
        ox, oy = _PADS[kind][1]
        far = bound_point(copper.rect, ox, oy)
        assert in_pad(board, pad, far)
        assert not in_pad(board, pad, (2 * hole.cx - far[0], 2 * hole.cy - far[1]))


def bound_point(rect: PadRect, ox: float, oy: float) -> tuple[float, float]:
    """A point 0.05 mm inside ``rect``'s edge on the side its drill offset
    ``(ox, oy)`` (pad frame) pushed the shape towards."""
    u = math.copysign(rect.w / 2 - 0.05, ox) if ox else 0.0
    v = math.copysign(rect.h / 2 - 0.05, oy) if oy else 0.0
    probe = PadRect(rect.cx, rect.cy, 2 * abs(u), 2 * abs(v), rect.angle_deg)
    return max(probe.corners(), key=lambda p: -math.hypot(
        *(a - b for a, b in zip(rect.to_local(*p), (u, v), strict=True))))


def test_a_pad_without_an_offset_reads_as_before_in_the_placement_reader():
    from silkroute.layout.authoring.pcb.placement_board import _read_part
    plain = _fp("off_smd", "F", 90).replace(" (drill (offset 0.3 0.2))", "")
    (fp,) = sexpr.find_all(sexpr.loads(_board([plain])), "footprint")
    (pad,) = _read_part(fp, {2: "C"}, {"C": 2}).pads
    assert pad.shape_offset_local == (0.0, 0.0)
    assert pad.copper_local_at == pad.local_at
    cx, cy = pad.at
    assert pad.rect == (cx - 0.8, cy - 0.3, cx + 0.8, cy + 0.3)


@pytest.mark.parametrize("side, frot, own", _CASES, ids=_IDS)
def test_the_stencil_review_reads_the_aperture_over_the_copper(tmp_path, side, frot, own):
    from silkroute.analysis.analysis.stencil import _parse_board, _point_in_pad
    text = _text("off_smd", side, frot, own).replace(
        '(net 0 "")', '(layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n  (net 0 "")')
    pcb = tmp_path / "s.kicad_pcb"
    pcb.write_text(text)
    copper = _copper(text)["Q1"]
    (fp,) = _parse_board(pcb).footprints
    (pad,) = fp.pads
    assert pad.shape_offset_mm == (0.3, 0.2)
    assert pad.copper_at == pytest.approx((copper.rect.cx, copper.rect.cy), abs=1e-9)
    hole = file_pad_rect((*_AT, frot), (1.2, 0.3, frot + own), (0.0, 0.0))
    assert pad.world_at == pytest.approx((hole.cx, hole.cy), abs=1e-9)
    # a track end on each corner of the copper lands on the pad
    inset = PadRect(copper.rect.cx, copper.rect.cy, 0.58, 1.58, copper.rect.angle_deg)
    assert all(_point_in_pad(pad, x, y) for x, y in inset.corners())
    # … and the corners of the box at the position that are off the copper do not
    old = PadRect(hole.cx, hole.cy, 0.58, 1.58, copper.rect.angle_deg)
    off = [p for p in old.corners() if copper.rect.distance(*p) > 0.02]
    assert off and not any(_point_in_pad(pad, x, y) for x, y in off)


def test_the_stencil_review_measures_chip_span_and_panes_on_the_copper(tmp_path):
    from silkroute.analysis.analysis.stencil import (
        _check_window_pane,
        _parse_board,
        classify_chip_package,
    )
    from silkroute.core.authoring.board_spec import get_fab_profile
    pads = "\n".join(
        f'    (pad "{n}" smd rect (at {x} 0) (size 0.9 0.95) (drill (offset {ox} 0))'
        f' (layers "F.Cu" "F.Paste" "F.Mask") (net 2 "C"))'
        for n, x, ox in (("1", -0.4, -0.425), ("2", 0.4, 0.425)))
    big = ('    (pad "3" smd rect (at 0 6) (size 5 5) (drill (offset 1.5 0))'
           ' (layers "F.Cu" "F.Paste" "F.Mask") (net 2 "C"))')
    text = _board([
        '  (footprint "t:C" (layer "F.Cu") (at 30 30)\n'
        '    (property "Reference" "C1" (at 0 0) (layer "F.SilkS"))\n' + pads + ")",
        '  (footprint "t:U" (layer "F.Cu") (at 60 30 90)\n'
        '    (property "Reference" "U1" (at 0 0) (layer "F.SilkS"))\n'
        + big.replace("(at 0 6)", "(at 0 6 90)") + ")"]).replace(
            '(net 0 "")', '(layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n  (net 0 "")')
    pcb = tmp_path / "s.kicad_pcb"
    pcb.write_text(text)
    board = _parse_board(pcb)
    by_ref = {fp.ref: fp for fp in board.footprints}
    # a chip land pattern drawn with its positions 0.8 apart and its copper 1.65
    _package, span = classify_chip_package(by_ref["C1"].pads)
    assert span == pytest.approx(1.65 + 0.9, abs=1e-9)
    (pane,) = _check_window_pane(by_ref["U1"].pads[0], get_fab_profile("jlcpcb_2layer"))
    copper = _copper(text)["U1"]
    xs = [s["x"] for s in pane.detail["segments"]]
    ys = [s["y"] for s in pane.detail["segments"]]
    assert ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2) == pytest.approx(
        (copper.rect.cx, copper.rect.cy), abs=1e-3)


@pytest.mark.parametrize("side, frot, own", _CASES, ids=_IDS)
def test_the_panel_keep_off_is_the_pads_copper(side, frot, own):
    """``panelize._pad_rects`` turned the size by the FOOTPRINT's angle and
    ignored the drill offset; it is ``file_pad_rect`` now."""
    from silkroute.fab.authoring.panelize import _pad_rects
    text = _text("off_smd", side, frot, own)
    copper = _copper(text)["Q1"]
    (r,) = _pad_rects(SimpleNamespace(tree=sexpr.loads(text), bbox=(0.0, 0.0, 0.0, 0.0)))
    assert r.rect == pytest.approx(copper.rect.aabb(), abs=1e-9)
    assert (r.ref, r.number, r.layer) == ("Q1", "1", f"{side}.Cu")


@pytest.mark.parametrize("side, frot, own", _CASES, ids=_IDS)
def test_a_probe_lands_on_a_surface_pads_copper_and_a_through_pads_hole(
        tmp_path, side, frot, own):
    from silkroute.layout.authoring.pcb.dft import read_probe_geometry
    hole = file_pad_rect((*_AT, frot), (1.2, 0.3, frot + own), (0.0, 0.0))
    for kind, on_copper in (("off_smd", True), ("off_xy", False)):
        text = _text(kind, side, frot, own)
        pcb = tmp_path / f"{kind}.kicad_pcb"
        pcb.write_text(text)
        copper = _copper(text)["Q1"]
        (point,) = [p for p in read_probe_geometry(pcb).points if p.ref == "Q1"]
        want = (copper.rect.cx, copper.rect.cy) if on_copper else (hole.cx, hole.cy)
        assert point.at_mm == pytest.approx(want, abs=1e-9), kind
        assert math.dist(want, (hole.cx, hole.cy)) == pytest.approx(
            math.hypot(0.3, 0.2) if on_copper else 0.0, abs=1e-9)


def test_the_thermal_envelope_and_the_exposed_pad_are_where_the_metal_is(tmp_path):
    from silkroute.analysis.analysis.thermal_geometry import (
        _iter_pads,
        thermal_geometry_from_footprint,
    )
    mod = tmp_path / "EpProbe.kicad_mod"
    leads = "\n".join(
        f'  (pad "{n}" smd rect (at {x} {y}) (size 0.3 0.8) (layers "F.Cu" "F.Paste" "F.Mask"))'
        for n, (x, y) in enumerate(((-1, -3), (0, -3), (1, -3), (-1, 3), (0, 3), (1, 3)), 1))
    mod.write_text(
        '(footprint "EpProbe" (version 20241229) (generator "test") (layer "F.Cu")\n'
        '  (attr smd)\n' + leads + '\n'
        '  (pad "7" smd rect (at 0.5 0 90) (size 2 3) (drill (offset 0.4 -0.25))'
        ' (layers "F.Cu" "F.Mask"))\n)\n')
    geo = thermal_geometry_from_footprint(mod)
    assert geo.source == "exposed_pad"
    want = file_pad_rect((0.0, 0.0, 0.0), (0.5, 0.0, 90.0), (2.0, 3.0), (0.4, -0.25))
    assert tuple(geo.exposed_pad["at_mm"]) == pytest.approx((want.cx, want.cy), abs=1e-4)
    assert (want.cx, want.cy) == pytest.approx((0.25, -0.4), abs=1e-9)
    # a pad with no offset is yielded at its (at …), to the bit
    rows = {r[0]: r for r in _iter_pads(sexpr.load(mod))}
    assert rows["1"][3:5] == (-1.0, -3.0)


def test_the_board_side_thermal_envelope_uses_the_copper_centre():
    """``analyze_thermal`` builds the lead-frame envelope from the same tuples
    as the footprint reader: both from the copper's centre."""
    from tests.util.product_tree import product_files
    (path,) = [p for r, p in product_files().items()
               if str(r).endswith("analysis/thermal.py") and "silkroute" in str(p)]
    src = path.read_text()
    assert "p.world_at[0], p.world_at[1], p.layers" not in src
    assert "r.cx, r.cy, p.layers" in src
