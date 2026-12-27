"""Where a track has pour copper on the layers next to it (#861, #862).

A track's centre line is cut exactly at every edge of every pour polygon, so a
gap is found whatever its width; until #862 the plane checks looked at points
0.5 mm apart and a plane split by 0.3 mm read as whole. An arc is flattened to
chords within :data:`ARC_ERR_MM` of it (``_Track.path``).
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import pairwise

import numpy as np
from silkrein.core.analysis.pdn_parse import zone_copper_polygons

Point = tuple[float, float]

#: Chord error of a flattened arc.
ARC_ERR_MM = 0.005
#: A shorter gap is not one: two pours that abut are written with points a few
#: um apart, and no fab holds copper this close open (their clearance floors
#: start near 0.05 mm).
GAP_FLOOR_MM = 0.01


class Poly:
    """One pour polygon as arrays. ``net_id`` and ``key`` (one per polygon) name it."""

    __slots__ = ("box", "key", "net_id", "nx", "ny", "x", "y")

    def __init__(self, points: Iterable[Point], net_id: int, key: int):
        pts = np.asarray(list(points), dtype=float).reshape(-1, 2)
        self.x, self.y = pts[:, 0], pts[:, 1]
        self.nx, self.ny = np.roll(self.x, -1), np.roll(self.y, -1)
        self.box = (self.x.min(), self.y.min(), self.x.max(), self.y.max())
        self.net_id, self.key = net_id, key

    def holds(self, x: float, y: float) -> bool:
        """``_point_in_poly``'s answer (a ray cast), over the arrays."""
        x0, y0, x1, y1 = self.box
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            return False
        hit = np.nonzero((self.y > y) != (self.ny > y))[0]
        ax, ay, bx, by = self.x[hit], self.y[hit], self.nx[hit], self.ny[hit]
        return bool(np.count_nonzero(x < ax + (y - ay) * (bx - ax) / (by - ay)) % 2)

    def inside(self, a: Point, b: Point) -> list[tuple[float, float]]:
        """The parts of segment ``a -> b`` inside, as ``(from, to)`` in 0..1.

        Every edge that crosses the infinite line through ``a`` and ``b`` is met
        once (an end point on the line counts as below it), so the crossings
        come in pairs and the line is inside between the two of each pair. A
        hole joined to the outline by a slit (how KiCad writes one) needs
        nothing more: the slit is crossed twice at one place."""
        x0, y0, x1, y1 = self.box
        if (max(a[0], b[0]) < x0 or min(a[0], b[0]) > x1
                or max(a[1], b[1]) < y0 or min(a[1], b[1]) > y1):
            return []
        ux, uy = b[0] - a[0], b[1] - a[1]
        side = ux * (self.y - a[1]) - uy * (self.x - a[0])
        side_n = ux * (self.ny - a[1]) - uy * (self.nx - a[0])
        hit = np.nonzero((side > 0) != (side_n > 0))[0]
        if not len(hit):
            return []
        f = side[hit] / (side[hit] - side_n[hit])
        px = self.x[hit] + f * (self.nx[hit] - self.x[hit])
        py = self.y[hit] + f * (self.ny[hit] - self.y[hit])
        s = np.sort(((px - a[0]) * ux + (py - a[1]) * uy) / (ux * ux + uy * uy))
        return [(max(lo, 0.0), min(hi, 1.0))
                for lo, hi in zip(s[::2].tolist(), s[1::2].tolist(), strict=True)
                if hi > 0.0 and lo < 1.0 and hi > lo]


@dataclass
class Gap:
    """One run of track with no copper beside it. ``pieces`` are its straight
    parts; ``ends`` its (up to two) ends, each with the :attr:`Poly.key` of the
    polygon that begins there, or ``None`` where the track itself ends."""
    layer: str
    pieces: list[tuple[Point, Point]] = field(default_factory=list)
    ends: list[tuple[Point, int | None]] = field(default_factory=list)

    @property
    def length_mm(self) -> float:
        return sum(math.dist(a, b) for a, b in self.pieces)

    def middle(self) -> Point:
        """The point half-way along."""
        left = self.length_mm / 2.0
        for a, b in self.pieces:
            d = math.dist(a, b)
            if d >= left and d > 0:
                return at(a, b, left / d)
            left -= d
        return self.pieces[-1][1]


@dataclass
class Cover:
    """What :meth:`PourCopper.cover` measured over some tracks."""
    length_mm: float = 0.0
    covered_mm: float = 0.0
    by_net: dict[int, float] = field(default_factory=lambda: defaultdict(float))
    by_layer: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    gaps: list[Gap] = field(default_factory=list)
    sampled: int = 0
    referenced: int = 0

    @property
    def fraction(self) -> float | None:
        return self.covered_mm / self.length_mm if self.length_mm > 0 else None


def at(a: Point, b: Point, f: float) -> Point:
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)


def _minus(spans: list, cut: list) -> list:
    """``spans`` (``(from, to, …)``) without the intervals ``cut``."""
    for lo, hi in cut:
        spans = [piece for s in spans for piece in
                 ((s[0], min(s[1], lo), *s[2:]), (max(s[0], hi), s[1], *s[2:]))
                 if piece[1] > piece[0]]
    return spans


def _between(spans: list) -> list[tuple[float, float]]:
    """The parts of 0..1 that joined ``spans`` leave out."""
    marks = [0.0, *(v for s in spans for v in s[:2]), 1.0]
    return [(lo, hi) for lo, hi in zip(marks[::2], marks[1::2], strict=True) if hi > lo]


def union(spans: Iterable[tuple], floor: float) -> list[list]:
    """``[from, to, first key, last key]`` of the joined ``(from, to, key)``
    spans; a break shorter than ``floor`` is none."""
    out: list[list] = []
    for lo, hi, key in sorted(spans, key=lambda s: s[:2]):
        if out and lo - out[-1][1] < floor:
            if hi > out[-1][1]:
                out[-1][1], out[-1][3] = hi, key
        else:
            out.append([lo, hi, key, key])
    if out and out[0][0] < floor:
        out[0][0] = 0.0
    if out and 1.0 - out[-1][1] < floor:
        out[-1][1] = 1.0
    return out


class PourCopper:
    """The pour polygons of a parsed board, per layer.

    ``keep(zone)`` says which pours count (all by default). :attr:`source` is where the
    polygons came from: ``"fill"``, ``"outline"`` (never filled: an upper bound),
    ``"mixed"`` or ``"none"``."""

    def __init__(self, pcb: dict, keep: Callable[[object], bool] | None = None):
        self.by_layer: dict[str, list[Poly]] = {}
        sources: set[str] = set()
        filled: set[str] = set()
        key = 0
        for z in pcb["zones"]:
            if keep is not None and not keep(z):
                continue
            for ly in z.layers:
                polys, src = zone_copper_polygons(z, ly)
                sources.add(src)
                if src == "fill":
                    filled.add(ly)
                for points in polys:
                    if len(points) >= 3:
                        key += 1
                        self.by_layer.setdefault(ly, []).append(Poly(points, z.net_id, key))
        self.source = ("mixed" if len(sources) > 1 else next(iter(sources), "none"))
        # SR-664: an OUTLINE spans a rule area that bars pour; a fill (SR-712)
        # already stops at it.
        self.barred: dict[str, list[Poly]] = {}
        for k in pcb.get("keepouts", []):
            for ly in k.layers if k.blocks_copperpour and len(k.outline) >= 3 else ():
                if ly not in filled:
                    self.barred.setdefault(ly, []).append(Poly(k.outline, -1, 0))

    def spans(self, a: Point, b: Point, layers: Iterable[str],
              skip_net: int | None = None) -> list[tuple[float, float, Poly]]:
        """``(from, to, polygon)`` of the parts of ``a -> b`` over a pour on any
        of ``layers``, unjoined. ``skip_net``: this net's own pours do not count."""
        out: list[tuple] = []
        for ly in layers:
            got = [(lo, hi, p) for p in self.by_layer.get(ly, ()) if p.net_id != skip_net
                   for lo, hi in p.inside(a, b)]
            if got:
                got = _minus(got, [s for k in self.barred.get(ly, ()) for s in k.inside(a, b)])
            out += got
        return out

    def cover(self, tracks: Iterable, layers_of, *, step_mm: float | None = None,
              skip_net: int | None = None, every_layer: bool = False) -> Cover:
        """How much of ``tracks`` lies over a pour on the layers
        ``layers_of(track layer)`` names (on each of them with ``every_layer``),
        and where it does not. ``step_mm``
        also counts the sample points that far apart, as the checks did before
        #862 (``sampled`` / ``referenced``); it decides nothing."""
        out = Cover()
        runs: list[Gap] = []
        begins: dict[tuple, int] = {}        # (layer, track end) -> polygon there
        for t in tracks:
            path = t.path(ARC_ERR_MM)
            for a, b in pairwise(path):
                length = math.dist(a, b)
                if length <= 0:
                    continue
                floor = GAP_FLOOR_MM / length
                each = {ly: self.spans(a, b, [ly], skip_net) for ly in layers_of(t.layer)}
                spans = [s for got in each.values() for s in got]
                joined = union(((lo, hi, p.key) for lo, hi, p in spans), floor)
                for ly, got in each.items():
                    whole = union(((lo, hi, p.key) for lo, hi, p in got), floor)
                    out.by_layer[ly] += length * sum(hi - lo for lo, hi, *_ in whole)
                    if every_layer:
                        joined = [j for j in _minus(joined, _between(whole))
                                  if j[1] - j[0] >= floor]
                out.length_mm += length
                out.covered_mm += length * sum(hi - lo for lo, hi, *_ in joined)
                for net in {p.net_id for *_, p in spans}:
                    mine = union(((lo, hi, 0) for lo, hi, p in spans if p.net_id == net),
                                 floor)
                    out.by_net[net] += length * sum(hi - lo for lo, hi, *_ in mine)
                if step_mm:
                    n = max(1, int(length / step_mm))
                    out.sampled += n + 1
                    out.referenced += sum(math.floor(hi * n + 1e-9) - math.ceil(lo * n - 1e-9) + 1
                                          for lo, hi, *_ in joined)
                if joined and joined[0][0] <= 0:
                    begins.setdefault((t.layer, _q(a)), joined[0][2])
                if joined and joined[-1][1] >= 1:
                    begins.setdefault((t.layer, _q(b)), joined[-1][3])
                runs += _breaks(t.layer, a, b, joined)
        out.gaps = _join(runs, begins)
        return out


def _q(p: Point) -> Point:
    return (round(p[0], 4), round(p[1], 4))


def _breaks(layer: str, a: Point, b: Point, joined: list[list]) -> list[Gap]:
    """The uncovered parts of ``a -> b``, given its covered ones."""
    out, last, key = [], 0.0, None
    for lo, hi, first, final in [*joined, [1.0, 1.0, None, None]]:
        if lo > last:
            out.append(Gap(layer, [(at(a, b, last), at(a, b, lo))],
                           [(at(a, b, last), key), (at(a, b, lo), first)]))
        last, key = hi, final
    return out


def _join(runs: list[Gap], begins: dict[tuple, int]) -> list[Gap]:
    """Gaps that go on past a track's end into the next track, as one."""
    root = list(range(len(runs)))

    def find(i: int) -> int:
        while root[i] != i:
            i = root[i]
        return i

    met: dict[tuple, list[int]] = defaultdict(list)
    for i, g in enumerate(runs):
        for p, key in g.ends:
            if key is None:
                met[g.layer, _q(p)].append(i)
    for same in met.values():
        for i in same[1:]:
            root[find(i)] = find(same[0])
    groups: dict[int, list[Gap]] = defaultdict(list)
    for i, g in enumerate(runs):
        groups[find(i)].append(g)
    out = []
    for parts in groups.values():
        layer = parts[0].layer
        ends = [(p, key if key is not None else begins.get((layer, _q(p))))
                for g in parts for p, key in g.ends]
        free = [e for e in ends if e[1] is not None or len(met[layer, _q(e[0])]) < 2]
        out.append(Gap(layer, [pc for g in parts for pc in g.pieces],
                       _outer(free or ends)))
    return out


def _outer(ends: list) -> list:
    """The two ends of a gap; the two farthest apart of a branched one's."""
    if len(ends) <= 2:
        return ends
    return list(max(((p, q) for i, p in enumerate(ends) for q in ends[i + 1:]),
                    key=lambda pq: math.dist(pq[0][0], pq[1][0])))


def layers_beside(copper: list[str]):
    """``track layer -> the copper layers next to it`` in the board's own order."""
    beside = {ly: [*copper[max(i - 1, 0):i], *copper[i + 1:i + 2]]
              for i, ly in enumerate(copper)}
    return lambda layer: beside.get(layer, [])
