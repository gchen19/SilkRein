"""What a stamped wide-net escape may not touch (#617).

An escape is stamped ``(type fix)``: no router can move it, so one that runs
over another net's pad ships a shorted board. :class:`EscapeGuard` holds the
copper and the rule areas of the emitted board and says what a run would hit.
"""
from __future__ import annotations

import itertools
from collections.abc import Sequence

from silkrein.core.analysis.pdn_parse import (
    _parse_keepouts,
    _parse_pad_apertures,
    pad_rect_of,
)
from silkrein.core.region_geometry import polygon_hits_rect

Point = tuple[float, float]
#: ``(x0, y0, x1, y1)``; ``region_geometry`` takes ``(x, y, w, h)``.
Box = tuple[float, float, float, float]


def _overlap(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _leg_boxes(points: Sequence[Point], reach: float) -> list[Box]:
    """Each axis-aligned leg of the run, grown by ``reach`` on every side."""
    return [(min(a[0], b[0]) - reach, min(a[1], b[1]) - reach,
             max(a[0], b[0]) + reach, max(a[1], b[1]) + reach)
            for a, b in itertools.pairwise(points)]


class EscapeGuard:
    """The obstacles on one copper ``layer`` of an emitted board."""

    def __init__(self, doc: list, circuit, *, layer: str, clearance_mm: float) -> None:
        self._clearance = clearance_mm
        net_of = {(r, str(p)): n.name for n in circuit.nets for (r, p) in n.nodes}
        # Every aperture, not one per pad number: the TPS61235's SW pad is two
        # rectangles, and the smaller one hides 2 mm of the bar.
        self._copper: list[tuple[str, str | None, Box]] = [
            (f"{ref} pad {num}", net_of.get((ref, num)), pad_rect_of(pad).aabb())
            for (ref, num), pads in _parse_pad_apertures(doc).items()
            for pad in pads if layer in pad.layers or "*.Cu" in pad.layers]
        self._areas = [(k.name or "unnamed", k.outline)
                       for k in _parse_keepouts(doc, [layer]) if k.blocks_tracks]

    def blocker(self, points: Sequence[Point], net: str, width_mm: float) -> str | None:
        """The first thing the run may not touch, or ``None`` when it is clear.

        A pad on no net counts: unnetted copper is still copper."""
        half = width_mm / 2.0
        reach = _leg_boxes(points, half + self._clearance)
        for name, other, box in self._copper:
            if other != net and any(_overlap(leg, box) for leg in reach):
                return f"{name} [{other or 'no net'}]"
        ink = [(x0, y0, x1 - x0, y1 - y0) for x0, y0, x1, y1 in _leg_boxes(points, half)]
        for name, outline in self._areas:
            if any(polygon_hits_rect([outline], leg) for leg in ink):
                return f"rule area {name}"
        return None

    def add(self, points: Sequence[Point], net: str, width_mm: float) -> None:
        """Make a placed escape an obstacle to the next net's."""
        self._copper += [(f"the {net} escape", net, box)
                         for box in _leg_boxes(points, width_mm / 2.0)]


def ordinate_offsets(half_mm: float, edge_clear_mm: float, first: float) -> list[float]:
    """Where across the pad a run may leave it, best first.

    The first is the only one there was before #617, so a run that was already
    clear is unchanged. All keep the centreline on the pad: a run that steps off
    it is no longer connected to it."""
    base = max(half_mm - edge_clear_mm, 0.0)
    sizes = [base, (base + half_mm) / 2.0, half_mm, base / 2.0, 0.0]
    return list(dict.fromkeys(side * s for s in sizes for side in (first, -first)))


__all__ = ["EscapeGuard", "ordinate_offsets"]
