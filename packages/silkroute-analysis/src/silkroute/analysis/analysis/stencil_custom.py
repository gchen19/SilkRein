"""The paste aperture of a ``custom`` pad, as the stencil review grades it (#311).

A ``custom`` pad's ``(size …)`` is only its anchor (5 µm on the VQFN-HR-10
comb pad 8), and its box would be wrong too: IPC-7525B's area ratio is the
opening's AREA over its wall, ``perimeter × foil``, and a comb's notches are
wall. So the aperture is read as the copper itself
(:func:`silkroute.core.pad_outline.copper_polygons`): its area and perimeter are
those of the union of the anchor and every primitive, and its narrow dimension
— the aspect ratio's ``min(L, W)`` — is the diameter of the largest disc inside
it, which is ``min(L, W)`` for a rectangle.

A paste margin opens the aperture past the copper the way KiCad grows a custom
pad: one margin, ``margin + w · ratio`` on the anchor's width. A positive one
is applied exactly (the union grown by it, :func:`~silkroute.core.pad_outline.grown`);
a negative one (a shrunk aperture) is NOT applied to the shape. It is named on
the aperture (``margin_applied=False``) and in every finding's detail, and a
margin at least as deep as the largest inscribed disc's radius closes it.
"""
from __future__ import annotations

from dataclasses import dataclass

from silkroute.core.pad_copper import PadCopper, copper_box
from silkroute.core.pad_outline import (
    copper_polygons,
    grown,
    inscribed_disc,
    inside,
    union_area_perimeter,
)


@dataclass(frozen=True)
class CustomAperture:
    """One custom pad's paste opening, board mm."""
    area_mm2: float
    perimeter_mm: float
    #: diameter of the largest disc inside the opening — its narrow dimension
    narrow_mm: float
    #: the box round the opening at the pad's angle (window-pane grid frame)
    box_w_mm: float
    box_h_mm: float
    box_centre: tuple[float, float]
    margin_mm: float
    margin_applied: bool
    closed: bool
    polygons: tuple[tuple[tuple[float, float], ...], ...] = ()

    def area_ratio(self, thickness_mm: float) -> float:
        if self.perimeter_mm <= 0 or thickness_mm <= 0:
            return 0.0
        return self.area_mm2 / (self.perimeter_mm * thickness_mm)

    def max_foil(self, target: float) -> float:
        if self.perimeter_mm <= 0 or target <= 0:
            return 0.0
        return self.area_mm2 / (self.perimeter_mm * target)

    def detail(self) -> dict:
        return {"aperture_shape": "custom",
                "aperture_area_mm2": round(self.area_mm2, 5),
                "aperture_perimeter_mm": round(self.perimeter_mm, 4),
                "narrow_mm": round(self.narrow_mm, 4),
                "aperture_w_mm": round(self.box_w_mm, 4),
                "aperture_h_mm": round(self.box_h_mm, 4),
                "margin_mm": round(self.margin_mm, 5),
                "margin_applied": self.margin_applied}


def custom_aperture(cu: PadCopper, margin_mm: float | None,
                    ratio: float | None) -> CustomAperture:
    """The paste opening of a custom pad's copper ``cu`` under its pad-level
    ``solder_paste_margin`` / ``_ratio`` (see the module docstring)."""
    margin = (margin_mm or 0.0) + cu.rect.w * (ratio or 0.0)
    polys = copper_polygons(cu)
    _x, _y, r = inscribed_disc(polys)
    applied = margin >= 0.0
    if margin > 0.0:
        polys = grown(polys, margin)
        _x, _y, r = inscribed_disc(polys)
    area, perimeter = union_area_perimeter(polys)
    box = copper_box(cu)
    grow = max(margin, 0.0)
    return CustomAperture(
        area_mm2=area, perimeter_mm=perimeter, narrow_mm=2.0 * r,
        box_w_mm=box.w + 2.0 * grow, box_h_mm=box.h + 2.0 * grow,
        box_centre=(box.cx, box.cy), margin_mm=margin, margin_applied=applied,
        closed=margin < 0.0 and -margin >= r,
        polygons=tuple(tuple(p) for p in polys))


def keep_inside(segments: list[dict], ap: CustomAperture, rot_deg: float,
                rotate) -> list[dict]:
    """The window-pane ``segments`` (laid over the aperture's box) whose
    corners, edge midpoints and centre are all on the opening — a comb's
    notches take no segment. ``rotate`` is the stencil module's pad-frame →
    board turn."""
    out = []
    for s in segments:
        pts = []
        for fu in (-0.5, 0.0, 0.5):
            for fv in (-0.5, 0.0, 0.5):
                du, dv = rotate(fu * s["w"], fv * s["h"], rot_deg)
                pts.append((s["x"] + du, s["y"] + dv))
        if all(inside(ap.polygons, x, y) for x, y in pts):
            out.append(s)
    return out


def describe(ap: CustomAperture) -> str:
    """``"<area> mm2 / <perimeter> mm wall"`` for a finding's message."""
    return (f"custom aperture {ap.area_mm2:.3f} mm2 inside a {ap.perimeter_mm:.3f} mm "
            f"wall (box {ap.box_w_mm:.3f}x{ap.box_h_mm:.3f} mm"
            + ("" if ap.margin_applied else
               f", its {ap.margin_mm:+.3f} mm paste margin NOT applied to the shape")
            + ")")

