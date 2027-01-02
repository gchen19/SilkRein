"""Equal channels: parts of the circuit that occur several times, wired alike.

Four relays with a diode, a LED and a terminal each are one layout made four times. The search
moves such channels as copies of one another: the first says where its parts are round its anchor,
the others have theirs in the same places, and the anchors stand in a row at one pitch. So equal
channels come out alike because nothing else is ever tried, not because a term asks for it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ..footprint_geom import _rotate2
from .intents import CONNECTORS, Netlist, is_chip

ROUNDS = 6
#: Links along a rail, which as a net ties nothing together.
TIES = ("decoupling", "bulk", "protection")
#: A net with more parts than this ties nothing together.
MOST_ON_A_NET = 8
MOST_CHANNELS = 16


@dataclass
class Group:
    """``channels[n][role]`` is a part's index; role 0 is the anchor."""

    channels: list[list[int]]
    edges: tuple[str, ...] = ()

    @property
    def members(self) -> list[int]:
        return [i for ch in self.channels for i in ch]


def find_channels(nl: Netlist, links) -> list[list[list[str]]]:
    """``[[[ref, ...] per channel] per group]``, the parts of each channel in the same order."""
    parts, colour = nl.problem.parts, _colours(nl, links)
    count: dict[object, int] = {}
    for p in parts:
        count[colour[p.ref]] = count.get(colour[p.ref], 0) + 1
    again = {p.ref for p in parts if count[colour[p.ref]] > 1}
    root = {r: r for r in again}

    def find(r):
        while root[r] != r:
            r = root[r]
        return r

    ties = [sorted({r for r, _ in nl.nets[n]}) for n in _signals(nl)]
    ties += [sorted({ln.a[0], ln.b[0]}) for ln in links if ln.kind in TIES]
    for refs in ties:
        mine = [r for r in refs if r in again]
        # a net two equal parts share joins channels, it is not inside one
        if len({colour[r] for r in mine}) == len(mine) > 1:
            for r in mine[1:]:
                root[find(r)] = find(mine[0])
    made: dict[str, list[str]] = {}
    for p in parts:
        if p.ref in again:
            made.setdefault(find(p.ref), []).append(p.ref)
    alike: dict[tuple, list[list[str]]] = {}
    for refs in made.values():
        order = sorted(refs, key=lambda r: (_rank(nl, r), str(colour[r])))
        if len(refs) > 1:
            alike.setdefault(tuple(colour[r] for r in order), []).append(order)
    return [g for g in alike.values() if 2 <= len(g) <= MOST_CHANNELS]


def _rank(nl, ref):
    """The anchor first: a connector, else the biggest part."""
    p = nl.problem.by_ref[ref]
    return (p.prefix not in CONNECTORS, -round(p.area, 2))


def _signals(nl) -> list[str]:
    return [
        n
        for n, nodes in nl.nets.items()
        if n not in nl.ground and n not in nl.supply and len(nodes) <= MOST_ON_A_NET
    ]


def _colours(nl, links) -> dict[str, int]:
    """Parts of one colour cannot be told apart by what they are and what they are wired to."""
    parts = nl.problem.parts
    of = {p.ref: (p.prefix, p.footprint, p.value if is_chip(p) else "") for p in parts}
    of = _numbered(of)
    signals = set(_signals(nl))
    serves: dict[str, list] = {p.ref: [] for p in parts}
    for ln in links:
        if ln.kind in TIES:
            serves[ln.a[0]].append((ln.b[0], nl.pad(ln.b).num, "to", ln.kind))
            serves[ln.b[0]].append((ln.a[0], nl.pad(ln.b).num, "from", ln.kind))
    for _ in range(ROUNDS):
        size: dict[int, int] = {}
        for c in of.values():
            size[c] = size.get(c, 0) + 1
        net = {}
        for n in nl.nets:
            if n in nl.ground:
                net[n] = "ground"
            elif n not in signals:
                net[n] = "rail"
            else:
                # which of its pins a part there is only once offers each channel says nothing
                net[n] = tuple(
                    sorted(
                        (of[r], nl.pad((r, k)).num if size[of[r]] > 1 else "")
                        for r, k in nl.nets[n]
                    )
                )
        # nor does which pin of the one terminal block a channel's clamp is at
        at_one = {r for r, c in of.items() if size[c] == 1}
        of = _numbered(
            {
                p.ref: (
                    of[p.ref],
                    tuple(sorted((q.num, str(net.get(q.net, ""))) for q in p.pads)),
                    tuple(
                        sorted(
                            (of[r], "" if kind == "protection" and r in at_one else num, way)
                            for r, num, way, kind in serves[p.ref]
                        )
                    ),
                )
                if size[of[p.ref]] > 1
                else ("once", of[p.ref])
                for p in parts
            }
        )
    return of


def _numbered(of: dict) -> dict[str, int]:
    names = {c: n for n, c in enumerate(sorted(set(of.values()), key=str))}
    return {r: names[c] for r, c in of.items()}


# ── moving a group ────────────────────────────────────────────────────────


def frame(s, group: Group) -> tuple[list[list[int]], list, tuple[float, float]]:
    """``(channels in their order along the row, relative poses of the roles, pitch)``."""
    pts = [s.at[ch[0]].tolist() for ch in group.channels]
    wide = max(p[0] for p in pts) - min(p[0] for p in pts)
    tall = max(p[1] for p in pts) - min(p[1] for p in pts)
    k = 0 if wide > tall else 1
    order = sorted(range(len(pts)), key=lambda n: (pts[n][k], n))
    row = [group.channels[n] for n in order]
    a, b, steps = pts[order[0]], pts[order[-1]], max(len(pts) - 1, 1)
    return row, relative(s, row[0]), ((b[0] - a[0]) / steps, (b[1] - a[1]) / steps)


def relative(s, channel) -> list[tuple[float, float, float]]:
    """Where each part is as its anchor sees it."""
    x, y = s.at[channel[0]].tolist()
    turn = s.rot[channel[0]]
    out = []
    for i in channel:
        dx, dy = _rotate2(s.at[i, 0] - x, s.at[i, 1] - y, -turn)
        out.append((dx, dy, (s.rot[i] - turn) % 360))
    return out


def poses(row, rel, start, pitch, turn) -> dict[int, tuple[float, float, float]]:
    """All parts of the group: anchors from ``start`` on at ``pitch``, turned ``turn``."""
    out = {}
    around = [(*_rotate2(dx, dy, turn), (q + turn) % 360) for dx, dy, q in rel]
    for n, channel in enumerate(row):
        x, y = round(start[0] + n * pitch[0], 2), round(start[1] + n * pitch[1], 2)
        for i, (dx, dy, q) in zip(channel, around, strict=True):
            out[i] = (x + dx, y + dy, q)
    return out


def alike(s, group: Group, slack: float = 0.05) -> bool:
    first = relative(s, group.channels[0])
    return all(
        math.dist(a[:2], b[:2]) <= slack and a[2] == b[2]
        for ch in group.channels[1:]
        for a, b in zip(first, relative(s, ch), strict=True)
    )
