"""#593 — the legend that is set outside a plot's frame, and whose it is.

Between two plots stand the lower one's legend, or the upper one's, or both. What a figure
caption cuts off from a plot is not that plot's. Of the plots left the nearest has it,
measured from the end of its axis titles; where two are about as near it is nobody's.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

from silkroute.parts.extraction.curve_reader.axes import Frame
from silkroute.parts.extraction.curve_reader.labels import names_its_curves
from silkroute.parts.extraction.curve_reader.page import Box, Page, Text
from silkroute.parts.extraction.curve_reader.surroundings import figure_lines
from silkroute.parts.extraction.curve_reader.text import is_tick
from silkroute.parts.extraction.curve_reader.trace import Curve

__all__ = ["Outside", "around"]

_LEFT, _FOOT = 34.0, 26.0       # how far tick labels and axis titles reach out of a frame
_CLEARLY, _ROOM = 1.3, 8.0      # so much further off, and so many points more, is the next


@dataclass
class Outside:
    """The short strokes and the words beside one frame. ``shared`` counts the strokes that
    could be another plot's as well."""

    strokes: list[Curve] = field(default_factory=list)
    words: list[Text] = field(default_factory=list)
    shared: int = 0


def _reaches(f: Frame, x: float, y: float) -> bool:
    return f.x0 <= x <= f.x1 + 110 and f.y0 - 30 <= y <= f.y1 + 45


def _distance(f: Frame, x: float, y: float) -> float:
    """From a plot with its axis titles."""
    return math.hypot(max(f.x0 - _LEFT - x, 0, x - f.x1), max(f.y0 - y, 0, y - f.y1 - _FOOT))


def _cut_off(f: Frame, y: float, captions: list[Text]) -> bool:
    """Does a caption stand between the plot and this height?"""
    return any(c.cx > f.x0 - 45 and c.cx < f.x1 + 30
               and (f.y1 < c.cy < y - 1 or y + 1 < c.cy < f.y0) for c in captions)


def _whose(page: Page, frame: Frame, frames: list[Frame]) -> Callable[[float, float], bool | None]:
    """A function that tells of a place whether it is ``frame``'s, ``None`` where that is
    not certain."""
    captions = figure_lines(page)
    # a plot whose texts name its curves has no use for a legend outside
    open_ = [f for f in frames if f == frame or not names_its_curves(
        [w for w in page.words if f.holds(w.cx, w.cy)])]

    def mine(x: float, y: float) -> bool | None:
        if any(f.holds(x, y) for f in frames) or not _reaches(frame, x, y) or (
                _cut_off(frame, y, captions)):
            return False
        own = _distance(frame, x, y)
        rival = min((_distance(f, x, y) for f in open_ if f != frame
                     and not _cut_off(f, y, captions)), default=math.inf)
        if rival > _CLEARLY * own + _ROOM:
            return True
        return False if own > _CLEARLY * rival + _ROOM else None

    return mine


def _has_text(page: Page, box: Box) -> bool:
    """Do words stand beside a stroke, as they do in a legend?"""
    return any(w.y0 <= (box[1] + box[3]) / 2 <= w.y1 and not is_tick(w.text)
               and (0 <= w.x0 - box[2] <= 25 or 0 <= box[0] - w.x1 <= 25) for w in page.words)


def around(page: Page, frame: Frame, frames: list[Frame]) -> Outside:
    """What may be the legend of ``frame``. ``frames`` are all plots of the page."""
    mine, out = _whose(page, frame, frames), Outside()
    for p in page.paths:
        x0, y0, x1, y1 = p.box
        if p.stroke and not p.closed and x1 - x0 <= 50 and y1 - y0 <= 0.4:
            got = mine((x0 + x1) / 2, (y0 + y1) / 2)
            if got:
                out.strokes.append(Curve(p.points, p.stroke, p.width, p.dash))
            out.shared += got is None and _has_text(page, p.box)
    out.words = [w for w in page.words if mine(w.cx, w.cy)]
    return out
