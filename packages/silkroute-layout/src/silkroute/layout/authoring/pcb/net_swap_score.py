"""#466 — what moving nets between pads does to a placed board's ratsnest.

Two numbers, from pad positions alone, no router: the crossings between the
nets' minimum spanning trees (the count ``check_placement`` reports) and the
total half-perimeter wirelength. Poured nets are left out of both, as there:
a plane makes no lateral demand.

:class:`NetSwapScore` keeps the board's own count and re-derives only the
nets a swap touches, so scoring hundreds of swaps is cheap.
"""
from __future__ import annotations

from .placement_board import PlacedBoard
from .placement_check import _mst_edges
from .routability_oracle import _segments_cross

__all__ = ["NetSwapScore"]

Node = tuple[str, str]                       # (ref, pad number)
Point = tuple[float, float]
Edge = tuple[Point, Point]


def _hpwl(points: list[Point]) -> float:
    if len(points) < 2:
        return 0.0
    xs, ys = zip(*points, strict=True)
    return max(xs) - min(xs) + max(ys) - min(ys)


def _crossings(a: list[Edge], b: list[Edge]) -> int:
    return sum(1 for u, v in a for p, q in b if _segments_cross(u, v, p, q))


class NetSwapScore:
    """The ratsnest of ``board``, and of ``board`` with nets moved."""

    def __init__(self, board: PlacedBoard) -> None:
        self.excluded = board.poured_nets()
        self.at: dict[Node, list[Point]] = {}
        self.net_of: dict[Node, str] = {}
        self.nodes: dict[str, set[Node]] = {}
        for pad in board.pads:
            if not pad.layers:
                continue
            node = (pad.ref, pad.num)
            self.at.setdefault(node, []).append((round(pad.at[0], 4), round(pad.at[1], 4)))
            if pad.net:
                self.net_of[node] = pad.net
                self.nodes.setdefault(pad.net, set()).add(node)
        self._hpwl: dict[str, float] = {}
        self._edges: dict[str, list[Edge]] = {}
        for net, nodes in sorted(self.nodes.items()):
            if net not in self.excluded:
                self._edges[net], self._hpwl[net] = self._measure(nodes)
        self.crossings = self._among(self._edges, set(self._edges))
        self.hpwl_mm = sum(self._hpwl.values())

    def _measure(self, nodes: set[Node]) -> tuple[list[Edge], float]:
        points = [p for n in sorted(nodes) for p in self.at[n]]
        return _mst_edges(points), _hpwl(points)

    @staticmethod
    def _among(edges: dict[str, list[Edge]], changed: set[str]) -> int:
        """Crossings between nets, of which at least one is in ``changed``."""
        return sum(_crossings(edges[a], edges[b])
                   for a in changed for b in edges
                   if a != b and (b not in changed or a < b))

    def after(self, moves: list[tuple[str, Node, Node]]) -> tuple[int, float]:
        """``(crossings, half-perimeter mm)`` once each ``(net, from, to)`` of
        ``moves`` has taken its net from one pad to the other."""
        nodes = {net: set(self.nodes[net]) for net, _, _ in moves}
        for net, source, _ in moves:
            nodes[net].discard(source)
        for net, _, target in moves:
            nodes[net].add(target)
        changed = {n for n in nodes if n not in self.excluded}
        edges, hpwl = dict(self._edges), self.hpwl_mm
        for net in changed:
            edges[net], length = self._measure(nodes[net])
            hpwl += length - self._hpwl[net]
        crossings = (self.crossings - self._among(self._edges, changed)
                     + self._among(edges, changed))
        return crossings, hpwl
