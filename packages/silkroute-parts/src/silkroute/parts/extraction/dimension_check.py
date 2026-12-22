"""Do the lands of a reply have the sizes its own dimensions give (#573)?

A reply lists each printed dimension it used and, apart from that, every land. A land that
was read half as large, with its sides exchanged, or not at all contradicts the first list,
and nothing after the conversion still knows that list.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:                       # .wire calls this module
    from silkroute.parts.extraction.wire import WireExposedPad, WireGeometry, WirePad

#: A land may differ from its dimension by this much, mm: rounding, and a range read as
#: its middle.
_LAND_TOL_MM = 0.06
_WIDE_TOL_MM = 0.11

#: Said of an exposed pad that is right but for its direction. A drawing that is turned
#: gives its two sides the other way round, so KiCad's footprint settles this one.
TURNED = "the two sides are exchanged in one of them"

Range = tuple[float, float]
Size = tuple[float, float]


def _ranges(geometry: WireGeometry, quantity: str) -> list[Range]:
    """Every value the reply gives for ``quantity``, as ``(lowest, highest)``."""
    given = [[*d.min, *d.nom, *d.max] for d in geometry.dimensions if d.quantity == quantity]
    return [(min(v), max(v)) for v in given if v]


def _fits(value: float, ranges: list[Range], tol: float) -> bool:
    return not ranges or any(lo - tol <= value <= hi + tol for lo, hi in ranges)


def _text(ranges: list[Range]) -> str:
    return " or ".join(f"{lo:g}" if lo == hi else f"{lo:g} to {hi:g}" for lo, hi in ranges) or "?"


def _around(lands: list[WireExposedPad]) -> Size:
    """The size of all the pieces of an exposed pad together."""
    return (max(p.x + p.w / 2 for p in lands) - min(p.x - p.w / 2 for p in lands),
            max(p.y + p.h / 2 for p in lands) - min(p.y - p.h / 2 for p in lands))


def _exposed_doubts(geometry: WireGeometry) -> list[str]:
    x, y = _ranges(geometry, "exposed_pad_x"), _ranges(geometry, "exposed_pad_y")
    if not x and not y:
        return []
    exposed = geometry.exposed_pad
    sizes = [(p.w, p.h) for p in (*exposed, *geometry.pads)]
    if exposed:
        sizes.append(_around(exposed))
    if any(_fits(w, x, _WIDE_TOL_MM) and _fits(h, y, _WIDE_TOL_MM) for w, h in sizes):
        return []
    given = f"the reading gives an exposed pad of {_text(x)} x {_text(y)} mm"
    if not exposed:
        return [f"{given}, but no land for it"]
    w, h = exposed[0].w, exposed[0].h
    turned = _fits(h, x, _WIDE_TOL_MM) and _fits(w, y, _WIDE_TOL_MM)
    return [f"{given}, but its land is {w:g} x {h:g} mm"
            + (f": {TURNED}" if turned else "")]


def _spans(pads: list[WirePad]) -> list[float]:
    """What a drawing may give as the span of the lands: outside, between the centres or
    inside, across all of them or as twice the distance of one row from the middle."""
    out = []
    for at in ([(p.x, p.w) for p in pads], [(p.y, p.h) for p in pads]):
        low, high = min(at), max(at)
        for centre, size in ((high[0] - low[0], (high[1] + low[1]) / 2),
                             (2 * abs(low[0]), low[1]), (2 * abs(high[0]), high[1])):
            out += [centre - size, centre, centre + size]
    return out


def dimension_doubts(geometry: WireGeometry) -> list[str]:
    """What the dimensions of a reply say of its lands that the lands do not show."""
    if geometry.ball_grid:
        return []
    out, pads = _exposed_doubts(geometry), geometry.pads
    if not pads:                        # the lands are calculated from the drawing
        return out
    sides = [v for p in (*pads, *geometry.exposed_pad) for v in (p.w, p.h)]
    for quantity, values, tol in (("land_length", sides, _LAND_TOL_MM),
                                  ("land_width", sides, _LAND_TOL_MM),
                                  ("land_span", _spans(pads), _WIDE_TOL_MM)):
        ranges = _ranges(geometry, quantity)
        if not any(_fits(v, ranges, tol) for v in values):
            out.append(f"the reading gives a {quantity.replace('_', ' ')} of {_text(ranges)} mm, "
                       f"which none of its lands has")
    return out


__all__ = ["TURNED", "dimension_doubts"]
