"""The small source symbols the emitter hangs on a signal that comes in from nowhere: where they
stand, so that no text and no part is put there first."""

from __future__ import annotations

from collections import defaultdict

from .grid import on_segment

_LONG = 2.286  # how far the symbol reaches out from the end of the wire
_UNFED = {"input", "unspecified"}  # an input that shares its net with these alone has no driver
_HALF = 0.5  # half its height, less the empty strip that the box of a name has over the letters


def pin_types(d):
    """``{net: the types of its pins}``"""
    kinds = defaultdict(set)
    for r in d.parts:
        for q in d.pins(r):
            if q.net:
                kinds[q.net].add(q.type)
    return kinds


def fed_nets(d) -> list[str]:
    """The nets with an input on them and nothing that could drive it."""
    return sorted(n for n, k in pin_types(d).items() if "input" in k <= _UNFED)


def source_spot(d, net):
    """Open wire end of a net, where what feeds it would come in: ``(point, rotation)``."""
    ends = defaultdict(list)
    wires = [(a, b) for n, a, b in d.wires if n == net]
    for a, b in wires:
        ends[a].append(b)
        ends[b].append(a)
    busy = {q.at for r in d.parts for q in d.pins(r)}
    for p, qs in sorted(ends.items()):
        lone = len(qs) == 1 and p not in busy and qs[0][1] == p[1]
        if lone and not any(on_segment(p, a, b) and p not in (a, b) for a, b in wires):
            return p, 0 if qs[0][0] > p[0] else 180
    return None


def source_boxes(d) -> list:
    """``[(net, drawn box)]`` of the sources that this drawing will get."""
    out = []
    for n in fed_nets(d):
        spot = None if d.is_ground(n) else source_spot(d, n)
        if spot:
            (x, y), rot = spot
            x0, x1 = (x, x + _LONG) if rot else (x - _LONG, x)
            out.append((n, (x0, y - _HALF, x1, y + _HALF)))
    return out
