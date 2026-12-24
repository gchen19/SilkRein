"""Plated through-hole pads in the openEMS export (#659).

The export drew SMD pads and vias and no through-hole pad, so an antenna grounded
through one (KiCad's ``Texas_SWRA117D_2.4GHz_Left``: pad 2, a 0.3 mm plated hole) was
solved without its short, and every connector pin and shield tab was missing. A
through-hole pad is drawn as the two things it is:

* **its land** on each copper layer it has, in the outline it has there: a pour's fill
  follows that outline, so the box of an oval pin reached into ``solar_charger``'s ground
  plane;
* **its barrel**: drill plus plating, over the layers the pad joins; a slot for an oval
  drill. Only a ``thru_hole`` pad has one. A non-plated hole with a land gets the land.

Both follow the via's policy: 3-D PEC on the net's via metal and no solder-mask coat (the
mask is open over such a pad).

Two steps, because the other stages meet these pads. :func:`plan_tht_pads` comes before
the first track:

* **Clearances.** A pour drawn from its outline has no gap round a foreign pad. What is
  taken out is the part of that outline within the clearance, and nothing else: a ring cut
  all the way round also cut the pad from its own pour or track beside the foreign one.
  Copper that is not a pour and meets such a cut is drawn above it (:meth:`ThtPlan.lifts`).
  A pour drawn from its saved fill has its gaps, and its thermal spokes, already.
* **Lands KiCad removes.** With ``remove_unused_layers`` a pad has no land on a layer where
  nothing of its net meets it, and a plane fills up to the hole there.
* **What these pads hide.** Lands and barrels are drawn over every clearance and under
  tracks, SMD pads and vias. A cut, a fill island or a low track wholly under them is left
  out by its own stage (:meth:`ThtPlan.hides`).

:func:`draw_tht_pads` comes last, when everything that could hide a land, a barrel or a cut
has been drawn, and leaves out what would own no cell (:mod:`.primitive_cover`).

Every aperture is drawn, also where a part uses a pad number again: a connector's four
shield tabs are one number. What stays out, and is named by :mod:`.omitted_copper`: a pad
with no net, and one off the quarter turns unless its land is a disc or its own polygons
and its hole is round.
"""
from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import Any

from silkrein.core.analysis.pdn_parse import copper_layers_on, pad_rect_of, zone_copper_polygons
from silkrein.core.copper_geometry import trapezoid_corners
from silkrein.core.pad_outline import copper_polygons

from .export_geometry import (
    _VIA_PLATING_MM,
    PRIO_THT_BARREL,
    PRIO_THT_CARVE,
    PRIO_THT_LAND,
    _dist_point_seg,
    _point_in_polygon,
    _trace_corners,
    is_multilayer_pad,
    multilayer_pad_is_turned,
    pad_on_layer,
    slot_drill,
)
from .primitive_cover import Pile, Prim, area, disc, drawn, inside, needed

_XY = tuple[float, float]
#: Segments of a quarter circle in an outline: 0.005 mm off a 1 mm radius.
_QUARTER = 8
#: Two outlines this close are the same (mm).
_EPS = 1e-6
#: Chord error of a custom pad's curves, as the SMD stage draws them.
_CUSTOM_ERR_MM = 0.005


# --- outlines --------------------------------------------------------------------


@dataclass(frozen=True)
class Shape:
    """A rectangle about ``(cx, cy)`` with corners of radius ``r``; a disc when
    ``r == hw == hh``. ``polys`` instead for any other outline: their union."""

    cx: float
    cy: float
    hw: float
    hh: float
    r: float = 0.0
    polys: tuple = ()

    @property
    def disc(self) -> bool:
        return not self.polys and self.r > 0 and max(self.hw, self.hh) - self.r < _EPS

    def box(self) -> tuple[float, float, float, float]:
        if self.polys:
            xs, ys = zip(*(p for poly in self.polys for p in poly), strict=True)
            return min(xs), min(ys), max(xs), max(ys)
        return self.cx - self.hw, self.cy - self.hh, self.cx + self.hw, self.cy + self.hh

    def outlines(self) -> list[list[_XY]]:
        if self.polys:
            return [list(p) for p in self.polys]
        if self.disc:
            return [disc((self.cx, self.cy), self.r)]
        return [_ring(self.cx, self.cy, self.hw, self.hh, [min(self.r, self.hw, self.hh)] * 4)]

    def grown(self, by: float) -> list[Shape]:
        """Convex pieces whose union is the outline grown by ``by``; of a hollow polygon only
        the band round its edges, which is all a clearance needs."""
        if not self.polys:
            return [replace(self, hw=self.hw + by, hh=self.hh + by,
                            r=self.r + by if self.r else 0.0)]
        out = []
        for poly in self.polys:
            if whole := _grown_convex(poly, by):
                out.append(replace(self, polys=(tuple(whole),)))
                continue
            for (ax, ay), (bx, by_) in zip(poly, [*poly[1:], poly[0]], strict=True):
                n = math.dist((ax, ay), (bx, by_))
                if n > 0:
                    ux, uy = (bx - ax) / n * by, (by_ - ay) / n * by
                    strip = _trace_corners(ax - ux, ay - uy, bx + ux, by_ + uy, 2 * by)
                    out.append(replace(self, polys=(tuple(zip(*strip, strict=True)),)))
        return out


def _grown_convex(poly: Any, by: float) -> list[_XY] | None:
    """A convex ring with every side moved out by ``by``; ``None`` for a hollow one, or one
    with a corner so sharp that its point would run off."""
    ring = [p for p, q in zip(poly, [*poly[1:], poly[0]], strict=True) if math.dist(p, q) > _EPS]
    if len(ring) < 3:
        return None
    side = 1.0 if area(ring) > 0 else -1.0
    dirs = [((bx - ax) / n, (by_ - ay) / n) for (ax, ay), (bx, by_) in zip(
        ring, [*ring[1:], ring[0]], strict=True) for n in [math.dist((ax, ay), (bx, by_))]]
    out, turned = [], 0.0
    for (x, y), (ux, uy), (vx, vy) in zip(ring, [dirs[-1], *dirs], dirs, strict=False):
        dot, cross = ux * vx + uy * vy, side * (ux * vy - uy * vx)
        if cross < -_EPS or dot < -0.1:
            return None
        turned += math.atan2(cross, dot)
        k = side * by / (1.0 + dot)
        out.append((x + k * (uy + vy), y - k * (ux + vx)))
    return out if abs(turned - 2 * math.pi) < 0.01 else None


def _ring(cx: float, cy: float, hw: float, hh: float, radii: list[float],
          cuts: tuple = (0.0,) * 4) -> list[_XY]:
    """A rectangle's outline, each corner (top left, top right, bottom right, bottom left;
    y runs down) rounded by its radius or cut off by its chamfer."""
    ring: list[_XY] = []
    for k, (sx, sy) in enumerate(((-1, -1), (1, -1), (1, 1), (-1, 1))):
        r, c, x, y = radii[k], cuts[k], cx + sx * hw, cy + sy * hh
        if c > 0:
            along, across = (x - sx * c, y), (x, y - sy * c)
            ring += [across, along] if sx == sy else [along, across]
        elif r > 0:
            ring += [(x - sx * r + r * math.cos(a), y - sy * r + r * math.sin(a))
                     for a in (math.pi / 2 * (k - 2 + i / _QUARTER) for i in range(_QUARTER + 1))]
        else:
            ring.append((x, y))
    return [p for p, q in zip(ring, [*ring[1:], ring[0]], strict=True) if math.dist(p, q) > _EPS]


def _chamfered(rect: Any, r: float, ratio: float, names: tuple) -> list[_XY]:
    cut, hw, hh = ratio * min(rect.w, rect.h), rect.w / 2.0, rect.h / 2.0
    order = ("top_left", "top_right", "bottom_right", "bottom_left")
    ring = _ring(0.0, 0.0, hw, hh, [r] * 4, tuple(cut if n in names else 0.0 for n in order))
    c, s = math.cos(math.radians(rect.angle_deg)), math.sin(math.radians(rect.angle_deg))
    return [(rect.cx + u * c + v * s, rect.cy - u * s + v * c) for u, v in ring]


def land_of(pad: Any, layer: str = "F.Cu") -> Shape:
    """The pad's land on ``layer``, centred on its shape and not on its hole."""
    pad = pad_on_layer(pad, layer)
    rect = pad_rect_of(pad)
    if pad.copper is not None:
        polys = copper_polygons(pad.copper, _CUSTOM_ERR_MM)
        return Shape(rect.cx, rect.cy, 0.0, 0.0, polys=tuple(map(tuple, polys)))
    short = min(rect.w, rect.h)
    if pad.shape == "circle":
        return Shape(rect.cx, rect.cy, short / 2.0, short / 2.0, short / 2.0)
    r = {"oval": short / 2.0, "roundrect": min(pad.corner_ratio, 0.5) * short}.get(pad.shape, 0.0)
    if pad.shape == "trapezoid" and any(pad.rect_delta_mm):
        ring = trapezoid_corners(rect.cx, rect.cy, *pad.size_mm, pad.rect_delta_mm,
                                 pad.rot_deg or 0.0)
        return Shape(rect.cx, rect.cy, 0.0, 0.0, polys=(tuple(ring),))
    ratio, names = pad.chamfer
    if pad.shape == "roundrect" and ratio > 0 and names:
        return Shape(rect.cx, rect.cy, 0.0, 0.0,
                     polys=(tuple(_chamfered(rect, r, ratio, names)),))
    if r > 0 and abs(rect.w - rect.h) < _EPS and abs(r - short / 2.0) < _EPS:
        return Shape(rect.cx, rect.cy, r, r, r)
    return Shape(rect.cx, rect.cy, *rect.aabb_half(), r)


def hole_of(pad: Any, plating: float = _VIA_PLATING_MM) -> Shape:
    """The plated hole's outside, never wider than the land (as for a via)."""
    rect = pad_rect_of(pad)
    w, h = (min(d / 2.0 + plating, s / 2.0) if d > 0 else min(rect.w, rect.h) / 2.0
            for d, s in zip(pad.drill_mm, (rect.w, rect.h), strict=True))
    if not slot_drill(pad):
        w = h = min(w, h)
    elif abs((pad.rot_deg or 0.0) % 180.0 - 90.0) < _EPS:
        w, h = h, w
    return Shape(*pad.world_at, w, h, min(w, h))


def clip_to_convex(poly: list[_XY], window: list[_XY]) -> list[_XY]:
    """The part of ``poly`` (any simple ring) in the convex ring ``window``
    (Sutherland-Hodgman); ``[]`` when they share no area."""
    side, out = (1.0 if area(window) > 0 else -1.0), list(poly)
    for (ax, ay), (bx, by) in zip(window, [*window[1:], window[0]], strict=True):
        pts, out = out, []
        depth = [side * ((bx - ax) * (y - ay) - (by - ay) * (x - ax)) for x, y in pts]
        for i, (p, d) in enumerate(zip(pts, depth, strict=True)):
            q, e = pts[(i + 1) % len(pts)], depth[(i + 1) % len(pts)]
            if d >= 0:
                out.append(p)
            if (d >= 0) != (e >= 0):
                t = d / (d - e)
                out.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
        if not out:
            return []
    return out if abs(area(out)) > 1e-6 else []


# --- the plan --------------------------------------------------------------------


@dataclass(frozen=True)
class Site:
    """Where a barrel stands, and the land round it by layer height, for the ports."""

    name: str
    z_low: float
    z_high: float
    hole: Shape
    lands: tuple                       # (z_low, z_high, Shape)

    def shorts(self, x: float, y: float, z_low: float, z_high: float) -> bool:
        """Would a port from ``z_low`` to ``z_high`` at this point end on it twice?"""
        if any(_point_in_polygon(x, y, o) for o in self.hole.outlines()):
            return self.z_low - _EPS <= z_low and z_high <= self.z_high + _EPS
        met = [any(lo - _EPS <= z <= hi + _EPS and any(
            _point_in_polygon(x, y, o) for o in land.outlines()) for lo, hi, land in self.lands)
            for z in (z_low, z_high)]
        return all(met)


@dataclass
class ThtPlan:
    """What the stage draws, settled before the first primitive."""

    lands: list = field(default_factory=list)      # (layer, net_id, Shape)
    barrels: list = field(default_factory=list)    # (net_id, Shape, z_low, z_high)
    #: ``(layer, cut, window)``: the convex window about a pad, and the Shape or clipped
    #: ring of it that is taken out of a pour
    cuts: list = field(default_factory=list)
    hints: list = field(default_factory=list)      # clearance Shapes a saved fill has already
    pads: int = 0
    sites: list = field(default_factory=list)
    layer_z: dict = field(default_factory=dict)
    _over: dict = field(default_factory=dict)      # layer -> Pile

    def _on(self, layer: str) -> Pile:
        if layer not in self._over:
            lo, hi = self.layer_z.get(layer, (0.0, 0.0))
            over = [
                *((PRIO_THT_CARVE, _outline(cut)) for ly, cut, _w in self.cuts if ly == layer),
                *((PRIO_THT_LAND, o) for ly, _n, s in self.lands if ly == layer
                  for o in s.outlines()),
                *((PRIO_THT_BARREL, s.outlines()[0]) for _n, s, a, b in self.barrels
                  if a <= lo + _EPS and hi <= b + _EPS)]
            self._over[layer] = Pile([Prim(prio, 0.0, 0.0, ring) for prio, ring in over])
        return self._over[layer]

    def lifts(self, layer: str, xs, ys) -> bool:
        """Does copper of this outline meet a clearance cut on ``layer``? It is real copper,
        and the cut is for the pour under it."""
        ring = list(zip(xs, ys, strict=True))
        # a graphic of any shape is held against the window; a track or a pad against what
        # is really cut
        return any(ly == layer and clip_to_convex(ring, window) and (
            len(ring) != 4 or clip_to_convex(_outline(cut), ring))
            for ly, cut, window in self.cuts)

    def hides(self, layer: str, priority: int, xs, ys) -> bool:
        """Would a primitive of this outline and priority lie wholly under these pads?"""
        return self._on(layer).over(Prim(priority, 0.0, 0.0, list(zip(xs, ys, strict=True))))

    def hides_disc(self, layer: str, priority: int, at: _XY, r: float) -> bool:
        return self.hides(layer, priority, *zip(*disc(at, r), strict=True))


def _outline(cut: Any) -> list[_XY]:
    return cut.outlines()[0] if isinstance(cut, Shape) else cut


def _in_region(at: _XY, region) -> bool:
    """A crop keeps a pad by its centre, as it does a via."""
    if region is None:
        return True
    (x, y), (x0, y0, x1, y1) = at, region
    return min(x0, x1) <= x <= max(x0, x1) and min(y0, y1) <= y <= max(y0, y1)


def _drawable(pcb: dict, layer_z: dict, region) -> Iterator[tuple[Any, tuple]]:
    for pad in pcb.get("all_pads") or pcb["pads"].values():
        layers = copper_layers_on(pad.layers, layer_z)
        if (not is_multilayer_pad(pad, layer_z) or not layers or min(pad.size_mm) <= 0
                or multilayer_pad_is_turned(pad) or not pcb["net_names"].get(pad.net_id)):
            continue
        if _in_region(pad.world_at, region):
            yield pad, layers


def _zones_round(zones: list, layer: str, at: _XY) -> list:
    """The zones whose outline holds the point, the one KiCad fills first in front."""
    return sorted((z for z in zones if layer in z.layers and len(z.outline) >= 3
                   and _point_in_polygon(*at, z.outline)), key=lambda z: -z.priority)


def _flashed(b: Any, pcb: dict, pad: Any, layers: tuple) -> tuple:
    """The layers KiCad leaves the land on: all of them, unless the pad has its unused ones
    removed (``keep_end_layers`` spares the outer two). As its ``FlashLayer`` has it, a land
    is used where a track of its net reaches the hole; where a via or a pad does, or only
    the land when the ends are kept; and where the zone that fills round the hole is its
    own. A foreign fill inside the land is the board's own word that there is none."""
    if not pad.drops_unused_lands:
        return layers
    from .omitted_copper import _drawn_copper, _touch
    others = [p for p in pcb.get("all_pads") or pcb["pads"].values() if p is not pad]
    none = {**pcb, "all_pads": [], "vias": [], "zones": [], "tracks": [], "graphic_polys": []}
    shapes = _drawn_copper({**none, "graphic_polys": pcb["graphic_polys"]}, {pad.net_id})
    posts = _drawn_copper({**none, "all_pads": others, "vias": pcb["vias"]}, {pad.net_id})
    drill = hole_of(pad, 0.0)
    hole = drill.outlines()
    ends = {"F.Cu", "B.Cu"} if pad.keeps_end_lands else set()

    def used(layer: str) -> bool:
        land = land_of(pad, layer)
        if _filled_over(b, pad.net_id, layer, land):
            return False
        first = _zones_round(pcb["zones"], layer, pad.world_at)[:1]
        reach = land.outlines() if pad.keeps_end_lands else hole
        return any(z.net_id == pad.net_id for z in first) or any(
            layer in on and _touch(ring, o) for met, target in ((shapes, hole), (posts, reach))
            for on, ring in met for o in target) or any(
            t.net_id == pad.net_id and t.layer == layer and _reaches(t, drill)
            for t in pcb["tracks"])
    return tuple(ly for ly in layers if ly in ends or used(ly))


def _reaches(track: Any, hole: Shape) -> bool:
    """Does a track, with its round ends, meet a round hole or a slot?"""
    dx, dy = hole.hw - hole.r, hole.hh - hole.r
    a, b = (hole.cx - dx, hole.cy - dy), (hole.cx + dx, hole.cy + dy)
    reach = hole.r + track.width_mm / 2.0 + _EPS
    return any(_segments_apart(p, q, a, b) <= reach for p, q in pairwise(
        track.path(_CUSTOM_ERR_MM)))


def _segments_apart(p: _XY, q: _XY, a: _XY, b: _XY) -> float:
    def side(o: _XY, u: _XY, v: _XY) -> float:
        return (u[0] - o[0]) * (v[1] - o[1]) - (u[1] - o[1]) * (v[0] - o[0])
    if side(p, q, a) * side(p, q, b) < 0 and side(a, b, p) * side(a, b, q) < 0:
        return 0.0
    return min(_dist_point_seg(*a, *p, *q), _dist_point_seg(*b, *p, *q),
               _dist_point_seg(*p, *a, *b), _dist_point_seg(*q, *a, *b))


def _filled_over(b: Any, net_id: Any, layer: str, land: Shape) -> bool:
    """Has a foreign saved fill a corner well inside this land?"""
    x0, y0, x1, y1 = land.box()
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    rings = [[(cx + 0.95 * (x - cx), cy + 0.95 * (y - cy)) for x, y in o]
             for o in land.outlines()]
    for z in b.zones if b.fill_mode else ():
        if z.net_id == net_id or layer not in z.layers:
            continue
        polys, how = zone_copper_polygons(z, layer)
        for poly in polys if how == "fill" else ():
            x, y = b.np.asarray(poly, dtype=float).T
            at = (x > x0) & (x < x1) & (y > y0) & (y < y1)
            if at.any() and any(inside(r, x[at], y[at]).any() for r in rings):
                return True
    return False


def _clear(b: Any, plan: ThtPlan, shape: Shape, layer: str, pad: Any) -> None:
    """Take every foreign pour drawn from its outline out of ``shape``'s clearance."""
    for z in b.zones:
        if (z.net_id == pad.net_id or layer not in z.layers or len(z.outline) < 3
                or not b.net_names.get(z.net_id)):
            continue
        saved = b.fill_mode and zone_copper_polygons(z, layer)[1] == "fill"
        # Where both outlines hold the pad and its own pour wins the place, the foreign one is
        # only an outline over it: a cut would part the pad from its pour and leave the two
        # as joined as before. One that lies beside is cut.
        here = _zones_round(b.zones, layer, pad.world_at)
        if not saved and any(q is z for q in here) and any(own.net_id == pad.net_id and (
                own.priority > z.priority or (b.fill_mode and own.fills.get(layer)))
                for own in here):
            continue
        gap = z.clearance_mm if z.clearance_mm and z.clearance_mm > 0 else (
            b.net_fallback_clearance_mm(pad.net_id))
        for part in shape.grown(gap):
            [window] = part.outlines()
            cut = clip_to_convex(z.outline, window)
            if cut and saved:
                plan.hints.append(part)
            elif cut:
                whole = abs(abs(area(cut)) - abs(area(window))) < 1e-9
                plan.cuts.append((layer, part if whole else cut, window))


def plan_tht_pads(b: Any, pcb: dict, draw_pads: bool) -> ThtPlan:
    """With ``draw_pads``, the lands, barrels and clearances of every pad on more than one
    copper layer. ``b`` is the exporter's ``_CsxBuilder``."""
    plan = ThtPlan(layer_z=b.layer_z)
    for pad, layers in _drawable(pcb, b.layer_z, b.region_mm) if draw_pads else ():
        plan.pads += 1
        lands = {layer: land_of(pad, layer) for layer in _flashed(b, pcb, pad, layers)}
        for layer, land in lands.items():
            plan.lands.append((layer, pad.net_id, land))
            _clear(b, plan, land, layer, pad)
        if pad.kind != "thru_hole" or len(layers) < 2:
            continue
        lo = min(b.layer_z[ly][0] for ly in layers)
        hi = max(b.layer_z[ly][1] for ly in layers)
        hole = hole_of(pad)
        plan.barrels.append((pad.net_id, hole, lo, hi))
        plan.sites.append(Site(f"{pad.ref}.{pad.number}", lo, hi, hole, tuple(
            (*b.layer_z[ly], land) for ly, land in lands.items())))
        for layer, (z_bot, z_top) in b.layer_z.items():
            if layer not in lands and lo <= z_bot and z_top <= hi:
                _clear(b, plan, hole, layer, pad)
    return plan


# --- drawing it ------------------------------------------------------------------


def _force(b: Any, shape: Shape) -> None:
    """The outline's straight edges and tangents as mesh lines."""
    if shape.polys:
        for poly in shape.polys:
            b.share(*zip(*poly, strict=True))
        return
    x0, y0, x1, y1 = shape.box()
    b.share((x0, x1), (y0, y1))


def _solids(plan: ThtPlan) -> list[tuple]:
    """``(owner, Prim, disc or None)`` of everything the plan would draw, piece by piece."""
    out = []

    def add(owner: tuple, shape: Any, z: tuple, priority: int) -> None:
        if isinstance(shape, Shape):
            out.extend((owner, Prim(priority, *z, ring), shape if shape.disc else None)
                       for ring in shape.outlines())
        else:
            out.append((owner, Prim(priority, *z, shape), None))
    for i, (layer, cut, _window) in enumerate(plan.cuts):
        add(("cut", i, None), cut, plan.layer_z[layer], PRIO_THT_CARVE)
    for i, (layer, net_id, land) in enumerate(plan.lands):
        add(("land", i, net_id), land, plan.layer_z[layer], PRIO_THT_LAND)
    for i, (net_id, hole, lo, hi) in enumerate(plan.barrels):
        add(("barrel", i, net_id), hole, (lo, hi), PRIO_THT_BARREL)
    return out


def draw_tht_pads(b: Any) -> dict:
    """The last stage: draw ``b.tht``, less what owns no cell. Returns ``{pads, lands,
    hidden, carves, barrels}``; ``barrels`` are the rows for ``ExportedModel.
    via_barrels_mm``: ``(x, y, r)``, a slot's with its half axis after it."""
    plan = b.tht
    if not plan.pads:
        return {"pads": 0, "lands": 0, "hidden": 0, "carves": 0, "barrels": []}
    # every edge is a mesh line, drawn or not: a saved fill's boundary runs along a hint,
    # and what is hidden here is the same model on the same mesh
    for shape in (*plan.hints, *(s for _l, _n, s in plan.lands), *(q[1] for q in plan.barrels)):
        _force(b, shape)
    b.n_carve_hints += len(plan.hints)
    for _layer, _cut, window in plan.cuts:
        xs, ys = zip(*window, strict=True)
        b.share((min(xs), max(xs)), (min(ys), max(ys)))
    solids, seen = _solids(plan), set()
    keeps = needed([p for _o, p, _d in solids], drawn(b.csx))
    for (owner, prim, round_), keep in zip(solids, keeps, strict=True):
        (what, _index, net_id), priority = owner, prim.priority
        if what != "cut":
            prop = b.via_prop_for(net_id) if keep else None
        elif keep:
            prop = b.adjacent_gap_prop(prim.z_low, prim.z_high)
        else:
            # Others cover it but for a hair, and a hair of pour is a short. Under the cuts
            # that are needed, so that it takes no cell from them.
            prop = b.sliver_prop(prim.z_low, prim.z_high)
            priority = PRIO_THT_CARVE - 1
        if prop is None:
            continue
        if keep:
            seen.add(owner)
        z = (prim.z_low, prim.z_high)
        if round_:
            prop.AddCylinder([round_.cx, round_.cy, z[0]], [round_.cx, round_.cy, z[1]],
                             round_.hw, priority=priority)
        else:
            xs, ys = b.on_shared(*zip(*prim.ring, strict=True))
            prop.AddLinPoly(b.np.array([xs, ys]), "z", z[0], z[1] - z[0], priority=priority)
    count = {w: sum(o[0] == w for o in seen) for w in ("cut", "land")}
    rows = [(s.cx, s.cy, s.r, *(() if s.disc else (s.hw - s.r, s.hh - s.r)))
            for _net, s, _lo, _hi in plan.barrels]
    return {"pads": plan.pads, "lands": count["land"], "hidden": len(plan.lands) - count["land"],
            "carves": count["cut"], "barrels": rows}
