"""SR-3503 — a pad's drill ``(offset …)`` and a trapezoid's ``rect_delta`` move copper.

``silkroute.core.pad_rect`` placed a pad's ``(size w h)`` rectangle at the
pad's ``(at …)``. Two pad forms that are not ``custom`` put copper elsewhere:

* ``(drill 0.3 (offset 0.4 0))`` — or ``(drill (offset …))`` on an SMD pad —
  moves the pad's SHAPE off its position by the offset, in the pad's frame.
  The hole stays at ``(at …)``;
* a ``trapezoid`` with ``(rect_delta dx dy)`` has one pair of sides ``delta / 2``
  longer at each corner than ``(size …)`` says.

The via pad guard (``recipes.hot_loop_drc._pad_short_filter``) and the audit
(``pcb.via_pad_shorts.via_pad_shorts``) read ``silkroute.core.pad_copper``,
which now centres the rectangle on the shape and reads a trapezoid as its four
corners. The other pad-box readers take the offset too.

The oracle is KiCad 10.0.0's DRC (``--all-track-errors``, a via-to-pad-only
clearance rule, 0.3 mm vias): ``_MEASURED`` is a slice of the ``actual`` gap it
reports round one pad per footprint — footprint at 0 / 90 / 180 / 270 / 45, on
F.Cu and B.Cu — with the gap the rectangle at the pad's position gave beside
it. ``test_the_reading_agrees_with_kicad_drc`` re-measures when kicad-cli is
present.
"""
from __future__ import annotations

import json
import math
import re
import subprocess

import pytest

from kicad_mcp.authoring.pcb.via_pad_shorts import via_pad_shorts
from kicad_mcp.authoring.recipes.hot_loop_drc import _pad_short_filter
from kicad_mcp.autorouter.dsn_si import FixedVia

VIA_MM = 0.3
_PAD_AT = (1.2, 0.3)          # footprint-local, in every hand probe below

#: The reading may sit this far on the unsafe side of DRC (a larger gap than
#: KiCad's) — the acceptance bound of SR-3503, and SR-3462's.
TOL_MM = 0.002

_TH = '(layers "*.Cu" "*.Mask")'
_PRIM = ('(options (clearance outline) (anchor rect)) (primitives (gr_poly (pts'
         ' (xy 0.2 -0.3) (xy 1.0 -0.3) (xy 1.0 0.5) (xy 0.2 0.5)) (width 0) (fill yes)))')

#: ``kind -> (pad text, drill offset, (size w h))``. ``{A}`` is the pad's
#: absolute angle token, ``{L}`` an SMD pad's layers.
_PADS = {
    "off_x": ('thru_hole rect (at 1.2 0.3{A}) (size 0.8 1.6) (drill 0.3 (offset 0.4 0)) '
              + _TH, (0.4, 0.0), (0.8, 1.6)),
    "off_xy": ('thru_hole rect (at 1.2 0.3{A}) (size 0.8 1.6) (drill 0.3 (offset 0.3 0.25)) '
               + _TH, (0.3, 0.25), (0.8, 1.6)),
    "off_smd": ('smd rect (at 1.2 0.3{A}) (size 0.6 1.6) (drill (offset 0.3 0.2)) {L}',
                (0.3, 0.2), (0.6, 1.6)),
    "off_oval": ('thru_hole oval (at 1.2 0.3{A}) (size 1.0 2.0) (drill 0.3 (offset 0 0.5)) '
                 + _TH, (0.0, 0.5), (1.0, 2.0)),
    "trap_dx": ('smd trapezoid (at 1.2 0.3{A}) (size 0.6 1.6) (rect_delta 0.4 0) {L}',
                (0.0, 0.0), (0.6, 1.6)),
    "trap_dx_neg": ('smd trapezoid (at 1.2 0.3{A}) (size 0.6 1.6) (rect_delta -0.4 0) {L}',
                    (0.0, 0.0), (0.6, 1.6)),
    "trap_dy": ('smd trapezoid (at 1.2 0.3{A}) (size 0.6 1.6) (rect_delta 0 0.4) {L}',
                (0.0, 0.0), (0.6, 1.6)),
    "trap_off": ('thru_hole trapezoid (at 1.2 0.3{A}) (size 0.8 1.6) (rect_delta 0 0.4)'
                 ' (drill 0.3 (offset 0.3 -0.2)) ' + _TH, (0.3, -0.2), (0.8, 1.6)),
    "custom_off": ('thru_hole custom (at 1.2 0.3{A}) (size 0.6 0.6)'
                   ' (drill 0.3 (offset 0.4 0.1)) ' + _TH + ' ' + _PRIM,
                   (0.4, 0.1), (0.6, 0.6)),
}
#: the kinds whose copper the reading has exactly (DRC to its four decimals);
#: an oval lies inside its rectangle, so there the reading is only a bound
_EXACT = [k for k in _PADS if k != "off_oval"]

#: ``(side, footprint rotation F)`` — the pad's file angle is ``F`` too
_CASES = [("F", 0), ("F", 90), ("F", 180), ("F", 270), ("F", 45),
          ("B", 0), ("B", 90), ("B", 180), ("B", 270), ("B", 45)]

#: the cases the live re-measurement runs (a DRC run is ~2 s)
_LIVE_CASES = [("F", 0), ("F", 90), ("F", 45), ("B", 180), ("B", 270), ("B", 45)]
_LIVE_KINDS = ["off_xy", "off_smd", "off_oval", "trap_dx", "trap_off", "custom_off"]

#: ``(kind, side, F, footprint at) -> [(via x, via y, DRC actual gap mm, the
#: gap the (size w h) rectangle at the pad's (at …) gave)]`` — KiCad 10.0.0.
_MEASURED = {
    ("off_x", "F", 0, (20, 20)): [
        (22.7954, 20.1954, 0.6454, 1.0454), (22.8688, 20.8917, 0.7188, 1.1188),
        (20.2053, 20.422, 0.8447, 0.4447)],
    ("off_x", "B", 90, (164, 92)): [
        (164.1954, 89.2046, 0.6454, 1.0454), (164.8917, 89.1312, 0.7188, 1.1188),
        (163.7083, 91.6688, 0.7188, 0.3188)],
    ("off_x", "F", 45, (68, 20)): [
        (70.2036, 18.4785, 0.484, 0.884), (69.7873, 18.1291, 0.4367, 0.8367),
        (68.2975, 19.1723, 0.2544, -0.1456)],
    ("off_xy", "F", 270, (176, 20)): [
        (174.3032, 22.303, 0.3817, 0.7722), (174.467, 22.1883, 0.1915, 0.5805),
        (176.5968, 20.697, 0.3817, -0.0086)],
    ("off_xy", "B", 180, (128, 104)): [
        (125.697, 102.3032, 0.3817, 0.7722), (125.8117, 102.467, 0.1915, 0.5805),
        (127.303, 104.5968, 0.3817, -0.0086)],
    ("off_xy", "B", 45, (152, 104)): [
        (154.8442, 103.2062, 0.5298, 0.8835), (154.7184, 103.9199, 0.3716, 0.7042),
        (152.0549, 103.4503, 0.5299, 0.2225)],
    ("off_smd", "F", 90, (56, 44)): [
        (57.6468, 41.697, 0.461, 0.8215), (57.483, 41.8117, 0.2793, 0.6377),
        (55.3532, 43.303, 0.461, 0.1005)],
    ("off_smd", "B", 0, (176, 116)): [
        (178.303, 117.6468, 0.461, 0.8215), (178.1883, 117.483, 0.2793, 0.6377),
        (176.697, 115.3532, 0.461, 0.1005)],
    ("off_smd", "B", 270, (44, 128)): [
        (42.3532, 130.303, 0.461, 0.8215), (42.517, 130.1883, 0.2793, 0.6377),
        (44.6468, 128.697, 0.461, 0.1005)],
    ("off_oval", "F", 0, (92, 32)): [
        (93.3089, 34.0452, 0.1031, 0.5952), (93.322, 34.1947, 0.253, 0.7447),
        (93.0606, 31.2061, 0.4527, -0.0561)],
    ("off_oval", "B", 90, (68, 116)): [
        (70.0452, 114.6911, 0.1031, 0.5952), (70.1947, 114.678, 0.253, 0.7447),
        (67.2061, 114.9394, 0.4527, -0.0561)],
    ("off_oval", "F", 45, (140, 32)): [
        (142.1312, 32.7411, 0.1126, 0.581), (142.2172, 32.864, 0.2618, 0.7287),
        (139.9641, 31.041, 0.493, -0.1026)],
    ("trap_dx", "F", 270, (140, 44)): [
        (141.0947, 45.078, 0.283, 0.4447), (138.4312, 44.6083, 0.2467, 0.4021),
        (140.7876, 45.7071, 0.3706, 0.2044)],
    ("trap_dx", "B", 180, (92, 128)): [
        (90.922, 129.0947, 0.283, 0.4447), (91.3917, 126.4312, 0.2467, 0.4021),
        (90.2929, 128.7876, 0.3706, 0.2044)],
    ("trap_dx", "B", 45, (116, 128)): [
        (117.8637, 128.5104, 0.233, 0.4287), (115.7918, 126.7719, 0.2128, 0.3957),
        (118.0123, 127.8074, 0.2046, 0.0459)],
    ("trap_dx_neg", "F", 90, (176, 44)): [
        (177.6947, 42.678, 0.283, 0.4447), (175.0312, 42.2083, 0.2467, 0.4021),
        (177.3876, 43.3071, 0.3706, 0.2044)],
    ("trap_dx_neg", "B", 0, (128, 128)): [
        (129.322, 129.6947, 0.283, 0.4447), (129.7917, 127.0312, 0.2467, 0.4021),
        (128.6929, 129.3876, 0.3706, 0.2044)],
    ("trap_dx_neg", "B", 270, (164, 128)): [
        (162.3053, 129.322, 0.283, 0.4447), (164.9688, 129.7917, 0.2467, 0.4021),
        (162.6124, 128.6929, 0.3706, 0.2044)],
    ("trap_dy", "F", 0, (56, 56)): [
        (56.0532, 57.103, 0.4968, 0.6968), (56.217, 56.9883, 0.3457, 0.533),
        (56.5977, 55.4399, 0.3519, 0.1582)],
    ("trap_dy", "B", 90, (32, 140)): [
        (33.103, 139.9468, 0.4968, 0.6968), (32.9883, 139.783, 0.3457, 0.533),
        (31.4399, 139.4023, 0.3519, 0.1582)],
    ("trap_dy", "F", 45, (104, 56)): [
        (106.2561, 55.259, 0.2702, 0.4693), (106.4553, 55.2416, 0.4311, 0.6289),
        (104.9561, 54.1682, 0.5302, 0.3362)],
    ("trap_off", "F", 270, (104, 68)): [
        (103.3083, 70.7688, 0.5494, 1.0188), (103.3929, 70.5876, 0.3941, 0.8376),
        (104.4917, 68.2312, 0.8364, 0.4188)],
    ("trap_off", "B", 180, (56, 152)): [
        (53.2312, 151.3083, 0.5494, 1.0188), (53.4124, 151.3929, 0.3941, 0.8376),
        (55.7688, 152.4917, 0.8364, 0.4188)],
    ("trap_off", "B", 45, (80, 152)): [
        (82.3268, 150.9055, 0.1705, 0.6692), (82.526, 150.888, 0.3329, 0.8225),
        (80.0854, 151.1016, 0.406, -0.0216)],
    ("custom_off", "F", 90, (32, 80)): [
        (31.8838, 77.6628, 0.0662, 0.6952), (33.1372, 77.8838, 0.0872, 0.6675),
        (32.0196, 79.2157, 0.3719, -0.0343)],
    ("custom_off", "B", 0, (152, 152)): [
        (154.3372, 151.8838, 0.0662, 0.6952), (154.1162, 153.1372, 0.0872, 0.6675),
        (152.7843, 152.0196, 0.3719, -0.0343)],
    ("custom_off", "B", 270, (20, 164)): [
        (20.1162, 166.3372, 0.0662, 0.6952), (18.8628, 166.1162, 0.0872, 0.6675),
        (19.9804, 164.7843, 0.3719, -0.0343)],
}


def _tok(angle: float) -> str:
    return "" if not angle % 360 else f" {angle % 360:g}"


def _board(footprints: list[str], vias: list[str] = ()) -> str:
    return ('(kicad_pcb (version 20241229) (generator "test")\n'
            '  (net 0 "") (net 1 "A") (net 2 "C")\n'
            + "\n".join(footprints) + "\n" + "\n".join(vias) + "\n)\n")


def _footprint(ref: str, at, side: str, frot: float, kind: str) -> str:
    """One footprint with ONE pad of ``kind`` on net C at local ``_PAD_AT``."""
    body = (_PADS[kind][0].replace("{A}", _tok(frot))
            .replace("{L}", f'(layers "{side}.Cu" "{side}.Mask")'))
    return (f'  (footprint "t:{kind}" (layer "{side}.Cu") (at {at[0]} {at[1]}{_tok(frot)})\n'
            f'    (property "Reference" "{ref}" (at 0 0) (layer "{side}.SilkS") (hide yes)\n'
            f'      (effects (font (size 1 1) (thickness 0.15))))\n'
            f'    (pad "1" {body} (net 2 "C")))')


#: A far-away pad on net A, so the audit can name net 1.
_NET_A_PAD = ('  (footprint "t:P" (layer "F.Cu") (at 150 150)\n'
              '    (property "Reference" "Q999" (at 0 0) (layer "F.SilkS")\n'
              '      (effects (font (size 1 1) (thickness 0.15))))\n'
              '    (pad "1" smd rect (at 0 0) (size 0.5 0.5)'
              ' (layers "F.Cu" "F.Mask") (net 1 "A")))')


def _via(x: float, y: float, net_id: int = 1) -> str:
    return (f'  (via (at {x} {y}) (size {VIA_MM}) (drill 0.15)'
            f' (layers "F.Cu" "B.Cu") (net {net_id}))')


def _copper(text: str) -> dict:
    """``{reference: PadCopper}`` of a one-pad-per-footprint board text."""
    from silkroute.core import sexpr
    from silkroute.core.pad_copper import iter_file_pad_copper
    out = {}
    for fp, _pad, copper in iter_file_pad_copper(sexpr.loads(text)):
        ref = next(str(c[2]).strip('"') for c in fp
                   if isinstance(c, list) and sexpr.tag_of(c) == "property")
        out[ref] = copper
    return out


def _to_board(at, frot: float, u: float, v: float, origin=(0.0, 0.0)):
    """A point ``(u, v)`` of the pad's own frame in board mm, by the file's
    transform written out here: the footprint's angle places the pad, the
    pad's (the same angle in these probes) turns its frame. ``origin`` is the
    frame's origin in that frame's own axes — the drill offset for a point
    given relative to the SHAPE."""
    t = math.radians(-frot)
    c, s = math.cos(t), math.sin(t)
    px, py = _PAD_AT
    u, v = u + origin[0], v + origin[1]
    return (round(at[0] + (px + u) * c - (py + v) * s, 6),
            round(at[1] + (px + u) * s + (py + v) * c, 6))


def _flat(points) -> list[float]:
    """Corner list -> flat floats (pytest 9 refuses a nested ``approx``)."""
    return [c for p in points for c in p]


def _old_gap(at, frot: float, kind: str, x: float, y: float) -> float:
    """The gap the reading before SR-3503 gave: ring edge to the ``(size w h)``
    rectangle centred on the pad's ``(at …)``."""
    from silkroute.core.pad_rect import file_pad_rect
    rect = file_pad_rect((at[0], at[1], frot), (*_PAD_AT, frot), _PADS[kind][2])
    return rect.distance(x, y) - VIA_MM / 2


# ---- the reading against the oracle ------------------------------------------

@pytest.mark.parametrize("key", list(_MEASURED),
                         ids=lambda k: f"{k[0]}-{k[1]}-F{k[2]}")
def test_the_copper_reading_matches_kicads_measured_gap(key):
    kind, side, frot, at = key
    copper = _copper(_board([_footprint("Q1", at, side, frot, kind)]))["Q1"]
    for vx, vy, actual, rect_gap in _MEASURED[key]:
        gap = copper.distance(vx, vy) - VIA_MM / 2
        assert gap <= actual + TOL_MM, (key, vx, vy)         # never looser than DRC
        if kind in _EXACT:
            assert gap == pytest.approx(actual, abs=2e-4), (key, vx, vy)
        else:
            assert gap >= actual - 0.25, (key, vx, vy)       # the oval's round ends
        # the stored fourth column is the rectangle at the pad's position
        assert _old_gap(at, frot, kind, vx, vy) == pytest.approx(rect_gap, abs=1e-4)


def test_the_rectangle_at_the_pad_position_overstates_the_gap():
    """The defect, in the stored measurements: on these pads the rectangle at
    ``(at …)`` claims up to the whole offset (0.4 mm), or ``rect_delta / 2``
    (0.2 mm), MORE gap than KiCad measures."""
    worst = {}
    for (kind, *_rest), rows in _MEASURED.items():
        for _x, _y, actual, rect_gap in rows:
            worst[kind] = max(worst.get(kind, 0.0), rect_gap - actual)
    assert set(worst) == set(_PADS)
    assert worst["off_x"] == pytest.approx(0.4, abs=1e-3)
    assert worst["off_xy"] > 0.35 and worst["off_smd"] > 0.3 and worst["off_oval"] > 0.3
    assert worst["trap_dx"] > 0.15 and worst["trap_dx_neg"] > 0.15
    assert worst["trap_dy"] == pytest.approx(0.2, abs=1e-3)
    assert worst["trap_off"] > 0.4 and worst["custom_off"] > 0.3


@pytest.mark.parametrize("side, frot", _CASES)
@pytest.mark.parametrize("kind", ["off_x", "off_xy", "off_smd", "off_oval"])
def test_the_rectangle_is_centred_on_the_shape_not_the_hole(kind, side, frot):
    """centre = pad position + R(-A)·offset, at every footprint angle, on both
    sides (a back-side footprint is stored already mirrored: nothing negated).
    Size and angle are the file's."""
    at = (40.0, 60.0)
    _text, offset, size = _PADS[kind]
    copper = _copper(_board([_footprint("Q1", at, side, frot, kind)]))["Q1"]
    assert (copper.rect.cx, copper.rect.cy) == pytest.approx(
        _to_board(at, frot, *offset), abs=1e-6)
    assert (copper.rect.w, copper.rect.h, copper.rect.angle_deg) == (*size, frot)
    assert not copper.outline and not copper.is_custom
    # the hole — the pad's position — is not the copper's centre
    hole = _to_board(at, frot, 0.0, 0.0)
    assert math.dist(hole, (copper.rect.cx, copper.rect.cy)) == pytest.approx(
        math.hypot(*offset), abs=1e-6)


@pytest.mark.parametrize("side, frot", _CASES)
@pytest.mark.parametrize("kind, corners", [
    # (rect_delta 0.4 0) on (size 0.6 1.6): the left side is 2.0 long, the right 1.2
    ("trap_dx", [(-0.3, -1.0), (0.3, -0.6), (0.3, 0.6), (-0.3, 1.0)]),
    ("trap_dx_neg", [(-0.3, -0.6), (0.3, -1.0), (0.3, 1.0), (-0.3, 0.6)]),
    # (rect_delta 0 0.4): the bottom side is 1.0 wide, the top 0.2
    ("trap_dy", [(-0.1, -0.8), (0.1, -0.8), (0.5, 0.8), (-0.5, 0.8)]),
    # (size 0.8 1.6) (rect_delta 0 0.4), laid round the offset shape centre
    ("trap_off", [(-0.2, -0.8), (0.2, -0.8), (0.6, 0.8), (-0.6, 0.8)]),
])
def test_a_trapezoid_is_its_four_corners(kind, corners, side, frot):
    at = (40.0, 60.0)
    offset = _PADS[kind][1]
    copper = _copper(_board([_footprint("Q1", at, side, frot, kind)]))["Q1"]
    assert copper.shape == "trapezoid" and len(copper.outline) == 4
    for got, (u, v) in zip(copper.outline, corners, strict=True):
        assert got == pytest.approx(_to_board(at, frot, u, v, offset), abs=1e-6)
    # each corner is ON the copper; the size rectangle puts the wide ones outside
    outside = 0
    for x, y in copper.outline:
        assert copper.distance(x, y) == pytest.approx(0.0, abs=1e-9)
        assert copper.within_reach(x, y, 1e-9)
        outside += copper.rect.distance(x, y) > 0.19
    assert outside == 2


# ---- what did not move --------------------------------------------------------

@pytest.mark.parametrize("pad", [
    'smd rect (at 1.2 0.3{A}) (size 0.6 1.6) {L}',
    'smd roundrect (at 1.2 0.3{A}) (size 0.6 1.6) {L} (roundrect_rratio 0.25)',
    'smd oval (at 1.2 0.3{A}) (size 0.6 1.6) {L}',
    'smd circle (at 1.2 0.3{A}) (size 0.6 0.6) {L}',
    'smd trapezoid (at 1.2 0.3{A}) (size 0.6 1.6) {L}',
    'smd trapezoid (at 1.2 0.3{A}) (size 0.6 1.6) (rect_delta 0 0) {L}',
    'thru_hole rect (at 1.2 0.3{A}) (size 0.8 1.6) (drill 0.3) ' + _TH,
    'thru_hole rect (at 1.2 0.3{A}) (size 0.8 1.6) (drill 0.3 (offset 0 0)) ' + _TH,
    'thru_hole oval (at 1.2 0.3{A}) (size 0.8 1.6) (drill oval 0.3 0.6) ' + _TH,
    'smd custom (at 1.2 0.3{A}) (size 0.6 0.6) {L} ' + _PRIM,
])
def test_a_pad_without_offset_or_delta_reads_as_before(pad):
    """No drill offset, no ``rect_delta``: the rectangle is the one at the
    pad's position and the distances are its own — bit for bit. A custom pad's
    primitives stay where SR-3462 put them."""
    from silkroute.core import sexpr
    from silkroute.core.copper_geometry import pad_primitive_shapes
    from silkroute.core.pad_copper import iter_file_pad_copper
    from silkroute.core.pad_rect import file_pad_rect, parse_at
    fps = []
    for i, (side, frot) in enumerate(_CASES):
        body = pad.replace("{A}", _tok(frot)).replace(
            "{L}", f'(layers "{side}.Cu" "{side}.Mask")')
        fps.append(f'  (footprint "t:P" (layer "{side}.Cu") (at {20 + 10 * i} 20{_tok(frot)})\n'
                   f'    (pad "1" {body} (net 2 "C")))')
    seen = 0
    for fp, node, copper in iter_file_pad_copper(sexpr.loads(_board(fps))):
        size = sexpr.first(node, "size")
        rect = file_pad_rect(parse_at(fp), parse_at(node), (float(size[1]), float(size[2])))
        assert copper.rect == rect and copper.outline == ()
        if copper.is_custom:
            # the primitives are laid round the pad's position, as in SR-3462
            assert copper.primitives == tuple(pad_primitive_shapes(node, parse_at(fp))[0])
            assert len(copper.primitives) == 1
            (pts,) = copper.primitives[0].args
            px, py = float(sexpr.first(node, "at")[1]), float(sexpr.first(node, "at")[2])
            fx, fy, frot = parse_at(fp)
            t = math.radians(-frot)
            want = (fx + (px + 0.2) * math.cos(t) - (py - 0.3) * math.sin(t),
                    fy + (px + 0.2) * math.sin(t) + (py - 0.3) * math.cos(t))
            assert pts[0] == pytest.approx(want, abs=1e-9)
        else:
            for i in range(36):
                for dist in (0.1, 0.5, 0.9, 1.4):
                    t = math.radians(10 * i + 3)
                    x, y = rect.cx + dist * math.cos(t), rect.cy + dist * math.sin(t)
                    assert copper.distance(x, y) == rect.distance(x, y)
                    for reach in (0.15, 0.35, 0.5):
                        assert copper.within_reach(x, y, reach) == rect.within_reach(x, y, reach)
        seen += 1
    assert seen == len(_CASES)


def test_pad_shape_offset_reads_every_form_of_the_drill_node():
    from silkroute.core import sexpr
    from silkroute.core.pad_rect import pad_shape_offset
    for text, want in [
            ('(pad "1" smd rect (at 0 0) (size 1 1))', (0.0, 0.0)),
            ('(pad "1" thru_hole rect (at 0 0) (size 1 1) (drill 0.3))', (0.0, 0.0)),
            ('(pad "1" thru_hole rect (at 0 0) (size 1 1) (drill 0.3 (offset 0.4 0)))',
             (0.4, 0.0)),
            ('(pad "1" thru_hole oval (at 0 0) (size 1 1) (drill oval 0.3 0.6 (offset 0 -0.25)))',
             (0.0, -0.25)),
            ('(pad "1" smd rect (at 0 0) (size 1 1) (drill (offset -0.141421 0.2)))',
             (-0.141421, 0.2))]:
        assert pad_shape_offset(sexpr.loads(text)) == want, text


# ---- the guard and the audit -------------------------------------------------

@pytest.mark.parametrize("key", [k for k in _MEASURED if k[0] in _EXACT],
                         ids=lambda k: f"{k[0]}-{k[1]}-F{k[2]}")
def test_pad_guard_refuses_inside_kicads_gap_and_reports_it(tmp_path, key):
    """At a clearance just above DRC's measured gap the via is refused and the
    reported ``gap_mm`` is DRC's; just below it the via is kept. With the
    rectangle at the pad's position the first was KEPT wherever the fourth
    column is larger, and the second REFUSED wherever it is smaller."""
    kind, side, frot, at = key
    pcb = tmp_path / "guard.kicad_pcb"
    pcb.write_text(_board([_footprint("Q1", at, side, frot, kind)]))
    for vx, vy, actual, _rect_gap in _MEASURED[key]:
        via = FixedVia(net="A", at_mm=(vx, vy))
        declined: list = []
        assert _pad_short_filter(pcb, [via], via_size_mm=VIA_MM,
                                 clearance_mm=actual + 0.01, declined=declined) == []
        assert declined[0]["conflicts"][0]["pad"] == "Q1.1"
        assert declined[0]["conflicts"][0]["gap_mm"] == pytest.approx(actual, abs=TOL_MM)
        assert _pad_short_filter(pcb, [via], via_size_mm=VIA_MM,
                                 clearance_mm=actual - 0.01) == [via]
        # its own net's pad is not an obstacle
        own = FixedVia(net="C", at_mm=(vx, vy))
        assert _pad_short_filter(pcb, [own], via_size_mm=VIA_MM,
                                 clearance_mm=actual + 0.01) == [own]


#: ``kind -> (a point ON the copper the old rectangle cleared, the old gap
#: there; a point the old rectangle covered that is clear copper-free board,
#: the true gap there)`` — pad frame, relative to the pad's POSITION.
_MOVED = {
    # shape spans x 0 .. 0.8: (0.7, 0) is on it, 0.3 mm outside the old box;
    # (-0.3, 0) was inside the old box and is 0.3 mm off the copper
    "off_x": ((0.7, 0.0), 0.15, (-0.3, 0.0), 0.15),
    # shape spans x 0 .. 0.6, y -0.6 .. 1.0; the old box x -0.3 .. 0.3
    "off_smd": ((0.55, 0.0), 0.1, (-0.25, 0.0), 0.1),
    # the long left side reaches y = -1.0; the old box stopped at -0.8
    "trap_dx": ((-0.29, -0.97), 0.02, None, None),
    "trap_dy": ((0.48, 0.78), 0.03, None, None),
}


@pytest.mark.parametrize("side, frot", _CASES)
@pytest.mark.parametrize("kind", list(_MOVED))
def test_a_via_on_the_moved_copper_is_refused_and_audited(tmp_path, kind, side, frot):
    """A via centred on copper that lies outside the rectangle at the pad's
    position: the guard kept it (the old gap is positive) and the audit said
    nothing. Both now see it. And where the offset VACATED the old rectangle, a
    via the guard refused and the audit reported is clear, and is kept."""
    at = (100, 100)
    on_uv, old_on_gap, off_uv, true_off_gap = _MOVED[kind]
    on = _to_board(at, frot, *on_uv)
    vias = [_via(*on)]
    if off_uv is not None:
        off = _to_board(at, frot, *off_uv)
        vias.append(_via(*off))
    pcb = tmp_path / "moved.kicad_pcb"
    pcb.write_text(_board([_footprint("Q1", at, side, frot, kind), _NET_A_PAD], vias))
    copper = _copper(pcb.read_text())["Q1"]
    assert _old_gap(at, frot, kind, *on) == pytest.approx(old_on_gap, abs=1e-6)
    assert old_on_gap > 0 and copper.distance(*on) == 0.0
    v_on = FixedVia(net="A", at_mm=on)
    declined: list = []
    # a clearance the old gap passed
    assert _pad_short_filter(pcb, [v_on], via_size_mm=VIA_MM,
                             clearance_mm=old_on_gap - 0.01, declined=declined) == []
    assert declined[0]["conflicts"] == [{"pad": "Q1.1", "net": "C", "gap_mm": -0.15}]
    assert via_pad_shorts(pcb) == [("Q1.1", "C", "A")]
    assert via_pad_shorts(pcb.read_text()) == [("Q1.1", "C", "A")]
    if off_uv is not None:
        assert _old_gap(at, frot, kind, *off) == pytest.approx(-0.15, abs=1e-6)
        assert copper.distance(*off) - VIA_MM / 2 == pytest.approx(true_off_gap, abs=1e-6)
        v_off = FixedVia(net="A", at_mm=off)
        assert _pad_short_filter(pcb, [v_off], via_size_mm=VIA_MM,
                                 clearance_mm=true_off_gap - 0.01) == [v_off]
        assert _pad_short_filter(pcb, [v_off], via_size_mm=VIA_MM,
                                 clearance_mm=true_off_gap + 0.01) == []


def test_the_filter_and_the_audit_agree_round_an_offset_and_a_trapezoid_pad(tmp_path):
    """One rule, two callers: the audit reports exactly the vias the filter
    refuses at zero clearance."""
    for kind in ("off_xy", "trap_off", "trap_dx", "custom_off"):
        for n, (side, frot) in enumerate(_CASES):
            at = (100.0, 100.0)
            fp = _footprint("Q1", at, side, frot, kind)
            pts = [_to_board(at, frot, 0.1 * i - 1.5, 0.13 * j - 1.6)
                   for i in range(0, 31, 2) for j in range(0, 26, 2)]
            pcb = tmp_path / f"{kind}{n}.kicad_pcb"
            pcb.write_text(_board([fp, _NET_A_PAD]))
            vias = [FixedVia(net="A", at_mm=p) for p in pts]
            kept = _pad_short_filter(pcb, vias, via_size_mm=VIA_MM, clearance_mm=0.0)
            refused = {v.at_mm for v in vias} - {v.at_mm for v in kept}
            assert 5 < len(refused) < len(pts) - 5, (kind, side, frot)
            for p in pts:
                one = tmp_path / "one.kicad_pcb"
                one.write_text(_board([fp, _NET_A_PAD], [_via(*p)]))
                assert bool(via_pad_shorts(one)) == (p in refused), (kind, side, frot, p)


# ---- live re-measurement -------------------------------------------------------

def _drc_via_pad_gaps(cli, work, footprints, vias) -> list[tuple[str, float, float, float]]:
    """``(pad's footprint ref, via x, via y, DRC actual gap)`` for every via-to-pad
    clearance violation KiCad reports on the probe board, under a 2.5 mm
    via-to-pad-only rule. A through-hole pad is reported once per copper
    layer: the smallest is kept."""
    work.mkdir(parents=True, exist_ok=True)
    pcb = work / "probe.kicad_pcb"
    pcb.write_text(_board(footprints, vias))
    (work / "probe.kicad_pro").write_text("{}")
    (work / "probe.kicad_dru").write_text(
        "(version 1)\n(rule wide (condition \"A.Type == 'Via' && B.Type == 'Pad'\")"
        " (constraint clearance (min 2.5mm)))\n")
    report = work / "drc.json"
    subprocess.run([str(cli), "pcb", "drc", "--format", "json", "--severity-all",
                    "--all-track-errors", "--units", "mm", "-o", str(report), str(pcb)],
                   capture_output=True, timeout=300, check=False)
    violations = json.loads(report.read_text())["violations"]
    assert not [v for v in violations if v["type"] == "padstack_invalid"]
    rows = [v for v in violations if v["type"] == "clearance"]
    # KiCad stops reporting a violation type near 199 rows
    assert len(rows) < 190, len(rows)
    out: dict = {}
    for v in rows:
        pad = next((i for i in v["items"] if " of Q" in i["description"]), None)
        via = next((i for i in v["items"] if i["description"].startswith("Via")), None)
        if pad is None or via is None:
            continue
        key = (re.search(r"of (Q\d+)", pad["description"]).group(1),
               via["pos"]["x"], via["pos"]["y"])
        actual = float(re.search(r"actual ([\d.]+) mm", v["description"]).group(1))
        out[key] = min(actual, out.get(key, 9.0))
    return [(*k, a) for k, a in out.items()]


def test_the_reading_agrees_with_kicad_drc(tmp_path):
    """Live re-measurement: six pad forms x six cases, through KiCad's DRC,
    against the product reader (ten runs). Skips without kicad-cli.

    Vias go round the SHAPE's centre as this file computes it. Each DRC run
    holds few enough via/pad pairs to stay under KiCad's report cap (a
    through-hole pad gives a row per copper layer), and no two vias touch: a
    via whose ring is on the pad takes the pad's net in KiCad's DRC, and so
    would any via overlapping it. Every pair is accounted for: a measured gap,
    or silence where the ring is on the copper."""
    from kicad_mcp.cli import find_kicad_cli
    try:
        cli = find_kicad_cli()
    except (OSError, RuntimeError):
        pytest.skip("kicad-cli not found — the DRC oracle is unavailable")
    seen: dict[str, int] = {}
    worst_over = worst_under = 0.0
    overstated = shorted = 0
    for kind in _LIVE_KINDS:
        text, offset, _size = _PADS[kind]
        ats = {f"Q{n}": ((20 + 10 * n, 20), side, frot)
               for n, (side, frot) in enumerate(_LIVE_CASES)}
        footprints = [_footprint(ref, at, side, frot, kind)
                      for ref, (at, side, frot) in ats.items()]
        coppers = _copper(_board(footprints))
        runs: list[dict] = [{} for _ in range(2 if "thru_hole" in text else 1)]
        for n, (ref, (at, _side, frot)) in enumerate(ats.items()):
            cx, cy = _to_board(at, frot, *offset)
            for radius, phase in ((1.3, 10), (1.75, 25)):
                for k in range(12):
                    t = math.radians(30 * k + phase)
                    run = runs[n % len(runs)]
                    run[round(cx + radius * math.cos(t), 4),
                        round(cy + radius * math.sin(t), 4)] = ref
        seen[kind] = 0
        for i, unreported in enumerate(runs):
            rows = _drc_via_pad_gaps(cli, tmp_path / f"{kind}{i}", footprints,
                                     [_via(*at) for at in unreported])
            for ref, x, y, actual in rows:
                at, _side, frot = ats[ref]
                copper = coppers[ref]
                gap = copper.distance(x, y) - VIA_MM / 2
                unreported.pop((round(x, 4), round(y, 4)))
                assert gap <= actual + TOL_MM, (kind, ref, x, y)
                if kind in _EXACT:
                    assert gap == pytest.approx(actual, abs=2e-4), (kind, ref, x, y)
                worst_over = max(worst_over, gap - actual)
                worst_under = max(worst_under, actual - gap)
                overstated += _old_gap(at, frot, kind, x, y) > actual + 0.05
            seen[kind] += len(rows)
            # A pair DRC says nothing about is a ring ON the copper (SR-1324)
            for at, ref in unreported.items():
                assert coppers[ref].distance(*at) - VIA_MM / 2 <= TOL_MM, (kind, ref, at)
            shorted += len(unreported)
    assert min(seen.values()) >= 120, seen
    assert sum(seen.values()) + shorted == len(_LIVE_KINDS) * len(_LIVE_CASES) * 24
    assert shorted <= 12, shorted
    assert overstated > 300, overstated
    print(f"\nSR-3503 live: {sum(seen.values())} via/pad pairs; reading above DRC by at "
          f"most {worst_over:.5f} mm, below by at most {worst_under:.5f} mm; the "
          f"rectangle at the pad position > DRC + 0.05 mm on {overstated}; {shorted} "
          f"rings on copper, unreported by DRC")


# ---- the other readers of a pad's box -----------------------------------------

def _one_pad_board(kind: str, side: str = "F", frot: float = 90, at=(40.0, 60.0)) -> str:
    return _board([_footprint("Q1", at, side, frot, kind)])


def test_the_copper_layer_reader_and_pad_copper_place_a_custom_pads_primitives_alike(tmp_path):
    """``read_board_copper`` drew a custom pad's primitives round the pad's
    position while its anchor went to the offset shape centre. KiCad moves
    both (DRC-measured: ``custom_off`` in ``_MEASURED``)."""
    from silkroute.core.copper_geometry import read_board_copper
    for side, frot in _CASES:
        at = (40.0, 60.0)
        pcb = tmp_path / "c.kicad_pcb"
        # the layer reader takes its copper layers from the board's table
        pcb.write_text(_one_pad_board("custom_off", side, frot, at).replace(
            '(net 0 "")', '(layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n  (net 0 "")'))
        copper = _copper(pcb.read_text())["Q1"]
        (poly,) = copper.primitives
        want = [_to_board(at, frot, u, v, (0.4, 0.1))
                for u, v in ((0.2, -0.3), (1.0, -0.3), (1.0, 0.5), (0.2, 0.5))]
        assert _flat(poly.args[0]) == pytest.approx(_flat(want), abs=1e-6)
        layer = read_board_copper(pcb).shapes["F.Cu"]["pads"]
        polys = [s for s in layer if s.op == "poly"]
        assert [list(s.args[0]) for s in polys] == [list(poly.args[0])]
        (anchor,) = [s for s in layer if s.op == "rrect"]
        assert anchor.args[:2] == pytest.approx((copper.rect.cx, copper.rect.cy))


@pytest.mark.parametrize("side, frot", _CASES)
def test_parsed_pads_carry_the_offset_and_pad_rect_of_applies_it(side, frot):
    """``pdn_parse``'s pad keeps ``world_at`` at the pad's position (the hole,
    where a net lands) and records the offset; ``pad_rect_of`` — the thermal
    extent, the antenna boxes, the openEMS port boxes — is the copper's box."""
    from silkroute.core import sexpr
    from silkroute.core.analysis.pdn_parse import _parse_pads, pad_rect_of
    at = (40.0, 60.0)
    for kind in ("off_xy", "off_smd"):
        doc = sexpr.loads(_one_pad_board(kind, side, frot, at))
        pad = _parse_pads(doc)[("Q1", "1")]
        assert pad.world_at == pytest.approx(_to_board(at, frot, 0.0, 0.0), abs=1e-6)
        assert pad.shape_offset_mm == _PADS[kind][1]
        copper = _copper(_one_pad_board(kind, side, frot, at))["Q1"]
        rect = pad_rect_of(pad)
        assert (rect.cx, rect.cy) == pytest.approx((copper.rect.cx, copper.rect.cy), abs=1e-9)
        assert rect.aabb() == pytest.approx(copper.rect.aabb(), abs=1e-9)
    # no offset: the same PadRect as before, to the bit
    from silkroute.core.pad_rect import PadRect
    plain = (f'  (footprint "t:P" (layer "{side}.Cu") (at 40 60{_tok(frot)})\n'
             f'    (property "Reference" "Q1" (at 0 0) (layer "F.SilkS"))\n'
             f'    (pad "1" smd rect (at 1.2 0.3{_tok(frot)}) (size 0.6 1.6)'
             f' (layers "{side}.Cu") (net 2 "C")))')
    doc = sexpr.loads(_board([plain]))
    pad = _parse_pads(doc)[("Q1", "1")]
    assert pad.shape_offset_mm == (0.0, 0.0)
    assert pad_rect_of(pad) == PadRect(*pad.world_at, 0.6, 1.6, float(frot))


def test_a_pad_shaped_object_without_the_field_reads_as_before():
    """``pad_rect_of`` takes any pad-shaped object (``analysis.stencil``'s, a
    test double): one with no ``shape_offset_mm`` is the rectangle at
    ``world_at``."""
    from types import SimpleNamespace

    from silkroute.core.analysis.pdn_parse import pad_rect_of
    from silkroute.core.pad_rect import PadRect
    pad = SimpleNamespace(world_at=(3.0, 4.0), size_mm=(0.6, 1.6), rot_deg=90.0)
    assert pad_rect_of(pad) == PadRect(3.0, 4.0, 0.6, 1.6, 90.0)


@pytest.mark.parametrize("side, frot", _CASES)
def test_the_3d_hull_the_silk_audit_and_the_ground_truth_polygon_follow_the_copper(
        tmp_path, side, frot):
    from silkroute.core import sexpr
    from silkroute.layout.authoring.pcb.orientation_audit import _read_parts
    from silkroute.parts.threed.heights import iter_pcb_footprints

    from kicad_mcp.authoring.recipes.ground_truth_runner import pad_world_poly, parse_pcb
    at = (40.0, 60.0)
    for kind in ("off_xy", "off_smd"):
        text = _one_pad_board(kind, side, frot, at)
        copper = _copper(text)["Q1"]
        box = copper.rect.aabb()
        # 3D hull: the pads' box in the footprint frame, turned to the board
        pcb = tmp_path / f"{kind}.kicad_pcb"
        pcb.write_text(text)
        (rec,) = iter_pcb_footprints(pcb)
        assert rec.world_bbox() == pytest.approx(box, abs=1e-6)
        # the silk-over-pad audit's pad boxes
        (part,) = _read_parts(sexpr, sexpr.loads(text))
        (pad_box,) = part["pads_world"]
        assert pad_box == pytest.approx(box, abs=1e-6)
        # the recipe grader's pad polygon
        parsed = parse_pcb(text)
        fp = parsed["footprints"]["Q1"]
        assert fp["pads"][0]["offset"] == _PADS[kind][1]
        assert _flat(pad_world_poly(fp, fp["pads"][0])) == pytest.approx(
            _flat(copper.rect.corners()), abs=1e-6)


def test_the_stub_generators_ic_pad_box_follows_an_smd_pads_offset(tmp_path):
    from silkroute.layout.authoring.recipes.hot_loop_stubs import _ic_pad_geometry
    for side, frot in (("F", 0), ("F", 90), ("F", 45)):
        text = _one_pad_board("off_smd", side, frot)
        pcb = tmp_path / "s.kicad_pcb"
        pcb.write_text(text)
        copper = _copper(text)["Q1"]
        (pad,) = _ic_pad_geometry(pcb, "Q1")
        assert pad["w"] == pytest.approx((copper.rect.cx, copper.rect.cy), abs=1e-6)
        assert pad["half"] == pytest.approx(copper.rect.aabb_half(), abs=1e-9)


def test_the_guard_and_audit_iterate_pad_copper_and_the_obstacle_box_is_pad_rect_of():
    from tests.util.product_tree import product_files
    files = product_files()
    for rel, want in (("authoring/recipes/hot_loop_drc.py", "iter_file_pad_copper"),
                      ("authoring/pcb/via_pad_shorts.py", "iter_file_pad_copper"),
                      ("authoring/recipes/hot_loop_escape.py", "pad_rect_of(pad)")):
        (path,) = [p for r, p in files.items()
                   if str(r).endswith(rel) and "silkroute" in str(p)]
        assert want in path.read_text(), rel
