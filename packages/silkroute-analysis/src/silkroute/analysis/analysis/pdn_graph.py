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
from silkroute.core.analysis.pdn_constants import (
    _DEFAULT_BOARD_THICKNESS_MM,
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


def _node_xy(key: tuple[int, int, str]) -> tuple[float, float]:
    """Recover world mm from a quantized graph-node key."""
    return (key[0] * _POS_QUANTUM_MM, key[1] * _POS_QUANTUM_MM)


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

    Returns ``{meshed: int, mesh_nodes: int, coarsened: bool, layers: [...]}``.
    Each pour becomes a square resistor grid (4-neighbour edges, edge
    resistance = sheet resistance ρ/t, ρ scaled to ``temp_c``). One global grid
    spacing is chosen so the *total* node count across every pour-layer on the
    net stays under ``_MAX_MESH_NODES`` — the Laplacian solve is O(N³), and a
    multi-layer GND plane (one pour per layer, all stitched together by vias) is
    otherwise a single huge component.
    """
    info = {"meshed": 0, "mesh_nodes": 0, "coarsened": False, "layers": set()}

    net_zones = [z for z in zones if z.net_id == net_id]
    if not net_zones:
        return info

    # Global spacing: estimate the bounding-box cell count summed over every
    # (zone, layer), then scale the spacing up uniformly if it busts the cap.
    step = max(resolution_mm, 1e-3)
    est = 0.0
    for zone in net_zones:
        xs = [p[0] for p in zone.outline]
        ys = [p[1] for p in zone.outline]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        if w > 0 and h > 0:
            est += (w / step + 1) * (h / step + 1) * len(zone.layers)
    if est > _MAX_MESH_NODES:
        step *= math.sqrt(est / _MAX_MESH_NODES)
        info["coarsened"] = True

    for zone in net_zones:
        poly = zone.outline
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        xmin, xmax = min(xs), max(xs)
        ymin, ymax = min(ys), max(ys)
        w, h = xmax - xmin, ymax - ymin
        if w <= 0 or h <= 0:
            continue

        nx_cells = int(w / step) + 1
        ny_cells = int(h / step) + 1

        for layer in zone.layers:
            r_sheet = copper_rho_at(temp_c) / copper_t_for_layer(copper_thickness_m, layer)
            # Snapshot pre-existing nodes on this layer for stitching after we
            # add the mesh (so we don't stitch mesh nodes to each other).
            pre_nodes = [n for n in graph.nodes if n[2] == layer]

            mesh: dict[tuple[int, int], tuple[int, int, str]] = {}
            for gi in range(nx_cells):
                for gj in range(ny_cells):
                    px = xmin + gi * step
                    py = ymin + gj * step
                    if not _point_in_poly(px, py, poly):
                        continue
                    key = _qkey(px, py, layer)
                    graph.add_node(key)
                    mesh[(gi, gj)] = key
            if not mesh:
                continue
            # 4-neighbour resistor edges (right + down avoids double-add).
            for (gi, gj), key in mesh.items():
                for di, dj in ((1, 0), (0, 1)):
                    nb = mesh.get((gi + di, gj + dj))
                    if nb is not None:
                        graph.add_edge(key, nb, resistance=r_sheet,
                                       kind="plane", layer=layer)
            info["meshed"] += 1
            info["mesh_nodes"] += len(mesh)
            info["layers"].add(layer)

            # Stitch: any track/via node on this layer sitting on the pour ties
            # into the nearest mesh node. Quantize the search to the grid cell.
            mesh_pts = [(k, _node_xy(k)) for k in mesh.values()]
            for node in pre_nodes:
                nx_, ny_ = _node_xy(node)
                if not _point_in_poly(nx_, ny_, poly):
                    continue
                nearest = min(
                    mesh_pts,
                    key=lambda kp: (kp[1][0] - nx_) ** 2 + (kp[1][1] - ny_) ** 2,
                )[0]
                if nearest != node:
                    graph.add_edge(node, nearest, resistance=_PLANE_STITCH_OHM,
                                   kind="stitch")

    info["layers"] = sorted(info["layers"])
    return info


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

    # Pour fallback: the pad isn't near a track, but if it's on its net's pour
    # the copper reaches it. Snap to the nearest mesh node on a shared layer.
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
