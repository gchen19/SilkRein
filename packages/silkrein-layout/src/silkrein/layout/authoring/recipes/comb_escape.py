"""Where a straight escape track leaves a ``custom`` pad on the pad's own copper (#383).

A comb pad's box covers the notches between its teeth, so a track laid from the box's centre
can leave the pad sideways through a notch, or be wider than the tooth it runs along. Read
here is the copper on a line across the pad: exact for the pad's polygons
(:func:`silkrein.core.pad_outline.copper_polygons`).
"""
from __future__ import annotations

import math

from silkrein.core.pad_copper import PadCopper
from silkrein.core.pad_outline import copper_polygons

#: A track's edge that lies on the copper's own edge is read this far inside it, mm.
_INSET_MM = 1e-4
#: Steps from the box centre to the pad's end in the search for a line that meets copper.
_DEPTHS = 20


def _copper_on(polys, axis: int, at: float) -> list[tuple[float, float]]:
    """The stretches of the line ``coordinate[axis] == at`` that are on the copper, as
    intervals of the other coordinate, joined where two polygons meet or overlap."""
    spans = []
    for poly in polys:
        hits = []
        for a, b in zip(poly, poly[1:] + poly[:1], strict=True):
            if (a[axis] > at) != (b[axis] > at):
                t = (at - a[axis]) / (b[axis] - a[axis])
                hits.append(a[1 - axis] + t * (b[1 - axis] - a[1 - axis]))
        hits.sort()
        spans += zip(hits[::2], hits[1::2], strict=True)
    out: list[tuple[float, float]] = []
    for lo, hi in sorted(spans):
        if out and lo <= out[-1][1] + 1e-9:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def escape_root(cu: PadCopper, centre: tuple[float, float], ax: int, sgn: float,
                max_width_mm: float) -> tuple[tuple[float, float], float]:
    """``(start, width)`` of the track that runs from the pad toward ``sgn`` along axis
    ``ax``: it starts on copper as deep in the pad as ``centre`` (the box's), is no wider
    than the copper there, and has the least of its run to the pad's end off the copper.
    The line nearest ``centre`` wins a tie, so a pad without notches keeps its centre."""
    lat = 1 - ax
    polys = copper_polygons(cu)
    end = max((p[ax] * sgn for poly in polys for p in poly), default=centre[ax] * sgn)
    deep = centre[ax] * sgn
    for k in range(_DEPTHS):
        start = (deep + (end - deep) * k / _DEPTHS) * sgn
        if spans := _copper_on(polys, ax, start):
            break
    else:
        return centre, max_width_mm

    def bare(v: float, half: float) -> float:
        """How much of the track's two edges and its middle is off the copper."""
        run = [start * sgn, end]
        off = 0.0
        for line in (v - half + _INSET_MM, v, v + half - _INSET_MM):
            on = [sorted((lo * sgn, hi * sgn)) for lo, hi in _copper_on(polys, lat, line)]
            off += run[1] - run[0] - sum(
                max(0.0, min(hi, run[1]) - max(lo, run[0])) for lo, hi in on)
        return off

    best = None
    for lo, hi in spans:
        width = min(max_width_mm, math.floor((hi - lo) * 1e3 + 1e-6) / 1e3)     # whole um
        half = width / 2.0
        edges = {p[lat] + side for poly in polys for p in poly for side in (-half, half)}
        for v in {min(max(v, lo + half), hi - half) for v in (centre[lat], *edges)}:
            rank = (round(bare(v, half), 4), round(-width, 4), round(abs(v - centre[lat]), 6), v)
            if best is None or rank < best[0]:
                best = (rank, v, width)
    _rank, v, width = best
    return ((start, v) if ax == 0 else (v, start)), width


__all__ = ["escape_root"]
