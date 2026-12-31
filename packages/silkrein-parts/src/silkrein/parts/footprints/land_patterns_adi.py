"""Analog Devices land patterns transcribed from a datasheet drawing (#1114).

One builder per package, each a thin parameterization of
:func:`~silkrein.parts.footprints.generators.land_pattern`, as
:mod:`~silkrein.parts.footprints.land_patterns_ti` is for TI's. The drawing a
builder cites is the only source of every number in it.
"""
from __future__ import annotations

from silkrein.parts.footprints.generators import PadSite, land_pattern
from silkrein.parts.footprints.writer import Footprint

# --- UDCF, LTC DWG 05-08-1617 Rev 0: "RECOMMENDED SOLDER PAD PITCH AND DIMENSIONS" ---
#
# The drawing shows the land turned a quarter turn from the pin configuration: its long
# axis lies across the page. The numbers below are set in the pin configuration's frame
# (top view, the 3 mm side across, pin 1 at the top of the left column), so "long" is y.

#: Lead lands: 0.25 +-0.05 wide on a 0.50 BSC pitch, 0.70 +-0.05 long.
UDCF_LAND_WIDTH_MM = 0.25
UDCF_LAND_LENGTH_MM = 0.70
UDCF_PITCH_MM = 0.50

#: Outer ends of the lands: 3.50 +-0.05 across the short axis (the two columns) and
#: 4.50 +-0.05 across the long one (the two rows). The inner ends are drawn 2.10 and 3.10
#: apart, which is the same thing less two land lengths.
UDCF_COLUMN_OUTER_MM = 3.50
UDCF_ROW_OUTER_MM = 4.50

#: A column holds six places over 2.50 REF with one left empty (pins 5 and 12 are removed);
#: a row holds four over 1.50 REF. Places are counted from the pin-1 end.
UDCF_COLUMN_PLACES = tuple(-1.25 + UDCF_PITCH_MM * i for i in range(6))
UDCF_ROW_PLACES = tuple(-0.75 + UDCF_PITCH_MM * i for i in range(4))

#: The two exposed lands, pins 22 and 21 (both SW), on the long centre line. Each is
#: 0.220 +-0.05 across. The nearer one is 0.356 +-0.05 long and its centre is 0.055 BSC
#: beyond the fourth place of the columns (0.25 + 0.055 from the centre: the outline page
#: puts its near edge 2.127 from the package's end, 0.127 past the middle of 4.00). The
#: farther one is 0.400 +-0.05 long, 0.770 BSC from the first, centre to centre.
UDCF_EXPOSED_WIDTH_MM = 0.220
UDCF_EXPOSED_22 = (0.25 + 0.055, 0.356)             # (y of its centre, length)
UDCF_EXPOSED_21 = (0.25 + 0.055 + 0.770, 0.400)


def _udcf_sites() -> list[PadSite]:
    col_x = (UDCF_COLUMN_OUTER_MM - UDCF_LAND_LENGTH_MM) / 2
    row_y = (UDCF_ROW_OUTER_MM - UDCF_LAND_LENGTH_MM) / 2
    across, along = (UDCF_LAND_LENGTH_MM, UDCF_LAND_WIDTH_MM), (UDCF_LAND_WIDTH_MM,
                                                               UDCF_LAND_LENGTH_MM)
    left = dict(zip((1, 2, 3, 4, None, 6), UDCF_COLUMN_PLACES, strict=True))
    right = dict(zip((16, 15, 14, 13, None, 11), UDCF_COLUMN_PLACES, strict=True))
    bottom = dict(zip((7, 8, 9, 10), UDCF_ROW_PLACES, strict=True))
    top = dict(zip((20, 19, 18, 17), UDCF_ROW_PLACES, strict=True))
    sites = [
        *(PadSite(str(n), -col_x, y, *across) for n, y in left.items() if n),
        *(PadSite(str(n), x, row_y, *along) for n, x in bottom.items()),
        *(PadSite(str(n), col_x, y, *across) for n, y in right.items() if n),
        *(PadSite(str(n), x, -row_y, *along) for n, x in top.items()),
        *(PadSite(n, 0.0, y, UDCF_EXPOSED_WIDTH_MM, length)
          for n, (y, length) in (("21", UDCF_EXPOSED_21), ("22", UDCF_EXPOSED_22))),
    ]
    return sorted(sites, key=lambda s: int(s.number))


def qfn18_udcf_05081617(*, name: str = "QFN-18_UDCF_05-08-1617") -> Footprint:
    """Analog Devices UDCF, the LT8640's 20(18)-lead side-wettable QFN (3 x 4 mm).

    Source: Analog Devices LT8640/LT8640-1 data sheet, Rev. G (08/24): "Pin Configuration"
    (page 2) for the numbers, and "Package Description", UDCF Package, Reference LTC DWG
    # 05-08-1617 Rev 0 (page 28) for every dimension. Each constant above names the
    dimension it came from.

    Turned as the pin configuration draws it, seen from above: pin 1 at the top of the left
    column, pins counter-clockwise, pins 5 and 12 removed. Pins 21 and 22 are the exposed
    SW lands, not ground.

    Not in the drawing, so left to the board's own rules: the solder-mask opening (the page
    says only "apply solder mask to areas that are not soldered") and the paste windows.
    Not reproduced: the rounded ends of the package's terminals (R = 0.110 TYP); the lands
    are the drawing's rectangles.
    """
    return land_pattern(
        name=name,
        pad_sites=_udcf_sites(),
        body_length_mm=3.0, body_width_mm=4.0,
        # Beside the body at pin 1's corner: outside the part, so it shows after assembly,
        # clear of the body's silk corner and of pin 1, and inside the courtyard.
        pin1_marker_xy_mm=(-1.84, -1.85),
        description=(
            "Analog Devices UDCF 20(18)-lead side-wettable QFN land pattern, LT8640. From "
            "the LT8640 data sheet Rev. G, LTC DWG 05-08-1617 Rev 0. Pins 5 and 12 removed; "
            "exposed SW lands 21 and 22."
        ),
        tags="QFN UDCF 18 LT8640 ADI LTC",
    )
