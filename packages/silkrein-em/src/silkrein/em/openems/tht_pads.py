"""Plated through-hole pads in the openEMS export (#659).

The export drew SMD pads and vias and no through-hole pad, so an antenna grounded
through one (KiCad's ``Texas_SWRA117D_2.4GHz_Left``: pad 2, a 0.3 mm plated hole) was
solved without its short, and every connector pin and shield tab was missing. A
through-hole pad is drawn as the two things it is:

* **its land** on each copper layer it has: a disc for a round pad, the ``(size w h)``
  rectangle at quarter turns for any other shape (the SMD stage's approximation), the
  copper polygons of a ``custom`` one;
* **its barrel**: drill plus plating, over the layers the pad joins; a slot for an oval
  drill. Only a ``thru_hole`` pad has one. A non-plated hole with a land gets the land.

Both follow the via's policy: 3-D PEC on the net's via metal, above every carve, and no
solder-mask coat (the mask is open over such a pad). In a foreign pour that is drawn as
its outline, the land gets the clearance carve SMD pads get, and a barrel that passes a
layer it has no land on gets a carve of its own. A pour drawn from its saved fill has the
gaps, and the thermal spokes, already.

Every aperture is drawn, also where a part uses a pad number again: a connector's four
shield tabs are one number. What stays out, and is named by :mod:`.omitted_copper`: a pad
with no net, and one off the quarter turns unless its land is a disc or its own polygons
and its hole is round. ``remove_unused_layers`` is not read: the land is drawn on every
layer the pad lists, as for a via.
"""
from __future__ import annotations

import math
from typing import Any

from silkrein.core.analysis.pdn_parse import pad_rect_of

from .export_geometry import (
    _VIA_PLATING_MM,
    copper_layers_on,
    disc_land,
    is_multilayer_pad,
    multilayer_pad_is_turned,
    slot_drill,
)
from .export_stages import (
    _PRIO_ANTIPAD,
    _PRIO_VIA,
    _covering_copper,
    _CsxBuilder,
    _disc_inside_polygon,
    _draw_custom_pad,
    _rect_inside_polygon,
    _share_disc,
)

#: Segments of a slot's rounded end. Its corners are not mesh lines.
_SLOT_END_SEGMENTS = 8


class _Shape:
    """A disc (``hw == hh == r``) or an axis-aligned rectangle about ``(cx, cy)``."""

    def __init__(self, cx: float, cy: float, hw: float, hh: float, *, disc: bool) -> None:
        self.cx, self.cy, self.hw, self.hh, self.disc = cx, cy, hw, hh, disc

    def grown(self, by: float) -> _Shape:
        return _Shape(self.cx, self.cy, self.hw + by, self.hh + by, disc=self.disc)

    def corners(self) -> tuple[list, list]:
        x0, x1, y0, y1 = (self.cx - self.hw, self.cx + self.hw,
                          self.cy - self.hh, self.cy + self.hh)
        return [x0, x1, x1, x0], [y0, y0, y1, y1]

    def samples(self) -> list[tuple[float, float]]:
        """The centre and the outermost points: is any of them in a pour?"""
        x, y, w, h = self.cx, self.cy, self.hw, self.hh
        if self.disc:
            return [(x, y), (x - w, y), (x + w, y), (x, y - h), (x, y + h)]
        return [(x, y), *zip(*self.corners(), strict=True)]

    def inside(self, xs, ys) -> bool:
        if self.disc:
            return _disc_inside_polygon(self.cx, self.cy, self.hw, xs, ys)
        return _rect_inside_polygon(self.cx - self.hw, self.cy - self.hh,
                                    self.cx + self.hw, self.cy + self.hh, xs, ys)

    def force(self, b: _CsxBuilder):
        """Its edges as mesh lines; a rectangle's corners as they are to be drawn."""
        if self.disc:
            _share_disc(b, (self.cx, self.cy), self.hw)
            return None
        return b.share(*self.corners())

    def draw(self, b: _CsxBuilder, prop, z_bot: float, z_top: float, priority: int):
        """Draw it on ``prop`` through one copper layer; returns :meth:`force`'s corners."""
        corners = self.force(b)
        if corners is None:
            prop.AddCylinder([self.cx, self.cy, z_bot], [self.cx, self.cy, z_top],
                             self.hw, priority=priority)
        else:
            prop.AddLinPoly(b.np.array(corners), "z", z_bot, z_top - z_bot, priority=priority)
        return corners


def _land(pad: Any) -> _Shape:
    rect = pad_rect_of(pad)                   # centred on the shape, not on the hole
    hw, hh = (rect.w / 2.0,) * 2 if disc_land(pad) else rect.aabb_half()
    return _Shape(rect.cx, rect.cy, hw, hh, disc=disc_land(pad))


def _hole(pad: Any) -> _Shape:
    """The plated hole's outside, never wider than the land (as for a via)."""
    rect = pad_rect_of(pad)
    w, h = (min(d / 2.0 + _VIA_PLATING_MM, s / 2.0) if d > 0 else min(rect.w, rect.h) / 2.0
            for d, s in zip(pad.drill_mm, (rect.w, rect.h), strict=True))
    if not slot_drill(pad):
        w = h = min(w, h)
    elif abs((pad.rot_deg or 0.0) % 180.0 - 90.0) < 1e-6:
        w, h = h, w
    return _Shape(*pad.world_at, w, h, disc=not slot_drill(pad))


def _carve(b: _CsxBuilder, shape: _Shape, layer: str, net_id) -> int:
    """The clearance round ``shape`` through a foreign pour on ``layer``; carves drawn."""
    clearance, _default = b.carve_clearance(shape.samples(), layer, net_id)
    diel = b.adjacent_gap_prop(*b.layer_z[layer]) if clearance is not None else None
    if diel is None:
        return 0
    gap = shape.grown(clearance)
    if b.fill_mode:                           # the saved fill has the gap: keep its edges
        gap.force(b)
        b.n_carve_hints += 1
        return 0
    gap.draw(b, diel, *b.layer_z[layer], _PRIO_ANTIPAD)
    return 1


def _covered(b: _CsxBuilder, pcb: dict, land: _Shape, layer: str, net_id) -> bool:
    """:func:`.export_stages._via_pad_is_covered`'s rule for a land."""
    if b.lossy_copper or b.metal_prio < _PRIO_VIA:
        return False
    covers = _covering_copper(pcb, layer, net_id)
    covers += [c for ly, net, c in b.smd_pads if ly == layer and net == net_id]
    return any(land.inside(xs, ys) for xs, ys in covers)


def _slot_outline(hole: _Shape) -> tuple[list, list]:
    """The slot's outline: two half circles on the short side's radius."""
    r = min(hole.hw, hole.hh)
    along_x = hole.hw >= hole.hh
    reach, pts = max(hole.hw, hole.hh) - r, []
    for end in (1.0, -1.0):
        for k in range(_SLOT_END_SEGMENTS + 1):
            a = math.pi * (k / _SLOT_END_SEGMENTS - 0.5)
            u, v = end * (reach + r * math.cos(a)), end * r * math.sin(a)
            pts.append((u, v) if along_x else (-v, u))
    return [hole.cx + x for x, _ in pts], [hole.cy + y for _, y in pts]


def _draw_barrel(b: _CsxBuilder, prop, hole: _Shape, z_low: float, z_high: float) -> tuple:
    """The barrel, one primitive; returns its row for the mesher's
    :func:`.mesh.pin_vias`: ``(x, y, r)``, a slot's with its half axis after it."""
    if hole.disc:
        prop.AddCylinder([hole.cx, hole.cy, z_low], [hole.cx, hole.cy, z_high],
                         hole.hw, priority=_PRIO_VIA)
        hole.force(b)
        return hole.cx, hole.cy, hole.hw
    xs, ys = b.on_shared(*_slot_outline(hole))
    prop.AddLinPoly(b.np.array([xs, ys]), "z", z_low, z_high - z_low, priority=_PRIO_VIA)
    hole.force(b)
    r = min(hole.hw, hole.hh)
    return hole.cx, hole.cy, r, hole.hw - r, hole.hh - r


def _in_region(b: _CsxBuilder, pad: Any) -> bool:
    if b.region_mm is None:
        return True
    (x, y), (x0, y0, x1, y1) = pad.world_at, b.region_mm
    return min(x0, x1) <= x <= max(x0, x1) and min(y0, y1) <= y <= max(y0, y1)


def _draw_lands(b: _CsxBuilder, pcb: dict, pad: Any, prop, layers: tuple, out: dict) -> None:
    for layer in layers:
        if pad.copper is not None:
            drawn, carves = _draw_custom_pad(b, pad, layer)
            out["lands"] += drawn
            out["carves"] += carves
            continue
        land = _land(pad)
        out["carves"] += _carve(b, land, layer, pad.net_id)
        if _covered(b, pcb, land, layer, pad.net_id):
            land.force(b)                     # same model, same mesh, nothing to drop
            out["covered"] += 1
            continue
        corners = land.draw(b, prop, *b.layer_z[layer], _PRIO_VIA)
        if corners is not None:
            b.smd_pads.append((layer, pad.net_id, corners))
        out["lands"] += 1


def draw_tht_pads(b: _CsxBuilder, pcb: dict, draw_pads: bool) -> dict:
    """Stage 4b — with ``draw_pads``, every pad on more than one copper layer.

    Returns ``{pads, lands, covered, carves, barrels}``; ``barrels`` are the rows for
    ``ExportedModel.via_barrels_mm``. Runs before the vias, which leave out a pad of
    theirs that lies in a land."""
    out: dict = {"pads": 0, "lands": 0, "covered": 0, "carves": 0, "barrels": []}
    for pad in (pcb.get("all_pads") or pcb["pads"].values()) if draw_pads else ():
        layers = copper_layers_on(pad.layers, b.layer_z)
        if (not is_multilayer_pad(pad, b.layer_z) or not layers or min(pad.size_mm) <= 0
                or multilayer_pad_is_turned(pad) or not _in_region(b, pad)):
            continue
        prop = b.via_prop_for(pad.net_id)     # None: the pad has no net
        if prop is None:
            continue
        _draw_lands(b, pcb, pad, prop, layers, out)
        out["pads"] += 1
        if pad.kind != "thru_hole" or len(layers) < 2:
            continue
        z_low = min(b.layer_z[ly][0] for ly in layers)
        z_high = max(b.layer_z[ly][1] for ly in layers)
        hole = _hole(pad)
        for layer, (z_bot, z_top) in b.layer_z.items():
            if layer not in layers and z_low < z_bot and z_top < z_high:
                out["carves"] += _carve(b, hole, layer, pad.net_id)
        out["barrels"].append(_draw_barrel(b, prop, hole, z_low, z_high))
    return out
