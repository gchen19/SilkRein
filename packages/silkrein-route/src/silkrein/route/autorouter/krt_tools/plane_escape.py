#!/usr/bin/env python3
"""Tie fine-pitch pads that a normal stitch via does not fit to their pour.

``stitch_planes.py`` runs this after its own vias. What is left are mostly the edge
pads of QFP and QFN parts whose pour is on another layer: a 0.45 mm via fits
neither the 0.3 mm pad nor the gap beside it. Such a pad is usually shut in by one
signal track under it on another layer, while its own layer is open. So this tool
uses a smaller via (the smallest a board house makes, raised to the board's own
minimums) and tries, in this order:

1. a via inside the pad, at a point along its long side where every other layer is
   clear;
2. a via at the nearest clear spot, with a track to it on the pad's own layer,
   routed by KiCadRoutingTools' ``route_via_to_pad``.

The via lands inside the outline of the net's own pour, which joins it when KiCad
fills the zone. Pours of other nets are not looked at: KiCad cuts their copper back
around the new via. Every via and track is checked with KiCadRoutingTools'
clearance functions at zero tolerance (:data:`PLACE_MARGIN`), and against the board's
edge.

    python plane_escape.py in.kicad_pcb out.kicad_pcb [--plane-via-size 0.3] ...

A pad is stranded when no track or via joins it to the pour's filled copper, as
KiCadRoutingTools works that fill out for the board as it is now (#1056).

Prints one ``ESCAPE_SUMMARY:`` line with the counts as JSON; ``pads_off_pour`` names the
pads that are still off the pour at the end. A board without pours,
or without such pads, comes out unchanged. Needs the KiCadRoutingTools tree named
by ``$KICAD_ROUTING_TOOLS_DIR`` (krt_adapter.py).
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import time
from dataclasses import dataclass, replace

import krt_adapter as krt
from copper_geometry import (
    BoardEdge,
    DisjointSets,
    board_rules,
    edge_clearance,
    in_foreign_shape,
    point_in_polygon,
)

GRID = 0.1                # routing grid and via positions (mm); the engine's own
SEARCH_MIN = 0.5          # look for a via spot from this far from the pad (mm) ...
SEARCH_MAX = 3.5          # ... to this far
MAX_CANDIDATES = 16       # spots to try a track to, nearest first
NEIGHBOR_RADIUS = 3.0     # copper further away than this is not checked (mm)
# KRT's clearance functions forgive 5 % by default (0.01 mm at a 0.2 mm rule). That
# is right for grading a finished board and wrong for placing copper, since KiCad
# forgives nothing: a via 0.1948 mm from a pad passed here and failed in KiCad
# (SR-2313).
PLACE_MARGIN = 0.0
HOLE_TO_HOLE = 0.25       # between two holes, when the board asks for no more (mm)
HOLE_TO_COPPER = 0.25     # KiCad's own, for a board that states none (mm)
MIN_RING = 0.05           # of a via, when the board asks for no more (mm); a board
#                           house's smallest via (0.25 / 0.15) has it

#: What an escape uses of KRT, for a caller that wants to check before it starts.
KRT_NAMES = (
    "parse_kicad_pcb", "Via", "Segment", "check_net_connectivity", "get_zone_model",
    "fab_floor_min",
    "GridRouteConfig", "board_edge_geometry",
    "build_routing_obstacle_map", "route_via_to_pad", "add_tracks_and_vias_to_pcb",
    "check_pad_via_overlap", "check_pad_drill_via_overlap", "check_via_via_overlap",
    "check_via_drill_overlap", "check_via_segment_overlap",
    "check_pad_segment_overlap", "check_segment_overlap", "segments_cross")


def _snap(v: float) -> float:
    return round(v / GRID) * GRID


def _own_copper_layers(pad) -> list[str]:
    """The copper layers a pad names itself (no ``*.Cu``)."""
    return [layer for layer in pad.layers if layer.endswith(".Cu") and "*" not in layer]


def detect_plane_nets(pcb_data) -> dict[str, list]:
    """``{net name: [zone, ...]}`` for every net that owns a copper pour. A teardrop is
    a zone in the file as well, and no pour."""
    out: dict[str, list] = {}
    for z in pcb_data.zones:
        if z.net_name and z.layer.endswith(".Cu") and not getattr(z, "teardrop", False):
            out.setdefault(z.net_name, []).append(z)
    return out


def _pad_outward(pad, fp) -> tuple[tuple[float, float], float]:
    """The direction along the pad's long side that leads away from the part, and
    half the length of that side. The edge pads of a QFP point outward."""
    if pad.size_y >= pad.size_x:
        return (0.0, 1.0 if (pad.global_y - fp.y) >= 0 else -1.0), pad.size_y / 2.0
    return (1.0 if (pad.global_x - fp.x) >= 0 else -1.0, 0.0), pad.size_x / 2.0


@dataclass
class _PourReach:
    """Which pads of one net are off its pour."""
    bare: list          # in a group that touches none of the pour's copper
    off: list           # these, and pads on a piece of the pour that is not the main one
    fill_known: bool    # False: the fill could not be worked out, so its outline counted


def _pour_reach(pcb_data, net, zones) -> _PourReach:
    """The net's pads against its pour: the filled copper is the reference, whatever the
    order or the number of the pads. The main piece is the one with the most pads."""
    segs = [s for s in pcb_data.segments if s.net_id == net.net_id]
    vias = [v for v in pcb_data.vias if v.net_id == net.net_id]
    known = all(krt.get_zone_model(pcb_data, z) is not None for z in zones)

    def look(segs, vias, pads) -> dict:
        return krt.check_net_connectivity(
            net.net_id, segs, vias, pads, zones, return_graph=True,
            pcb_data=pcb_data if known else None)
    whole = look(segs, vias, net.pads)
    if whole["num_components"] <= 1:
        return _PourReach([], [], known)
    graph, joined = whole["graph"], DisjointSets()
    for a, b in graph["edges"]:
        joined.union(a, b)
    pads: dict = {}
    for i, point in graph["pad_index_repr"].items():
        pads.setdefault(joined.find(point), []).append(net.pads[i])

    def on_pour(root) -> bool:
        """Whether the group alone finds copper of the pour."""
        own = look([s for i, s in enumerate(segs) if joined.find(2 * i) == root],
                   [vias[i] for i, point in graph["via_index_repr"].items()
                    if joined.find(point) == root], pads[root])
        return bool(own["graph"]["zone_index_repr"])
    on = [root for root in pads if on_pour(root)]
    main = max(on, key=lambda root: len(pads[root]), default=None)
    bare = {id(p) for root in pads if root not in on for p in pads[root]}
    off = {id(p) for root in pads if root != main for p in pads[root]}
    return _PourReach([p for p in net.pads if id(p) in bare],
                      [p for p in net.pads if id(p) in off], known)


def _wants_via(pad, zones) -> bool:
    """Whether a via can help the pad: it has none of its own, and the pour is on
    another layer."""
    return not (pad.drill and pad.drill > 0) and not (
        {z.layer for z in zones} & set(_own_copper_layers(pad)))


def _pad_reach(pad) -> float:
    """How far the pad's copper can lie from its centre."""
    outline = [math.dist(p, (pad.global_x, pad.global_y))
               for ring in (getattr(pad, "polygons", None) or []) for p in ring]
    return max([math.hypot(pad.size_x, pad.size_y) / 2.0, *outline])


def _via_clean(cand, clearance: float, h2h: float, routing_layers,
               other_pads, all_vias, all_segments) -> bool:
    """Whether the via ``cand`` breaks no clearance; for its hole see :func:`_holes_clean`.

    Copper of other nets counts, copper of all vias (two vias of one net may not
    overlap either), and every drilled hole."""
    vx, vy = cand.x, cand.y
    strict = {"clearance_margin": PLACE_MARGIN}
    for pad in other_pads:
        reach = NEIGHBOR_RADIUS + _pad_reach(pad)
        if abs(pad.global_x - vx) > reach or abs(pad.global_y - vy) > reach:
            continue
        if pad.net_id != cand.net_id and krt.check_pad_via_overlap(
                pad, cand, clearance, routing_layers, **strict)[0]:
            return False
        if pad.drill and pad.drill > 0 and krt.check_pad_drill_via_overlap(
                pad, cand, h2h, **strict)[0]:
            return False
    for v in all_vias:
        if abs(v.x - vx) > NEIGHBOR_RADIUS or abs(v.y - vy) > NEIGHBOR_RADIUS:
            continue
        if (krt.check_via_via_overlap(v, cand, clearance, **strict)[0]
                or krt.check_via_drill_overlap(v, cand, h2h, **strict)[0]):
            return False
    # The box of the WHOLE track is compared: a long one can pass close by with
    # both ends far away.
    return not in_foreign_shape(vx, vy, cand.net_id, all_segments) and not any(
        krt.check_via_segment_overlap(cand, seg, clearance, **strict)[0]
        for seg in all_segments
        if seg.net_id != cand.net_id
        and min(seg.start_x, seg.end_x) - NEIGHBOR_RADIUS <= vx
        <= max(seg.start_x, seg.end_x) + NEIGHBOR_RADIUS
        and min(seg.start_y, seg.end_y) - NEIGHBOR_RADIUS <= vy
        <= max(seg.start_y, seg.end_y) + NEIGHBOR_RADIUS)


def _holes_clean(cand, gap: float, routing_layers, other_pads, all_vias,
                 all_segments) -> bool:
    """Whether ``gap`` is kept between the hole of the via ``cand`` and the copper of
    other nets, and between its copper and their holes. Around a narrow ring that asks
    for more than the copper clearance does."""
    strict = {"clearance_margin": PLACE_MARGIN}
    hole, disk = replace(cand, size=cand.drill), replace(cand, drill=cand.size)
    for pad in other_pads:
        reach = NEIGHBOR_RADIUS + _pad_reach(pad)
        if (pad.net_id == cand.net_id or abs(pad.global_x - cand.x) > reach
                or abs(pad.global_y - cand.y) > reach):
            continue
        if krt.check_pad_via_overlap(pad, hole, gap, routing_layers, **strict)[0] or (
                pad.drill and pad.drill > 0
                and krt.check_pad_drill_via_overlap(pad, disk, gap, **strict)[0]):
            return False
    return not any(
        krt.check_via_drill_overlap(replace(v, drill=v.size), cand, gap, **strict)[0]
        or krt.check_via_drill_overlap(v, disk, gap, **strict)[0]
        for v in all_vias if v.net_id != cand.net_id) and not any(
        krt.check_via_segment_overlap(hole, seg, gap, **strict)[0]
        for seg in all_segments if seg.net_id != cand.net_id)


def _stub_clears_holes(stub, gap: float, other_pads, all_vias) -> bool:
    """Whether the track ``stub`` keeps ``gap`` from the holes of other nets."""
    strict = {"clearance_margin": PLACE_MARGIN}
    if any(krt.check_via_segment_overlap(replace(v, size=v.drill), stub, gap, **strict)[0]
           for v in all_vias if v.net_id != stub.net_id):
        return False
    # KRT measures a drilled pad, slots too, against a round hole: here the track's
    # own width, moved along it.
    dx, dy = stub.end_x - stub.start_x, stub.end_y - stub.start_y
    n = max(1, math.ceil(math.hypot(dx, dy) / (GRID / 2.0)))
    disks = [krt.Via(x=stub.start_x + dx * i / n, y=stub.start_y + dy * i / n,
                     size=stub.width, drill=stub.width, layers=["F.Cu", "B.Cu"],
                     net_id=stub.net_id) for i in range(n + 1)]
    return not any(krt.check_pad_drill_via_overlap(pad, disk, gap, **strict)[0]
                   for pad in other_pads
                   if pad.net_id != stub.net_id and pad.drill and pad.drill > 0
                   for disk in disks)


def _stub_clean(stub, clearance: float, routing_layers,
                other_pads, all_vias, all_segments) -> bool:
    """Whether the track ``stub`` breaks no clearance to copper of other nets."""
    x0 = min(stub.start_x, stub.end_x) - NEIGHBOR_RADIUS
    x1 = max(stub.start_x, stub.end_x) + NEIGHBOR_RADIUS
    y0 = min(stub.start_y, stub.end_y) - NEIGHBOR_RADIUS
    y1 = max(stub.start_y, stub.end_y) + NEIGHBOR_RADIUS
    strict = {"clearance_margin": PLACE_MARGIN}
    for pad in other_pads:
        reach = _pad_reach(pad)
        if (pad.net_id != stub.net_id
                and x0 - reach <= pad.global_x <= x1 + reach
                and y0 - reach <= pad.global_y <= y1 + reach
                and krt.check_pad_segment_overlap(
                    pad, stub, clearance, routing_layers, **strict)[0]):
            return False
    for v in all_vias:
        if (v.net_id != stub.net_id and x0 <= v.x <= x1 and y0 <= v.y <= y1
                and krt.check_via_segment_overlap(v, stub, clearance, **strict)[0]):
            return False
    for seg in all_segments:
        if seg.net_id == stub.net_id or seg.layer != stub.layer:
            continue
        if (max(seg.start_x, seg.end_x) < x0 or min(seg.start_x, seg.end_x) > x1 or
                max(seg.start_y, seg.end_y) < y0 or min(seg.start_y, seg.end_y) > y1):
            continue
        if (krt.check_segment_overlap(seg, stub, clearance, **strict)[0]
                or krt.segments_cross(seg, stub)[0]):
            return False
    return True


def board_via_floor(pcb_path) -> dict[str, float]:
    """The board's OWN minimums for a through via (SR-1913), from the project file
    beside it: ``drill``, ``size`` (at least drill + 2 x ring) and ``ring``. A key is
    absent when the board does not say."""
    rules = board_rules(pcb_path) if pcb_path else {}
    drill = rules.get("min_through_hole_diameter", 0.0)
    size = rules.get("min_via_diameter", 0.0)
    ring = rules.get("min_via_annular_width", 0.0)
    out = {}
    if drill > 0:
        out["drill"] = round(drill, 4)
    if size > 0 or ring > 0:
        out["size"] = round(max(size, drill + 2.0 * ring), 4)
    if ring > 0:
        out["ring"] = round(ring, 4)
    return out


def raise_to_board_floor(size: float, drill: float,
                         floor: dict[str, float]) -> tuple[float, float]:
    """``(size, drill)`` raised to :func:`board_via_floor`'s minimums. The ring
    stays at least as wide as asked for and as the board wants, so a larger drill
    makes a larger via."""
    ring = max(0.0, (size - drill) / 2.0, floor.get("ring", 0.0))
    drill = max(drill, floor.get("drill", 0.0))
    size = max(size, floor.get("size", 0.0), drill + 2.0 * ring)
    return round(size, 4), round(drill, 4)


def via_to_lay(size: float | None, drill: float | None, default: tuple[float, float],
               floor: dict[str, float]) -> tuple[float, float]:
    """``(size, drill)`` of a via the caller named in full, in half or not at all.

    What is named is used as named. The rest comes from ``default``, raised to
    :func:`board_via_floor`'s minimums. A half that is filled in leaves a ring: a wider
    via around a named drill, a smaller drill (down to the board's) in a named via. A
    named via too small even for that is refused."""
    if size is not None and drill is not None:
        return size, drill
    if size is None and drill is None:
        return raise_to_board_floor(*default, floor)
    ring = max(MIN_RING, floor.get("ring", 0.0))
    if size is None:
        size, _ = raise_to_board_floor(default[0], drill, floor)
        return round(max(size, drill + 2.0 * ring), 4), drill
    least = floor.get("drill", default[1])
    drill = round(max(least, min(default[1], size - 2.0 * ring)), 4)
    if size - 2.0 * ring < drill - 1e-6:
        msg = (f"a {size:g} mm via with a {drill:g} mm drill, the smallest for this board, "
               f"has a ring under {ring:g} mm: ask for {drill + 2.0 * ring:g} mm or more, "
               "or name the drill as well")
        raise krt.RefusedError(msg)
    return size, drill


def escape_via(size: float | None, drill: float | None, copper_layer_count: int,
               pcb_path=None) -> tuple[float, float]:
    """``(size, drill)`` of the escape via. By default it is the smallest a board house
    makes for this many layers, raised to the board's own minimums (SR-1913)."""
    fab = krt.fab_floor_min(copper_layer_count)
    return via_to_lay(size, drill, (fab["via_diameter"], fab["via_drill"]),
                      board_via_floor(pcb_path))


def copper_layers(pcb_data) -> list[str]:
    return [layer for layer in pcb_data.board_info.copper_layers if layer.endswith(".Cu")]


def board_edge(pcb_data, pcb_path=None) -> BoardEdge:
    """The board's milled contours with the distance its project asks for."""
    return BoardEdge(*krt.board_edge_geometry(pcb_data.board_info, rect_ring=True),
                     edge_clearance(pcb_path))


@dataclass
class _Escape:
    """One run over a board: the via to use, the rules, and the copper laid so far."""
    pcb: object
    config: object                  # KRT's routing settings
    size: float
    drill: float
    clearance: float
    h2h: float
    layers: list
    pads: list
    edge: BoardEdge
    hole_gap: float = HOLE_TO_COPPER     # between a hole and the copper of other nets

    def __post_init__(self) -> None:
        self.new_vias: list[dict] = []
        self.new_segs: list[dict] = []
        self._maps: dict[tuple[int, str], object] = {}

    def _clear_via(self, x: float, y: float, zones, net_id: int):
        """A via at ``(x, y)`` when that is inside the pour and clear, else None."""
        if not any(point_in_polygon(x, y, z.polygon) for z in zones):
            return None
        via = krt.Via(x=x, y=y, size=self.size, drill=self.drill,
                      layers=["F.Cu", "B.Cu"], net_id=net_id)
        ok = _via_clean(via, self.clearance, self.h2h, self.layers, self.pads,
                        self.pcb.vias, self.pcb.segments) and _holes_clean(
            via, self.hole_gap, self.layers, self.pads, self.pcb.vias, self.pcb.segments
        ) and self.edge.clears(x, y, x, y, self.size / 2.0)
        return via if ok else None

    def via_in_pad(self, pad, fp, zones, net_id: int):
        """A clear via inside the pad, looked for from its outer end inward."""
        (ox, oy), half = _pad_outward(pad, fp)
        reach = max(0.0, half - self.size / 2.0)
        n = max(1, int(2 * reach / GRID))
        for i in range(n + 1):
            t = reach - i * (2 * reach / n)
            via = self._clear_via(_snap(pad.global_x + ox * t),
                                  _snap(pad.global_y + oy * t), zones, net_id)
            if via is not None:
                return via
        return None

    def spots(self, pad, zones, net_id: int) -> list:
        """Clear vias around the pad, nearest first, in every direction: under an
        LQFP the open space is often on the inside."""
        px, py = pad.global_x, pad.global_y
        found, seen = [], set()
        r = SEARCH_MIN
        while r <= SEARCH_MAX:
            steps = max(8, int(2 * math.pi * r / GRID))
            for k in range(steps):
                a = 2 * math.pi * k / steps
                at = (_snap(px + r * math.cos(a)), _snap(py + r * math.sin(a)))
                if at in seen:
                    continue
                seen.add(at)
                via = self._clear_via(*at, zones, net_id)
                if via is not None:
                    found.append(((at[0] - px) ** 2 + (at[1] - py) ** 2, *at, via))
            r += GRID
        found.sort(key=lambda s: s[0])
        return [s[-1] for s in found[:MAX_CANDIDATES * 4]]

    def track_to(self, via, pad, layer: str) -> list[dict] | None:
        """A clear track on ``layer`` from the pad to the via, or None."""
        key = (via.net_id, layer)
        if key not in self._maps:
            self._maps[key] = krt.build_routing_obstacle_map(
                self.pcb, self.config, via.net_id, layer)
        track = krt.route_via_to_pad((via.x, via.y), pad, layer, via.net_id,
                                     self._maps[key], self.config)
        if track is None:
            return None
        segs = _segments(track)
        if not all(_stub_clean(s, self.clearance, self.layers, self.pads,
                               self.pcb.vias, self.pcb.segments)
                   and _stub_clears_holes(s, self.hole_gap, self.pads, self.pcb.vias)
                   and self.edge.clears(s.start_x, s.start_y, s.end_x, s.end_y,
                                        s.width / 2.0)
                   for s in segs):
            return None
        return track

    def lay(self, via, track: list[dict] | None = None) -> None:
        """Put the copper on the board, so that the next pad keeps clear of it."""
        self.pcb.vias.append(via)
        self.new_vias.append({"x": via.x, "y": via.y, "size": self.size,
                              "drill": self.drill, "layers": ["F.Cu", "B.Cu"],
                              "net_id": via.net_id})
        if track is not None:
            self.pcb.segments.extend(_segments(track))
            self.new_segs.extend(track)

    def forget_map(self, net_id: int, layer: str) -> None:
        self._maps.pop((net_id, layer), None)

    def escape(self, pad, fp, zones, net_id: int) -> tuple[bool, str]:
        """Tie one pad to its pour. ``(done, what happened)``."""
        via = self.via_in_pad(pad, fp, zones, net_id)
        if via is not None:
            self.lay(via)
            return True, f"-> via-in-pad ({via.x:.2f},{via.y:.2f})"
        layer = next(iter(_own_copper_layers(pad)), "F.Cu")
        spots = self.spots(pad, zones, net_id)
        for via in spots[:MAX_CANDIDATES]:
            track = self.track_to(via, pad, layer)
            if track is not None:
                self.lay(via, track)
                self.forget_map(net_id, layer)      # it does not know the new track
                return True, f"-> via ({via.x:.2f},{via.y:.2f}), {len(track)} seg(s)"
        return False, f"({len(spots)} clean spot(s), none routable)"


def _segments(track: list[dict]) -> list:
    """KRT's track dicts as the track objects of a parsed board."""
    return [krt.Segment(start_x=s["start"][0], start_y=s["start"][1],
                        end_x=s["end"][0], end_y=s["end"][1],
                        width=s["width"], layer=s["layer"], net_id=s["net_id"])
            for s in track]


def escape_planes_inplace(pcb_data, *, track_width: float, clearance: float,
                          hole_to_hole_clearance: float = 0.25,
                          plane_via_size: float | None = None,
                          plane_via_drill: float | None = None,
                          board_path: str | None = None,
                          grid_step: float = GRID, verbose: bool = False
                          ) -> tuple[list[dict], list[dict], dict]:
    """Tie the stranded fine-pitch pads of a parsed board to their pours.

    Adds the new copper to ``pcb_data`` and returns it as well, as dicts for the
    writer: ``(vias, tracks, counts)``."""
    plane_nets = detect_plane_nets(pcb_data)
    if not plane_nets:
        return [], [], {"escaped_pads": 0, "attempted_pads": 0, "vias": 0,
                        "plane_nets": [], "pads_off_pour": {},
                        "fill_not_known": []}

    layers = copper_layers(pcb_data)
    board_path = board_path or getattr(pcb_data, "source_path", None) or None
    plane_via_size, plane_via_drill = escape_via(plane_via_size, plane_via_drill,
                                                 len(layers), board_path)
    edge = board_edge(pcb_data, board_path)
    run = _Escape(
        pcb=pcb_data, size=plane_via_size, drill=plane_via_drill, clearance=clearance,
        h2h=hole_to_hole_clearance, layers=layers,
        pads=[p for fp in pcb_data.footprints.values() for p in fp.pads], edge=edge,
        hole_gap=(board_rules(board_path) if board_path else {}).get(
            "min_hole_clearance", HOLE_TO_COPPER),
        config=krt.GridRouteConfig(
            track_width=track_width, clearance=clearance, via_size=plane_via_size,
            via_drill=plane_via_drill, grid_step=grid_step,
            hole_to_hole_clearance=hole_to_hole_clearance,
            board_edge_clearance=edge.clearance, layers=layers))

    attempted = escaped = 0
    touched = set()
    off_pour: dict[str, list[str]] = {}
    fill_not_known = []
    for net_name, zones in plane_nets.items():
        net = next((n for n in pcb_data.nets.values() if n.name == net_name), None)
        if net is None:
            continue
        reach = _pour_reach(pcb_data, net, zones)
        for pad in reach.bare:
            fp = pcb_data.footprints.get(pad.component_ref)
            if fp is None or not _wants_via(pad, zones):
                continue
            attempted += 1
            done, what = run.escape(pad, fp, zones, net.net_id)
            if done:
                escaped += 1
                touched.add(net_name)
            if verbose:
                print(f"  {'escaped' if done else 'FAILED'} "
                      f"{pad.component_ref}.{pad.pad_number} {net_name} {what}")
        if net_name in touched:                     # against the fill with the new vias
            reach = _pour_reach(pcb_data, net, zones)
        if reach.off:
            off_pour[net_name] = sorted({f"{p.component_ref}.{p.pad_number}"
                                         for p in reach.off})
        if not reach.fill_known:
            fill_not_known.append(net_name)

    return run.new_vias, run.new_segs, {
        "escaped_pads": escaped, "attempted_pads": attempted,
        "vias": len(run.new_vias), "plane_nets": sorted(touched),
        "pads_off_pour": off_pour, "fill_not_known": fill_not_known,
        "plane_via_size": plane_via_size, "plane_via_drill": plane_via_drill}


def escape_planes_to_file(in_path: str, out_path: str, *, track_width: float,
                          clearance: float, hole_to_hole_clearance: float = 0.25,
                          plane_via_size: float | None = None,
                          plane_via_drill: float | None = None,
                          board_path: str | None = None,
                          verbose: bool = False) -> dict:
    """:func:`escape_planes_inplace` from file to file. ``board_path`` is the board
    whose project states the via minimums, ``in_path`` by default."""
    pcb = krt.parse_kicad_pcb(in_path)
    new_vias, new_segs, summary = escape_planes_inplace(
        pcb, track_width=track_width, clearance=clearance,
        hole_to_hole_clearance=hole_to_hole_clearance,
        plane_via_size=plane_via_size, plane_via_drill=plane_via_drill,
        board_path=board_path or in_path, verbose=verbose)
    if new_vias or new_segs:
        krt.add_tracks_and_vias_to_pcb(in_path, out_path, new_segs, new_vias)
    elif in_path != out_path:
        shutil.copyfile(in_path, out_path)
    return summary


def hole_spacing(args) -> float:
    """The hole-to-hole distance to keep: the caller's, or the usual 0.25 mm raised
    to the board's own minimum."""
    if args.hole_to_hole_clearance is not None:
        return args.hole_to_hole_clearance
    return max(HOLE_TO_HOLE, board_rules(args.input).get("min_hole_to_hole", 0.0))


def add_plane_via_args(ap) -> None:
    """The fine-pitch escape via (``--plane-via-size`` / ``--plane-via-drill``) and
    ``--hole-to-hole-clearance``."""
    ap.add_argument("--hole-to-hole-clearance", type=float, default=None,
                    help="Least distance between two holes (mm). Default 0.25, "
                         "raised to the board's own minimum")
    ap.add_argument("--plane-via-size", type=float, default=None,
                    help="Fine-pitch escape via diameter (mm). Default: the fab "
                         "fine-via floor raised to the board's min via diameter "
                         "and min drill + 2 x min annular ring")
    ap.add_argument("--plane-via-drill", type=float, default=None,
                    help="Fine-pitch escape via drill (mm). Default: the fab "
                         "fine-via drill raised to the board's min through-hole")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Escape stranded fine-pitch plane pads to their pour with "
                    "staggered outward vias (run after stitch_planes). No-op if "
                    "the board has no pours or nothing is stranded.")
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--track-width", type=float, default=0.15)
    ap.add_argument("--clearance", type=float, default=0.15)
    ap.add_argument("--via-size", type=float, default=0.45,
                    help="Accepted and not used: this is the stitch via")
    ap.add_argument("--via-drill", type=float, default=0.25,
                    help="Accepted and not used: this is the stitch via")
    add_plane_via_args(ap)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    krt.need(*KRT_NAMES)

    t0 = time.time()
    summary = escape_planes_to_file(
        args.input, args.output, track_width=args.track_width,
        clearance=args.clearance,
        hole_to_hole_clearance=hole_spacing(args),
        plane_via_size=args.plane_via_size, plane_via_drill=args.plane_via_drill,
        verbose=args.verbose)
    summary["total_time"] = round(time.time() - t0, 1)
    if summary["attempted_pads"] == 0:
        print("plane_escape: no stranded fine-pitch plane pads -> no-op")
    else:
        print(f"plane_escape: escaped {summary['escaped_pads']}/{summary['attempted_pads']} "
              f"stranded pad(s) over {summary['plane_nets']} -> {summary['vias']} via(s)")
    for net_name, pads in summary["pads_off_pour"].items():
        print(f"  still off the pour of {net_name}: {', '.join(pads)}")
    print("ESCAPE_SUMMARY: " + json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(krt.run(main))
