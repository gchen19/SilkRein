"""#130 — redundant net naming on a drawn sheet (REPORT-ONLY).

In ballot 3 (``experiments/human_anchor_sch3_3598``) the human gave "unnecessary /
duplicate / redundant label" as the reason on 7 pairs. The defects had been injected
as overlap kinds, but the reader reacted to the second name, not to the overlap. No
kind priced that, so this module counts it.

A *naming item* is a local ``(label …)`` or a rail power glyph (``power:*`` except
``PWR_FLAG``, which takes the net it lands on and names nothing). Two naming items
with the same text on the same connected **wire run** name the net twice. One of
them can go without unnaming the net or disconnecting anything, because the run
itself carries the connection. Three sub-types:

* ``label_dup`` — a local label whose run already carries a same-text local label
  (issue clause (a));
* ``power_dup`` — a rail glyph whose run already carries a glyph of the same rail
  (clause (b), first half);
* ``rail_label`` — a local label naming a rail whose glyph already sits on the run,
  e.g. a ``GND`` label next to a ``GND`` symbol (clause (b), second half).

Not redundant, by construction:

* two same-text labels on DIFFERENT runs — that is how labelled nets join, so they
  are never grouped together;
* ``global_label`` / ``hierarchical_label`` — they are never naming items here;
* a name repeated far along one run, where a reader may need it twice: every
  instance carries its wire-path distance ``path_mm`` to the nearest same-name item,
  and only ``path_mm <= max_path_mm`` is ``flagged``.

A wire run follows KiCad's own rule: wires bond at shared endpoints and at a junction
dot. A label or pin bonds anywhere along a wire. A wire end that only touches another
wire's interior, with no dot, does not bond. Coincidence uses the shared quantizer in
:mod:`.connection_points`, which the in-process netlist and the dangling-wire detector
also use. :func:`.wire_detour.wire_runs` only bonds endpoints and gives no distances,
so the graph here is built from the same pool, with interior stops added.

With ``n`` same-text items on one run, the module reports ``n - 1`` instances: the
edges of a minimum spanning tree over their path distances. The tree is rooted at a
glyph when the group has one, because the glyph is the conventional way to draw a rail.
So when a label and a glyph tie, the label is the redundant one.

REPORT-ONLY (#130 phase 1): no scorer, tier map, selector or emitter reads this.
Call :func:`redundant_names_of_sch` on a sheet, or :func:`detect_redundant_names` on
a parsed pool. The census that set :data:`MAX_PATH_MM` is
``experiments/redundant_names_130/CENSUS.md``.
"""
from __future__ import annotations

import heapq
import math
from collections import defaultdict
from itertools import pairwise
from pathlib import Path

from .boundary_score_model import _wire_endpoints
from .connection_points import UnionFind, quantize_point
from .obstacle_pool import Kind, Obstacle, ObstaclePool

#: Wire-path distance (mm) at or under which a repeated name is flagged: 30 grid
#: pitches. The shipped corpus has no instance at any distance (122 golden sheets),
#: so the value comes from ballot 3. There the human objected to repeats at 0 to
#: 35.56 mm along the wire, and to none further out. 38.1 mm is the first grid
#: multiple past that, plus two pitches. A repeat beyond it is reported, not flagged
#: ("one name on a long run that a reader needs twice"). No sheet yet shows that
#: case, so the cap is an upper estimate. ``experiments/redundant_names_130/CENSUS.md``
MAX_PATH_MM = 38.1

#: A point this close to a wire's line, between its ends, lies on it.
_ON_WIRE_TOL_MM = 0.01

SUBTYPES = ("label_dup", "power_dup", "rail_label")


def _is_rail_glyph(ob: Obstacle) -> bool:
    return ob.kind is Kind.POWER_SYMBOL and ob.lib_id != "power:PWR_FLAG"


def naming_items(pool: ObstaclePool) -> list[Obstacle]:
    """Local labels plus rail power glyphs (PWR_FLAG excluded), in pool order."""
    items = list(pool.iter_kind(Kind.LABEL))
    items += [ob for ob in pool.iter_kind(Kind.POWER_SYMBOL) if _is_rail_glyph(ob)]
    return [ob for ob in items if ob.name]


def _interior(p, a, b) -> float | None:
    """Fraction along a-b at which ``p`` lies strictly inside the segment, else None."""
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 == 0.0:
        return None
    t = ((px - ax) * dx + (py - ay) * dy) / length2
    if t <= 0.0 or t >= 1.0:
        return None
    qx, qy = ax + t * dx, ay + t * dy
    if math.hypot(px - qx, py - qy) > _ON_WIRE_TOL_MM:
        return None
    return t


def run_graph(pool: ObstaclePool, extra_points=()) -> dict:
    """Weighted adjacency ``{node: {node: mm}}`` of the sheet's wire runs.

    Nodes are quantized points. Every wire is split at each junction dot and each
    ``extra_points`` point that lies on its interior, and consecutive stops are
    joined by their distance along the wire."""
    stops_on_interior = {quantize_point(p) for p in pool.junctions}
    stops_on_interior |= {quantize_point(p) for p in extra_points}
    adj: dict = defaultdict(dict)
    for wire in pool.iter_kind(Kind.WIRE_SEGMENT):
        ends = _wire_endpoints(wire)
        if ends is None:
            continue
        a, b = quantize_point(ends[0]), quantize_point(ends[1])
        stops = [(0.0, a), (1.0, b)]
        stops += [(t, p) for p in stops_on_interior
                  if (t := _interior(p, a, b)) is not None]
        stops.sort()
        for (_t0, p0), (_t1, p1) in pairwise(stops):
            if p0 == p1:
                continue
            d = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            adj[p0][p1] = min(d, adj[p0].get(p1, d))
            adj[p1][p0] = adj[p0][p1]
    return adj


def _components(adj: dict, nodes) -> dict:
    uf = UnionFind()
    for n in nodes:
        uf.add(n)
    for p, nbrs in adj.items():
        for q in nbrs:
            uf.union(p, q)
    return {n: uf.find(n) for n in set(nodes) | set(adj)}


def _path_lengths(adj: dict, src) -> dict:
    """Dijkstra distances (mm along the wires) from ``src`` to every reachable node."""
    dist = {src: 0.0}
    heap = [(0.0, src)]
    while heap:
        d, p = heapq.heappop(heap)
        if d > dist.get(p, math.inf):
            continue
        for q, w in adj.get(p, {}).items():
            nd = d + w
            if nd < dist.get(q, math.inf):
                dist[q] = nd
                heapq.heappush(heap, (nd, q))
    return dist


def _subtype(item: Obstacle, rail_drawn: bool) -> str:
    """A redundant glyph is a ``power_dup``. A redundant label is a ``rail_label`` when the
    run carries a glyph of that rail anywhere, and a ``label_dup`` otherwise."""
    if _is_rail_glyph(item):
        return "power_dup"
    return "rail_label" if rail_drawn else "label_dup"


def _spanning_edges(group: list[Obstacle], adj: dict) -> list[tuple[Obstacle, Obstacle, float]]:
    """Prim's tree over one same-text group; ``(redundant item, kept item, mm)``."""
    group = sorted(group, key=lambda ob: (not _is_rail_glyph(ob), ob.anchor, ob.uuid))
    dist = {ob.uuid: _path_lengths(adj, quantize_point(ob.anchor)) for ob in group}
    inside = [group[0]]
    outside = group[1:]
    edges = []
    while outside:
        best = None
        for ob in outside:
            for keep in inside:
                d = dist[keep.uuid].get(quantize_point(ob.anchor), math.inf)
                if best is None or d < best[2]:
                    best = (ob, keep, d)
        edges.append(best)
        outside.remove(best[0])
        inside.append(best[0])
    return edges


def detect_redundant_names(pool: ObstaclePool, *,
                           max_path_mm: float = MAX_PATH_MM) -> list[dict]:
    """Every repeated name on one wire run, flagged when within ``max_path_mm``.

    One record per redundant item: ``subtype``, ``net``, ``item`` / ``kept``
    (``{"kind", "uuid", "at"}``), ``path_mm`` (along the wires),
    ``euclid_mm``, ``flagged``. Sorted by (subtype, net, position)."""
    items = naming_items(pool)
    anchors = [quantize_point(ob.anchor) for ob in items]
    tips = [ob.anchor for ob in pool.iter_kind(Kind.PIN_TIP)]
    adj = run_graph(pool, extra_points=anchors + tips)
    comp = _components(adj, anchors)
    groups: dict = defaultdict(list)
    for ob, key in zip(items, anchors, strict=True):
        groups[(comp[key], ob.name)].append(ob)
    out = []
    for (_root, name), group in groups.items():
        if len(group) < 2:
            continue
        rail_drawn = any(_is_rail_glyph(ob) for ob in group)
        for ob, keep, d in _spanning_edges(group, adj):
            out.append({
                "subtype": _subtype(ob, rail_drawn),
                "net": name,
                "item": _ref(ob),
                "kept": _ref(keep),
                "path_mm": round(d, 3),
                "euclid_mm": round(math.dist(ob.anchor, keep.anchor), 3),
                "flagged": d <= max_path_mm + 1e-6,
            })
    out.sort(key=lambda r: (r["subtype"], r["net"], r["item"]["at"]))
    return out


def _ref(ob: Obstacle) -> dict:
    kind = "power" if ob.kind is Kind.POWER_SYMBOL else "label"
    return {"kind": kind, "uuid": ob.uuid,
            "at": [round(ob.anchor[0], 3), round(ob.anchor[1], 3)]}


def redundant_names_of_sch(sch_path: Path, *, max_path_mm: float = MAX_PATH_MM) -> list[dict]:
    """:func:`detect_redundant_names` on a ``.kicad_sch`` file (parsed, not emitted)."""
    from .obstacle_pool_parser import build_pool_from_sch
    return detect_redundant_names(build_pool_from_sch(Path(sch_path)),
                                  max_path_mm=max_path_mm)
