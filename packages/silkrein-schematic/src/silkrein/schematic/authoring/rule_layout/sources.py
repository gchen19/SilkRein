"""The small source symbols the emitter hangs on a signal that comes in from nowhere: where they
stand, so that no text and no part is put there first."""

from __future__ import annotations

from collections import defaultdict

from .grid import G, boxes_overlap, on_segment, point
from .outside import outside

_LONG = 2.286  # how far the symbol reaches out from the end of the wire
_UNFED = {"input", "unspecified"}  # an input that shares its net with these alone has no driver
_HALF = 0.762  # half its height
_LONGER = 12  # grid steps a wire may grow to bring its source clear of a name


def pin_types(d):
    """``{net: the types of its pins}``"""
    kinds = defaultdict(set)
    for r in d.parts:
        for q in d.pins(r):
            if q.net:
                kinds[q.net].add(q.type)
    return kinds


def fed_nets(d) -> list[str]:
    """The nets with an input on them and nothing that could drive it, here or outside the block."""
    beyond = outside(d.spec)
    return sorted(n for n, k in pin_types(d).items() if "input" in k <= _UNFED
                  and n not in beyond.ports and n not in beyond.away)  # fmt: skip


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


def _spots(d):
    """``{net: (point, rotation)}`` of the sources that this drawing will get."""
    spots = {n: source_spot(d, n) for n in fed_nets(d) if not d.is_ground(n)}
    return {n: spot for n, spot in spots.items() if spot}


def _box(at, rot):
    (x, y), way = at, 1 if rot else -1
    x0, x1 = sorted((x, x + way * _LONG))
    return x0, y - _HALF, x1, y + _HALF


def source_boxes(d) -> list:
    """``[(net, drawn box)]`` of the sources that this drawing will get."""
    return [(n, _box(*spot)) for n, spot in _spots(d).items()]


def clear_sources(d, scene):
    """Lead the wire of each source that stands on a name further out, past the name: the name in
    the next row is often longer than its own. Without room there it stays."""
    for net, (at, rot) in _spots(d).items():
        names = [d.label_box(*x) for x in d.labels]
        if not any(boxes_overlap(_box(at, rot), b) for b in names):
            continue
        i, (_n, a, b) = next((i, w) for i, w in enumerate(d.wires) if w[0] == net and at in w[1:])
        sc = scene(d)
        sc.sources = [b for n, b in source_boxes(d) if n != net]
        for k in range(1, _LONGER + 1):
            end = point((at[0] + k * G * (1 if rot else -1), at[1]))
            if not sc.free(net, at, end, (), (at,)):
                break
            if sc.clear(_box(end, rot), -0.05):  # it touches its own wire
                d.wires[i] = (net, a if b == at else b, end)
                break
