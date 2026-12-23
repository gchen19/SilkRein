"""Two-row no-lead packages: find the rows and put them in KiCad's frame (#463).

A DFN, and a QFN-family name whose pads all sit in two facing rows, is built by
the dual-row generator, not the four-sided one. That generator wants the rows on
-X and +X. :func:`two_row_extraction` finds which axis the rows are on and
returns the extraction turned that way: pins, exposed pad and body together. The
axis is decided here once, so no later step guesses it again.

The pads decide, not the name. A row is a set of pads the same distance from the
centre (within ``ROW_TOL_MM``). When the pads of a row are plainly one row but
stand at different distances, :class:`UnevenRowsError` says so: the generator can
only build equal rows.

Measured on 2026-12-23 on the 275 two-row footprints of KiCad 10's DFN/QFN, SON
and LGA libraries, each built from its own pads with the rows on X and on Y: 271
come out with the stock row spacing and pad positions, 4 are refused as uneven.
The body side across the rows cannot always be told from the pads. Of the 121 with
a body that is not square it is right for 113; 6 of the other 8 get the warning of
:func:`_body_across`, and the last 2 have sides only 0.04 mm apart.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from silkrein.parts.extraction.models import ExposedPad, FootprintExtraction, Pad
from silkrein.parts.extraction.pad_frame import ROW_TOL_MM, turn_exposed_pad

#: The nearest pad of an uneven row is at least this share of the farthest one's
#: distance. KiCad's uneven two-row footprints have 0.76 and more; the pads of a
#: four-sided package run in towards the middle of each side.
UNEVEN_ROW_SHARE = 2.0 / 3.0

#: Row spacing against the body side it crosses (mm): the land centres are at
#: most 0.15 outside that side in all, and at most 0.8 inside it.
_ACROSS_OUTSIDE_MM, _ACROSS_INSIDE_MM = 0.15, 0.8
#: Body sides closer than this are not worth a warning.
_NEAR_SQUARE_MM = 0.1


class UnevenRowsError(ValueError):
    """The pads sit in two rows that are not straight or not centred."""


def _split_thermal(pads: Sequence[Pad], pins: int) -> tuple[list[Pad], list[Pad]]:
    """``(pins, pads that are not pins)``. A pad that is not a pin sits at the
    origin, is named as a thermal pad or, when more pads than pins are left, is
    numbered past them."""
    def named(p: Pad) -> bool:
        return (max(map(abs, p.position_mm)) <= ROW_TOL_MM
                or p.number.strip().upper() in {"EP", "PAD", "TP", "DAP"})

    kept = [p for p in pads if not named(p)]
    if len(kept) > pins:
        kept = [p for p in kept
                if not (p.number.strip().isdigit() and int(p.number) > pins)]
    return kept, [p for p in pads if not any(p is k for k in kept)]


def _uneven(near: float, far: float) -> bool:
    return round(far - near, 6) > ROW_TOL_MM


def _lie_one_way(pads: Sequence[Pad]) -> bool:
    return (all(p.size_mm[0] >= p.size_mm[1] for p in pads)
            or all(p.size_mm[0] <= p.size_mm[1] for p in pads))


def _row_axis(pads: Sequence[Pad], pins: int, pitch: float | None, *,
              one_row_is_enough: bool) -> tuple[int, float, float] | None:
    """``(axis, nearest, farthest)`` of the two rows, or ``None`` for four sides."""
    found = []
    for axis in (0, 1):
        vals = [p.position_mm[axis] for p in pads]
        far = max(map(abs, vals), default=0.0)
        near = min(map(abs, vals), default=0.0)
        if far <= ROW_TOL_MM:
            continue
        both = min(vals) < 0 < max(vals) and len(vals) == pins
        if not (both or one_row_is_enough):
            continue
        even = not _uneven(near, far)
        if even or (near >= UNEVEN_ROW_SHARE * far and _lie_one_way(pads)):
            found.append((not even, axis, near, far))
    if not found:
        return None
    if len(found) == 2 and found[0][0] == found[1][0]:
        # 2 x 2 pads: both axes look like rows. The pads of a row are one pitch
        # apart. On a square grid the axis makes no difference to the result.
        miss = [abs(2 * far - (pitch or 0.0)) for _, _, _, far in found]
        pick = found[0] if miss[1] <= miss[0] else found[1]
    else:
        pick = min(found)
    return pick[1:]


def _body_across(sides: tuple[float, float], span: float, inner: float,
                 row: float) -> tuple[float, float, str | None]:
    """``(side across the rows, side along them, warning)``.

    The lands of a no-lead package lie about on the edge of the body, so the side
    across is near the row spacing and wider than the gap between the lands, and
    the side along is not shorter than the row. When both sides fit, or neither,
    the nearer one is used and the warning says so.
    """
    short, long = sorted(sides)
    fits = [
        (across, along) for across, along in ((short, long), (long, short))
        if along >= row and across > inner
        and -_ACROSS_OUTSIDE_MM <= across - span <= _ACROSS_INSIDE_MM]
    if len(fits) == 1:
        return (*fits[0], None)
    across = min((short, long), key=lambda d: abs(d - span))
    along = short + long - across
    if long - short <= _NEAR_SQUARE_MM:
        return across, along, None
    return across, along, (
        f"body outline: the pads do not show which side of the {long:g} x {short:g} mm "
        f"body lies across the two pad rows; {across:g} mm was used. Check F.Fab and "
        "the courtyard against the drawing")


def _body(e: FootprintExtraction, pins: int, far: float,
          pads: Sequence[Pad]) -> tuple[Any, str | None]:
    """The body with ``width`` across the rows and ``length`` along them, which
    is how the dual-row dispatcher reads it. One missing side copies the other."""
    b = e.body_mm
    if b is None or not (b.length or b.width):
        return b, None
    sides = (b.length or b.width, b.width or b.length)
    # A land's long side points across the rows (the generator sees to that).
    inner = 2.0 * min(abs(p.position_mm[0]) - max(p.size_mm) / 2 for p in pads)
    row = (pins // 2 - 1) * float(e.pitch_mm or 0.0)
    across, along, note = _body_across(sides, 2.0 * far, inner, row)
    return b.model_copy(update={"width": across, "length": along}), note


def _exposed_pad(e: FootprintExtraction, thermal: Sequence[Pad],
                 pins: Sequence[Pad], swap: bool) -> tuple[ExposedPad | None, str | None]:
    """The exposed pad in the pins' new frame. One listed with the pins is used
    when the extraction has no ``exposed_pad``."""
    ep, note = e.exposed_pad, None
    if ep is None:
        if not thermal:
            return None, None
        big = max(thermal, key=lambda p: p.size_mm[0] * p.size_mm[1])
        ep = ExposedPad(size_mm=big.size_mm, position_mm=big.position_mm)
        if len(thermal) > 1:
            note = (f"{len(thermal)} pads are not pins; only the largest was built, "
                    "as the exposed pad")
    x, y = ep.position_mm
    data = {**ep.model_dump(), "position_mm": [y, x] if swap else [x, y]}
    if note is None and max(abs(x), abs(y)) > ROW_TOL_MM:
        note = "the exposed pad is off centre in the drawing and was built centred"
    turned = turn_exposed_pad(
        data, [p.model_dump() for p in pins], (lambda a, b: (b, a)) if swap
        else (lambda a, b: (a, b)))
    return ExposedPad.model_validate(turned), note


def _size_note(pads: Sequence[Pad]) -> str | None:
    """The generators give every pin the first pad's size; say so when it is not
    the size of all of them."""
    sizes = [sorted(p.size_mm) for p in pads]
    if not any(_uneven(min(side), max(side)) for side in zip(*sizes, strict=True)):
        return None
    a, b = pads[0].size_mm
    return (f"the pins' pads differ in size; all were built {a:g} x {b:g} mm, "
            f"the size of pad {pads[0].number}")


def two_row_extraction(
    e: FootprintExtraction, pins: int, *, one_row_is_enough: bool,
) -> tuple[FootprintExtraction, list[str]] | None:
    """``(extraction with its rows on -X and +X, warnings)``, or ``None`` when the
    pads are not in two rows.

    ``one_row_is_enough`` is for a DFN, which has no top and bottom row: one
    listed row is then half of the package. Any other name needs both rows and
    every pin, because an extraction may list one representative side of a QFN.
    """
    pads, thermal = _split_thermal(e.pads, pins)
    rows = _row_axis(pads, pins, e.pitch_mm, one_row_is_enough=one_row_is_enough)
    if rows is None:
        return None
    axis, near, far = rows
    if _uneven(near, far):
        msg = (f"the pads sit in two uneven rows, {near:g} to {far:g} mm from the "
               "centre; only equal, centred rows can be built")
        raise UnevenRowsError(msg)
    if pins % 2:
        msg = f"the pads sit in two rows but the pin count {pins} is odd"
        raise UnevenRowsError(msg)
    swap = axis == 1
    if swap:
        turned = [p.model_copy(update={"position_mm": p.position_mm[::-1],
                                       "size_mm": p.size_mm[::-1]}) for p in pads]
    else:
        turned = pads
    ep, ep_note = _exposed_pad(e, thermal, pads, swap)
    if pins == 2:
        body, body_note = e.body_mm, None  # the lands sit at the ends of its length
    else:
        body, body_note = _body(e, pins, far, turned)
    out = e.model_copy(update={"pads": turned, "exposed_pad": ep, "body_mm": body})
    return out, [n for n in (_size_note(turned), ep_note, body_note) if n]


__all__ = ["UnevenRowsError", "two_row_extraction"]
