"""Wires that run up the open back of a header (#952).

Many header symbols draw no box, only the ends of their pins. A wire that runs close along those
ends looks as if it joined every pin it passes. So the columns leave it more room there than beside
a box (:func:`step_back`). A wire that is drawn later in the place of names (:mod:`.rewire`) does
not go there at all: round the back of a header the names are easier to read.
"""

from __future__ import annotations

import functools
import itertools
import re

from .cost import set_columns
from .grid import G

NEAR = 7.0  # millimetres from the ends of the pins: a wire closer than this is a fault
ROUND = 13.0  # and no wire takes the place of names closer than this
FEW = 2  # a wire past so many pins looks as if it joined them
_DRAWN = ("rectangle", "polyline", "arc", "circle", "bezier")
_SHAPE = re.compile(rf"\(({'|'.join(_DRAWN)}|pin|text|property|symbol)\b")
_POINT = re.compile(r"\((?:start|mid|end|xy|center)\s+(-?[\d.]+)\s+(-?[\d.]+)\)")
_RADIUS = re.compile(r"\(radius\s+([\d.]+)\)")


@functools.lru_cache(maxsize=256)
def _tallest(block):
    """The height of the tallest line or shape that a symbol draws, in millimetres, its pins left
    out."""
    out, marks = 0.0, list(_SHAPE.finditer(block))
    for a, b in zip(marks, [*marks[1:], None], strict=True):
        if a[1] in _DRAWN:
            text = block[a.start() : b.start() if b else None]
            ys = [float(y) for _x, y in _POINT.findall(text)]
            wide = 2 * sum(map(float, _RADIUS.findall(text)))
            out = max(out, max(ys, default=0) - min(ys, default=0) + wide)
    return out


def is_open(block, rows):
    """Does the symbol draw nothing that joins one of the ``rows`` of its pins, in millimetres, to
    the next?"""
    steps = [b - a for a, b in itertools.pairwise(sorted(rows))]
    return bool(steps) and _tallest(block) < min(steps)


# --- on the arrangement that the search found
def step_back(sv, s):
    """Give the wires up an open back more room. The arrangement stays as it is."""
    set_columns(sv, s, _passed(sv.m, s))


def _passed(m, s):
    """``{(column, side of it)}`` where a wire runs up the open back of a header; side 0 is the
    left."""
    out = set()
    for r in set(m.conn) & set(s.at):
        pins = [(at[1], way[0]) for *_pin, at, way in m.dev_pins(r, s.opt[r].get("mir"))[0]]
        rows = {y for y, _way in pins}
        if len({way for _y, way in pins}) > 1 or not pins[0][1]:
            continue
        if not is_open(m.d.cat.block(m.d.parts[r].symbol), {y * G for y in rows}):
            continue
        i, side = s.key.index((r, 0)), int(pins[0][1] < 0)
        c = s.layer_of[i] + side
        for n in s.tracks.get(c, ()):
            ends = [s.y[j] + dy for ports in s.chan[c][n] for j, dy in ports]
            if sum(min(ends) <= s.y[i] + y <= max(ends) for y in rows) >= FEW:
                out.add((s.layer_of[i], side))
    return out


# --- on the sheet
def open_backs(d, reach):
    """``[(reference, x0, x1, rows)]``: the strip behind each header without a box, ``reach``
    millimetres wide, and the rows of its pins."""
    out = []
    for r in d.parts:
        pins = d.pins(r)
        ways = {q.out for q in pins}
        rows = {q.at[1] for q in pins}
        if ways not in ({(1, 0)}, {(-1, 0)}) or not is_open(d.cat.block(d.parts[r].symbol), rows):
            continue
        way = next(iter(ways))[0]
        x = max(-way * d.lead(q)[1][0] for q in pins) * -way
        out.append((r, *sorted((x, x - way * reach)), rows))
    return out


def behind_headers(d, reach=NEAR):
    """``[(net, reference)]`` of the upright wires that run up an open back, no further than
    ``reach`` from the pins."""
    return [
        (n, r)
        for r, x0, x1, rows in open_backs(d, reach)
        for n, a, b in d.wires
        if a[0] == b[0] and x0 < a[0] < x1
        and sum(min(a[1], b[1]) <= y <= max(a[1], b[1]) for y in rows) >= FEW
    ]  # fmt: skip
