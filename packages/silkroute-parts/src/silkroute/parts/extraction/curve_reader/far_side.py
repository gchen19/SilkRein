"""#593 — does a plot have a second axis, on its right or on top?

Which curve belongs to which of two axes is not read, so a plot with a second one is
refused. It shows in either of two things: a column of numbers beside the frame that do
not repeat the axis on the left, or a title along the right side that names a quantity
of its own.
"""
from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import TYPE_CHECKING

from silkroute.parts.extraction.curve_reader.page import Text
from silkroute.parts.extraction.curve_reader.text import (
    Tick,
    is_number,
    one_notation,
    ticks_of,
    title_unit,
)

if TYPE_CHECKING:
    from silkroute.parts.extraction.curve_reader.axes import Axis, Frame

__all__ = ["names_a_loss", "right_title", "second_x_axis", "second_y_axis"]

_NEAR = 14.0                    # this close to the frame two numbers are an axis
_REACH = 42.0                   # further out it takes a column along half of the frame
_TITLE = 70.0                   # how far out the title of an axis on the right may stand
_QUANTITY = re.compile(r"\b(?:loss(?:es)?|power|current|voltage|efficiency|temperature|"
                       r"frequency|dissipation|gain|phase)\b", re.IGNORECASE)
_LOSS = re.compile(r"\b(?:loss(?:es)?|dissipation|dissipated)\b", re.IGNORECASE)


def names_a_loss(text: str) -> bool:
    """Does a text beside an efficiency speak of a loss in watts, which has its own axis?"""
    return bool(_LOSS.search(text))


def _alone(ticks: list[Tick], words: Sequence[Text]) -> list[Tick]:
    """The numbers with no other word beside them. "4.7 µH, 53 mΩ" is a caption."""
    out = []
    for k in ticks:
        room = k.box[3] - k.box[1]
        if not any(w.upright and w.y0 < k.y < w.y1 and not is_number(w.text)
                   and (0 <= w.x0 - k.box[2] <= room or 0 <= k.box[0] - w.x1 <= room)
                   for w in words):
            out.append(k)
    return out


def _repeats(ticks: list[Tick], axis: Axis, *, upright: bool) -> bool:
    """Do the labels of the far side repeat this axis?"""
    slack = 0.02 * (axis.hi - axis.lo)
    return all(k.unit in ("", "%") and (k.value > 0 or axis.scale == "linear")
               and abs(axis.position(k.value) - (k.y if upright else k.x)) <= slack for k in ticks)


def _neighbours(frame: Frame, others: list[Frame]) -> list[Frame]:
    """The plots to the right, level with this one."""
    return [o for o in others if o.x0 > frame.x1 - 1 and o.y0 < frame.y1 and o.y1 > frame.y0]


def _column(ticks: list[Tick]) -> list[Tick]:
    """The most labels that share a left edge, a right edge or a middle."""
    columns = [[k for k in ticks if abs(edge(k) - edge(first)) <= 2] for first in ticks
               for edge in (lambda k: k.box[0], lambda k: k.box[2], lambda k: k.x)]
    return max(columns, key=len, default=[])


def second_y_axis(frame: Frame, words: Sequence[Text], others: list[Frame],
                  y: Axis) -> str | None:
    """Why the numbers on the right of the frame are an axis of their own, if they are."""
    beside = [k for k in _alone(ticks_of(words), words)
              if frame.y0 - 4 <= k.y <= frame.y1 + 4 and -1 <= k.box[0] - frame.x1 <= _REACH
              and not any(o.x0 - k.box[2] < k.box[0] - frame.x1
                          for o in _neighbours(frame, others))]
    near = [k for k in beside if k.box[0] - frame.x1 <= _NEAR and not k.unit]
    if len(near) < 2:
        near = _column(beside)
        ys = [k.y for k in near]
        if len(near) < 2 or max(ys) - min(ys) < 0.5 * frame.height:
            return None
    near = one_notation(near)
    if _repeats(near, y, upright=True):
        return None
    return ("it has a second y axis (" + ", ".join(k.text for k in near)
            + " on the right), and which curve belongs to which axis is not read")


def second_x_axis(frame: Frame, words: Sequence[Text], others: list[Frame], top: list[Tick],
                  x: Axis) -> str | None:
    """The same of the numbers on top."""
    top = [k for k in _alone(top, words)
           if not any(abs(k.box[1] - o.y1) < frame.y0 - k.box[3] for o in others)]
    if len(top) < 2 or _repeats(top, x, upright=False):
        return None
    return ("it has a second x axis (" + ", ".join(k.text for k in top)
            + " on top), and which curve belongs to which axis is not read")


def right_title(frame: Frame, words: Sequence[Text], others: list[Frame],
                y_title: str) -> str | None:
    """The title of an axis on the right that names something else than ``y_title``. Of the
    titles between two plots the last is the right plot's own."""
    turned = sorted((w for w in words if not w.upright and frame.x1 < w.cx <= frame.x1 + _TITLE
                     and frame.y0 - 12 <= w.cy <= frame.y1 + 12), key=lambda w: w.cx)
    columns: list[list[Text]] = []
    for w in turned:
        if columns and w.cx - columns[-1][0].cx <= 4:
            columns[-1].append(w)
        else:
            columns.append([w])
    edge = min((o.x0 for o in _neighbours(frame, others)), default=math.inf)
    columns = [c for c in columns if c[0].cx < edge]
    if columns and edge - columns[-1][0].cx <= _REACH:
        columns.pop()
    if not columns:
        return None
    down = " ".join(w.text for w in sorted(columns[0], key=lambda w: w.cy))
    up = " ".join(w.text for w in sorted(columns[0], key=lambda w: -w.cy))
    if y_title.casefold() in (up.casefold(), down.casefold()):
        return None
    named = [t for t in (up, down) if title_unit(t)] or [t for t in (up,) if _QUANTITY.search(t)]
    return named[0] if named else None
