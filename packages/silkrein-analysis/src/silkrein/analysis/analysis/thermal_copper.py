"""Which copper carries a part's heat, and whether there is enough to say — issue #706.

:mod:`.thermal` used to take one number per layer, *all* copper on the board over the
board's area, and hand it to every part. A pour of an unrelated net in the far corner then
cooled a part as well as a pour under it, pads counted as no copper at all, and a board
with no pour gave a four-digit temperature with no word about it.

Here the copper is drawn on a bitmap (:class:`~silkrein.core.copper_raster.Raster`: a
union, so a track over a pour counts once) and read ring by ring around the part:

* **only the part's own nets** — every net one of its pads is on. Copper of another net
  does pick up some heat through the laminate; leaving it out reads warm, not cool;
* **where it is** — a ring at radius *r* gets the share of the board at *r* that is
  credited copper, so a pour 20 mm away helps 20 mm away and not under the part;
* **pads and tracks too**, and a pour as it was *filled*. A pour with no fill in the file
  is read from its outline, which is more than the copper will be, and the result says so.

:func:`near_copper` then asks whether copper or bare laminate sets the answer.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from silkrein.core.analysis.pdn_parse import pad_rect_of, zone_copper_polygons
from silkrein.core.copper_geometry import trapezoid_corners
from silkrein.core.copper_raster import Raster
from silkrein.core.pad_outline import copper_polygons

#: Bitmap pitch, mm, and the pixel budget that coarsens it on a large board.
RESOLUTION_MM = 0.05
MAX_PIXELS = 4_000_000

#: Points read around each ring.
_N_ANGLES = 360

#: "Near the part": this far out from the edge of its heat source, mm. Bare 1.6 mm FR-4 in
#: still air spreads heat over sqrt(k·t / h) = 7-8 mm, so copper that starts further out
#: than this meets heat the laminate has already shed.
NEAR_MM = 10.0

#: Copper has to make spreading over :data:`NEAR_MM` at least this much easier than the
#: laminate does alone. Below 2 the FR-4 carries more of the heat than the copper, and the
#: ±25 % band of the model, which was checked on boards with planes, says nothing.
MIN_SPREADING_GAIN = 2.0


@dataclass
class CopperMap:
    """The copper of one parsed board (:func:`...pdn_parse._parse_pcb`), by net and layer.

    ``outline`` is the board's edge as one ring; with none, a ring's share is taken of the
    whole circle. A layer's bitmap is drawn when it is first asked for."""
    parsed: dict
    outline: list | None = None
    outline_sourced: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        pts = self._extent()
        x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
        w = max(max(p[0] for p in pts) - x0, 1.0)
        h = max(max(p[1] for p in pts) - y0, 1.0)
        px = max(RESOLUTION_MM, math.sqrt(w * h / MAX_PIXELS))
        self.raster = Raster(x0, y0, w, h, px)
        self.board = None
        if self.outline:
            self.board = self.raster.new()
            self.raster.polygon(self.board, self.outline)

    def _extent(self) -> list:
        if self.outline:
            return list(self.outline)
        pts = [q for z in self.parsed["zones"] for q in z.outline]
        pts += [q for t in self.parsed["tracks"] for q in (t.start, t.end)]
        for p in self.parsed["all_pads"]:
            x0, y0, x1, y1 = pad_rect_of(p).aabb()
            pts += [(x0, y0), (x1, y1)]
        return pts or [(0.0, 0.0)]

    def mask(self, layer: str, nets: frozenset | None = None, ref: str | None = None):
        """The union of the copper on ``layer``: every net, or ``nets`` alone plus the pads
        of ``ref`` whatever net they are on."""
        r, out = self.raster, self.raster.new()

        def wanted(item) -> bool:
            return nets is None or (bool(item.net_id) and item.net_id in nets)

        for z in self.parsed["zones"]:
            if layer not in z.layers or not wanted(z):
                continue
            polys, source = zone_copper_polygons(z, layer)
            if source == "outline":
                self.outline_sourced.add(layer)
            for poly in polys:
                r.polygon(out, poly)
        for t in self.parsed["tracks"]:
            if t.layer == layer and wanted(t):
                r.polyline(out, t.path(), t.width_mm)
        for p in self.parsed["all_pads"]:
            if (layer in p.layers or "*.Cu" in p.layers) and (
                    wanted(p) or (ref is not None and p.ref == ref)):
                _draw_pad(r, out, p)
        if self.board is not None:
            out &= self.board
        return out

    def area_mm2(self, layer: str) -> float:
        """Copper of every net on ``layer``, mm²."""
        return float(self.mask(layer).sum()) * self.raster.pixel_area

    def ring_coverage(self, layers, nets: frozenset, ref: str, centre, radii_mm) -> dict:
        """``{layer: [share of the board at each radius that is credited copper]}``."""
        ang = (np.arange(_N_ANGLES) + 0.5) * (2.0 * math.pi / _N_ANGLES)
        rad = np.asarray(list(radii_mm), dtype=float)[:, None]
        r = self.raster
        col = np.floor((centre[0] + rad * np.cos(ang) - r.x0) / r.px).astype(np.int64)
        row = np.floor((centre[1] + rad * np.sin(ang) - r.y0) / r.px).astype(np.int64)
        on = (col >= 0) & (col < r.w) & (row >= 0) & (row < r.h)
        col, row = np.clip(col, 0, r.w - 1), np.clip(row, 0, r.h - 1)
        if self.board is not None:
            on &= self.board[row, col]
            whole = np.maximum(on.sum(axis=1), 1)
        else:
            whole = np.full(len(rad), _N_ANGLES)
        out = {}
        for ly in layers:
            hit = self.mask(ly, nets, ref)[row, col] & on
            out[ly] = [float(v) for v in hit.sum(axis=1) / whole]
        return out


def _draw_pad(r: Raster, out, p) -> None:
    if getattr(p, "copper", None) is not None:
        for poly in copper_polygons(p.copper, max_err=0.01):
            r.polygon(out, poly)
        return
    rect = pad_rect_of(p)
    w, h = p.size_mm
    delta = p.rect_delta_mm
    if delta[0] or delta[1]:
        r.polygon(out, trapezoid_corners(rect.cx, rect.cy, w, h, delta, rect.angle_deg))
        return
    radius = min(w, h) * (0.5 if p.shape in ("circle", "oval") else p.corner_ratio)
    r.round_rect(out, rect.cx, rect.cy, w, h, radius, rect.angle_deg)


def part_nets(parsed: dict, ref: str) -> frozenset:
    """The ids of the nets the part's pads are on."""
    return frozenset(p.net_id for p in parsed["all_pads"] if p.ref == ref and p.net_id)


def near_copper(layers: list[dict], coverage: dict, radii_mm, source_radius_mm: float,
                laminate_w_k: float, k_copper: float) -> dict:
    """How much easier the credited copper makes it for heat to leave the part.

    ``layers`` is ``[{name, t_cu_m, …}]``, ``laminate_w_k`` the in-plane sheet conductance
    of the laminate (k·t). Rings are in series and layers in parallel, so
    ``spreading_gain`` is the radial resistance of the first :data:`NEAR_MM` in bare
    laminate over the same with the copper. A pour that starts further out leaves it at 1;
    one that a gap cuts off counts only as far as the gap lets it.

    Returns ``{within_mm, coverage, spreading_gain}``, coverage by area."""
    edge = source_radius_mm + NEAR_MM
    idx = [j for j, r in enumerate(radii_mm) if source_radius_mm < r <= edge]
    if not idx:                                   # a source about as large as the board
        idx = [len(radii_mm) - 1]
    bare = real = area = 0.0
    share = {ly["name"]: 0.0 for ly in layers}
    for j in idx:
        r = radii_mm[j]
        dr = r - radii_mm[j - 1] if j else r
        sheet = sum(k_copper * ly["t_cu_m"] * coverage[ly["name"]][j] for ly in layers)
        bare += dr / (r * laminate_w_k)
        real += dr / (r * (laminate_w_k + sheet))
        area += r * dr
        for name in share:
            share[name] += coverage[name][j] * r * dr
    return {"within_mm": NEAR_MM,
            "coverage": {n: round(v / area, 4) for n, v in share.items()},
            "spreading_gain": round(bare / real, 2)}


def not_assessed_reason(ref: str, near: dict, nets: list[str]) -> str | None:
    """Why the part has no temperature, or ``None`` when copper sets it."""
    if near["spreading_gain"] >= MIN_SPREADING_GAIN:
        return None
    most = max(near["coverage"].values(), default=0.0)
    named = ", ".join(nets[:4]) + (f" and {len(nets) - 4} more" if len(nets) > 4 else "")
    return (f"{ref}: not assessed, about no copper to spread the heat — within "
            f"{near['within_mm']:g} mm, copper on its nets ({named or 'none'}) covers "
            f"{most:.0%} of the best layer and bare laminate carries more heat than it "
            "does. Copper of other nets is not counted. The model is good for a part on a "
            "pour or plane: give this one a pour on its own net, refill the zones and run "
            "again")
