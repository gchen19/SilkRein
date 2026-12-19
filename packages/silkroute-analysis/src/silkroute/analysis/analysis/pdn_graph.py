"""Resistor-graph construction: track/via edges, zone meshing, pad snapping.

Split out of :mod:`pdn` (SR-1666); re-exported there.
"""
from __future__ import annotations

import dataclasses
import itertools
import math
from collections.abc import Iterable

import networkx as nx
import numpy as np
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
    zone_copper_polygons,
)

from .pdn_contacts import pad_joints, pour_strips, relief_void
from .pdn_mesh import _mesh_island, _node_xy, _qkey

# --- graph construction ----------------------------------------------------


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


def _track_mm(tr: _Track) -> float:
    return math.hypot(tr.end[0] - tr.start[0], tr.end[1] - tr.start[1])


def track_ohm(tr: _Track, copper_thickness_m, rho: float) -> float | None:
    """A whole track's resistance ``ρ·L / (w·t)``; ``None`` for one with no
    length or width."""
    length_m = _track_mm(tr) / 1000.0
    if length_m <= 0 or tr.width_mm <= 0:
        return None
    return rho * length_m / (
        (tr.width_mm / 1000.0) * copper_t_for_layer(copper_thickness_m, tr.layer))


def add_track_edge(g: nx.Graph, a, b, r_ohm: float, tr: _Track, length_mm: float) -> None:
    """One track stretch. Parallel tracks between the same two points combine
    by 1/R sum."""
    existing = g.get_edge_data(a, b)
    if existing is not None and "resistance" in existing:
        r_ohm = 1.0 / (1.0 / existing["resistance"] + 1.0 / r_ohm)
    g.add_edge(a, b, resistance=r_ohm, kind="track", width_mm=tr.width_mm,
               length_mm=length_mm, layer=tr.layer)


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
        r_ohm = track_ohm(tr, copper_thickness_m, rho)
        if tr.net_id != net_id or r_ohm is None:
            continue
        a = _qkey(tr.start[0], tr.start[1], tr.layer)
        b = _qkey(tr.end[0], tr.end[1], tr.layer)
        if a != b:
            add_track_edge(g, a, b, r_ohm, tr, _track_mm(tr))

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
    pads: Iterable[_Pad] = (),
    tracks: Iterable[_Track] = (),
) -> dict:
    """Mesh every pour on ``net_id`` into ``graph``.

    The pour is only meshed here; :func:`.pdn_build.build_rail_graph` joins the
    rail's tracks, vias and pads to it. ``pads`` (the rail's) are looked at to
    find the thermal reliefs, whose hole and spokes are left out of the grid and
    listed on ``graph.graph["pad_joints"]``; ``tracks`` (the rail's) say which
    spokes lie under a track.

    What is meshed is the copper the filler produced — each ``filled_polygon``
    island on its own — when the board carries fills, and the drawn outline
    only when it does not (#238, :func:`zone_copper_polygons`). Each copper
    polygon becomes a closed resistor grid (:mod:`.pdn_mesh`, sheet resistance
    ρ/t, ρ scaled to ``temp_c``). One global grid spacing is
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
    is recorded on ``graph.graph["pour_islands"]`` with its :class:`PourMesh`.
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
    joints = graph.graph.setdefault("pad_joints", [])
    pads = [p for p in pads if p.net_id == net_id]
    tracks = [t for t in tracks if t.net_id == net_id]

    for zi, layer, polys, basis in pieces:
        r_sheet = copper_rho_at(temp_c) / copper_t_for_layer(copper_thickness_m, layer)
        entry = {"zone": zi, "layer": layer, "basis": basis,
                 "islands": len(polys), "islands_meshed": 0}
        info["zones"].append(entry)
        n_nodes = 0
        for poly in polys:
            found = pad_joints(pads, net_zones[zi], poly, layer, basis, tracks)
            mesh = _mesh_island(graph, poly, layer, step, r_sheet, basis=basis,
                                voids=[relief_void(j) for j in found if not j.solid],
                                strips=pour_strips(tracks, layer, poly))
            if mesh is None:
                info["islands_unmeshed"] += 1
                continue
            entry["islands_meshed"] += 1
            n_nodes += len(mesh.keys)
            info["islands_fragmented"] += mesh.fragments > 1
            registry.append({"net_id": net_id, "layer": layer, "poly": poly,
                             "basis": basis, "nodes": mesh.keys, "mesh": mesh})
            joints.extend((mesh, j, r_sheet) for j in found)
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
    say how much copper was floating (#238). A component with a track or a via
    in it is left alone.
    """
    islands = graph.graph.get("pour_islands") or []
    if not islands:
        return 0
    wired = {n for a, b, d in graph.edges(data=True)
             if d.get("kind") in ("track", "via") for n in (a, b)}
    keep = wired | {t for t in terminals if t is not None}
    dropped = 0
    for comp in list(nx.connected_components(graph)):
        if not keep.isdisjoint(comp):
            continue
        dropped += sum(1 for island in islands if island["nodes"]
                       and island["nodes"][0] in comp)
        graph.remove_nodes_from(comp)
    if dropped:
        graph.graph["pour_islands"] = [
            island for island in islands
            if island["nodes"] and island["nodes"][0] in graph]
    return dropped


# A node this close to a custom pad's copper is on it (mm).
_ON_COPPER_MM = 1e-3


def _snap_on_copper(pad: _Pad, graph: nx.Graph,
                    pad_layers: list[str]) -> tuple[int, int, str] | None:
    """#310: a node ON a ``custom`` pad's copper (anchor ∪ primitives), the
    nearest to its anchor. A track that lands on a comb pad's far tooth ends
    millimetres from the anchor, past the snap tolerance round ``world_at``."""
    ax, ay = pad.world_at
    best, best_d2 = None, float("inf")
    for node in graph.graph.get("wire_nodes", graph.nodes):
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
) -> tuple[int, int, str] | None:
    """The graph node standing for a pad: the one at its position, which
    :func:`.pdn_contacts.attach_pads` made when any copper touches the pad, else
    the nearest track end or via within the snap tolerance.

    Returns ``None`` when neither exists — the pad is floating. In a graph that
    names its ``wire_nodes`` (:func:`.pdn_build.build_rail_graph`) only those
    and the pads' own nodes count: pour copper that merely passes near a pad
    does not connect it (#271).
    """
    wires = graph.graph.get("wire_nodes")
    pads = graph.graph.get("pad_nodes", ())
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
        if candidate in graph and (wires is None or candidate in wires or candidate in pads):
            return candidate

    # Slow path: search within tolerance.
    tol2_um = (_PAD_SNAP_TOL_MM / _POS_QUANTUM_MM) ** 2
    pad_x = pad.world_at[0] / _POS_QUANTUM_MM
    pad_y = pad.world_at[1] / _POS_QUANTUM_MM
    best = None
    best_d2 = tol2_um
    for node in graph.nodes if wires is None else wires:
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
        return _snap_on_copper(pad, graph, pad_layers)
    return None


def _pad_copper_layers(pad: _Pad, copper_layers: list[str]) -> list[str]:
    """The copper layers ``pad`` sits on, in stack order (``*.Cu`` = all)."""
    if "*.Cu" in pad.layers:
        return list(copper_layers)
    return [ly for ly in copper_layers if ly in pad.layers]


def _pad_barrel_ohm(pad: _Pad, length_mm: float, rho: float) -> float:
    """The plating of a pad's hole over ``length_mm``: ``ρ·L / A`` with ``A`` the
    plating's cross-section, a slot's counting its straight sides too. ~0 Ω when
    the board gives no drill."""
    short, long = sorted(pad.drill_mm)
    area = _via_barrel_area_m2(short)
    if area <= 0 or length_mm <= 0:
        return _PLANE_STITCH_OHM
    area += 2.0 * (long - short) * 1e-3 * DEFAULT_VIA_PLATING_UM * 1e-6
    return max(rho * length_mm * 1e-3 / area, _PLANE_STITCH_OHM)


def _add_pad_barrels(
    graph: nx.Graph, pads: Iterable[_Pad], net_id: int,
    copper_layers: list[str], *,
    board_thickness_mm: float = _DEFAULT_BOARD_THICKNESS_MM, temp_c: float = 20.0,
) -> int:
    """Join each plated through-hole pad's per-layer copper with barrel edges.

    A THT pad's plated barrel ties every layer it spans together, but tracks
    only add nodes per layer — so without these edges a pad whose copper on the
    first layer the snap tries is a dead-end stub never saw its real path on
    another layer (#245).

    For each pad on ``net_id`` spanning two or more copper layers, every layer
    is snapped on its own (:func:`_snap_pad_to_graph` restricted to that layer)
    and the anchors are chained in stack order. Only existing nodes are joined,
    so a layer with no copper at the pad adds nothing, and SMD pads (one layer)
    are untouched.

    Each edge is the plating between its two layers (#271), the copper layers
    taken as evenly spaced through the board like a via's: ~0.35 mΩ through a
    1 mm hole in a 1.6 mm board. A soldered lead carries part of the current and
    is not modelled, so this is the high side for a populated pad. Edges are
    ``kind="pad_barrel"``; an existing edge (a via in the pad) is kept. Returns
    the number of barrel edges added."""
    added = 0
    rho = copper_rho_at(temp_c)
    gap_mm = board_thickness_mm / max(1, len(copper_layers) - 1)
    for pad in pads:
        if pad.net_id != net_id or pad.kind in ("np_thru_hole", "connect"):
            continue
        layers = _pad_copper_layers(pad, copper_layers)
        if len(layers) < 2:
            continue
        anchors: list[tuple[int, int, str]] = []
        for ly in layers:
            one = dataclasses.replace(pad, layers=[ly])
            node = _snap_pad_to_graph(one, graph, copper_layers)
            if node is not None:
                anchors.append(node)
        for a, b in itertools.pairwise(anchors):
            if graph.has_edge(a, b):
                continue
            span = abs(copper_layers.index(b[2]) - copper_layers.index(a[2])) * gap_mm
            graph.add_edge(a, b, resistance=_pad_barrel_ohm(pad, span, rho),
                           kind="pad_barrel", at=pad.world_at, ref=pad.ref, pad=pad.number)
            added += 1
    return added
