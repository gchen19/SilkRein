"""TI land patterns transcribed from a datasheet drawing (#445).

One builder per package, each a thin parameterization of
:func:`~silkrein.parts.footprints.generators.land_pattern`: the irregular
packages the parametric families (``qfn()`` and the ``generate_part``
dispatcher) cannot place. Unlike the builders in ``generators.py``, which were
measured off golden reference files, these are read straight off the
manufacturer's EXAMPLE BOARD LAYOUT page, so the drawing they cite is the only
source of every number.
"""
from __future__ import annotations

from collections.abc import Iterable
from itertools import pairwise

from silkrein.parts.footprints.generators import PadSite, land_pattern
from silkrein.parts.footprints.writer import Footprint, Pad

#: Solder-mask-defined pads 1, 2 and 9 of RWL0009A: TI draws the metal
#: 0.07 mm larger than the mask opening all around ("0.07 MIN ALL AROUND").
RWL0009A_SMD_PADS = ("1", "2", "9")
RWL0009A_MASK_INSET_MM = 0.07

#: ``(number, x, y, size_x, size_y)`` of every copper land, in mm, KiCad screen
#: coordinates (+y down), origin at the package centre. Pads 3-8 are the
#: drawing's metal (non-solder-mask-defined). Pads 1, 2 and 9 are its mask
#: opening grown by ``RWL0009A_MASK_INSET_MM`` per side, which is the metal
#: under the mask. Pad 2 is a T: a full-width bar and a 0.975 mm tab below
#: its centre, two lands sharing one number.
RWL0009A_LANDS: tuple[tuple[str, float, float, float, float], ...] = (
    # Top row: (1.1) x (0.3) and (1.45) x (0.3) openings at y = -(0.77).
    ("1", -0.9, -0.77, 1.24, 0.44),
    ("9", 0.725, -0.77, 1.59, 0.44),
    # SW bar: (2.9) x (0.3) opening at y = -(0.17).
    ("2", 0.0, -0.17, 3.04, 0.44),
    # SW tab: (0.975) wide, (0.15) below the bar's opening (y -0.02..0.13).
    # Grown 0.07 like the bar, so its opening meets the bar's at y = -0.02.
    ("2", 0.0, 0.055, 1.115, 0.29),
    # Side pads: 6X (0.6) x (0.25), 2X (0.475) below centre, (2.3) apart.
    ("3", -1.15, 0.475, 0.6, 0.25),
    ("8", 1.15, 0.475, 0.6, 0.25),
    # Bottom row: 3X (0.5) pitch, (1.15) below centre.
    ("4", -0.75, 1.15, 0.25, 0.6),
    ("5", -0.25, 1.15, 0.25, 0.6),
    ("6", 0.25, 1.15, 0.25, 0.6),
    ("7", 0.75, 1.15, 0.25, 0.6),
)


def vqfn_hr9_rwl0009a(*, name: str = "RWL0009A") -> Footprint:
    """TI VQFN-HR-9 RWL0009A (2.5 x 2.5 mm, 1 mm max) — TPS61235P / TPS61236P.

    Source: TI SLVSCK4A (Sep 2015, rev. May 2016), section 13, drawing
    4221609/A 08/2014, pages "PACKAGE OUTLINE" and "EXAMPLE BOARD LAYOUT".
    Every coordinate is in :data:`RWL0009A_LANDS`, with the dimension it came
    from.

    Why not ``qfn()``: the package has no exposed pad and no uniform ring.
    Pins 1, 2 and 9 are power bars of three different lengths, pin 2 is
    T-shaped, the side pads (3, 8) sit below the body centre, and the only
    regular row is pins 4-7 at 0.5 mm pitch.

    The mask follows the drawing's SOLDER MASK DETAILS: pads 1, 2 and 9 are
    solder-mask-defined, so they carry a negative mask margin that brings the
    opening back to the drawn size, and the same negative paste margin.
    Pads 3-8 are non-solder-mask-defined and keep the board's mask margin.
    The stencil page's paste subdivision (86 % coverage on pads 1, 2, 9) is
    not reproduced.
    """
    sites = [PadSite(n, x, y, w, h) for n, x, y, w, h in RWL0009A_LANDS]
    fp = land_pattern(
        name=name, pad_sites=sites,
        body_length_mm=2.5, body_width_mm=2.5,
        pin1_marker_xy_mm=(-1.35, -1.38),
        description=(
            "TI VQFN-HR-9 (RWL0009A) land pattern, TPS61235P/TPS61236P. "
            "From TI SLVSCK4A drawing 4221609/A, example board layout. "
            "Solder-mask-defined power bars 1/2/9 (pin 2 T-shaped), "
            "side pads 3/8, 0.5 mm row 4-7."
        ),
        tags="VQFN-HR HotRod 9 TI RWL0009A TPS61235P",
    )
    for node in fp.of(Pad):
        if node.number in RWL0009A_SMD_PADS:
            node.solder_mask_margin = -RWL0009A_MASK_INSET_MM
            node.solder_paste_margin = -RWL0009A_MASK_INSET_MM
    return fp


#: Non-solder-mask-defined lands of RPA0010A: the mask opening is drawn "0.07 MIN
#: ALL AROUND" outside the metal.
RPA0010A_MASK_MARGIN_MM = 0.07

#: ``(number, x, y, size_x, size_y)`` of every rectangular copper land of RPA0010A,
#: in mm, KiCad screen coordinates (+y down), origin at the package centre (both "PKG"
#: centre lines), turned as TI draws the board: pin 1 top left, seen from above.
#: The board page prints the bars' offsets as (0.21) and (0.95); the outline page
#: gives the same two as 0.205 and 0.945, which are used here.
RPA0010A_LANDS: tuple[tuple[str, float, float, float, float], ...] = (
    # Left column: (1.4) from the centre, 7X (0.6) x 8X (0.25), 5X (0.5) pitch. The
    # column's height is not dimensioned; it is drawn centred on the package.
    ("1", -1.4, -0.75, 0.6, 0.25),
    ("2", -1.4, -0.25, 0.6, 0.25),
    ("3", -1.4, 0.25, 0.6, 0.25),
    ("4", -1.4, 0.75, 0.6, 0.25),
    # Corner lands: rows (2.8) apart; 2X (0.93) left of centre, (0.87) right of it.
    ("5", -0.93, 1.4, 0.25, 0.6),
    ("7", 0.87, 1.4, 0.25, 0.6),
    ("10", -0.93, -1.4, 0.25, 0.6),
    # SW bar: (0.37) right of centre, (0.25) x (1.7), its middle (0.85) below centre.
    ("6", 0.37, 0.85, 0.25, 1.7),
    # PGND bar: 0.205 left of centre, 2X (0.4) x 2X (2.1), middle 2X (0.65) above it.
    ("9", -0.205, -0.65, 0.4, 2.1),
)

#: VIN, pad 8: a bar like pad 9's, 0.945 right of centre, with three fingers of
#: (0.56) x 3X (0.25) whose middles are (1.42) right of centre, on pad 1-3's rows.
RPA0010A_VIN_BAR = (0.945, -0.65, 0.4, 2.1)
RPA0010A_VIN_FINGER_ROWS_MM = (-0.75, -0.25, 0.25)
RPA0010A_VIN_FINGER_HEIGHT_MM = 0.25
RPA0010A_VIN_FINGER_TIP_MM = 1.42 + 0.56 / 2

#: ``(x, y, size_x, size_y)`` of the paste windows on pads 9 and 6, from the EXAMPLE
#: STENCIL DESIGN page: two of (0.95) on pad 9, (1.15) apart, two of (0.75) on pad 6,
#: (0.95) apart, each pair filling its land end to end ("89% PRINTED COVERAGE BY AREA").
RPA0010A_PASTE: tuple[tuple[float, float, float, float], ...] = (
    (-0.205, -1.225, 0.4, 0.95),
    (-0.205, -0.075, 0.4, 0.95),
    (0.37, 0.375, 0.25, 0.75),
    (0.37, 1.325, 0.25, 0.75),
)


def _rpa0010a_vin_site() -> PadSite:
    """Pad 8 as one custom land: the outline of the bar and its fingers, on a round
    anchor as wide as the bar, so the anchor adds no copper."""
    x, y, w, h = RPA0010A_VIN_BAR
    left, right, top, bottom = x - w / 2, x + w / 2, y - h / 2, y + h / 2
    half = RPA0010A_VIN_FINGER_HEIGHT_MM / 2
    outline = [(left, top), (right, top)]
    for row in RPA0010A_VIN_FINGER_ROWS_MM:
        tip = RPA0010A_VIN_FINGER_TIP_MM
        outline += [(right, row - half), (tip, row - half), (tip, row + half), (right, row + half)]
    outline += [(right, bottom), (left, bottom)]
    local = tuple((round(px - x, 6), round(py - y, 6)) for px, py in outline)
    return PadSite("8", x, y, w, w, poly_pts_mm=local)


def vqfn_hr10_rpa0010a(*, name: str = "RPA0010A") -> Footprint:
    """TI VQFN-HR-10 RPA0010A (3 x 3 mm, 1 mm max), the TPS56A37's package.

    Source: TI SLVSHC9 (January 2024), section 10, drawing 4224047/A 01/2018: pages
    "PACKAGE OUTLINE", "EXAMPLE BOARD LAYOUT" and "EXAMPLE STENCIL DESIGN" (PDF pages
    26 to 28). Each constant above names the dimension it came from.

    There is no exposed pad: pins 6 (SW), 8 (VIN) and 9 (PGND) are power bars that run
    under the body. All lands are non-solder-mask-defined and carry the drawing's
    0.07 mm mask margin. Pads 6 and 9 take the stencil page's two windows each,
    on unnumbered paste pads; every other land is printed whole. Not reproduced: the
    (R0.05) corners, drawn square here.
    """
    bars = {"6", "9"}
    sites = [PadSite(n, x, y, w, h,
                     layers=("F.Cu", "F.Mask") if n in bars else PadSite.layers)
             for n, x, y, w, h in RPA0010A_LANDS]
    fp = land_pattern(
        name=name, pad_sites=[*sites, _rpa0010a_vin_site()],
        body_length_mm=3.0, body_width_mm=3.0,
        pin1_marker_xy_mm=(-1.75, -1.3),
        description=(
            "TI VQFN-HR-10 (RPA0010A) land pattern, TPS56A37. From TI SLVSHC9 drawing "
            "4224047/A, example board layout and stencil design. Power bars SW 6, "
            "PGND 9 and VIN 8 (with three fingers)."
        ),
        tags="VQFN-HR HotRod 10 TI RPA0010A TPS56A37",
    )
    for node in fp.of(Pad):
        node.solder_mask_margin = RPA0010A_MASK_MARGIN_MM
    for x, y, w, h in RPA0010A_PASTE:
        fp.append(Pad(number="", type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
                      at=[x, y], size=[w, h], layers=["F.Paste"]))
    return fp


#: Non-solder-mask-defined lands of VBD0033A: the mask opening is drawn "0.05 MAX ALL
#: AROUND" outside the metal. Pins 10-15 are the other way round: their metal is drawn
#: "0.05 MIN ALL AROUND" outside the opening.
VBD0033A_MASK_MARGIN_MM = 0.05

#: The rows each side pin and each top or bottom pin sits on, from the two PKG centre lines.
_VBD_SIDE_ROWS = (-2.0, -1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5, 2.0)
_VBD_END_COLUMNS = (-1.25, -0.75, -0.25, 0.25, 0.75, 1.25)

#: ``(number, x, y, size_x, size_y)`` of every land of VBD0033A but pins 10-15, in mm,
#: KiCad screen coordinates (+y down), origin at the package centre, turned as TI draws the
#: board: pin 1 top left, seen from above.
VBD0033A_LANDS: tuple[tuple[str, float, float, float, float], ...] = (
    # 24X (0.575) x 24X (0.25): the columns (1.913) from the centre, the top row (2.413).
    *((str(1 + i), -1.913, y, 0.575, 0.25) for i, y in enumerate(_VBD_SIDE_ROWS)),
    *((str(24 - i), 1.913, y, 0.575, 0.25) for i, y in enumerate(_VBD_SIDE_ROWS)),
    *((str(30 - i), x, -2.413, 0.25, 0.575) for i, x in enumerate(_VBD_END_COLUMNS)),
    # Under the body, 3X (2.25) wide: (1.475) high, (0.988) above the centre, and two of
    # (0.7), 0.5 and 1.5 below it.
    ("31", 0.0, -0.988, 2.25, 1.475),
    ("32", 0.0, 0.5, 2.25, 0.7),
    ("33", 0.0, 1.5, 2.25, 0.7),
)

#: Pins 10-15 are one comb. Its mask opening, ``(x, y, size_x, size_y)``: a bar from (2.125)
#: to 5X (2.375) below the centre, and a tooth 6X (0.25) wide per pin, on to (2.7).
VBD0033A_COMB_BAR = (0.0, 2.25, 2.75, 0.25)
VBD0033A_COMB_TEETH: tuple[tuple[float, float, float, float], ...] = tuple(
    (x, 2.5375, 0.25, 0.325) for x in _VBD_END_COLUMNS)

#: The paste windows from the EXAMPLE STENCIL DESIGN page: 4X (1) x 4X (0.66) and 2X (1) x
#: 2X (1.34), 3X (0.6) either side of the centre, on pads 31-33 ("81%", "84%"); on the comb,
#: a bar over each pair of teeth and the six teeth themselves ("89%").
VBD0033A_PASTE: tuple[tuple[float, float, float, float], ...] = (
    *((x, -0.988, 1.0, 1.34) for x in (-0.6, 0.6)),
    *((x, y, 1.0, 0.66) for y in (0.5, 1.5) for x in (-0.6, 0.6)),
    *((x, 2.25, 0.75, 0.25) for x in (-1.0, 0.0, 1.0)),
    *VBD0033A_COMB_TEETH,
)


def _vbd0033a_comb_copper() -> list[PadSite]:
    """The metal under the comb's mask, drawn as one plain rectangle, cut half way between
    the pins so that each pin has its own land. The six touch: they are one net, SW."""
    x, y, w, h = VBD0033A_COMB_BAR
    grow = VBD0033A_MASK_MARGIN_MM
    top = y - h / 2 - grow
    bottom = VBD0033A_COMB_TEETH[0][1] + VBD0033A_COMB_TEETH[0][3] / 2 + grow
    cuts = [x - w / 2 - grow, -1.0, -0.5, 0.0, 0.5, 1.0, x + w / 2 + grow]
    return [PadSite(str(10 + i), round((a + b) / 2, 6), round((top + bottom) / 2, 6),
                    round(b - a, 6), round(bottom - top, 6), layers=("F.Cu",))
            for i, (a, b) in enumerate(pairwise(cuts))]


def _apertures(fp: Footprint, layer: str,
               windows: Iterable[tuple[float, float, float, float]]) -> None:
    """Add unnumbered openings on ``layer`` alone, each ``(x, y, size_x, size_y)``."""
    fp.extend(Pad(number="", type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
                  at=[x, y], size=[w, h], layers=[layer]) for x, y, w, h in windows)


def wqfn_fcrlf33_vbd0033a(*, name: str = "VBD0033A") -> Footprint:
    """TI WQFN-FCRLF-33 VBD0033A (4 x 5 mm, 0.7 mm max), the TPS546C25's package.

    Source: TI SLVSH95A (July 2024, revised September 2025), drawing 4229673/A 05/2023:
    pages "PACKAGE OUTLINE", "EXAMPLE BOARD LAYOUT" and "EXAMPLE STENCIL DESIGN" (PDF pages
    161 to 163). Each constant above names the dimension it came from.

    Pins 10-15 (SW) share one solder-mask-defined comb: each has a slice of its metal, and
    the opening is drawn on unnumbered mask pads. Lands 31-33 and the comb take the stencil
    page's windows on unnumbered paste pads. Not reproduced: the (R0.05) corners, drawn
    square here, and the twelve vias of 0.2 mm in lands 31-33.
    """
    split = {"31", "32", "33"}
    sites = [PadSite(n, x, y, w, h,
                     layers=("F.Cu", "F.Mask") if n in split else PadSite.layers)
             for n, x, y, w, h in VBD0033A_LANDS]
    fp = land_pattern(
        name=name, pad_sites=[*sites, *_vbd0033a_comb_copper()],
        body_length_mm=4.0, body_width_mm=5.0,
        pin1_marker_xy_mm=(-2.2, -2.45),
        description=(
            "TI WQFN-FCRLF-33 (VBD0033A) land pattern, TPS546C25. From TI SLVSH95A drawing "
            "4229673/A, example board layout and stencil design. SW comb 10-15; AGND 31, "
            "PVIN 32 and PGND 33 under the body."
        ),
        tags="WQFN-FCRLF 33 TI VBD0033A TPS546C25",
    )
    for node in fp.of(Pad):
        if "F.Mask" in node.layers:
            node.solder_mask_margin = VBD0033A_MASK_MARGIN_MM
    _apertures(fp, "F.Mask", (VBD0033A_COMB_BAR, *VBD0033A_COMB_TEETH))
    _apertures(fp, "F.Paste", VBD0033A_PASTE)
    return fp


#: RHL0020A: pads 1-20 are non-solder-mask-defined, the opening drawn "0.07 MAX ALL AROUND"
#: outside the metal. Pad 21 is solder-mask-defined, its metal "0.07 MIN ALL AROUND" outside
#: the opening.
RHL0020A_MASK_MARGIN_MM = 0.07

_RHL_SIDE_ROWS = (-1.75, -1.25, -0.75, -0.25, 0.25, 0.75, 1.25, 1.75)

#: ``(number, x, y, size_x, size_y)`` of pads 1-20 of RHL0020A, in mm, KiCad screen
#: coordinates (+y down), origin at the package centre, turned as TI draws the board: pins 1
#: and 20 at the top, seen from above. 20X (0.6) x 20X (0.24); the columns (3.3) apart on a
#: 14X (0.5) pitch, the end rows (4.3) apart with 2X (1.5) between their two pads.
RHL0020A_LANDS: tuple[tuple[str, float, float, float, float], ...] = (
    ("1", -0.75, -2.15, 0.24, 0.6),
    *((str(2 + i), -1.65, y, 0.6, 0.24) for i, y in enumerate(_RHL_SIDE_ROWS)),
    ("10", -0.75, 2.15, 0.24, 0.6),
    ("11", 0.75, 2.15, 0.24, 0.6),
    *((str(19 - i), 1.65, y, 0.6, 0.24) for i, y in enumerate(_RHL_SIDE_ROWS)),
    ("20", 0.75, -2.15, 0.24, 0.6),
)

#: Pad 21's mask opening, as distances from the centre: the body (2.05) x (3.05); a neck at
#: each end as wide as two fingers 4X (0.2) on 2X (0.55) centres; the notch between the
#: fingers 2X (0.4) beyond the body. The land page gives no length for the fingers. The
#: stencil page does: its end window starts 2X (0.25) short of the notch and is 2X (0.775)
#: long, to the fingers' tips. That is level with the outer ends of the pads beside them.
RHL0020A_EP_BODY_HALF = (2.05 / 2, 3.05 / 2)
RHL0020A_EP_FINGER_X = (0.55 / 2 - 0.2 / 2, 0.55 / 2 + 0.2 / 2)
RHL0020A_EP_NOTCH_Y = 3.05 / 2 + 0.4
RHL0020A_EP_TIP_Y = RHL0020A_EP_NOTCH_Y - 0.25 + 0.775

#: ``(x, y, size_x, size_y)`` of pad 21's paste windows from the EXAMPLE STENCIL DESIGN page:
#: 6X (0.92) x 6X (0.85), (0.56) either side of the centre and (1.05) apart, and at each end
#: a U of a (0.25) high bar and two fingers ("75% PRINTED COVERAGE BY AREA").
RHL0020A_PASTE: tuple[tuple[float, float, float, float], ...] = (
    *((x, y, 0.92, 0.85) for y in (-1.05, 0.0, 1.05) for x in (-0.56, 0.56)),
    *((0.0, y, 0.75, 0.25) for y in (-1.8, 1.8)),
    *((x, y, 0.2, 0.525) for y in (-2.1875, 2.1875) for x in (-0.275, 0.275)),
)


def _rhl0020a_ep_site() -> PadSite:
    """Pad 21's metal as one custom land: the opening's outline, moved out by the mask
    margin, on a round anchor inside the body."""
    grow = RHL0020A_MASK_MARGIN_MM
    half_w, half_h = (v + grow for v in RHL0020A_EP_BODY_HALF)
    inner, outer = RHL0020A_EP_FINGER_X[0] - grow, RHL0020A_EP_FINGER_X[1] + grow
    notch, tip = RHL0020A_EP_NOTCH_Y + grow, RHL0020A_EP_TIP_Y + grow
    # The lower half, right to left; the upper half is the same turned round.
    lower = [(half_w, half_h), (outer, half_h), (outer, tip), (inner, tip), (inner, notch),
             (-inner, notch), (-inner, tip), (-outer, tip), (-outer, half_h), (-half_w, half_h)]
    outline = [*lower, *((-x, -y) for x, y in lower)]
    return PadSite("21", 0.0, 0.0, 2.0, 2.0, layers=("F.Cu", "F.Mask"),
                   poly_pts_mm=tuple((round(x, 6), round(y, 6)) for x, y in outline))


def vqfn20_rhl0020a(*, name: str = "VQFN-20_RHL0020A") -> Footprint:
    """TI VQFN-20 RHL0020A (3.5 x 4.5 mm, 1 mm max), the TPS61088's package.

    Source: TI SLVSE52A (TPS61088-Q1, September 2018, revised November 2018), drawing
    4219071/A 05/2017: pages "PACKAGE OUTLINE", "EXAMPLE BOARD LAYOUT" and "EXAMPLE STENCIL
    DESIGN" (PDF pages 32 to 34). Each constant above names the dimension it came from.

    Pad 21 (PGND) is solder-mask-defined, with two fingers at each end between the corner
    pins; it takes the stencil page's windows on unnumbered paste pads. The fingers' metal is
    0.185 mm from pads 1, 10, 11 and 20, so a board needs a clearance no larger than that
    there. Not reproduced: the (R0.05) corners, drawn square here, and the eight optional
    vias of 0.2 mm in pad 21.
    """
    fp = land_pattern(
        name=name,
        pad_sites=[*(PadSite(*land) for land in RHL0020A_LANDS), _rhl0020a_ep_site()],
        body_length_mm=3.5, body_width_mm=4.5,
        pin1_marker_xy_mm=(-1.45, -2.45),
        description=(
            "TI VQFN-20 (RHL0020A) land pattern, TPS61088. From TI SLVSE52A drawing "
            "4219071/A, example board layout and stencil design. Solder-mask-defined PGND "
            "pad 21 with two fingers at each end."
        ),
        tags="VQFN 20 TI RHL0020A TPS61088",
    )
    for node in fp.of(Pad):
        smd = node.number == "21"
        node.solder_mask_margin = -RHL0020A_MASK_MARGIN_MM if smd else RHL0020A_MASK_MARGIN_MM
    _apertures(fp, "F.Paste", RHL0020A_PASTE)
    return fp
