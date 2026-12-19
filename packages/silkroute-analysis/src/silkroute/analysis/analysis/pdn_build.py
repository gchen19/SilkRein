"""The one conductor-graph builder of the DC PDN analyzers (#272).

``analyze_pdn``, ``segment_currents``, the via-ampacity check, the heatmap and
the ground-coupling grader all solve the graph :func:`build_refined_rail` (or
:func:`build_rail_graph`, one mesh step of it) returns, so they cannot disagree
about what is connected to what.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import networkx as nx
from silkroute.core.analysis.pdn_constants import (
    _DEFAULT_BOARD_THICKNESS_MM,
    _MAX_MESH_NODES,
    _MIN_ZONE_RESOLUTION_MM,
    _ZONE_REFINE_BUDGET_S,
    copper_rho_at,
)
from silkroute.core.analysis.pdn_parse import _Pad

from .pdn_contacts import (
    TrackPiece,
    attach_pads,
    attach_track_ends,
    attach_vias,
    join_grazing,
    split_track,
)
from .pdn_graph import (
    _add_pad_barrels,
    _add_zones_to_graph,
    _build_graph,
    _snap_pad_to_graph,
    add_track_edge,
    track_ohm,
)
from .pdn_mesh import PourMesh, tie_contacts
from .pdn_solver import _effective_resistances

#: A rail whose answer is still moving is re-meshed finer, without being asked,
#: while the finer mesh has at most this many nodes (about two seconds).
_REFINE_AUTO_NODES = 25_000
#: A sink resistance that moves more than this when the step is halved has not
#: converged (%).
_CONVERGENCE_LIMIT_PCT = 5.0
#: No mesh is made finer than this to settle the answer (mm).
_MIN_CONVERGE_MM = 0.05


@dataclass
class RailGraph:
    """One rail's conductor graph at one mesh step."""
    graph: nx.Graph
    mesh_info: dict
    copper_layers: list[str]
    #: ``(track, its pieces)`` for every track of the rail with copper in it.
    tracks: list[tuple] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def has_zone(self) -> bool:
        return self.mesh_info.get("meshed", 0) > 0

    def node(self, pad: _Pad | None) -> tuple[int, int, str] | None:
        """The node a pad is in this graph; ``None`` when nothing reaches it."""
        if pad is None:
            return None
        return _snap_pad_to_graph(pad, self.graph, self.copper_layers)

    def relief(self, pad: _Pad | None) -> dict | None:
        """The thermal relief between a pad and the pour: every spoke's width,
        and their resistance in parallel over all layers. ``None`` for a pad on
        no relief."""
        row = None if pad is None else self.graph.graph.get("thermal_reliefs", {}).get(
            (pad.ref, pad.number, pad.world_at))
        if row is None:
            return None
        ohms = [r for e in row["layers"].values() for r in e["r_ohm"]]
        return {
            "gap_mm": row["gap_mm"],
            "spokes": len(ohms),
            "spoke_widths_mm": {ly: e["widths_mm"] for ly, e in row["layers"].items()},
            "resistance_mohm": (1000.0 / sum(1.0 / r for r in ohms)) if ohms else None,
        }


def build_rail_graph(
    pcb: dict, net_id: int, *,
    copper_thickness_m, via_resistance_ohm: float,
    include_zones: bool = True, zone_resolution_mm: float = 1.0,
    temp_c: float = 20.0, terminals: list[_Pad] = (),
) -> RailGraph:
    """Every conductor of ``net_id`` at one mesh step.

    Vias and the poured copper go in first. Each track is then cut where it
    enters and leaves the pour: a stretch on the pour is the sheet under it, the
    rest are resistors (#347). Last, pads, vias and track ends are joined to the
    copper they touch — a pad over its footprint or its relief's spokes, the
    others at their own size (#270, #271) — and plated holes join their layers.
    ``terminals`` are the pads current enters and leaves by: each is one
    potential over its whole copper, so a track's stretch on one drops nothing.
    """
    layers = pcb["copper_layers"]
    thickness = pcb.get("board_thickness_mm", _DEFAULT_BOARD_THICKNESS_MM)
    tracks = [t for t in pcb["tracks"] if t.net_id == net_id]
    vias = [v for v in pcb["vias"] if v.net_id == net_id]
    pads = [p for p in pcb.get("all_pads") or pcb["pads"].values() if p.net_id == net_id]
    graph = _build_graph([], vias, net_id, layers, copper_thickness_m, via_resistance_ohm,
                         board_thickness_mm=thickness, temp_c=temp_c)
    info: dict = {"meshed": 0}
    if include_zones and pcb.get("zones"):
        info = _add_zones_to_graph(
            graph, pcb["zones"], net_id, resolution_mm=zone_resolution_mm,
            copper_thickness_m=copper_thickness_m, temp_c=temp_c, pads=pads, tracks=tracks)
    meshes: list[PourMesh] = [i["mesh"] for i in graph.graph.get("pour_islands", [])]

    rail = RailGraph(graph, info, layers)
    half: dict = {}
    rho = copper_rho_at(temp_c)
    for tr in tracks:
        r_ohm = track_ohm(tr, copper_thickness_m, rho)
        if r_ohm is None:
            continue
        # A rail with no pour keeps the pad-centre-to-pad-centre track length.
        pieces = split_track(tr, r_ohm, meshes, *((terminals, pads) if meshes else ()))
        rail.tracks.append((tr, pieces))
        for pc in pieces:
            if pc.mesh is None:
                add_track_edge(graph, pc.a, pc.b, pc.r_ohm, tr, math.dist(pc.p, pc.q))
                for n in pc.open_ends:
                    half[n] = max(half.get(n, 0.0), tr.width_mm / 2.0)
    via_nodes = {n for a, b, d in graph.edges(data=True) if d.get("kind") == "via"
                 for n in (a, b)}
    ring = {(round(v.at[0] * 1000), round(v.at[1] * 1000)): v.size_mm / 2.0 for v in vias}
    touching = dict(half)
    for n in via_nodes:
        touching[n] = max(touching.get(n, 0.0), ring.get(n[:2], 0.0))

    joints = graph.graph.get("pad_joints", [])
    pad_nodes, on_pad, grazing, missed = attach_pads(graph, pads, touching, joints)
    missed += attach_vias(graph, vias, meshes, on_pad)
    attach_track_ends(graph, half, meshes, on_pad | via_nodes)
    for mesh in meshes:
        tie_contacts(graph, mesh)
    pad_nodes |= join_grazing(graph, grazing)
    if missed:
        info["contacts_unresolved"] = missed
    graph.graph["wire_nodes"] = dict.fromkeys(n for n in touching if n in graph)
    graph.graph["pad_nodes"] = pad_nodes
    _add_pad_barrels(graph, pads, net_id, layers,
                     board_thickness_mm=thickness, temp_c=temp_c)
    return rail


def track_current(rail: RailGraph, pieces: list[TrackPiece], voltages: dict,
                  grids: dict) -> float | None:
    """The highest current (A) inside a track's width along its length, or
    ``None`` when no part of it was solved.

    Over the pour the track is part of the sheet, so its share is the sheet's
    current density across its own width: ``Δv / r`` of that stretch, exactly as
    off the pour. ``grids`` caches each mesh's voltage grid between calls."""
    best = None
    for pc in pieces:
        if pc.mesh is None:
            va, vb = voltages.get(pc.a), voltages.get(pc.b)
        else:
            if id(pc.mesh) not in grids:
                grids[id(pc.mesh)] = pc.mesh.volts(voltages)
            grid = grids[id(pc.mesh)]
            va, vb = pc.mesh.volt_at(grid, *pc.p), pc.mesh.volt_at(grid, *pc.q)
        if va is None or vb is None:
            continue
        best = max(best or 0.0, abs(va - vb) / pc.r_ohm)
    return best


# --- refinement --------------------------------------------------------------


def _cuts_a_terminal(rail: RailGraph, source: _Pad | None, sinks: list[_Pad]) -> bool:
    """Whether the source or a sink pad is cut off from the source's copper.

    Only asked of a fill mesh the grid may have broken apart (#239): there, a
    terminal on the far side of a neck narrower than the step reads as open when
    the copper is not."""
    src = rail.node(source)
    if src is None:
        return True
    comp = nx.node_connected_component(rail.graph, src)
    return any(rail.node(p) not in comp for p in sinks)


def build_refined_rail(
    pcb: dict, net_id: int, *, source: _Pad | None, sinks: list[_Pad],
    zone_resolution_mm: float, check_convergence: bool | None = None, **build,
) -> RailGraph:
    """:func:`build_rail_graph`, re-meshed at half the step while a fill neck
    cuts a terminal off (#239), then while the answer still moves (#270).

    When the grid broke a fill island apart and a terminal reads as cut off, the
    mesh is rebuilt at half the step, down to ``_MIN_ZONE_RESOLUTION_MM``, while
    the next mesh stays under ``_MAX_MESH_NODES`` and the time spent stays under
    ``_ZONE_REFINE_BUDGET_S``. Every refinement is a warning and
    ``mesh.refined_from_mm``. A terminal still cut off when refining stops is a
    warning naming why it stopped (``mesh.still_cut_off``): with no island
    broken apart on the grid, refining cannot help — that is an open in the
    copper as this model sees it, not a neck.

    The answer is then tested against the next finer mesh
    (:func:`_converge`). ``check_convergence=False`` skips that, ``True`` lets
    it go up to ``_MAX_MESH_NODES``.
    """
    build["terminals"] = [p for p in (source, *sinks) if p is not None]
    t0 = time.monotonic()
    step, stop = zone_resolution_mm, None
    while True:
        rail = build_rail_graph(pcb, net_id, zone_resolution_mm=step, **build)
        info = rail.mesh_info
        if (not rail.has_zone or info.get("coarsened")
                or info.get("copper_basis") == "outline"
                or not _cuts_a_terminal(rail, source, sinks)):
            break
        stop = _refine_stop_reason(info, t0)
        if stop is not None:
            break
        step = info["step_mm"] / 2.0
    meshed_s = time.monotonic() - t0
    coarsest = step
    if stop is None and check_convergence is not False:
        rail = _converge(pcb, net_id, rail, source, sinks, build,
                         _MAX_MESH_NODES if check_convergence else _REFINE_AUTO_NODES)
        info, step = rail.mesh_info, rail.mesh_info.get("step_mm", step)
    rail.warnings = _mesh_warnings(info, zone_resolution_mm)
    if info.get("coarsened"):
        return rail
    if step != zone_resolution_mm:
        info["refined_from_mm"] = zone_resolution_mm
    if stop is None and coarsest != zone_resolution_mm:
        rail.warnings.append(
            f"pour mesh refined from {zone_resolution_mm} mm to {coarsest} mm: a fill neck "
            f"narrower than the step cut a terminal off the source "
            f"({meshed_s:.1f} s spent meshing).")
    elif stop is not None:
        info["still_cut_off"] = stop
        refined = f" (refined from {zone_resolution_mm} mm)" if step != zone_resolution_mm else ""
        rail.warnings.append(
            f"a terminal is still cut off the source on the {step} mm mesh"
            f"{refined}, and refining stopped: {stop}.")
    return rail


def _sink_ohms(rail: RailGraph, source: _Pad, sinks: list[_Pad]) -> list[float | None]:
    nodes = [rail.node(p) for p in sinks]
    ohms = _effective_resistances(rail.graph, rail.node(source),
                                  list(dict.fromkeys(n for n in nodes if n is not None)))
    return [ohms.get(n) for n in nodes]


def _converge(pcb, net_id, rail: RailGraph, source: _Pad, sinks: list[_Pad], build: dict,
              limit: int) -> RailGraph:
    """Halve the step until no sink's resistance moves by more than
    ``_CONVERGENCE_LIMIT_PCT``, while the finer mesh stays within ``limit``
    nodes. Returns the mesh to report, with ``mesh_info["convergence"]``: how
    far the answer moved over the last halving, and on which sink. A mesh the
    next one confirms is kept; one it does not is replaced by it."""
    info = rail.mesh_info
    if not rail.has_zone or not sinks or rail.node(source) is None:
        return rail
    note: dict = {"checked": False, "step_mm": info["step_mm"]}
    info["convergence"] = note
    ohms = _sink_ohms(rail, source, sinks)
    if all(r is None for r in ohms):
        note["reason"] = "no sink is reached from the source"
        return rail
    while True:
        step, nodes = rail.mesh_info["step_mm"], 4 * rail.mesh_info["mesh_nodes"]
        if rail.mesh_info["coarsened"] or nodes > limit or step / 2 < _MIN_CONVERGE_MM:
            if not note["checked"]:
                note["reason"] = (f"the {step / 2} mm mesh would have about {nodes} nodes "
                                  f"(limit {limit})")
            break
        finer = build_rail_graph(pcb, net_id, zone_resolution_mm=step / 2, **build)
        if finer.node(source) is None:
            note["reason"] = f"the source is cut off on the {step / 2} mm mesh"
            break
        new = _sink_ohms(finer, source, sinks)
        if any(b is None and a is not None for a, b in zip(ohms, new, strict=True)):
            note["reason"] = f"a sink is cut off on the {step / 2} mm mesh"
            break
        change, pad = max((_moved(a, b), f"{p.ref}.{p.number}")
                          for a, b, p in zip(ohms, new, sinks, strict=True))
        done = change <= _CONVERGENCE_LIMIT_PCT
        note = {"checked": True, "step_mm": step if done else step / 2,
                "compared_with_mm": step / 2 if done else step,
                "max_change_pct": round(change, 3) if math.isfinite(change) else None,
                "worst_sink": pad, "threshold_pct": _CONVERGENCE_LIMIT_PCT, "converged": done}
        if not done:
            rail, ohms = finer, new
        rail.mesh_info["convergence"] = note
        if done:
            break
    return rail


def _moved(a: float | None, b: float | None) -> float:
    """How far a resistance moved between two meshes, in percent of the finer."""
    if a is None or b is None:
        return 0.0 if a is b else math.inf
    return abs(a - b) / b * 100.0 if b > 0 else 0.0


def _refine_stop_reason(mesh_info: dict, t0: float) -> str | None:
    """Why a mesh with a terminal cut off is not refined further, or ``None``
    to refine. The first reason means the grid is not what cuts it — the
    copper is (a real open, or a layer change the model does not see)."""
    if not any(mesh_info.get(k) for k in (
            "islands_fragmented", "islands_unmeshed", "contacts_unresolved")):
        return ("no fill island is broken apart on the grid, so a finer mesh "
                "cannot reconnect it — this looks like a real open in the "
                "copper, not a resolution artefact")
    finer = mesh_info["step_mm"] / 2.0
    tail = " — it may be a neck narrower still, or a real open"
    if finer < _MIN_ZONE_RESOLUTION_MM - 1e-9:
        return f"the {_MIN_ZONE_RESOLUTION_MM} mm resolution floor{tail}"
    if 4 * mesh_info.get("mesh_nodes", 0) > _MAX_MESH_NODES:
        return f"a finer mesh would pass {_MAX_MESH_NODES} nodes{tail}"
    if time.monotonic() - t0 > _ZONE_REFINE_BUDGET_S:
        return f"the {_ZONE_REFINE_BUDGET_S:g} s meshing budget is spent{tail}"
    return None


def _mesh_warnings(mesh_info: dict, asked_mm: float) -> list[str]:
    """Say when the pour mesh is coarser than asked, or is not the real copper
    (#238): an outline-meshed pour (the board was never refilled), a fill island
    too small for the grid, or one whose grid fell apart at a narrow neck."""
    out: list[str] = []
    if mesh_info.get("coarsened"):
        out.append(
            f"pour mesh coarsened past {asked_mm} mm to stay "
            f"under {_MAX_MESH_NODES} nodes — resistance is slightly "
            f"conservative; pass a larger zone_resolution_mm to silence."
        )
    outline = sorted({e["layer"] for e in mesh_info.get("zones", [])
                      if e["basis"] == "outline"})
    if outline:
        out.append(
            f"pour on {', '.join(outline)} has no filled copper in the file — "
            f"meshed its drawn outline, which counts every anti-pad, thermal "
            f"relief and clearance moat as copper: the IR drop is optimistic. "
            f"Refill the zones (KiCad: Edit → Fill All Zones) and re-run."
        )
    step = mesh_info.get("step_mm")
    if mesh_info.get("islands_unmeshed"):
        out.append(
            f"{mesh_info['islands_unmeshed']} pour island(s) are smaller than "
            f"the {step} mm mesh step and carry no node — pass a smaller "
            f"zone_resolution_mm to resolve them."
        )
    if mesh_info.get("islands_fragmented"):
        out.append(
            f"{mesh_info['islands_fragmented']} pour island(s) break apart on "
            f"the {step} mm mesh (a neck narrower than the step) — the drop "
            f"through them is pessimistic or unreachable; pass a smaller "
            f"zone_resolution_mm."
        )
    note = mesh_info.get("convergence") or {}
    if note.get("checked") and step != asked_mm:
        out.append(
            f"pour mesh refined from {asked_mm} mm to {step} mm: the answer was still "
            f"moving with the step.")
    if note.get("checked") and not note["converged"]:
        moved = (f"moved by {note['max_change_pct']:.1f} %"
                 if note["max_change_pct"] is not None else "was reached at only one step")
        out.append(
            f"the answer has not converged with the mesh: {note['worst_sink']} {moved} "
            f"between the {note['compared_with_mm']} mm and {note['step_mm']} mm meshes — "
            f"pass a smaller zone_resolution_mm (or check_convergence=True).")
    return out


def mesh_report(rail: RailGraph) -> dict | None:
    """The ``mesh`` block every PDN tool returns; ``None`` without a pour."""
    if not rail.has_zone:
        return None
    info = rail.mesh_info
    return {
        "zones_meshed": info.get("meshed", 0),
        "mesh_nodes": info.get("mesh_nodes", 0),
        "layers": info.get("layers", []),
        "step_mm": info.get("step_mm"),
        "refined_from_mm": info.get("refined_from_mm"),
        "still_cut_off": info.get("still_cut_off"),
        "coarsened": info.get("coarsened", False),
        # What was meshed (#238): "filled" copper, the drawn "outline"
        # (an upper bound), or "mixed"; one row per pour-layer.
        "copper_basis": info.get("copper_basis"),
        "zones": info.get("zones", []),
        "islands_dropped": info.get("islands_dropped", 0),
        "islands_unmeshed": info.get("islands_unmeshed", 0),
        "islands_fragmented": info.get("islands_fragmented", 0),
        # How far the answer moved over the last halving of the step (#270).
        "convergence": info.get("convergence") or {
            "checked": False, "step_mm": info.get("step_mm"),
            "reason": info.get("still_cut_off") or "not asked for"},
    }
