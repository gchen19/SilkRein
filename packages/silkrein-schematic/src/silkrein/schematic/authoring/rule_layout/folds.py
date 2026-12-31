"""A long chain of equal chips in rows (owner, 2026-12-29).

Of nine LED chips in one line: "the algorithm should consider the real estate of the drawing area
and consider making an additional row if necessary, so instead of a 1x9, it would be 1 row of 5 and
1 row of 4". So a chain that makes its group wider than an A3 page is folded into the fewest rows
that fit one, the first ones the longer. The rows stand one below the other, link under link, and
a wire leads from the end of each to the start of the next.
"""

from __future__ import annotations

import math

from .page_rows import width_of

PAGE = "A3"


def folds(a):
    """The nets of the arrangement ``a`` at which its chains turn to the next row."""
    out, wide = set(), width_of(PAGE)
    for chain in a.m.chains:
        s = next((s for s in a.sols if {*chain} <= {*s.at}), None)
        if s is None or _wide(s) <= wide:
            continue
        step = (_x(s, chain[-1]) - _x(s, chain[0])) / (len(chain) - 1)
        rest = _wide(s) - step * len(chain)
        links = max(2, math.floor((wide - rest) / step))
        rows = math.ceil(len(chain) / links)
        for k in _starts(len(chain), rows)[1:]:
            out |= _joins(a.m, *chain[k - 1 : k + 1])
    return frozenset(out)


def _starts(count, rows):
    """The first link of each row: nine in two rows are five and four."""
    size, more = divmod(count, rows)
    return [k * size + min(k, more) for k in range(rows)]


def _joins(m, one, two):
    return {n for n, on in m.nodes_of.items()
            if m.c(n) == "S" and {r for r, _p in on} == {one, two}}  # fmt: skip


def _wide(s):
    return s.box[2] - s.box[0]


def _x(s, ref):
    return s.x[s.at[ref]]


def in_one_column(m, columns):
    """The ``columns`` of groups with the rows of a folded chain one below the other."""
    for chain in m.chains if m.reading.folds else ():
        rows = [c for r in chain for c in columns if any(r in s.at for s in c)]
        rows = [c for k, c in enumerate(rows) if c not in rows[:k]]
        if len(rows) > 1:
            at = columns.index(rows[0])
            columns = [c for c in columns if c not in rows]
            columns.insert(at, [s for c in rows for s in c])
    return columns


def shifts(m, column):
    """How far right each group of a column stands: the first link of every row under the first one
    of the chain."""
    for chain in m.chains if m.reading.folds else ():
        first = [next((r for r in chain if r in s.at), None) for s in column]
        if len(column) > 1 and None not in first:
            at = [_x(s, r) for s, r in zip(column, first, strict=True)]
            return [round(max(at) - x) for x in at]
    return [0] * len(column)
