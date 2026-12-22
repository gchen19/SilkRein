"""Which way a body lies between its two rows of leads (#573).

A datasheet gives a body's two sides, not which of them runs along the leads. The land
pattern says it: the body of a gull-wing package fills the gap between the two rows of
lands, one without long leads reaches to the middle of its lands, and neither is shorter
than its rows. The numbers are fitted to KiCad's own footprints.
"""
from __future__ import annotations

from itertools import pairwise

from silkroute.parts.extraction import families as fam_rules
from silkroute.parts.extraction.models import Pad
from silkroute.parts.extraction.pad_geometry import (
    ROW_TOL_MM,
    pad_box,
    rows,
    two_row_axis,
)

Size = tuple[float, float]
Rows = tuple[list[Pad], list[Pad]]

#: A row's leads lie this share of the way out from the middle, or further.
_ROW_SHARE = 0.6


def _two_sides(pads: list[Pad], axis: int) -> Rows | None:
    """The leads on the two opposite sides of the part along ``axis``, None when some lie
    between. The lands of a side need not be in line: a SOT-665's middle one is longer."""
    at = [p.position_mm[axis] for p in pads]
    middle, half = (min(at) + max(at)) / 2, (max(at) - min(at)) / 2
    if half < ROW_TOL_MM or any(abs(v - middle) < _ROW_SHARE * half for v in at):
        return None
    return ([p for p in pads if p.position_mm[axis] < middle],
            [p for p in pads if p.position_mm[axis] > middle])


def row_axis(pads: list[Pad]) -> int | None:
    """0 when the leads leave a two-row package along X, 1 along Y, else None.

    Four pads look the same either way; there the first two numbers share a row."""
    axis = two_row_axis(pads)
    if axis is not None and (len(pads) == 3 or min(map(len, rows(pads, axis))) > 1):
        return axis
    numbers = {p.number for p in pads}
    if any(p.drill_mm for p in pads):       # a relay's few pins lie anywhere
        axes = [0, 1] if numbers == set("1234") and min(
            len(rows(pads, a)) for a in (0, 1)) > 1 else []
    else:
        axes = [a for a in (0, 1) if (two := _two_sides(pads, a)) and all(
            len({p.number for p in side}) > 1 for side in two)]
    if len(axes) == 1:
        return axes[0]
    if not axes or len(pads) != 4 or not all(n.isdigit() for n in numbers):
        return None
    one, two = (p.position_mm for p in sorted(pads, key=lambda p: int(p.number))[:2])
    return 0 if abs(one[0] - two[0]) < abs(one[1] - two[1]) else 1


def _row_length(sides: Rows, axis: int) -> float:
    """How long a row is, a whole pitch for every lead."""
    at = [[p.position_mm[1 - axis] for p in side] for side in sides]
    steps = [b - a for row in at for a, b in pairwise(sorted(row)) if b - a > ROW_TOL_MM]
    length = max(map(max, at)) - min(map(min, at))
    return length + min(steps, default=0.0)


def body_between_rows(leads: list[Pad], axis: int, fam: str, sizes: tuple[Size, Size]) -> Size:
    """The one of the two ``sizes`` (X, Y) that fits between the rows of leads, which
    leave the part along ``axis``."""
    sides = _two_sides(leads, axis)
    if sides is None:
        return sizes[0]
    boxes = [pad_box(p) for p in leads]
    toes = max(b[axis + 2] for b in boxes) - min(b[axis] for b in boxes)
    heels = min(pad_box(p)[axis] for p in sides[1]) - max(pad_box(p)[axis + 2] for p in sides[0])
    lands = max(b[3 - axis] for b in boxes) - min(b[1 - axis] for b in boxes)
    pitches = _row_length(sides, axis)
    is_so = fam_rules.family_prefix(fam) in fam_rules.SOIC_PREFIXES
    drilled = any(p.drill_mm for p in leads)

    def misfit(size: Size) -> float:
        across, along = size[axis], size[1 - axis]
        if drilled:
            return (10 * max(0.0, lands - along) + 10 * max(0.0, across - toes)
                    + abs(along - pitches) + abs(toes - across - (3.0 if is_so else 1.0)))
        if len(leads) == 3 and not fam_rules.has_leads(fam):
            return abs(across - toes) + abs(along - lands)      # DFN1006-3: it is its lands
        no_room = 10 * (max(0.0, lands - 0.15 - along) + max(0.0, across - toes))
        if is_so:
            # two leads a side say more about the length than many: an SSOP-14 is as long
            # as an SSOP-16
            return no_room + abs(across - heels) + (
                0.7 if len(leads) == 4 else 0.2) * abs(along - pitches)
        no_room += abs(across - (heels + toes) / 2 - 0.2)
        if fam_rules.has_leads(fam):
            return no_room + 0.2 * abs(along - lands - 0.3) + 1.5 * abs(along - pitches - 0.3)
        return no_room + 1.5 * abs(along - lands - 0.6) + 1.5 * abs(along - pitches)
    return min(sizes, key=misfit)


__all__ = ["body_between_rows", "row_axis"]
