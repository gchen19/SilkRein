"""Groups that no wire joins stand in one row, and in several where that fits a smaller page.

One row of ten groups is seven times as wide as it is tall: the page has to be A2 or A1, and
nobody can read it at the size it is printed or shown.
"""

from __future__ import annotations

import math

from ..sch.boundary_score_sheet import SHEET_DIMS_MM
from ..sch_gd.serialize_frame import _PAGE_MARGIN_MM
from .grid import G

LEFT, TOP = 24.0, 30.0  # grid steps: where the first group starts
GAP = 5  # grid steps between two groups
ROW_GAP = 8  # and between two rows: the names over the lower one, the symbols under the upper
TITLE = (108.0 / G, 32.0 / G)  # the title block in the lower right corner
AROUND = 6  # what names and symbols add round the whole drawing
PAGES = ("A4", "A3", "A2", "A1")


def clear_of(taken, x, boxes, wires=(), apart=1):
    """``x``, or how much further right something has to start so that neither its ``boxes`` nor
    the ``wires`` beside them run into what is ``taken`` or touch it: the edge of a box may be the
    end of a name, and that of what is taken a wire. The boxes give their left edge only. ``apart``:
    how many grid steps there are between the two at least."""
    out = x
    for x0, y0, _x1, y1 in [*boxes, *wires]:
        for _a, b, c, e in taken:
            if y0 < e and b < y1 and x0 + x <= c + apart - 1:
                out = max(out, math.ceil(c - x0) + apart)
    return out


def _usable(page):
    w, h = SHEET_DIMS_MM[page]
    return (w - 2 * _PAGE_MARGIN_MM) / G - AROUND, (h - 2 * _PAGE_MARGIN_MM) / G - AROUND


def in_rows(sizes, tied=()):
    """``[[index, ...], ...]``: which of the groups of these ``(width, height)`` stand in each row,
    in their order. One row, unless several fit a smaller page than it does. A group in ``tied``
    stays in the row of the one before it; where that costs a larger page the first ties go."""
    ties = sorted(tied)
    for page in PAGES:
        wide, tall = _usable(page)
        for held in (ties[k:] for k in range(len(ties) + 1)):
            rows = _wrapped(sizes, wide, held)
            if rows and _fits(sizes, rows, wide, tall):
                return rows
    return [list(range(len(sizes)))]


def width_of(page):
    """The room for groups across a page, in grid steps."""
    return _usable(page)[0]


def room_of(sizes, rows):
    """``(number of the smallest page that holds the rows, their area)``."""
    page = next((k for k, p in enumerate(PAGES) if _fits(sizes, rows, *_usable(p))
                 and _long(sizes, rows) <= _usable(p)[0]), len(PAGES))  # fmt: skip
    return page, _long(sizes, rows) * _high(sizes, rows)


def _high(sizes, rows):
    return sum(max(sizes[i][1] for i in r) for r in rows) + ROW_GAP * (len(rows) - 1)


def _long(sizes, rows):
    return max(sum(sizes[i][0] for i in r) + GAP * (len(r) - 1) for r in rows)


def _fits(sizes, rows, wide, tall):
    """Do the rows go on a page of this room? Several also keep off the title block: the last one
    ends before it, or they all end above it."""
    high = _high(sizes, rows)
    if len(rows) < 2:
        return high <= tall
    ends = [sum(sizes[i][0] for i in r) + GAP * (len(r) - 1) for r in rows]
    last = (wide - max(ends)) / 2 + ends[-1]  # the drawing stands in the middle of the page
    return high <= tall - TITLE[1] or (high <= tall and last <= wide - TITLE[0])


def _wrapped(sizes, wide, tied):
    """The groups in rows no wider than this; None when one that has to stay whole is wider."""
    blocks = []
    for i in range(len(sizes)):
        if i in tied and blocks:
            blocks[-1].append(i)
        else:
            blocks.append([i])
    rows, used = [], math.inf
    for block in blocks:
        w = sum(sizes[i][0] for i in block) + GAP * (len(block) - 1)
        if w > wide:
            return None
        if used + GAP + w > wide:
            rows.append([])
            used = -GAP
        rows[-1] += block
        used += GAP + w
    return rows
