"""TI land patterns transcribed from a datasheet drawing (#445).

One builder per package, each a thin parameterization of
:func:`~silkroute.parts.footprints.generators.land_pattern`: the irregular
packages the parametric families (``qfn()`` and the ``generate_part``
dispatcher) cannot place. Unlike the builders in ``generators.py``, which were
measured off golden reference files, these are read straight off the
manufacturer's EXAMPLE BOARD LAYOUT page, so the drawing they cite is the only
source of every number.
"""
from __future__ import annotations

from KicadModTree import Footprint, Pad
from silkroute.parts.footprints.generators import PadSite, land_pattern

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
    for node in fp.getAllChilds():
        if isinstance(node, Pad) and str(node.number) in RWL0009A_SMD_PADS:
            node.solder_mask_margin = -RWL0009A_MASK_INSET_MM
            node.solder_paste_margin = -RWL0009A_MASK_INSET_MM
    return fp
