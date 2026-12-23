"""Plated through-hole pads in the openEMS export (#659).

The export drew SMD pads and vias and no through-hole pad, so an antenna grounded
through one (KiCad's ``Texas_SWRA117D_2.4GHz_Left``: pad 2, a 0.3 mm plated hole) was
solved without its short, and every connector pin and shield tab was missing. A
through-hole pad is drawn as the two things it is:

* **its land** on each copper layer it has, in its real outline: a disc, a rectangle at
  quarter turns, an oval or a rounded rectangle with its corners (a pour's fill follows
  them, so on ``solar_charger`` the box of an oval pin reached into the ground plane), the
  copper polygons of a ``custom`` one;
* **its barrel**: drill plus plating, over the layers the pad joins; a slot for an oval
  drill. Only a ``thru_hole`` pad has one. A non-plated hole with a land gets the land.

Both follow the via's policy: 3-D PEC on the net's via metal and no solder-mask coat (the
mask is open over such a pad).

:func:`plan_tht_pads` settles it all before anything is drawn, because three things depend
on the whole set:

* **Clearances.** A pour drawn from its outline has no gap round a foreign pad. What is
  taken out is the part of that outline within the clearance, and nothing else: a ring cut
  all the way round also cut the pad from its own pour or track beside the foreign one.
  Copper that is not a pour and meets such a cut is drawn above it (:meth:`ThtPlan.lifts`).
  A pour drawn from its saved fill has its gaps, and its thermal spokes, already.
* **What hides what.** openEMS gives each cell to one primitive and reports one that got
  none as unused, which voids an antenna verdict. A land inside another (the ring of vias
  in a mounting hole's land), inside its barrel or inside a track of its net is left out,
  and lands and barrels are drawn below tracks, SMD pads and vias, so that a track's last
  jog inside a pad keeps its cells.
* **Lands KiCad removes.** With ``remove_unused_layers`` a pad has no land on a layer where
  nothing of its net meets it, and a plane fills up to the hole there.

Every aperture is drawn, also where a part uses a pad number again: a connector's four
shield tabs are one number. What stays out, and is named by :mod:`.omitted_copper`: a pad
with no net, and one off the quarter turns unless its land is a disc or its own polygons
and its hole is round. A trapezoid is its box, and a KiCad pad stack is its outer land on
every layer.
"""
from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Any

from silkrein.core.analysis.pdn_parse import copper_layers_on, pad_rect_of, zone_copper_polygons
from silkrein.core.pad_outline import copper_polygons

from .export_geometry import (
    _VIA_PLATING_MM,
    PRIO_THT_BARREL,
    PRIO_THT_CARVE,
    PRIO_THT_LAND,
    _covering_copper,
    _rect_inside_polygon,
    _trace_corners,
    _via_antipads,
    is_multilayer_pad,
    multilayer_pad_is_turned,
    slot_drill,
)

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
    ``r == hw == hh``. ``polys`` instead for a custom pad."""

    cx: float
    cy: float
    hw: float
    hh: float
    r: float = 0.0
    polys: tuple = ()

    @property
    def disc(self) -> bool:
        return not self.polys and self.r > 0 and max(self.hw, self.hh) - self.r < _EPS

    def grown(self, by: float) -> Shape:
        return replace(self, hw=self.hw + by, hh=self.hh + by, r=self.r + by if self.r else 0.0)

    def box(self) -> tuple[float, float, float, float]:
        if self.polys:
            xs, ys = zip(*(p for poly in self.polys for p in poly), strict=True)
            return min(xs), min(ys), max(xs), max(ys)
        return self.cx - self.hw, self.cy - self.hh, self.cx + self.hw, self.cy + self.hh

    def outlines(self) -> list[list[_XY]]:
        if self.polys:
            return [list(p) for p in self.polys]
        x0, y0, x1, y1 = self.box()
        r = min(self.r, self.hw, self.hh)
        if r <= 0:
            return [[(x0, y0), (x1, y0), (x1, y1), (x0, y1)]]
        ring = []
        for quarter, (x, y) in enumerate(((x1 - r, y0 + r), (x1 - r, y1 - r),
                                          (x0 + r, y1 - r), (x0 + r, y0 + r))):
            for k in range(_QUARTER + 1):
                a = math.pi / 2 * (quarter - 1 + k / _QUARTER)
                ring.append((x + r * math.cos(a), y + r * math.sin(a)))
        return [[p for p, q in zip(ring, [*ring[1:], ring[0]], strict=True)
                 if math.dist(p, q) > _EPS]]

    def convex_parts(self, by: float) -> list[Shape]:
        """Convex pieces whose union is the outline grown by ``by``; for a custom pad
        only the band round its edges, which is all a clearance needs."""
        if not self.polys:
            return [self.grown(by)]
        out = []
        for poly in self.polys:
            for (ax, ay), (bx, by_) in zip(poly, [*poly[1:], poly[0]], strict=True):
                n = math.dist((ax, ay), (bx, by_))
                if n > 0:
                    ux, uy = (bx - ax) / n * by, (by_ - ay) / n * by
                    strip = _trace_corners(ax - ux, ay - uy, bx + ux, by_ + uy, 2 * by)
                    out.append(replace(self, polys=(tuple(zip(*strip, strict=True)),)))
        return out


def _holds(outer: list[_XY], points: list[_XY]) -> bool:
    """Are all ``points`` in the CONVEX ring ``outer``, or on its edge?"""
    side = 1.0 if _area(outer) > 0 else -1.0
    return all(side * ((bx - ax) * (y - ay) - (by - ay) * (x - ax)) >= -_EPS * max(
        1.0, math.dist((ax, ay), (bx, by)))
        for (ax, ay), (bx, by) in zip(outer, [*outer[1:], outer[0]], strict=True)
        for x, y in points)


def _area(ring: list[_XY]) -> float:
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(
        ring, [*ring[1:], ring[0]], strict=True)) / 2.0


def clip_to_convex(poly: list[_XY], window: list[_XY]) -> list[_XY]:
    """The part of ``poly`` (any simple ring) in the convex ring ``window``
    (Sutherland-Hodgman); ``[]`` when they share no area."""
    side, out = (1.0 if _area(window) > 0 else -1.0), list(poly)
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
    return out if abs(_area(out)) > 1e-6 else []


def land_of(pad: Any) -> Shape:
    """The pad's land, centred on its shape and not on its hole."""
    rect = pad_rect_of(pad)
    if pad.copper is not None:
        polys = copper_polygons(pad.copper, _CUSTOM_ERR_MM)
        return Shape(rect.cx, rect.cy, 0.0, 0.0, polys=tuple(map(tuple, polys)))
    short = min(rect.w, rect.h)
    r = {"circle": short / 2.0, "oval": short / 2.0,
         "roundrect": min(pad.corner_ratio, 0.5) * short}.get(pad.shape, 0.0)
    if pad.shape == "circle":
        return Shape(rect.cx, rect.cy, r, r, r)
    disc = r > 0 and abs(rect.w - rect.h) < _EPS and abs(r - short / 2.0) < _EPS
    hw, hh = (r, r) if disc else rect.aabb_half()
    return Shape(rect.cx, rect.cy, hw, hh, r)


def hole_of(pad: Any) -> Shape:
    """The plated hole's outside, never wider than the land (as for a via)."""
    rect = pad_rect_of(pad)
    w, h = (min(d / 2.0 + _VIA_PLATING_MM, s / 2.0) if d > 0 else min(rect.w, rect.h) / 2.0
            for d, s in zip(pad.drill_mm, (rect.w, rect.h), strict=True))
    if not slot_drill(pad):
        w = h = min(w, h)
    elif abs((pad.rot_deg or 0.0) % 180.0 - 90.0) < _EPS:
        w, h = h, w
    return Shape(*pad.world_at, w, h, min(w, h))


# --- the plan --------------------------------------------------------------------


@dataclass
class ThtPlan:
    """What the stage draws, settled before the first primitive."""

    lands: list = field(default_factory=list)      # (layer, net_id, Shape)
    hidden: list = field(default_factory=list)     # the same, kept as mesh lines only
    carves: list = field(default_factory=list)     # (layer, Shape or clipped ring, forced)
    hints: list = field(default_factory=list)      # clearance Shapes a saved fill has already
    barrels: list = field(default_factory=list)    # (net_id, Shape, z_low, z_high)
    pads: int = 0
    #: ``(name, z_low, z_high, hole, land)`` of every barrel, for the ports.
    sites: list = field(default_factory=list)

    def lifts(self, layer: str, xs, ys) -> bool:
        """Does copper of this outline meet a clearance cut on ``layer``? It is real copper,
        and the cut is for the pour under it."""
        ring = list(zip(xs, ys, strict=True))
        # a graphic of any shape is held against the window; a track or a pad against what
        # is really cut
        return any(ly == layer and clip_to_convex(ring, window) and (
            len(ring) != 4 or clip_to_convex(window if isinstance(cut, Shape) else cut, ring))
            for ly, cut, window in self.carves)

    def swallows(self, layer: str, net_id, xs, ys) -> bool:
        """Does the outline lie wholly in one land of its own net?"""
        ring = list(zip(xs, ys, strict=True))
        return any(ly == layer and net == net_id and not land.polys
                   and _holds(land.outlines()[0], ring) for ly, net, land in self.lands)

    def swallows_disc(self, layer: str, net_id, at: _XY, r: float) -> bool:
        [ring] = Shape(*at, r, r, r).outlines()
        return self.swallows(layer, net_id, *zip(*ring, strict=True))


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


def _flashed(pcb: dict, pad: Any, layers: tuple, land: Shape) -> tuple:
    """The layers KiCad leaves the land on: all of them, unless the pad has its unused ones
    removed (``keep_end_layers`` spares the outer two)."""
    if not pad.drops_unused_lands:
        return layers
    from .omitted_copper import _drawn_copper, _touch
    others = [p for p in pcb.get("all_pads") or pcb["pads"].values() if p is not pad]
    met = _drawn_copper({**pcb, "all_pads": others}, {pad.net_id})
    ends = {"F.Cu", "B.Cu"} if pad.keeps_end_lands else set()
    return tuple(ly for ly in layers if ly in ends or any(
        ly in on and _touch(ring, outline) for on, ring in met for outline in land.outlines()))


def _clear(b: Any, plan: ThtPlan, shape: Shape, layer: str, net_id) -> None:
    """Take every foreign pour drawn from its outline out of ``shape``'s clearance."""
    for z in b.zones:
        if (z.net_id == net_id or layer not in z.layers or len(z.outline) < 3
                or not b.net_names.get(z.net_id)):
            continue
        gap = z.clearance_mm if z.clearance_mm and z.clearance_mm > 0 else (
            b.net_fallback_clearance_mm(net_id))
        saved = b.fill_mode and zone_copper_polygons(z, layer)[1] == "fill"
        for part in shape.convex_parts(gap):
            [window] = part.outlines()
            cut = clip_to_convex(z.outline, window)
            if not cut:
                continue
            if saved:
                plan.hints.append(part)
            else:
                whole = abs(abs(_area(cut)) - abs(_area(window))) < 1e-9
                plan.carves.append((layer, part if whole else cut, window))


def _under_drawn_copper(b: Any, pcb: dict, layer: str, net_id, land: Shape) -> bool:
    """Is the land wholly in one track, copper graphic or drawn SMD pad, all of which are
    drawn above it?"""
    covers = _covering_copper(pcb, layer, net_id)
    covers += [tuple(zip(*rect.outlines()[0], strict=True))
               for on, net, rect in _smd_pads(b, pcb) if on == layer and net == net_id]
    points = [p for ring in land.outlines() for p in ring]
    return any(_holds(list(zip(xs, ys, strict=True)), points) if len(xs) == 4
               else _rect_inside_polygon(*land.box(), xs, ys) for xs, ys in covers)


def _other_cuts(b: Any, pcb: dict) -> Iterator[tuple[str, list[_XY]]]:
    """``(layer, ring)`` of the clearances the track, SMD pad and via stages cut out of a
    pour's outline: they are drawn above this stage's own. Same samples, same sizes."""
    for t in pcb["tracks"]:
        gap, _default = b.track_carve_clearance(t)
        if gap is not None and t.width_mm > 0 and (n := math.dist(t.start, t.end)) > 0:
            ux, uy = ((q - p) / n * gap for p, q in zip(t.start, t.end, strict=True))
            yield t.layer, list(zip(*_trace_corners(
                t.start[0] - ux, t.start[1] - uy, t.end[0] + ux, t.end[1] + uy,
                t.width_mm + 2.0 * gap), strict=True))
    for layer, net_id, rect in _smd_pads(b, pcb):
        gap, _default = b.carve_clearance([(rect.cx, rect.cy)], layer, net_id)
        if gap is not None:
            yield layer, rect.grown(gap).outlines()[0]
    for v in pcb["vias"]:
        for cut in _via_antipads(v, b.zones, b.layer_z, b.net_fallback_clearance_mm.fallback_clearance_mm):
            r = cut["radius_mm"]
            yield cut["layer"], Shape(*v.at, r, r, r).outlines()[0]


def _smd_pads(b: Any, pcb: dict) -> Iterator[tuple[str, Any, Shape]]:
    """``(layer, net_id, rectangle)`` of what the SMD pad stage draws."""
    for pad in pcb["pads"].values():
        layers = copper_layers_on(pad.layers, b.layer_z)
        if (_in_region(pad.world_at, b.region_mm) and len(layers) == 1 and pad.copper is None and min(pad.size_mm) > 0
                and pcb["net_names"].get(pad.net_id)
                and abs((pad.rot_deg or 0.0) % 90.0) < _EPS):
            yield layers[0], pad.net_id, Shape(*pad.world_at, *pad_rect_of(pad).aabb_half())


def _settle(plan: ThtPlan, b: Any, pcb: dict) -> None:
    """Leave out what would own no cell: see the module docstring."""
    def inside(land: Shape, ring: list[_XY]) -> bool:
        return all(_holds(ring, outline) for outline in land.outlines())

    kept: list = []
    # largest first, so that a land is held against every one that could hide it
    for layer, net, land in sorted(plan.lands, key=lambda q: -sum(
            abs(_area(o)) for o in q[2].outlines())):
        z = b.layer_z[layer]
        under = [q.outlines()[0] for ly, n, q in kept if ly == layer and n == net and not q.polys]
        under += [hole.outlines()[0] for n, hole, lo, hi in plan.barrels
                  if n == net and lo <= z[0] and z[1] <= hi]
        hidden = any(inside(land, ring) for ring in under)
        if not b.lossy_copper and b.metal_prio > PRIO_THT_LAND:
            hidden = hidden or _under_drawn_copper(b, pcb, layer, net, land)
        (plan.hidden if hidden else kept).append((layer, net, land))
    plan.lands = kept
    posts: list = []
    for net, hole, lo, hi in sorted(plan.barrels, key=lambda q: -abs(_area(q[1].outlines()[0]))):
        if not any(n == net and (a, z) == (lo, hi) and inside(hole, q.outlines()[0])
                   for n, q, a, z in posts):
            posts.append((net, hole, lo, hi))
    plan.barrels = posts
    cuts: list = []
    above = [] if b.fill_mode or not plan.carves else list(_other_cuts(b, pcb))
    for layer, cut, window in sorted(plan.carves, key=lambda q: -abs(_area(q[2]))):
        ring = cut.outlines()[0] if isinstance(cut, Shape) else cut
        if any(ly == layer and _holds(o, ring) for ly, o in above) or any(
                ly == layer and isinstance(c, Shape) and _holds(c.outlines()[0], ring)
                for ly, c, _w in cuts):
            plan.hints.append(_box_of(window))
        else:
            cuts.append((layer, cut, window))
    plan.carves = cuts


def plan_tht_pads(b: Any, pcb: dict, draw_pads: bool) -> ThtPlan:
    """With ``draw_pads``, the lands, barrels and clearances of every pad on more than one
    copper layer. ``b`` is the exporter's ``_CsxBuilder``."""
    plan = ThtPlan()
    for pad, layers in _drawable(pcb, b.layer_z, b.region_mm) if draw_pads else ():
        land, plan.pads = land_of(pad), plan.pads + 1
        lands = _flashed(pcb, pad, layers, land)
        for layer in lands:
            plan.lands.append((layer, pad.net_id, land))
            _clear(b, plan, land, layer, pad.net_id)
        if pad.kind != "thru_hole" or len(layers) < 2:
            continue
        lo = min(b.layer_z[ly][0] for ly in layers)
        hi = max(b.layer_z[ly][1] for ly in layers)
        hole = hole_of(pad)
        plan.barrels.append((pad.net_id, hole, lo, hi))
        plan.sites.append((f"{pad.ref}.{pad.number}", lo, hi, hole, land))
        for layer, (z_bot, z_top) in b.layer_z.items():
            if layer not in lands and lo <= z_bot and z_top <= hi:
                _clear(b, plan, hole, layer, pad.net_id)
    if plan.pads:
        _settle(plan, b, pcb)
    return plan


# --- drawing it ------------------------------------------------------------------


def _box_of(ring: list[_XY]) -> Shape:
    xs, ys = zip(*ring, strict=True)
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    return Shape((x0 + x1) / 2.0, (y0 + y1) / 2.0, (x1 - x0) / 2.0, (y1 - y0) / 2.0)


def _force(b: Any, shape: Shape) -> None:
    """The outline's straight edges and tangents as mesh lines."""
    if shape.polys:
        for poly in shape.polys:
            b.share(*zip(*poly, strict=True))
        return
    x0, y0, x1, y1 = shape.box()
    b.share((x0, x1), (y0, y1))


def _draw(b: Any, prop: Any, shape: Shape, z_low: float, z_high: float, priority: int) -> None:
    _force(b, shape)
    if shape.disc:
        prop.AddCylinder([shape.cx, shape.cy, z_low], [shape.cx, shape.cy, z_high],
                         shape.hw, priority=priority)
        return
    for ring in shape.outlines():
        xs, ys = b.on_shared(*zip(*ring, strict=True))
        prop.AddLinPoly(b.np.array([xs, ys]), "z", z_low, z_high - z_low, priority=priority)


def draw_tht_pads(b: Any) -> dict:
    """Stage 4b — draw ``b.tht``. Returns ``{pads, lands, hidden, carves, barrels}``;
    ``barrels`` are the rows for ``ExportedModel.via_barrels_mm``: ``(x, y, r)``, a slot's
    with its half axis after it."""
    plan, rows, n_carves = b.tht, [], 0
    for layer, cut, window in plan.carves:
        diel = b.adjacent_gap_prop(*b.layer_z[layer])
        if diel is None:
            continue
        z_bot, z_top = b.layer_z[layer]
        if isinstance(cut, Shape):
            _draw(b, diel, cut, z_bot, z_top, PRIO_THT_CARVE)
        else:
            xs, ys = zip(*window, strict=True)
            b.share((min(xs), max(xs)), (min(ys), max(ys)))
            pts = b.np.array(b.on_shared(*zip(*cut, strict=True)))
            diel.AddLinPoly(pts, "z", z_bot, z_top - z_bot, priority=PRIO_THT_CARVE)
        n_carves += 1
    for shape in plan.hints:                  # the saved fill's boundary runs here
        _force(b, shape)
        b.n_carve_hints += 1
    for layer, net_id, land in plan.lands:
        _draw(b, b.via_prop_for(net_id), land, *b.layer_z[layer], PRIO_THT_LAND)
    for _layer, _net, land in plan.hidden:    # same model, same mesh, nothing to drop
        _force(b, land)
    for net_id, hole, z_low, z_high in plan.barrels:
        _draw(b, b.via_prop_for(net_id), hole, z_low, z_high, PRIO_THT_BARREL)
        slot = () if hole.disc else (hole.hw - hole.r, hole.hh - hole.r)
        rows.append((hole.cx, hole.cy, hole.r, *slot))
    return {"pads": plan.pads, "lands": len(plan.lands), "hidden": len(plan.hidden),
            "carves": n_carves, "barrels": rows}


# --- ports -----------------------------------------------------------------------


def port_in_pad(port: dict, sites: list) -> str | None:
    """Why a vertical port (as :func:`.run_ports._resolve_port` gives it) cannot stand where
    it is: in a through-hole pad that joins both of its layers, the barrel shorts it."""
    if "z_bottom" not in port or "z_top" not in port or port.get("gap_mm") is not None:
        return None
    x, y = port["at"]
    for name, z_low, z_high, hole, land in sites:
        joins = z_low - _EPS <= port["z_bottom"] and port["z_top"] <= z_high + _EPS
        if joins and any(_contains(o, x, y) for s in (hole, land) for o in s.outlines()):
            return (f"the port at ({x:g}, {y:g}) stands in through-hole pad {name}, whose "
                    "barrel joins the signal and the reference layer and shorts it: put the "
                    "port on the track outside the pad")
    return None


def refuse_ports_in_pads(ports: list[dict], sites: list) -> None:
    """``ValueError`` naming every port that :func:`port_in_pad` says cannot stand."""
    if blocked := [why for p in ports if (why := port_in_pad(p, sites))]:
        raise ValueError("; ".join(blocked))


def _contains(ring: list[_XY], x: float, y: float) -> bool:
    hit = False
    for (ax, ay), (bx, by) in zip(ring, [*ring[1:], ring[0]], strict=True):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            hit = not hit
    return hit


def port_beside_pad(pcb: dict, net_id, port: dict, *, clearance_mm: float = 0.5) -> dict:
    """``port``, moved along its track out of the through-hole pad the track ends in: past
    the land and the gap the reference plane has round it. Left where it is when the track's
    last segment is too short, which :func:`port_in_pad` then refuses."""
    x, y = port["at"]
    layer_z = dict.fromkeys(pcb["copper_layers"])
    reach = [land_of(pad).grown(clearance_mm) if pad.copper is None else land_of(pad)
             for pad, _layers in _drawable(pcb, layer_z, None) if pad.net_id == net_id]
    reach = [s for s in reach if any(_contains(o, x, y) for o in s.outlines())]
    ends = [(t.start, t.end) for t in pcb["tracks"]
            if t.net_id == net_id and t.layer == port.get("signal_layer", t.layer)]
    away = next((b if math.dist(a, (x, y)) < 1e-3 else a for a, b in ends
                 if min(math.dist(a, (x, y)), math.dist(b, (x, y))) < 1e-3), None)
    if not reach or away is None:
        return port
    length = math.dist((x, y), away)
    for k in range(1, int(length / 0.05)):
        px, py = (x + (away[0] - x) * 0.05 * k / length, y + (away[1] - y) * 0.05 * k / length)
        if not any(_contains(o, px, py) for s in reach for o in s.outlines()):
            return {**port, "at": [round(px, 4), round(py, 4)], "moved_from": [x, y]}
    return port
