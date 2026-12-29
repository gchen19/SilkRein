"""Further sheets for a function that is too big for one page.

The owner's choice (2026-12-25): titled blocks on one page, and more sheets of the same function
when they do not fit."""

from __future__ import annotations

import collections
import itertools

from .page import box_of, pack
from .sections import PAPERS
from .wiring import natural

_EVERY = 9  # up to this many blocks every division is looked at


def _between(groups: list, nets: list) -> int:
    """How many more sheets than one the nets stand on, together."""
    out = 0
    for net in set().union(*nets):
        out += max(0, sum(any(net in nets[i] for i in g) for g in groups) - 1)
    return out


def _divisions(n: int, k: int):
    """Every way to put ``n`` blocks on exactly ``k`` sheets, once each."""

    def grow(i, groups):
        if i == n:
            if len(groups) == k:
                yield [list(g) for g in groups]
            return
        if len(groups) + n - i < k:
            return
        for g in groups:
            g.append(i)
            yield from grow(i + 1, groups)
            g.pop()
        if len(groups) < k:
            yield from grow(i + 1, [*groups, [i]])

    return grow(0, [])


def divide(nets: list, fits) -> list:
    """``[[block, ...], ...]``: the fewest sheets on which the blocks fit, with the fewest nets
    between them. ``nets[i]`` are the signals of block ``i``, ``fits(blocks)`` says if they go on
    one page. A block that fits on no page gets one of its own."""
    known = {}

    def ok(group):
        key = tuple(group)
        if key not in known:
            known[key] = len(group) < 2 or fits(group)
        return known[key]

    n = len(nets)
    if n <= _EVERY:
        for k in range(1, n + 1):
            ways = [(_between(g, nets), g) for g in _divisions(n, k) if all(map(ok, g))]
            if ways:
                return min(ways)[1]
    groups = []
    for i in range(n):  # many blocks: in their order, page after page
        if groups and ok([*groups[-1], i]):
            groups[-1].append(i)
        else:
            groups.append([i])
    while found := _better(groups, nets, ok):  # then move or swap while that cuts less
        groups = found
    return sorted(groups)


def _better(groups, nets, ok):
    """The best division that one move or one swap leads to, when it is better than this one."""
    now, tries = (len(groups), _between(groups, nets)), []
    for a, b in itertools.permutations(range(len(groups)), 2):
        for i in groups[a]:
            for j in (None, *groups[b]):
                new = [list(g) for g in groups]
                new[a] = sorted({*groups[a], j} - {i, None})
                new[b] = sorted({*groups[b], i} - {j})
                new = [g for g in new if g]
                rank = len(new), _between(new, nets)
                if rank < now:
                    tries.append((*rank, new))
    return next((t[2] for t in sorted(tries) if all(ok(g) for g in t[2])), None)


def further_sheets(work: list, rows: dict, function: dict, largest: str) -> dict:
    """``{"to": {(sheet, block): new sheet}, "function": {new sheet: its function}}`` when a
    function does not fit on the paper ``largest``, else nothing. ``work[k]``: ``sheet``, ``block``
    and ``signals`` of a block, ``rows[k]`` its drawing."""
    names = [p[0] for p in PAPERS]
    allowed = names[: names.index(largest) + 1]
    out, said, given = {}, {}, set(function.values())
    for f in dict.fromkeys(function[j["sheet"]] for j in work):
        mine = [k for k, j in enumerate(work) if function[j["sheet"]] == f]
        if any(rows[k]["result"] != "drawn" for k in mine):
            continue
        now = collections.defaultdict(list)
        for k in mine:
            now[work[k]["sheet"]].append(box_of(rows[k]))
        if all(len(v) == 1 or pack(v)[0] in allowed for v in now.values()):
            continue

        def fits(group, mine=mine):
            return pack([box_of(rows[mine[i]]) for i in group])[0] in allowed

        pages = divide([set(work[k]["signals"]) for k in mine], fits)
        # the product's name for such a page, unless a sheet of the division has it
        free = (n for n in (f"{f}_p{i}" for i in itertools.count(1)) if n not in given)
        for group in pages:
            name = next(free) if len(pages) > 1 else f
            said[name] = f
            out |= {(work[mine[g]]["sheet"], work[mine[g]]["block"]): name for g in group}
    return {"to": out, "function": said} if out else {}


def title_of(sheet: str, function: dict, titles: dict) -> str:
    """``Audio (2 of 3)`` for a further sheet, else its title or name."""
    f = function[sheet]
    said = titles.get(f) or f
    pages = sorted((s for s, g in function.items() if g == f), key=natural)
    return said if sheet == f else f"{said} ({pages.index(sheet) + 1} of {len(pages)})"
