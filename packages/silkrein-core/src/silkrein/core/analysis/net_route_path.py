"""The routed path of one net, pad to pad (#688).

A length match compares how far a signal travels, which is not the sum of the
net's copper: an open net, a dead-end stub and an orphan segment all add copper
and no path. :func:`net_route_path` joins a net's tracks, vias and pads into a
graph and returns the length only when the graph is one unbranched chain between
two pads; otherwise it returns why there is no such length.

What joins what is KiCad's connectivity rule: two items meet wherever their copper
overlaps on a layer (:func:`~silkrein.core.copper_overlap.touch`, which the count of a
net's pieces goes by too). Where an anchor of one (a track end, a via centre, a pad
centre) lies in the copper of the other, the path goes there. Copper that only overlaps
beside its anchors (two round track ends, a track over the edge of a pad) is joined last,
between the nearest points of the two, and only if nothing else joins them (#1048). A
chain through a pad is measured to the pad's centre.

* A via's barrel counts between the layers the chain uses, middle of copper to
  middle of copper (KiCad's own figure is one copper thickness more per via). A
  plated pad's own barrel does not.
* A dead end no longer than the net's widest track is a drawing artefact inside
  the joint, not a branch.
* Pads of one part tied together by a few mm of copper at an end of the route (a
  USB-C receptacle's A6 and B6) are one end, and the route is measured from where it
  leaves them: :mod:`.pad_ties` has the rule and its limit.
* A pour joins copper with no path length of its own, so a net that has one
  (teardrops apart) has no measurable path.
* A net with no pad on the board (a coupon, a test structure) is measured between
  the two ends of its track, and :attr:`RoutePath.pads` says so by being empty.
* Pads that are one through their part (a jumper) and drawings on the net are not
  followed: a net that needs one of them to be whole reads as not connected.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import combinations, pairwise

from ..copper_overlap import Blob, gap, touch
from .pad_ties import PadTie, merge_pad_ties
from .parsed_copper import pad_copper, pad_land, track_copper, via_copper, via_span
from .pdn_parse import copper_layers_on, pad_rect_of

#: Two points nearer than this are one point: far below any fab's resolution.
_SAME_MM = 1e-3
#: Chord error of the polyline an arc's contacts are looked up on, and of the one
#: its length is taken from.
_ARC_CONTACT_MM = 0.002
_ARC_LENGTH_MM = 1e-5

Point = tuple[float, float]


@dataclass(frozen=True)
class RoutePath:
    """An unbranched route. ``length_mm`` includes ``via_length_mm``."""
    length_mm: float
    via_length_mm: float
    via_count: int
    pads: tuple[str, ...]          # the two ends, or () on a net with no pad; tied
                                   # pads that are one end read "J1.A6+J1.B6"
    pads_between: tuple[str, ...]  # the pads it runs through on the way
    tracks: tuple                  # the parsed tracks of the route
    loose_mm: float                # copper of the net that is joined to none of it
    ties: tuple[PadTie, ...] = ()  # the ends that are several pads of one part


@dataclass
class _Line:
    """A track as a polyline, with the graph nodes found along it."""
    track: object
    pts: list[Point]
    at: list[float]                # distance along ``pts``, per vertex
    scale: float                   # true length / polyline length (an arc's)
    cuts: list[tuple[float, tuple, float]] = field(default_factory=list)

    def nearest(self, p: Point) -> tuple[float, float, Point]:
        """``(distance from p, distance along, the point)`` of the closest point."""
        best = (math.inf, 0.0, self.pts[0])
        for a, b, s0 in zip(self.pts, self.pts[1:], self.at, strict=False):
            dx, dy = b[0] - a[0], b[1] - a[1]
            n = dx * dx + dy * dy
            t = 0.0 if n == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx
                                                      + (p[1] - a[1]) * dy) / n))
            q = (a[0] + t * dx, a[1] + t * dy)
            d = math.dist(p, q)
            if d < best[0]:
                best = (d, s0 + t * math.sqrt(n), q)
        return best


def _line(track) -> _Line:
    pts = track.path(_ARC_CONTACT_MM)
    at = [0.0]
    for a, b in pairwise(pts):
        at.append(at[-1] + math.dist(a, b))
    true = at[-1]
    if track.mid is not None:
        fine = track.path(_ARC_LENGTH_MM)
        true = sum(math.dist(a, b) for a, b in pairwise(fine))
    return _Line(track, pts, at, true / at[-1] if at[-1] else 1.0)


def _holds_point(pad, layer: str, p: Point) -> bool:
    """Is ``p`` in the pad's copper? In its true shape: the corner of a round pad's
    rectangle is board."""
    if not pad.stack and pad_rect_of(pad).distance(*p) > _SAME_MM:
        return False
    at = Blob([p])
    return any(gap(at, on) <= _SAME_MM for on in pad_land(pad, layer))


def _nearest_points(a: _Line, b: _Line) -> tuple[float, tuple, tuple]:
    """``(distance, (along a, point), (along b, point))`` where two centrelines are
    nearest: where they cross, or at a vertex of one of them."""
    best = (math.inf, (0.0, a.pts[0]), (0.0, b.pts[0]))
    for p, s in zip(a.pts, a.at, strict=True):
        d, t, q = b.nearest(p)
        best = min(best, (d, (s, p), (t, q)))
    for q, t in zip(b.pts, b.at, strict=True):
        d, s, p = a.nearest(q)
        best = min(best, (d, (s, p), (t, q)))
    for (p0, p1), s0 in zip(pairwise(a.pts), a.at, strict=False):
        ux, uy = p1[0] - p0[0], p1[1] - p0[1]
        for (q0, q1), t0 in zip(pairwise(b.pts), b.at, strict=False):
            vx, vy = q1[0] - q0[0], q1[1] - q0[1]
            wx, wy = q0[0] - p0[0], q0[1] - p0[1]
            turn = ux * vy - uy * vx
            if turn == 0:
                continue
            f, g = (wx * vy - wy * vx) / turn, (wx * uy - wy * ux) / turn
            if 0 <= f <= 1 and 0 <= g <= 1:
                x = (p0[0] + f * ux, p0[1] + f * uy)
                return 0.0, (s0 + f * math.hypot(ux, uy), x), (t0 + g * math.hypot(vx, vy), x)
    return best


def _layer_depths(stackup, copper_layers: list[str], board_mm: float) -> dict[str, float]:
    """Depth of the middle of each copper layer. A stackup that does not name every
    copper layer is not used: the layers are then spread evenly over the board."""
    depths, z = {}, 0.0
    for ly in stackup or ():
        if ly.kind == "copper":
            depths[ly.name] = z + ly.thickness_mm / 2
        z += ly.thickness_mm
    if set(copper_layers) <= set(depths):
        return depths
    step = board_mm / max(len(copper_layers) - 1, 1)
    return {name: i * step for i, name in enumerate(copper_layers)}


class _Sets:
    """Union-find over graph nodes."""

    def __init__(self):
        self.up: dict = {}

    def root(self, n):
        while self.up.setdefault(n, n) != n:
            n = self.up[n]
        return n

    def join(self, a, b) -> None:
        self.up[self.root(a)] = self.root(b)


class _Net:
    """One net's copper as a graph. A node is ``("pad", i)``, ``("via", i, layer)``
    or ``("end", layer, x, y)``."""

    def __init__(self, pcb: dict, net_id: int, stackup):
        layers = pcb["copper_layers"]
        self.depth = _layer_depths(stackup, layers, pcb["board_thickness_mm"])
        self.lines = [_line(t) for t in pcb["tracks"]
                      if t.net_id == net_id and t.width_mm > 0 and t.start != t.end]
        self.vias = [v for v in pcb["vias"] if v.net_id == net_id]
        self.via_layers = [via_span(v, layers) for v in self.vias]
        self.pads, self.pad_layers = [], []
        for p in pcb["all_pads"]:
            on = copper_layers_on(p.layers, layers)
            if p.net_id == net_id and on and p.kind != "np_thru_hole":
                self.pads.append(p)
                self.pad_layers.append(on)
        self.sets = _Sets()
        self.links: list[tuple[tuple, tuple, float]] = []
        self.in_pad: set[tuple] = set()     # via nodes that a pad stands for
        self._link_vias()
        self._cut_ends()
        self._cut_exact()
        self._link_overlaps()
        self._cut_loose()
        self._link_touching(layers)

    # --- joints -------------------------------------------------------------

    def _hub(self, p: Point, layer: str) -> tuple[tuple, Point] | None:
        """The pad, else the via, whose copper on ``layer`` holds ``p``."""
        for i, pad in enumerate(self.pads):
            if layer in self.pad_layers[i] and self._holds(("pad", i), p, layer):
                return ("pad", i), pad.world_at
        for i, via in enumerate(self.vias):
            if layer in self.via_layers[i] and self._holds(("via", i, layer), p, layer):
                return ("via", i, layer), via.at
        return None

    def _cut(self, line: _Line, s: float, node: tuple, extra: float = 0.0) -> None:
        line.cuts.append((s, node, extra))
        self.sets.join(node, line.cuts[0][1])

    def _cut_ends(self) -> None:
        """Both ends of every track. An end in a pad or via is taken to its centre
        from the track's closest point, so an overshoot is not counted twice."""
        for ln in self.lines:
            for s, p in ((0.0, ln.pts[0]), (ln.at[-1], ln.pts[-1])):
                hub = self._hub(p, ln.track.layer)
                if hub is None:
                    self._cut(ln, s, ("end", ln.track.layer, round(p[0], 4), round(p[1], 4)))
                else:
                    d, along, _ = ln.nearest(hub[1])
                    self._cut(ln, along, hub[0], d)

    def _hubs(self):
        """``(node, centre, layer)`` of every pad and via on each of its layers,
        without a via on a layer where it sits in a pad."""
        for i, pad in enumerate(self.pads):
            for ly in self.pad_layers[i]:
                yield ("pad", i), pad.world_at, ly
        for i, via in enumerate(self.vias):
            for ly in self.via_layers[i]:
                if ("via", i, ly) not in self.in_pad:
                    yield ("via", i, ly), via.at, ly

    def _ends(self) -> dict[tuple, int]:
        """How many track ends meet at each free end node."""
        count: dict[tuple, int] = defaultdict(int)
        for ln in self.lines:
            for _, node, _ in ln.cuts[:2]:
                if node[0] == "end":
                    count[node] += 1
        return count

    def _cut_exact(self) -> None:
        """A joint on the centreline of a track that runs through it."""
        points = [(n, (n[2], n[3]), n[1]) for n in self._ends()] + list(self._hubs())
        for ln in self.lines:
            xs, ys = [p[0] for p in ln.pts], [p[1] for p in ln.pts]
            box = (min(xs) - _SAME_MM, min(ys) - _SAME_MM, max(xs) + _SAME_MM, max(ys) + _SAME_MM)
            own = {node for _, node, _ in ln.cuts}
            for node, p, layer in points:
                if (layer != ln.track.layer or node in own
                        or not (box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3])):
                    continue
                d, s, _ = ln.nearest(p)
                if d <= _SAME_MM:
                    self._cut(ln, s, node)

    def _link(self, a: tuple, b: tuple, mm: float) -> None:
        self.links.append((a, b, mm))
        self.sets.join(a, b)

    def _link_vias(self) -> None:
        """Each via's barrel, and each via-in-pad to its pad."""
        for i, (via, span) in enumerate(zip(self.vias, self.via_layers, strict=True)):
            for a, b in pairwise(span):
                self._link(("via", i, a), ("via", i, b), abs(self.depth[a] - self.depth[b]))
            pads = {ly: hub[0] for ly in span
                    if (hub := self._hub(via.at, ly)) and hub[0][0] == "pad"}
            self.in_pad |= {("via", i, ly) for ly in pads}
            for pad in dict.fromkeys(pads.values()):
                ly = next(ly for ly, p in pads.items() if p == pad)
                self._link(("via", i, ly), pad, math.dist(via.at, self.pads[pad[1]].world_at))

    def _link_overlaps(self) -> None:
        """Pads, and vias, that overlap with no track between them."""
        hubs = list(self._hubs())
        for i, (a, pa, la) in enumerate(hubs):
            for b, pb, lb in hubs[i + 1:]:
                if la == lb and self.sets.root(a) != self.sets.root(b) and (
                        self._holds(a, pb, la) or self._holds(b, pa, la)):
                    self._link(a, b, math.dist(pa, pb))

    def _holds(self, node: tuple, p: Point, layer: str) -> bool:
        if node[0] == "pad":
            return _holds_point(self.pads[node[1]], layer, p)
        via = self.vias[node[1]]
        return math.dist(p, via.at) <= max(via.size_mm / 2, _SAME_MM)

    def _cut_loose(self) -> None:
        """A dead end, pad or via that meets a track off its centreline. Only what
        is not yet joined some other way: a second joint would read as a loop."""
        todo = [(n, (n[2], n[3]), n[1]) for n, k in self._ends().items() if k == 1]
        for node, p, layer in todo + list(self._hubs()):
            best = None
            for ln in self.lines:
                if (ln.track.layer != layer
                        or self.sets.root(node) == self.sets.root(ln.cuts[0][1])):
                    continue
                d, s, q = ln.nearest(p)
                meets = d <= ln.track.width_mm / 2 + 1e-6 or (
                    node[0] == "pad" and self._holds(node, q, layer))
                if meets and (best is None or d < best[0]):
                    best = (d, s, ln)
            if best is not None:
                # a pad or via beside a track that runs past it adds no length
                self._cut(best[2], best[1], node, best[0] if node[0] == "end" else 0.0)

    def _link_touching(self, layers: list[str]) -> None:
        """What is still apart though its copper overlaps, nearest first."""
        if len({self._root_of(i) for i in (*self.lines, *(n for n, _p, _ly in self._hubs()))}) < 2:
            return
        there: dict[str, list] = defaultdict(list)     # layer -> (pad or via | line, copper)
        for ln in self.lines:
            there[ln.track.layer].append((ln, track_copper(ln.track)))
        for node, _p, ly in self._hubs():
            on = (pad_copper(self.pads[node[1]], ly, layers) if node[0] == "pad"
                  else via_copper(self.vias[node[1]], ly, layers))
            there[ly].append((node, on))
        found = [(*self._joint(a, b), a, b) for items in there.values()
                 for (a, on), (b, by) in combinations(items, 2)
                 if self._root_of(a) != self._root_of(b)
                 and any(touch(x, y) for x in on for y in by)]
        for _d, at_a, at_b, a, b in sorted(found, key=lambda f: f[0]):
            if self._root_of(a) != self._root_of(b):
                self._join_at(a, at_a, b, at_b)

    def _root_of(self, item):
        return self.sets.root(item.cuts[0][1] if isinstance(item, _Line) else item)

    def _joint(self, a, b) -> tuple[float, tuple, tuple]:
        """:func:`_nearest_points` of two items, a pad or a via being its centre."""
        if isinstance(a, _Line) and isinstance(b, _Line):
            return _nearest_points(a, b)
        if isinstance(b, _Line):
            d, at_b, at_a = self._joint(b, a)
            return d, at_a, at_b
        centre = self._centre(b)
        if isinstance(a, _Line):
            d, s, q = a.nearest(centre)
            return d, (s, q), (0.0, centre)
        return math.dist(self._centre(a), centre), (0.0, self._centre(a)), (0.0, centre)

    def _centre(self, hub: tuple) -> Point:
        return self.pads[hub[1]].world_at if hub[0] == "pad" else self.vias[hub[1]].at

    def _join_at(self, a, at_a: tuple, b, at_b: tuple) -> None:
        for ln, (s, _q), hub in ((a, at_a, b), (b, at_b, a)):
            if isinstance(ln, _Line) and not isinstance(hub, _Line) and (
                    _SAME_MM < s < ln.at[-1] - _SAME_MM):
                self._cut(ln, s, hub)       # it runs past: no length, as in _cut_loose
                return
        one, other = self._node_at(a, *at_a), self._node_at(b, *at_b)
        self._link(one, other, math.dist(_point(self, one), _point(self, other)))

    def _node_at(self, item, s: float, p: Point) -> tuple:
        """The node of the graph there, a new one in the middle of a track."""
        if not isinstance(item, _Line):
            return item
        if s <= _SAME_MM or s >= item.at[-1] - _SAME_MM:
            return item.cuts[0 if s <= _SAME_MM else 1][1]
        node = ("end", item.track.layer, round(p[0], 4), round(p[1], 4))
        self._cut(item, s, node)
        return node

    # --- the graph ----------------------------------------------------------

    def edges(self):
        """``(a, b, mm)`` of every piece of track, joint and barrel."""
        for ln in self.lines:
            cuts = sorted(ln.cuts, key=lambda c: c[0])
            for (s0, a, x0), (s1, b, x1) in pairwise(cuts):
                yield a, b, (s1 - s0) * ln.scale + (x0 + x1 if a != b else 0.0)
        yield from self.links

    def pad_name(self, i: int) -> str:
        return f"{self.pads[i].ref}.{self.pads[i].number}"

    def widest(self) -> float:
        return max(ln.track.width_mm for ln in self.lines)


def _graph(net: _Net, root) -> tuple[dict, bool]:
    """``({node: {neighbour: mm}}, whether two pieces run side by side)`` of the
    connected piece ``root`` names. Copper drawn twice is one piece."""
    adj: dict[tuple, dict] = defaultdict(dict)
    loop = False
    for a, b, mm in net.edges():
        if net.sets.root(a) != root:
            continue
        if a == b:
            loop = loop or mm > net.widest()
        elif b in adj[a]:
            loop = loop or abs(adj[a][b] - mm) > net.widest()
            adj[a][b] = adj[b][a] = min(mm, adj[a][b])
        else:
            adj[a][b] = adj[b][a] = mm
    return adj, loop


def _drop(adj: dict, node) -> None:
    for other in adj.pop(node):
        del adj[other][node]


def _prune(adj: dict, limit_mm: float) -> None:
    """Remove dead ends no longer than ``limit_mm`` (an unused layer of a via's
    barrel is one of any length: it is part of the via)."""
    for leaf in [n for n in adj if len(adj[n]) == 1 and n[0] == "via"]:
        node = leaf
        while node in adj and len(adj[node]) == 1 and node[0] == "via":
            nxt = next(iter(adj[node]))
            if nxt[:2] != node[:2]:
                break
            _drop(adj, node)
            node = nxt
    for leaf in [n for n in adj if len(adj[n]) == 1 and n[0] != "pad"]:
        walk, node, mm = [leaf], leaf, 0.0
        while True:
            onward = [n for n in adj.get(node, ()) if n not in walk]
            if len(onward) != 1:
                break
            mm += adj[node][onward[0]]
            node = onward[0]
            if node[0] == "pad" or len(adj[node]) > 2:
                if mm <= limit_mm:
                    for n in walk:
                        _drop(adj, n)
                break
            walk.append(node)


def _point(net: _Net, node) -> Point:
    if node[0] == "pad":
        return net.pads[node[1]].world_at
    return net.vias[node[1]].at if node[0] == "via" else node[2:]


def _where(net: _Net, node) -> str:
    if node[0] == "pad":
        return f"pad {net.pad_name(node[1])}"
    x, y = _point(net, node)
    return f"({x:g}, {y:g})"


def _not_a_chain(net: _Net, adj: dict, ties: dict, *, loop: bool) -> str | None:
    """Why the pruned graph is not one unbranched run, or ``None``."""
    forks = sorted((n for n in adj if len(adj[n]) > 2), key=str)
    if forks:
        return (f"it branches at {_where(net, forks[0])}: no single path to measure "
                f"(route it as one chain, or compare one branch by hand)")
    ends = [n for n in adj if len(adj[n]) == 1]
    if loop or len(ends) != 2:
        return "its tracks form a loop: no single path to measure"
    stub = next((n for n in ends if n[0] != "pad" and n not in ties), None) if net.pads else None
    if stub is not None:
        return f"it runs on past its pads to a dead end at {_where(net, stub)}"
    return None


def _open_reason(net: _Net) -> str | None:
    """Why the net's pads are not all on one connected piece, or ``None``."""
    if len(net.pads) == 1:
        return f"only one pad on the board ({net.pad_name(0)}): no pad-to-pad path"
    roots = [net.sets.root(("pad", i)) for i in range(len(net.pads))]
    apart = next((i for i, r in enumerate(roots) if r != roots[0]), None)
    if apart is None:
        return None
    return (f"not connected: no track joins pad {net.pad_name(apart)} to "
            f"pad {net.pad_name(0)}")


def _tracks_of(net: _Net, root, adj: dict) -> tuple:
    """The tracks of the piece ``root`` names that are not wholly inside a tie."""
    on = [ln for ln in net.lines if net.sets.root(ln.cuts[0][1]) == root]
    kept = [ln for ln in on if sum(node in adj for node in {c[1] for c in ln.cuts}) > 1]
    return tuple(ln.track for ln in kept or on)


def net_route_path(pcb: dict, net_id: int, stackup=()) -> RoutePath | str:
    """The pad-to-pad route of ``net_id`` on a board parsed by
    :func:`~silkrein.core.analysis.pdn_parse._parse_pcb`, or the reason it has none.

    ``stackup`` (:class:`~silkrein.core.analysis.tline.StackLayer` list) gives the
    via barrels their length; without one the layers are spread evenly over the
    board's thickness."""
    if any(z.net_id == net_id and not z.teardrop for z in pcb["zones"]):
        return "it has a copper pour: a pour has no path length"
    net = _Net(pcb, net_id, stackup)
    if not net.lines:
        return "unrouted"
    if (why := _open_reason(net)) is not None:
        return why
    pieces = {net.sets.root(ln.cuts[0][1]) for ln in net.lines}
    if not net.pads and len(pieces) > 1:
        return f"not connected: its tracks are {len(pieces)} separate pieces"
    root = net.sets.root(("pad", 0)) if net.pads else pieces.pop()
    adj, loop = _graph(net, root)
    _prune(adj, net.widest())
    ties, too_long = ({}, []) if loop else merge_pad_ties(
        adj, net.pads, lambda node: _point(net, node))
    if (why := _not_a_chain(net, adj, ties, loop=loop)) is not None:
        return "; ".join([why, *too_long])
    barrels = [(a, adj[a][b]) for a in adj for b in adj[a]
               if a < b and a[0] == b[0] == "via" and a[1] == b[1]]
    return RoutePath(
        length_mm=sum(mm for near in adj.values() for mm in near.values()) / 2,
        via_length_mm=sum(mm for _, mm in barrels),
        via_count=len({a[1] for a, _ in barrels}),
        pads=tuple(ties[n].name if n in ties else net.pad_name(n[1]) for n in adj
                   if len(adj[n]) == 1 and (n[0] == "pad" or n in ties)),
        pads_between=tuple(net.pad_name(n[1]) for n in adj
                           if n[0] == "pad" and len(adj[n]) == 2),
        tracks=_tracks_of(net, root, adj),
        loose_mm=sum(ln.at[-1] * ln.scale for ln in net.lines
                     if net.sets.root(ln.cuts[0][1]) != root),
        ties=tuple(ties.values()))
