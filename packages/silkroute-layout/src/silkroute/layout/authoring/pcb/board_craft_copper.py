"""SR-2545 — the routed copper of a board, as a per-net graph the craft rulers walk.

:mod:`placement_board` reads what a placement owns (footprints, pads,
courtyards, pours). The rulers of :mod:`board_craft` also need what a router
adds: track segments, arcs and vias, and which of them touch. This module
reads those off the SAME parsed document and joins them into one graph per
net:

* a **point** node per distinct track end on a layer (ends within
  :data:`JOIN_TOL_MM` are one point);
* a **via** hub per via, linked to every point of its net that lies on its
  copper on a layer it spans;
* a **pad** hub per pad, linked to every point inside the pad's box on a
  layer the pad has, and to a via whose centre is inside it (via-in-pad).

A track that ends ON another track of its net (a T), or runs over a via or a
pad without ending there, is split at that point first, so the join is by
copper and not by coincident coordinates only.

Conventions, the file's own (see :mod:`placement_board`): y-down board frame;
a pad box is tested in the FOOTPRINT frame (``BoardPart.to_local``), so it is
exact for a footprint at any angle whose pads are axis-aligned in it.
"""
from __future__ import annotations

import heapq
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field

from silkroute.core import sexpr
from silkroute.core.analysis.pdn_parse import _extract_net_id, _num
from silkroute.core.arc_geometry import arc_circle

from .placement_board import BoardPad, PlacedBoard

JOIN_TOL_MM = 0.005
_MIN_HALF_WIDTH_MM = 0.01
_DEFAULT_VIA_MM = 0.6
_INNER = re.compile(r"^In(\d+)\.Cu$")


@dataclass
class Seg:
    """One ``segment`` or ``arc``. An arc keeps its chord ends and its true
    length; ``arc`` tells a ruler not to read a direction off it."""
    net: str
    layer: str
    a: tuple[float, float]
    b: tuple[float, float]
    width: float
    length: float
    arc: bool = False

    @property
    def heading(self) -> float:
        """Direction a→b in degrees, y-down, in [0, 360)."""
        return math.degrees(math.atan2(self.b[1] - self.a[1], self.b[0] - self.a[0])) % 360.0


@dataclass
class Via:
    net: str
    at: tuple[float, float]
    layers: tuple[str, ...]       # every copper layer the barrel spans
    size: float
    drill: float
    kind: str = "through"         # through | blind | micro


@dataclass
class Node:
    kind: str                     # "pt" | "via" | "pad"
    at: tuple[float, float]
    layer: str = ""               # pt only
    via: Via | None = None
    pad: BoardPad | None = None


@dataclass
class NetGraph:
    net: str
    nodes: list[Node] = field(default_factory=list)
    # node -> [(other node, length mm, Seg | None)]; None = a hub link (0 mm)
    adj: dict[int, list[tuple[int, float, Seg | None]]] = field(
        default_factory=lambda: defaultdict(list))
    pad_node: dict[str, int] = field(default_factory=dict)      # "U1.3" -> node

    def pt_edges(self, n: int) -> list[tuple[int, float, Seg | None]]:
        """Edges to other track points: a track piece, or (``None``) the short
        hop between a track end and the axis of the track it lands on."""
        return [(m, w, s) for m, w, s in self.adj[n] if self.nodes[m].kind == "pt"]

    def hubs(self, n: int, kind: str) -> list[Node]:
        return [self.nodes[m] for m, _w, s in self.adj[n]
                if s is None and self.nodes[m].kind == kind]

    def shortest(self, src: int, dst: int) -> tuple[float, int] | None:
        """(copper length mm, vias passed) of the shortest track path, or None."""
        best = {src: 0.0}
        heap = [(0.0, 0, src)]
        while heap:
            d, vias, n = heapq.heappop(heap)
            if n == dst:
                return d, vias
            if d > best.get(n, math.inf):
                continue
            for m, w, _s in self.adj[n]:
                nd = d + w
                if nd < best.get(m, math.inf) - 1e-9:
                    best[m] = nd
                    heapq.heappush(heap, (nd, vias + (self.nodes[m].kind == "via"), m))
        return None

    def reach(self, src: int) -> set[int]:
        seen, todo = {src}, [src]
        while todo:
            n = todo.pop()
            for m, _w, _s in self.adj[n]:
                if m not in seen:
                    seen.add(m)
                    todo.append(m)
        return seen


def stack_order(layers) -> list[str]:
    """Copper layers front to back. The file lists them by id (KiCad 9+ writes
    ``F.Cu`` 0, ``B.Cu`` 2, ``In1.Cu`` 4 …), which is not the stack."""
    def key(name: str):
        if name == "F.Cu":
            return (0, 0)
        m = _INNER.match(name)
        return (1, int(m.group(1))) if m else (2, 0) if name == "B.Cu" else (1, 10 ** 6)
    return sorted(dict.fromkeys(layers), key=key)


def _root(doc: list) -> list:
    nested = doc and isinstance(doc[0], list) and sexpr.tag_of(doc[0]) == "kicad_pcb"
    return doc[0] if nested else doc


def layer_types(doc: list) -> dict[str, str]:
    """Copper layer → the stackup table's own tag (``signal`` / ``power`` / ``mixed``)."""
    out: dict[str, str] = {}
    for ly in (sexpr.first(_root(doc), "layers") or [])[1:]:
        if isinstance(ly, list) and len(ly) >= 3 and str(ly[1]).strip('"').endswith(".Cu"):
            out[str(ly[1]).strip('"')] = str(sexpr._sym(ly[2]) or ly[2])
    return out


def _xy(node, tag) -> tuple[float, float] | None:
    v = sexpr.first(node, tag)
    return (_num(v[1]), _num(v[2])) if v is not None and len(v) >= 3 else None


def _arc_length(a, m, b) -> float:
    """Length of the circular arc a→m→b (the chord when the three are in line)."""
    arc = arc_circle(a, m, b)
    if arc is None:
        return math.hypot(b[0] - a[0], b[1] - a[1])
    # start == end is a whole turn, 2 pi r: the length KiCad's DRC reports for
    # such an arc track (SR-3346)
    return arc.length


def read_copper(doc: list, board: PlacedBoard, net_names: dict, name_to_id: dict,
                ) -> tuple[list[Seg], list[Via], int]:
    """``(segments + arcs, vias, items with no readable net)`` of a parsed board."""
    root = _root(doc)
    stack = stack_order(board.copper_layers)
    segs: list[Seg] = []
    vias: list[Via] = []
    netless = 0
    for node in root:
        if not isinstance(node, list):
            continue
        tag = sexpr.tag_of(node)
        if tag not in ("segment", "arc", "via"):
            continue
        nid = _extract_net_id(node, name_to_id)
        net = net_names.get(nid or 0, "") if nid else ""
        if not net:
            netless += 1
        if tag == "via":
            at = _xy(node, "at")
            if at is None:
                continue
            span = [str(v).strip('"') for v in (sexpr.first(node, "layers") or [])[1:]]
            idx = sorted(stack.index(ly) for ly in span if ly in stack)
            layers = tuple(stack[idx[0]:idx[-1] + 1]) if idx else tuple(span)
            kind = sexpr._sym(node[1]) if len(node) > 1 else None
            vias.append(Via(net=net, at=at, layers=layers,
                            size=_num(sexpr.value_of(node, "size", 0.0) or 0.0),
                            drill=_num(sexpr.value_of(node, "drill", 0.0) or 0.0),
                            kind=kind if kind in ("blind", "micro") else "through"))
            continue
        a, b = _xy(node, "start"), _xy(node, "end")
        if a is None or b is None:
            continue
        mid = _xy(node, "mid") if tag == "arc" else None
        segs.append(Seg(
            net=net, layer=str(sexpr.value_of(node, "layer", "F.Cu")).strip('"'), a=a, b=b,
            width=_num(sexpr.value_of(node, "width", 0.2) or 0.2),
            length=_arc_length(a, mid, b) if mid else math.hypot(b[0] - a[0], b[1] - a[1]),
            arc=tag == "arc"))
    return segs, vias, netless


def in_pad(board: PlacedBoard, pad: BoardPad, xy, grow: float = 0.0) -> bool:
    """Is board point ``xy`` inside ``pad``'s box (footprint frame)? The box
    is the pad's copper: on its drill-offset shape centre (SR-3531)."""
    lx, ly = board.parts[pad.ref].to_local(*xy)
    cx, cy = pad.copper_local_at
    return (abs(lx - cx) <= pad.local_size[0] / 2 + grow + 1e-9
            and abs(ly - cy) <= pad.local_size[1] / 2 + grow + 1e-9)


def pad_on_layer(pad: BoardPad, layer: str) -> bool:
    return "*.Cu" in pad.layers or layer in pad.layers


def _project(p, a, b) -> tuple[float, tuple[float, float], float]:
    """(t in [0, 1], closest point on a–b, its distance to p)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2))
    q = (a[0] + t * dx, a[1] + t * dy)
    return t, q, math.hypot(p[0] - q[0], p[1] - q[1])


class _Points:
    """Track ends on a layer, merged within :data:`JOIN_TOL_MM`."""

    def __init__(self, graph: NetGraph):
        self.g = graph
        self.cells: dict[tuple, list[int]] = defaultdict(list)

    def get(self, layer: str, xy) -> int:
        cx, cy = round(xy[0] / 0.01), round(xy[1] / 0.01)
        for i in (cx - 1, cx, cx + 1):
            for j in (cy - 1, cy, cy + 1):
                for n in self.cells.get((layer, i, j), ()):
                    at = self.g.nodes[n].at
                    if math.hypot(at[0] - xy[0], at[1] - xy[1]) <= JOIN_TOL_MM:
                        return n
        self.g.nodes.append(Node("pt", (xy[0], xy[1]), layer=layer))
        n = len(self.g.nodes) - 1
        self.cells[(layer, cx, cy)].append(n)
        return n


def _link(g: NetGraph, a: int, b: int, w: float, seg: Seg | None) -> None:
    if a != b:
        g.adj[a].append((b, w, seg))
        g.adj[b].append((a, w, seg))


def _attach_hubs(g: NetGraph, vias: list[Via], pads: list[BoardPad],
                 board: PlacedBoard) -> None:
    """Add the via and pad hubs and link them to the track points they touch."""
    points = [n for n, node in enumerate(g.nodes) if node.kind == "pt"]
    via_nodes: list[int] = []
    for v in vias:
        g.nodes.append(Node("via", v.at, via=v))
        vn = len(g.nodes) - 1
        via_nodes.append(vn)
        reach = max((v.size or _DEFAULT_VIA_MM) / 2.0, _MIN_HALF_WIDTH_MM)
        for n in points:
            node = g.nodes[n]
            if node.layer in v.layers and math.hypot(node.at[0] - v.at[0],
                                                     node.at[1] - v.at[1]) <= reach:
                _link(g, vn, n, 0.0, None)
    for pad in pads:
        g.nodes.append(Node("pad", pad.at, pad=pad))
        pn = len(g.nodes) - 1
        # pads sharing a number are one pin (a split exposed pad): one copper
        _link(g, pn, g.pad_node.setdefault(pad.name, pn), 0.0, None)
        for n in points:
            node = g.nodes[n]
            if pad_on_layer(pad, node.layer) and in_pad(board, pad, node.at):
                _link(g, pn, n, 0.0, None)
        for vn in via_nodes:
            v = g.nodes[vn].via
            if any(pad_on_layer(pad, ly) for ly in v.layers) and in_pad(board, pad, v.at):
                _link(g, pn, vn, 0.0, None)


def build_graph(net: str, segs: list[Seg], vias: list[Via], pads: list[BoardPad],
                board: PlacedBoard) -> NetGraph:
    """The copper graph of one net (module docstring)."""
    g = NetGraph(net)
    pts = _Points(g)
    by_layer: dict[str, list[Seg]] = defaultdict(list)
    for s in segs:
        by_layer[s.layer].append(s)
    for layer, group in by_layer.items():
        # every point a track of this layer may have to be cut at
        ends_xy = [p for s in group for p in (s.a, s.b)]
        cuts = ends_xy + [v.at for v in vias if layer in v.layers]
        pad_here = [p for p in pads if pad_on_layer(p, layer)]
        for s in group:
            if s.arc or s.length == 0.0:
                _link(g, pts.get(layer, s.a), pts.get(layer, s.b), s.length, s)
                continue
            half = max(s.width / 2.0, _MIN_HALF_WIDTH_MM)
            ts = {0.0, 1.0}
            off_centre: list[tuple] = []          # a track end on this copper, off its axis
            for k, p in enumerate(cuts):
                t, q, d = _project(p, s.a, s.b)
                if d <= half and JOIN_TOL_MM < t * s.length < s.length - JOIN_TOL_MM:
                    ts.add(t)
                    if d > JOIN_TOL_MM and k < len(ends_xy):
                        off_centre.append((p, q, d))
            for pad in pad_here:
                t, q, _d = _project(pad.at, s.a, s.b)
                if JOIN_TOL_MM < t * s.length < s.length - JOIN_TOL_MM and in_pad(board, pad, q):
                    ts.add(t)
            order = sorted(ts)
            chain = [pts.get(layer, (s.a[0] + t * (s.b[0] - s.a[0]),
                                     s.a[1] + t * (s.b[1] - s.a[1]))) for t in order]
            for k in range(len(order) - 1):
                _link(g, chain[k], chain[k + 1], (order[k + 1] - order[k]) * s.length, s)
            for p, q, d in off_centre:
                _link(g, pts.get(layer, p), pts.get(layer, q), d, None)
        # an end that lies on a neighbour's copper without meeting its end exactly
        ends = [n for n, node in enumerate(g.nodes) if node.kind == "pt" and node.layer == layer]
        for s in group:
            if s.arc:
                continue
            half = max(s.width / 2.0, _MIN_HALF_WIDTH_MM)
            for n in ends:
                t, q, d = _project(g.nodes[n].at, s.a, s.b)
                if JOIN_TOL_MM < d <= half and (t * s.length <= JOIN_TOL_MM
                                                or t * s.length >= s.length - JOIN_TOL_MM):
                    _link(g, n, pts.get(layer, q), d, None)
    _attach_hubs(g, vias, pads, board)
    return g


def build_graphs(board: PlacedBoard, segs: list[Seg], vias: list[Via]) -> dict[str, NetGraph]:
    """One :class:`NetGraph` per named net that has any track or via."""
    seg_by: dict[str, list[Seg]] = defaultdict(list)
    via_by: dict[str, list[Via]] = defaultdict(list)
    pad_by: dict[str, list[BoardPad]] = defaultdict(list)
    for s in segs:
        seg_by[s.net].append(s)
    for v in vias:
        via_by[v.net].append(v)
    for p in board.pads:
        if p.net and p.layers:
            pad_by[p.net].append(p)
    return {net: build_graph(net, seg_by.get(net, []), via_by.get(net, []),
                             pad_by.get(net, []), board)
            for net in sorted((set(seg_by) | set(via_by)) - {""})}
