"""The placed board as every information set of a router brief reads it (#1054).

One read of the file, with the traps of the other readers closed: a net's class comes from
:func:`silkrein.route.explain_errors.classes_of`, which knows explicit assignments and
patterns, and a repeated reference keeps all its footprints.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import cached_property
from itertools import pairwise
from pathlib import Path
from statistics import median

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_graphics import joined_ring, outline_points
from silkrein.core.analysis.pdn_parse import _net_tables, _parse_zones, copper_layers_on
from silkrein.core.diff_pair_names import find_diff_pairs
from silkrein.core.kicad_files import read_project
from silkrein.core.pad_rect import pad_rect_delta, trapezoid_bound
from silkrein.route.autorouter.plane_layers import (
    MIN_PLANE_COVERAGE,
    _edge_cuts_bbox,
    detect_plane_layers,
)
from silkrein.route.explain_errors import board_rules, class_values, classes_of
from silkrein.route.rule_view import rules_view

from ..footprint_geom import _rotate2
from ..placement_board import (
    _KEEPOUT_ARC_ERR_MM,
    BoardPad,
    BoardPart,
    PlacedBoard,
    _layer_names,
    _outline_pts,
    _rotated_size,
)
from ..quench_board import read_repair_board
from .copper import Copper, copper_gap, drawings, pad_copper, touching
from .outline import complete_outline, drawn_lines

#: An outer layer whose pours outline at least this share of the board is a flood.
FLOOD_COVERAGE = 0.5
Pt = tuple[float, float]


def area(points: list[Pt]) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1]
                   for a, b in zip(points, points[1:] + points[:1], strict=True))) / 2


def mst(points: list[Pt]) -> list[tuple[int, int, float]]:
    """The minimum spanning tree of ``points`` as ``(i, j, length)``."""
    if len(points) < 2:
        return []
    near = {i: (math.dist(points[0], points[i]), 0) for i in range(1, len(points))}
    out = []
    while near:
        i = min(near, key=lambda k: (near[k][0], k))
        d, j = near.pop(i)
        out.append((j, i, d))
        for k, (best, _) in near.items():
            if (dk := math.dist(points[i], points[k])) < best:
                near[k] = (dk, i)
    return out


@dataclass
class View:
    """What the sets share. ``flood`` is ``{outer layer: nets poured over most of it}``."""

    pcb: Path
    placed: PlacedBoard
    doc: list
    rules: dict
    project: dict
    floors: dict
    mask_margin_mm: float
    planes: dict[str, list[str]]
    plane_reason: dict[str, str]
    flood: dict[str, list[str]]
    zones: list
    #: whose rules these are: :func:`_rules_from`
    rules_from: str
    names: dict[int, str]
    #: the outline is one closed shape; else ``box`` is all that is known of it
    closed: bool
    more: dict[tuple, dict]
    #: lines that copper keeps the edge clearance from besides the outline, as pairs of points
    edge_lines: list[list[Pt]]
    #: ``{id(pad): zone_connect}`` where the pad or its footprint sets one; 0 joins no pour
    connect: dict[int, int]
    _values: dict[str, dict] = field(default_factory=dict)
    _shapes: dict[int, Copper] = field(default_factory=dict)

    def class_name(self, net: str) -> str:
        return classes_of(net, self.rules)[0]

    def of(self, net: str) -> dict:
        """``{track_width, clearance, via_diameter, via_drill}`` of ``net``: its class, and
        the board's minimum where that is larger."""
        if net not in self._values:
            c = class_values(classes_of(net, self.rules), self.rules)
            m = self.project["rules"]
            drill = max(c["via_drill"], m["min_through_hole_diameter"])
            self._values[net] = {
                **c, "track_width": max(c["track_width"], m["min_track_width"]),
                "clearance": max(c["clearance"], m["min_clearance"]), "via_drill": drill,
                "via_diameter": max(c["via_diameter"], m["min_via_diameter"],
                                    drill + 2 * m["min_via_annular_width"])}
        return self._values[net]

    @cached_property
    def parts(self) -> list[BoardPart]:
        return sorted(self.placed.parts.values(), key=lambda p: p.ref)

    @cached_property
    def pads(self) -> list[BoardPad]:
        """Every copper pad, one that is written twice only once."""
        seen, out = set(), []
        for pad in self.placed.pads:
            key = (pad.ref, pad.num, pad.net, pad.at, pad.layers, pad.rect, pad.core,
                   pad.local_size, pad.drill_mm, pad.kind)
            if pad.layers and key not in seen:
                seen.add(key)
                out.append(pad)
        return out

    @cached_property
    def minima(self) -> dict[str, float]:
        """The board's minima. A least width, via or hole of 0 is no figure to draw one at (three
        routers of the pilot did, and KiCad has no track of width 0): the smallest class then."""
        out = {k: x for k, x in self.project["rules"].items() if k.startswith("min_")}
        for name, size in (("min_track_width", "track_width"), ("min_via_diameter", "via_diameter"),
                           ("min_through_hole_diameter", "via_drill")):
            if out[name] <= 0 and self.nets:
                out[name] = min(self.of(n)[size] for n in self.nets)
        return out

    @cached_property
    def doubtful(self) -> list[str]:
        """Classes whose sizes the board cannot have been drawn with: a track twice as wide as
        most of the class's pads are long, or a via ten times its hole."""
        ends: dict[str, list[float]] = {}
        for p in self.pads:
            if p.net in self.nets:
                ends.setdefault(self.class_name(p.net), []).append(max(p.local_size))
        size = {self.class_name(n): self.of(n) for n in self.nets}
        return sorted(c for c, long in ends.items()
                      if size[c]["track_width"] > 2 * median(long)
                      or size[c]["via_diameter"] > 10 * size[c]["via_drill"])

    def mask_margin(self, pad: BoardPad) -> float:
        """How far foreign copper has to stay from ``pad`` for its mask opening; nearer is
        KiCad's ``solder_mask_bridge``, whatever the clearance."""
        return self._opening(pad.mask_margin_mm) if pad.mask_sides else 0.0

    def _opening(self, own: float | None) -> float:
        """The margin of an opening, and the board's least distance from it to other copper.
        KiCad 10.0.9 asks for the sum. It overlooks some of it where the distance is larger than
        the margin, so there the sum is more than its DRC would report."""
        return max(0.0, self.mask_margin_mm if own is None else own) + (
            self.project["rules"].get("solder_mask_to_copper_clearance") or 0.0)

    @cached_property
    def via_mask(self) -> float:
        """The same for a new via: 0 where the board covers its vias with mask (KiCad's default)."""
        root = self.doc[0] if isinstance(self.doc[0], list) else self.doc
        said = sexpr.first(sexpr.first(root, "setup") or [], "tenting")
        if said is None:
            return 0.0
        # (tenting front back), or since KiCad 10 (tenting (front yes) (back no))
        on = {str(x) for x in said[1:] if not isinstance(x, list)}
        on |= {sexpr.tag_of(x) for x in said[1:] if isinstance(x, list) and str(x[1]) == "yes"}
        return 0.0 if {"front", "back"} <= on else self._opening(None)

    @property
    def outline_note(self) -> dict:
        """What a figure of the whole board has to say when its outline is not known."""
        return {} if self.closed else {
            "outline": "not one closed shape: its box is measured, and cutouts are not known"}

    @cached_property
    def pieces(self) -> dict[str, list[list[BoardPad]]]:
        """The pads of each net, those whose copper touches together: the land under a chip
        and the vias in it are one piece, and nobody has to join them."""
        held: dict[str, list[BoardPad]] = {}
        for pad in self.pads:
            if pad.net:
                held.setdefault(pad.net, []).append(pad)
        return {n: touching(held[n], self.copper) for n in sorted(held)}

    @cached_property
    def piece_of(self) -> dict[int, tuple[str, int]]:
        """``{id(pad): (net, number of its piece)}``."""
        return {id(p): (n, k) for n, groups in self.pieces.items()
                for k, g in enumerate(groups) for p in g}

    @cached_property
    def part_of(self) -> dict[int, BoardPart]:
        """``{id(pad): its part}``."""
        return {id(p): q for q in self.placed.parts.values() for p in q.pads}

    def copper(self, pad: BoardPad) -> Copper:
        """The true shape of ``pad`` on the board."""
        if id(pad) not in self._shapes:
            self._shapes[id(pad)] = pad_copper(pad, self.part_of.get(id(pad)))
        return self._shapes[id(pad)]

    def hole(self, pad: BoardPad) -> Copper:
        """The hole of ``pad`` on the board: a point or a line, grown by its radius."""
        dx, dy = _rotate2(*pad.slot_local, self.angle.get(id(pad), 0.0))
        x, y = pad.at
        return [[(x - dx, y - dy), (x + dx, y + dy)]], pad.hole_radius

    def is_bare_hole(self, pad: BoardPad) -> bool:
        """A hole with no copper round it: one that is not plated and has no larger land."""
        if pad.kind != "np_thru_hole" or not pad.drill_mm:
            return False
        r = pad.hole_radius
        return all(size <= 2 * (abs(s) + r) + 1e-3 for size, s in
                   zip(pad.local_size, pad.slot_local, strict=True))

    def is_open_slot(self, pad: BoardPad) -> bool:
        """A hole that is neither plated nor round: KiCad holds copper to the board's edge
        clearance there."""
        return pad.kind == "np_thru_hole" and any(abs(s) > 1e-6 for s in pad.slot_local)

    @cached_property
    def bare_holes(self) -> list[BoardPad]:
        return [p for p in self.placed.pads if p.drill_mm and (not p.layers
                                                               or self.is_bare_hole(p))]

    @cached_property
    def widest_clearance(self) -> float:
        """The largest clearance any pad here asks for."""
        return max((max(p.own_clearance_mm or 0.0, self.of(p.net)["clearance"])
                    for p in (*self.pads, *self.bare_holes)), default=0.0)

    @cached_property
    def drawn(self) -> list[tuple[str, tuple[str, ...], Copper]]:
        """Copper graphics and texts as ``(net, layers, shape)``. One without a net that
        touches the pads of one net only is taken for a piece of it."""
        out = []
        for g in drawings(self.doc, *_net_tables(self.doc)):
            line = g["outline"]
            shape = ([line] if g["solid"] or len(line) < 2 else
                     [list(s) for s in pairwise(line)]), g["width"] / 2
            net = g["net"]
            if not net:
                x0, y0, x1, y1 = (f(p[k] for p in line) + s * shape[1] for f, k, s in
                                  ((min, 0, -1), (min, 1, -1), (max, 0, 1), (max, 1, 1)))
                met = {p.net for p in self.pads if p.net and p.rect[0] <= x1 and p.rect[2] >= x0
                       and p.rect[1] <= y1 and p.rect[3] >= y0
                       and (p.through or set(p.layers) & set(g["layers"]))
                       and copper_gap(self.copper(p), shape) <= 1e-6}
                net = met.pop() if len(met) == 1 else ""
            out.append((net, tuple(g["layers"]), shape))
        return out

    @cached_property
    def angle(self) -> dict[int, float]:
        """``{id(pad): the angle of its part}``."""
        return {id(p): q.rot for q in self.placed.parts.values() for p in q.pads}

    @cached_property
    def nets(self) -> dict[str, list[BoardPad]]:
        """The pads of each net that has two or more pieces to join."""
        return {n: [p for g in groups for p in g] for n, groups in self.pieces.items()
                if len(groups) > 1}

    def ends(self, net: str) -> list[BoardPad]:
        """One pad for each piece of ``net``, the largest."""
        return [max(g, key=lambda p: p.local_size[0] * p.local_size[1])
                for g in self.pieces[net]]

    def corners(self, pad: BoardPad) -> list[Pt]:
        """The rectangle of ``pad``'s copper as it lies on the board."""
        x, y = (pad.rect[0] + pad.rect[2]) / 2, (pad.rect[1] + pad.rect[3]) / 2
        w, h = pad.local_size[0] / 2, pad.local_size[1] / 2
        deg = self.angle.get(id(pad), 0.0)
        out = [_rotate2(a, b, deg) for a, b in ((-w, -h), (w, -h), (w, h), (-w, h))]
        return [(x + a, y + b) for a, b in out]

    @cached_property
    def poured(self) -> set[str]:
        """Nets a plane or a flood carries."""
        return {n for nets in (*self.planes.values(), *self.flood.values()) for n in nets}

    @cached_property
    def local_pours(self) -> set[str]:
        """Signal nets with a pour of their own, which may join some of their pads."""
        return {self.names.get(z.net_id, "") for z in self.zones} - self.poured - {""}

    @cached_property
    def signals(self) -> dict[str, list[BoardPad]]:
        """The nets that tracks have to join."""
        return {n: p for n, p in self.nets.items() if n not in self.poured}

    @cached_property
    def trees(self) -> dict[str, list[tuple[Pt, Pt, float]]]:
        """The spanning tree of each signal net, as board points."""
        out = {}
        for net in self.signals:
            at = [p.at for p in self.ends(net)]
            out[net] = [(at[i], at[j], d) for i, j, d in mst(at)]
        return out

    @cached_property
    def signal_layers(self) -> list[str]:
        return [ly for ly in self.placed.copper_layers if ly not in self.planes]

    @cached_property
    def pairs(self) -> list[tuple[str, str]]:
        return find_diff_pairs(self.nets)

    @cached_property
    def box(self) -> tuple[float, float, float, float]:
        if self.placed.outline:
            return self.placed.outline
        rects = [p.rect for p in self.pads]
        return (min(r[0] for r in rects), min(r[1] for r in rects),
                max(r[2] for r in rects), max(r[3] for r in rects))

    def shape(self, area) -> list[list[Pt]]:
        """The outline of a pour or rule area, and the holes in it."""
        return self.zone_more(area).get("rings") or [area.outline]

    def zone_more(self, area) -> dict:
        """What the shared readers do not say of a pour or rule area: :func:`_zone_more`."""
        key = _zone_key(hasattr(area, "bars"), area.layers, self.placed.copper_layers, area.outline)
        return self.more.get(key, {})

    @cached_property
    def board_area(self) -> float:
        if self.placed.outline_polygon:
            return area(self.placed.outline_polygon) - sum(map(area, self.placed.cutouts))
        return (self.box[2] - self.box[0]) * (self.box[3] - self.box[1])


def _zone_key(bars: bool, layers, copper: list[str], outline: list[Pt]) -> tuple:
    return bars, tuple(copper_layers_on(layers, copper)), tuple(outline)


def _zone_more(doc: list, copper: list[str]) -> dict[tuple, dict]:
    """``{which zone: {rings, min_thickness}}``. ``rings``: the outline as drawn, then its
    holes. The shared readers join them into one ring; a router is told each by itself."""
    out = {}
    for zone in sexpr.find_all(doc, "zone"):
        polys = [n for n in zone if isinstance(n, list) and sexpr.tag_of(n) == "polygon"]
        if polys:
            bars = sexpr.first(zone, "keepout") is not None
            points = [_outline_pts(p, _KEEPOUT_ARC_ERR_MM) if bars
                      else outline_points(sexpr.first(p, "pts")) for p in polys]
            out[_zone_key(bars, _layer_names(zone), copper, joined_ring(points))] = {
                "rings": points,
                "min_thickness": float(sexpr.value_of(zone, "min_thickness", 0.25) or 0.0)}
    return out


def _as_drawn(placed: PlacedBoard) -> None:
    """Name each pad's copper layers, and give a trapezoid the box that holds it (the shared
    reader leaves its longer side out)."""
    for part in placed.parts.values():
        for pad in part.pads:
            if (pad.own_clearance_mm or 0.0) <= 0:      # 0: it asks for nothing
                pad.own_clearance_mm = None
            if set(pad.layers) & {"F&B.Cu", "*.Cu"}:
                pad.layers = copper_layers_on(pad.layers, placed.copper_layers)
            delta = pad_rect_delta(pad.node) if pad.node else (0.0, 0.0)
            if any(delta):
                more = trapezoid_bound((0.0, 0.0), delta)
                deg = float((sexpr.first(pad.node, "at") + [0.0] * 3)[3])
                w, h = _rotated_size(*more, deg - part.rot)
                pad.local_size = pad.local_size[0] + w, pad.local_size[1] + h
                w, h = (x / 2 for x in _rotated_size(*more, deg))
                for name in ("rect", "core"):
                    q = getattr(pad, name)
                    setattr(pad, name, (q[0] - w, q[1] - h, q[2] + w, q[3] + h))


def _rules_from(project: dict | None) -> str:
    if project is None:
        return "KiCad defaults: the board has no project"
    rules = ((project.get("board") or {}).get("design_settings") or {}).get("rules")
    if not rules and not (project.get("net_settings") or {}).get("classes"):
        return "KiCad defaults: the project sets no net class and no minimum"
    return "project"


def _unseen_planes(view: View, text: str) -> None:
    """:func:`detect_plane_layers` measures against the lines of the board on Edge.Cuts. For an
    outline that a footprint draws it has none, and finds no plane by its pours."""
    if _edge_cuts_bbox(text) is not None or not view.closed:
        return
    for layer in view.placed.copper_layers[1:-1]:
        on = [z for z in view.zones if layer in z.layers and view.names.get(z.net_id)]
        if layer not in view.planes and sum(area(z.outline) for z in on) >= \
                MIN_PLANE_COVERAGE * view.board_area:
            view.planes[layer] = sorted({view.names[z.net_id] for z in on})
            view.plane_reason[layer] = "zone_coverage"


def _no_less_than_the_board(view: View) -> None:
    """KiCad holds the board's minimum also at a pad that asks for less. A bare hole has the hole
    clearance for its minimum."""
    for pad in view.placed.pads:
        if pad.own_clearance_mm and pad.layers and not view.is_bare_hole(pad):
            pad.own_clearance_mm = max(pad.own_clearance_mm, view.project["rules"]["min_clearance"])


def at_least(v: float, digits: int = 4) -> float:
    """``v`` rounded up: a width of 0.1981 breaks a rule of 0.19812."""
    whole = 10 ** digits
    return math.ceil(float(v) * whole - 1e-6) / whole


def _connects(placed: PlacedBoard, doc: list) -> dict[int, int]:
    of_part = {}
    for fp in sexpr.find_all(doc, "footprint"):
        if (own := sexpr.value_of(fp, "zone_connect")) is not None:
            of_part[tuple(round(float(x), 4) for x in sexpr.first(fp, "at")[1:3])] = int(own)
    out = {}
    for part in placed.parts.values():
        usual = of_part.get(tuple(round(x, 4) for x in part.at))
        for pad in part.pads:
            own = sexpr.value_of(pad.node, "zone_connect") if pad.node else None
            if (own := usual if own is None else int(own)) is not None:
                out[id(pad)] = own
    return out


def _floods(zones: list, names: dict, layers: list[str], board_area: float) -> dict:
    out: dict[str, list[str]] = {}
    for layer in {"F.Cu", "B.Cu"} & set(layers):
        nets: dict[str, float] = {}
        for z in zones:
            if layer in z.layers and names.get(z.net_id):
                nets[names[z.net_id]] = nets.get(names[z.net_id], 0.0) + area(z.outline)
        found = sorted(n for n, a in nets.items() if a >= FLOOD_COVERAGE * board_area)
        if found:
            out[layer] = found
    return out


def read_view(pcb: Path | str) -> View:
    """Raises :class:`silkrein.core.escape_plan.BoardUnreadable` as the readers do."""
    pcb = Path(pcb)
    repair = read_repair_board(pcb)
    placed, doc = repair.placed, sexpr.load(pcb)
    closed = complete_outline(placed, doc)
    _as_drawn(placed)
    names, ids = _net_tables(doc)
    zones = [z for z in _parse_zones(doc, ids, placed.copper_layers) if not z.teardrop]
    pro = pcb.with_suffix(".kicad_pro")
    project = read_project(pro) if pro.is_file() else None
    found = detect_plane_layers(pcb)
    lines = drawn_lines(doc, "Margin") + ([] if closed else drawn_lines(doc, "Edge.Cuts"))
    view = View(pcb=pcb, placed=placed, doc=doc,
                rules=board_rules(pcb), project=rules_view(project or {}), floors=repair.floors,
                mask_margin_mm=repair.mask_margin_mm,
                planes={ly: found["detail"][ly]["nets"] for ly in found["layers"]},
                plane_reason={ly: found["detail"][ly]["reason"] for ly in found["layers"]},
                flood={}, zones=zones, rules_from=_rules_from(project), names=names, closed=closed,
                more=_zone_more(doc, placed.copper_layers), edge_lines=lines,
                connect=_connects(placed, doc))
    _no_less_than_the_board(view)
    _unseen_planes(view, pcb.read_text(errors="replace"))
    view.flood = _floods(zones, names, placed.copper_layers, view.board_area)
    # The channel and escape reports look classes up by pattern only: give them each net's own.
    placed.patterns = [(n, view.class_name(n)) for n in {p.net for p in placed.pads if p.net}]
    return view
