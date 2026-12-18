"""Resistor-graph construction: track/via edges, zone meshing, pad snapping.

Split out of :mod:`pdn` (SR-1666); re-exported there.
"""
from __future__ import annotations

import dataclasses
import itertools
import math
from collections.abc import Iterable
from typing import Optional

import networkx as nx
import numpy as np
from silkroute.core.analysis.pdn_constants import (
    _DEFAULT_BOARD_THICKNESS_MM,
    _FILL_STITCH_TOL_MM,
    _MAX_MESH_NODES,
    _PAD_SNAP_TOL_MM,
    _PLANE_STITCH_OHM,
    _POS_QUANTUM_MM,
    COPPER_RHO_OHM_M,
    DEFAULT_VIA_PLATING_UM,
    copper_rho_at,
    copper_t_for_layer,
)
from silkroute.core.analysis.pdn_parse import (
    _Pad,
    _Track,
    _Via,
    _Zone,
    pad_rect_of,
    zone_copper_polygons,
)

# --- graph construction ----------------------------------------------------


def _qkey(x_mm: float, y_mm: float, layer: str) -> tuple[int, int, str]:
    """Quantize (x, y) to 1 µm precision + bind to a copper layer."""
    return (
        round(x_mm / _POS_QUANTUM_MM),
        round(y_mm / _POS_QUANTUM_MM),
        layer,
    )


def _via_barrel_area_m2(drill_mm: float, plating_um: float = DEFAULT_VIA_PLATING_UM) -> float:
    """Copper cross-sectional area (m²) of a plated via barrel.

    ``A_annulus = π·((r+t)² − r²)`` with ``r = drill/2`` and ``t`` the plating
    thickness — the copper tube around the drilled hole. Returns ``0.0`` for
    degenerate input so callers can fall back to a default."""
    if drill_mm <= 0 or plating_um <= 0:
        return 0.0
    r_in = (drill_mm / 2.0) / 1000.0          # m
    t = plating_um * 1e-6                       # m
    return math.pi * ((r_in + t) ** 2 - r_in ** 2)


def _via_barrel_resistance_ohm(
    drill_mm: float, length_mm: float, plating_um: float = DEFAULT_VIA_PLATING_UM,
    *, rho_ohm_m: float = COPPER_RHO_OHM_M,
) -> float:
    """DC resistance of a plated via barrel: ``R = ρ·L / A_annulus``.

    Reuses :func:`_via_barrel_area_m2` for the annulus. ``rho_ohm_m`` lets the
    caller pass a temperature-scaled resistivity. Returns ``0.0`` for degenerate
    input so the caller falls back to the flat default."""
    area = _via_barrel_area_m2(drill_mm, plating_um)
    if area <= 0 or length_mm <= 0:
        return 0.0
    return rho_ohm_m * (length_mm / 1000.0) / area


def _build_graph(
    tracks: list[_Track], vias: list[_Via], net_id: int,
    copper_layers: list[str],
    copper_thickness_m: float | dict[str, float],
    via_resistance_ohm: float,
    *,
    board_thickness_mm: float = _DEFAULT_BOARD_THICKNESS_MM,
    via_plating_um: float = DEFAULT_VIA_PLATING_UM,
    temp_c: float = 20.0,
) -> nx.Graph:
    """Resistor-weighted graph of every conductor on ``net_id``.

    Track and via copper resistance both scale with ``temp_c`` via
    :func:`copper_rho_at` (default 20 °C ⇒ the reference ``COPPER_RHO_OHM_M``,
    so results are byte-identical to the temperature-agnostic path). Via
    resistance comes from real barrel geometry (drill + plating + spanned board
    thickness) when the board carries the drill; otherwise it falls back to the
    flat ``via_resistance_ohm`` default."""
    g = nx.Graph()
    rho = copper_rho_at(temp_c)

    # Tracks: one edge per segment, resistance = ρ·L / (w·t).
    # Units: L, w in metres after unit conversion.
    for tr in tracks:
        if tr.net_id != net_id:
            continue
        dx_mm = tr.end[0] - tr.start[0]
        dy_mm = tr.end[1] - tr.start[1]
        length_m = math.hypot(dx_mm, dy_mm) / 1000.0
        if length_m <= 0 or tr.width_mm <= 0:
            continue
        width_m = tr.width_mm / 1000.0
        r_ohm = rho * length_m / (width_m * copper_t_for_layer(copper_thickness_m, tr.layer))
        a = _qkey(tr.start[0], tr.start[1], tr.layer)
        b = _qkey(tr.end[0], tr.end[1], tr.layer)
        if a == b:
            continue
        # Parallel tracks between the same endpoint pair combine by 1/R sum.
        existing = g.get_edge_data(a, b)
        if existing is not None and "resistance" in existing:
            g_combined = 1.0 / existing["resistance"] + 1.0 / r_ohm
            g.add_edge(a, b, resistance=1.0 / g_combined,
                       kind="track", width_mm=tr.width_mm,
                       length_mm=length_m * 1000.0)
        else:
            g.add_edge(a, b, resistance=r_ohm, kind="track",
                       width_mm=tr.width_mm, length_mm=length_m * 1000.0,
                       layer=tr.layer)

    # Vias: connect every layer pair the via touches. The via's total
    # resistance is split across its layer-pair edges so the full cross-stack
    # path sums to one via's resistance regardless of how many layers it spans.
    n_total_gaps = max(1, len(copper_layers) - 1)
    for via in vias:
        if via.net_id != net_id:
            continue
        layers = [ly for ly in via.layers if ly in copper_layers or ly == "F.Cu" or ly == "B.Cu"]
        if len(layers) < 2:
            continue
        n_pairs = len(layers) - 1
        # Total via resistance from real barrel geometry when the board carries
        # the drill, else the flat default. Barrel length ≈ board thickness
        # scaled by the fraction of the layer stack this via spans (full
        # thickness for a through via).
        r_total = 0.0
        if getattr(via, "drill_mm", 0.0) > 0:
            length_mm = board_thickness_mm * (n_pairs / n_total_gaps)
            r_total = _via_barrel_resistance_ohm(via.drill_mm, length_mm,
                                                 via_plating_um, rho_ohm_m=rho)
        if r_total <= 0:
            r_total = via_resistance_ohm
        r_per_pair = r_total / n_pairs
        for top, bot in zip(layers[:-1], layers[1:]):
            a = _qkey(via.at[0], via.at[1], top)
            b = _qkey(via.at[0], via.at[1], bot)
            g.add_edge(a, b, resistance=r_per_pair, kind="via",
                       at=via.at)

    return g


def _point_in_poly(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    """Ray-casting point-in-polygon. Boundary points count as inside enough
    for meshing (a grid node exactly on the edge is a degenerate case we don't
    special-case — sub-µm coordinate noise makes exact-edge hits vanishingly
    rare)."""
    n = len(poly)
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / (yj - yi + 1e-30) + xi
        ):
            inside = not inside
        j = i
    return inside


def _points_in_poly(px: np.ndarray, py: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Vectorised even-odd :func:`_point_in_poly` over many points (#238).

    A KiCad ``filled_polygon`` is *fractured*: its holes (anti-pads, thermal
    reliefs, clearance moats) are joined to the outer ring by zero-width slits,
    so one even-odd ring answers "is this point copper" with the holes taken
    out. Fills run to 15 k vertices on solar_charger, which is why this walks
    the edges and vectorises over the points.
    """
    inside = np.zeros(px.shape, dtype=bool)
    xj, yj = poly[-1]
    for xi, yi in poly:
        crosses = (yi > py) != (yj > py)
        if crosses.any():
            xint = (xj - xi) * (py - yi) / (yj - yi + 1e-30) + xi
            inside ^= crosses & (px < xint)
        xj, yj = xi, yi
    return inside


def _dist_to_poly_edges(x: float, y: float, poly: np.ndarray) -> float:
    """Shortest distance (mm) from ``(x, y)`` to the polygon's boundary."""
    a = poly
    b = np.roll(poly, -1, axis=0)
    ab = b - a
    ap = np.array([x, y]) - a
    denom = (ab * ab).sum(axis=1)
    t = np.clip((ap * ab).sum(axis=1) / np.where(denom > 0, denom, 1.0), 0.0, 1.0)
    d = ap - ab * t[:, None]
    return float(np.sqrt((d * d).sum(axis=1)).min())


def _node_xy(key: tuple[int, int, str]) -> tuple[float, float]:
    """Recover world mm from a quantized graph-node key."""
    return (key[0] * _POS_QUANTUM_MM, key[1] * _POS_QUANTUM_MM)


_BASIS_NAME = {"fill": "filled", "outline": "outline"}


def _zone_pieces(net_zones: list[_Zone]) -> list[tuple[int, str, list, str]]:
    """``(zone index, layer, copper polygons, basis)`` for every pour-layer.

    The polygons are :func:`zone_copper_polygons` — the filled copper when the
    board was refilled, the drawn outline when it was not (#238). ``basis``
    is ``"filled"`` or ``"outline"``; an outline answer is an upper bound on
    the copper (it spans every anti-pad, relief and moat as solid).
    """
    pieces = []
    for zi, zone in enumerate(net_zones):
        for layer in zone.layers:
            polys, source = zone_copper_polygons(zone, layer)
            polys = [np.asarray(p, dtype=float) for p in polys if len(p) >= 3]
            pieces.append((zi, layer, polys, _BASIS_NAME[source]))
    return pieces


def _grid_axis(lo: float, hi: float, step: float) -> np.ndarray:
    """Grid coordinates across ``[lo, hi]`` at ``step``, centred in the span so
    a polygon narrower than one step still gets its middle sampled."""
    n = int((hi - lo) / step) + 1
    off = ((hi - lo) - (n - 1) * step) / 2.0
    return lo + off + step * np.arange(n)


def _mesh_island(
    graph: nx.Graph, poly: np.ndarray, layer: str, step: float, r_sheet: float,
) -> list[tuple[int, int, str]]:
    """Mesh one copper polygon into a 4-neighbour resistor grid; return its
    node keys (empty when no grid point lands inside it)."""
    xmin, ymin = poly.min(axis=0)
    xmax, ymax = poly.max(axis=0)
    if xmax - xmin <= 0 or ymax - ymin <= 0:
        return []
    gx = _grid_axis(xmin, xmax, step)
    gy = _grid_axis(ymin, ymax, step)
    mx, my = np.meshgrid(gx, gy, indexing="ij")
    inside = _points_in_poly(mx.ravel(), my.ravel(), poly).reshape(mx.shape)
    mesh: dict[tuple[int, int], tuple[int, int, str]] = {}
    for gi, gj in zip(*np.nonzero(inside), strict=True):
        key = _qkey(float(gx[gi]), float(gy[gj]), layer)
        graph.add_node(key)
        mesh[(int(gi), int(gj))] = key
    # 4-neighbour resistor edges (right + down avoids double-add). An edge is
    # copper only if its midpoint is too: two nodes either side of a slot or
    # an anti-pad row narrower than the step must not be bridged (#238).
    pairs = [(key, mesh.get((gi + di, gj + dj)), gi + di / 2, gj + dj / 2)
             for (gi, gj), key in mesh.items() for di, dj in ((1, 0), (0, 1))]
    pairs = [p for p in pairs if p[1] is not None]
    if pairs:
        mid_x = np.interp([p[2] for p in pairs], np.arange(len(gx)), gx)
        mid_y = np.interp([p[3] for p in pairs], np.arange(len(gy)), gy)
        ok = _points_in_poly(mid_x, mid_y, poly)
        for (key, nb, _mx, _my), good in zip(pairs, ok, strict=True):
            if good:
                graph.add_edge(key, nb, resistance=r_sheet, kind="plane", layer=layer)
    return list(mesh.values())


def _stitch_island(
    graph: nx.Graph, poly: np.ndarray, island_nodes: list, pre_nodes: list,
    mesh_set: set, basis: str, step: float,
) -> None:
    """Tie every track / via / earlier-pour node on this layer that sits on the
    island to the island's mesh.

    A node strictly inside the copper always stitches. On a *filled* basis a
    track or via node within ``_FILL_STITCH_TOL_MM`` of the island also
    stitches: a thermal-relief via sits in a hole of the fill and reaches the
    copper through spokes the grid does not resolve. An earlier pour's mesh
    node must be inside — overlapping pours of one net touch, neighbours across
    a split do not.

    A track or via node is tied to every mesh node within its gap to the copper
    plus ``0.75·step`` — the ring of copper around its hole — not just the
    nearest one (#238). On a fill the nearest node can be a one-node sliver
    between two anti-pads that the grid cut loose, and a via tied only to that
    reads as all but open; the ring is what the spokes and annulus reach.
    """
    if not pre_nodes or not island_nodes:
        return
    pts = np.array([_node_xy(n) for n in pre_nodes])
    inside = _points_in_poly(pts[:, 0], pts[:, 1], poly)
    gap = np.where(inside, 0.0, np.inf)
    if basis == "filled":
        lo = poly.min(axis=0) - _FILL_STITCH_TOL_MM
        hi = poly.max(axis=0) + _FILL_STITCH_TOL_MM
        for i, node in enumerate(pre_nodes):
            if inside[i] or node in mesh_set:
                continue
            x, y = pts[i]
            if lo[0] <= x <= hi[0] and lo[1] <= y <= hi[1]:
                d = _dist_to_poly_edges(x, y, poly)
                if d <= _FILL_STITCH_TOL_MM:
                    gap[i] = d
    near = np.nonzero(np.isfinite(gap))[0]
    if not len(near):
        return
    mesh_xy = np.array([_node_xy(k) for k in island_nodes])
    for i in near:
        node = pre_nodes[i]
        d2 = ((mesh_xy - pts[i]) ** 2).sum(axis=1)
        if node in mesh_set:
            ties = [int(d2.argmin())]
        else:
            reach = gap[i] + 0.75 * step
            ties = list(np.nonzero(d2 <= reach * reach)[0]) or [int(d2.argmin())]
        for j in ties:
            nb = island_nodes[int(j)]
            if nb != node:
                graph.add_edge(node, nb, resistance=_PLANE_STITCH_OHM, kind="stitch")


def _mesh_step(pieces: list, resolution_mm: float) -> tuple[float, bool]:
    """One global grid spacing for the net: the requested resolution, raised
    uniformly when the summed bounding-box node estimate busts
    ``_MAX_MESH_NODES``. Returns ``(step, coarsened)``."""
    step = max(resolution_mm, 1e-3)
    est = 0.0
    for _zi, _layer, polys, _basis in pieces:
        for poly in polys:
            w, h = np.ptp(poly[:, 0]), np.ptp(poly[:, 1])
            if w > 0 and h > 0:
                est += (w / step + 1) * (h / step + 1)
    if est > _MAX_MESH_NODES:
        return step * math.sqrt(est / _MAX_MESH_NODES), True
    return step, False


def _add_zones_to_graph(
    graph: nx.Graph,
    zones: list[_Zone],
    net_id: int,
    *,
    resolution_mm: float,
    copper_thickness_m: float | dict[str, float],
    temp_c: float = 20.0,
) -> dict:
    """Mesh every pour on ``net_id`` into ``graph`` and stitch existing
    track/via nodes that land on the copper to the nearest mesh node.

    What is meshed is the copper the filler produced — each ``filled_polygon``
    island on its own — when the board carries fills, and the drawn outline
    only when it does not (#238, :func:`zone_copper_polygons`). Each copper
    polygon becomes a square resistor grid (4-neighbour edges, edge resistance
    = sheet resistance ρ/t, ρ scaled to ``temp_c``). One global grid spacing is
    chosen so the *total* node count across every pour-layer on the net stays
    under ``_MAX_MESH_NODES`` — a multi-layer GND plane (one pour per layer,
    all stitched together by vias) is a single component, and its graph and
    sparse LU (#239) grow with the node count.

    Returns ``{meshed, mesh_nodes, coarsened, step_mm, layers, copper_basis,
    zones, islands_unmeshed, islands_fragmented}``. ``copper_basis`` is
    ``"filled"``, ``"outline"`` or ``"mixed"``; ``zones`` has one entry per
    pour-layer naming its basis and island counts. ``islands_unmeshed`` counts
    copper islands too small for a grid node; ``islands_fragmented`` counts
    islands whose grid fell apart (a neck narrower than the step). Every island
    is recorded on ``graph.graph["pour_islands"]`` for :func:`_snap_pad_to_graph`
    and :func:`_drop_floating_islands`.
    """
    info: dict = {"meshed": 0, "mesh_nodes": 0, "coarsened": False,
                  "step_mm": None, "layers": set(), "copper_basis": None,
                  "zones": [], "islands_unmeshed": 0, "islands_fragmented": 0}

    net_zones = [z for z in zones if z.net_id == net_id]
    if not net_zones:
        info["layers"] = []
        return info

    pieces = _zone_pieces(net_zones)
    step, info["coarsened"] = _mesh_step(pieces, resolution_mm)
    info["step_mm"] = round(step, 4)
    registry = graph.graph.setdefault("pour_islands", [])
    mesh_set: set = set()
    for island in registry:
        mesh_set.update(island["nodes"])

    for zi, layer, polys, basis in pieces:
        r_sheet = copper_rho_at(temp_c) / copper_t_for_layer(copper_thickness_m, layer)
        entry = {"zone": zi, "layer": layer, "basis": basis,
                 "islands": len(polys), "islands_meshed": 0}
        info["zones"].append(entry)
        n_nodes = 0
        for poly in polys:
            # Snapshot pre-existing nodes on this layer for stitching after we
            # add the mesh (so we don't stitch the island to itself).
            pre_nodes = [n for n in graph.nodes if isinstance(n, tuple) and n[2] == layer]
            nodes = _mesh_island(graph, poly, layer, step, r_sheet)
            if not nodes:
                info["islands_unmeshed"] += 1
                continue
            entry["islands_meshed"] += 1
            n_nodes += len(nodes)
            if nx.number_connected_components(graph.subgraph(nodes)) > 1:
                info["islands_fragmented"] += 1
            registry.append({"net_id": net_id, "layer": layer, "poly": poly,
                             "basis": basis, "nodes": nodes})
            _stitch_island(graph, poly, nodes, pre_nodes, mesh_set, basis, step)
            mesh_set.update(nodes)
        if n_nodes:
            info["meshed"] += 1
            info["mesh_nodes"] += n_nodes
            info["layers"].add(layer)

    bases = {e["basis"] for e in info["zones"]}
    info["copper_basis"] = bases.pop() if len(bases) == 1 else "mixed"
    info["layers"] = sorted(info["layers"])
    return info


def _drop_floating_islands(graph: nx.Graph, terminals) -> int:
    """Remove every pour island no terminal can reach; return how many.

    A copper island that touches no source or sink — and no track, via or
    other island that does — carries no current. The grounded-source solve
    already ignores it (it only factors the source's component); removing it
    keeps it out of everything else that walks the graph and lets the report
    say how much copper was floating (#238). Only components made purely of
    pour mesh go; a stray track is left alone.
    """
    islands = graph.graph.get("pour_islands") or []
    if not islands:
        return 0
    mesh_set: set = set()
    for island in islands:
        mesh_set.update(island["nodes"])
    keep = {t for t in terminals if t is not None}
    dropped = 0
    for comp in list(nx.connected_components(graph)):
        if comp & keep or not comp <= mesh_set:
            continue
        dropped += sum(1 for island in islands if island["nodes"]
                       and island["nodes"][0] in comp)
        graph.remove_nodes_from(comp)
    if dropped:
        graph.graph["pour_islands"] = [
            island for island in islands
            if island["nodes"] and island["nodes"][0] in graph]
    return dropped


def _snap_to_island(
    pad: _Pad, graph: nx.Graph, pad_layers: list[str], net_id: int | None,
) -> tuple[int, int, str] | None:
    """Pour fallback against the meshed islands (#238).

    The pad snaps to the island it sits on — or, on a filled basis, the island
    within reach of its thermal-relief spokes (half its diagonal plus
    ``_FILL_STITCH_TOL_MM``) — and then to that island's nearest mesh node. It
    never jumps to a neighbouring island across a split, which a nearest-node
    search over the whole layer would.
    """
    # Measured from the pad's COPPER, its centre and its size together
    # (#310): a drill offset or a custom pad's primitives put the land off
    # ``world_at``, which is the pad's position.
    rect = pad_rect_of(pad)
    wx, wy = rect.cx, rect.cy
    half_diag = 0.5 * math.hypot(rect.w, rect.h)
    best = None
    best_d = float("inf")
    for island in graph.graph.get("pour_islands") or []:
        if net_id is not None and island["net_id"] != net_id:
            continue
        if island["layer"] not in pad_layers or not island["nodes"]:
            continue
        poly = island["poly"]
        if _points_in_poly(np.array([wx]), np.array([wy]), poly)[0]:
            d = 0.0
        elif island["basis"] == "filled":
            d = _dist_to_poly_edges(wx, wy, poly)
            if d > half_diag + _FILL_STITCH_TOL_MM:
                continue
        else:
            continue
        if d < best_d:
            best_d, best = d, island
    if best is None:
        return None
    nodes = [n for n in best["nodes"] if n in graph]
    if not nodes:
        return None
    xy = np.array([_node_xy(n) for n in nodes])
    return nodes[int(((xy - (wx, wy)) ** 2).sum(axis=1).argmin())]


# A node this close to a custom pad's copper is on it (mm).
_ON_COPPER_MM = 1e-3


def _snap_on_copper(pad: _Pad, graph: nx.Graph,
                    pad_layers: list[str]) -> tuple[int, int, str] | None:
    """#310: a node ON a ``custom`` pad's copper (anchor ∪ primitives), the
    nearest to its anchor. A track that lands on a comb pad's far tooth ends
    millimetres from the anchor, past the snap tolerance round ``world_at``."""
    ax, ay = pad.world_at
    best, best_d2 = None, float("inf")
    for node in graph.nodes:
        if node[2] not in pad_layers:
            continue
        x, y = _node_xy(node)
        if pad.copper.distance(x, y) > _ON_COPPER_MM:
            continue
        d2 = (x - ax) ** 2 + (y - ay) ** 2
        if d2 < best_d2:
            best, best_d2 = node, d2
    return best


def _snap_pad_to_graph(
    pad: _Pad, graph: nx.Graph, copper_layers: list[str],
    zones: Optional[list[_Zone]] = None, net_id: Optional[int] = None,
) -> Optional[tuple[int, int, str]]:
    """Map a pad's world position to the closest graph node on a compatible
    layer.

    Returns ``None`` if no conductor terminates within snap tolerance —
    which usually means the pad is floating (unconnected). When ``zones`` is
    provided, a pad sitting on its net's pour snaps to the nearest mesh node
    even beyond the track tolerance: it's physically on the copper.
    """
    pad_layers = []
    for ly in pad.layers:
        if ly == "*.Cu":
            pad_layers = list(copper_layers)
            break
        pad_layers.append(ly)
    if not pad_layers:
        pad_layers = list(copper_layers)

    # Fast path: exact quantized match on any accessible layer.
    for ly in pad_layers:
        candidate = _qkey(pad.world_at[0], pad.world_at[1], ly)
        if candidate in graph:
            return candidate

    # Slow path: search within tolerance.
    tol2_um = (_PAD_SNAP_TOL_MM / _POS_QUANTUM_MM) ** 2
    pad_x = pad.world_at[0] / _POS_QUANTUM_MM
    pad_y = pad.world_at[1] / _POS_QUANTUM_MM
    best = None
    best_d2 = tol2_um
    for node in graph.nodes:
        nx_, ny_, nl = node
        if nl not in pad_layers:
            continue
        d2 = (nx_ - pad_x) ** 2 + (ny_ - pad_y) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best = node
    if best is not None:
        return best
    if pad.copper is not None:
        best = _snap_on_copper(pad, graph, pad_layers)
        if best is not None:
            return best

    # Pour fallback: the pad isn't near a track, but if it's on its net's pour
    # the copper reaches it. A graph meshed by _add_zones_to_graph knows its
    # islands: snap to the one the pad sits on (#238), never across a split.
    if zones and "pour_islands" in graph.graph:
        return _snap_to_island(pad, graph, pad_layers, net_id)
    # A hand-built graph (no island registry): nearest node on a shared layer
    # of a pour whose outline holds the pad.
    if zones:
        wx, wy = pad.world_at
        for zone in zones:
            if net_id is not None and zone.net_id != net_id:
                continue
            shared = [ly for ly in zone.layers if ly in pad_layers]
            if not shared or not _point_in_poly(wx, wy, zone.outline):
                continue
            cand = None
            cand_d2 = float("inf")
            for node in graph.nodes:
                if node[2] not in shared or graph.degree(node) == 0:
                    continue
                nx_, ny_ = _node_xy(node)
                d2 = (nx_ - wx) ** 2 + (ny_ - wy) ** 2
                if d2 < cand_d2:
                    cand_d2 = d2
                    cand = node
            if cand is not None:
                return cand
    return None


def _pad_copper_layers(pad: _Pad, copper_layers: list[str]) -> list[str]:
    """The copper layers ``pad`` sits on, in stack order (``*.Cu`` = all)."""
    if "*.Cu" in pad.layers:
        return list(copper_layers)
    return [ly for ly in copper_layers if ly in pad.layers]


def _add_pad_barrels(
    graph: nx.Graph, pads: Iterable[_Pad], net_id: int,
    copper_layers: list[str], zones: list[_Zone] | None = None,
) -> int:
    """Join each plated through-hole pad's per-layer copper with barrel edges.

    A THT pad's plated barrel (and, once populated, the soldered lead in it)
    ties every layer it spans together, but tracks only add nodes per layer —
    so without these edges a pad whose copper on the first layer the snap
    tries is a dead-end stub never saw its real path on another layer (#245).

    For each pad on ``net_id`` spanning two or more copper layers, every layer
    is snapped on its own (exact node, then snap tolerance, then the pour
    fallback — :func:`_snap_pad_to_graph` restricted to that layer) and the
    anchors are chained in stack order. Only existing nodes are joined, so a
    layer with no copper at the pad adds nothing, and SMD pads (one layer) are
    untouched. Call after :func:`_add_zones_to_graph` so pours are anchors too.

    The edge is ~0 Ω (``_PLANE_STITCH_OHM``), not a via barrel: the pad's
    drill isn't parsed, and a populated pin's lead + solder fill carries the
    current through the hole at a small fraction of the plating's resistance
    (itself ~0.3 mΩ for a 1 mm drill), well below the track mΩ that set the
    drop. Edges are ``kind="pad_barrel"``; an existing edge (a via in the pad)
    is kept. Returns the number of barrel edges added."""
    added = 0
    for pad in pads:
        if pad.net_id != net_id or pad.kind in ("np_thru_hole", "connect"):
            continue
        layers = _pad_copper_layers(pad, copper_layers)
        if len(layers) < 2:
            continue
        anchors: list[tuple[int, int, str]] = []
        for ly in layers:
            one = dataclasses.replace(pad, layers=[ly])
            node = _snap_pad_to_graph(one, graph, copper_layers,
                                      zones=zones, net_id=net_id)
            if node is not None and node not in anchors:
                anchors.append(node)
        for a, b in itertools.pairwise(anchors):
            if graph.has_edge(a, b):
                continue
            graph.add_edge(a, b, resistance=_PLANE_STITCH_OHM, kind="pad_barrel",
                           at=pad.world_at, ref=pad.ref, pad=pad.number)
            added += 1
    return added
