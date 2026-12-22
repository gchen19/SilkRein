"""What a footprint carries besides its lands: keep-out areas and holes (#573).

KicadModTree has no node for a rule area, so :func:`add_keepouts` leaves the
``(zone ... (keepout ...))`` nodes on the footprint for
:func:`.library.save_to_pretty` to write; ``kicad-cli fp upgrade`` keeps them.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from KicadModTree import Footprint, Pad, PolygoneLine, Text

Box = tuple[float, float, float, float]
Pt = tuple[float, float]

_LAYER = re.compile(r"^(?:\*|F|B|F&B|In(?:[1-9]|[12]\d|30))\.Cu$")
#: Ring a plated hole gets when no copper size is known, mm.
DEFAULT_RING_MM = 0.3


@dataclass(frozen=True)
class KeepoutArea:
    """One keep-out: outline in footprint coordinates and what it bars."""
    name: str
    polygon: tuple[Pt, ...]
    layers: tuple[str, ...] = ("*.Cu",)
    tracks: bool = True
    vias: bool = True
    pads: bool = True
    copperpour: bool = True
    footprints: bool = False
    max_height_mm: float | None = None


def _area(points: Sequence[Pt]) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1]
                   for a, b in zip(points, (*points[1:], points[0]), strict=True))) / 2


def _inside(p: Pt, poly: Sequence[Pt]) -> bool:
    hit = False
    for (x0, y0), (x1, y1) in zip(poly, (*poly[1:], poly[0]), strict=True):
        if (y0 > p[1]) != (y1 > p[1]) and p[0] < x0 + (p[1] - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def _crosses(a: Pt, b: Pt, box: Box) -> bool:
    """Whether segment ``a``-``b`` passes through the inside of ``box``."""
    t0, t1 = 0.0, 1.0
    dx, dy = b[0] - a[0], b[1] - a[1]
    for p, q in ((-dx, a[0] - box[0]), (dx, box[2] - a[0]),
                 (-dy, a[1] - box[1]), (dy, box[3] - a[1])):
        if p == 0:
            if q <= 0:
                return False
        elif p < 0:
            t0 = max(t0, q / p)
        else:
            t1 = min(t1, q / p)
    return t1 - t0 > 1e-9


def polygon_meets_box(poly: Sequence[Pt], box: Box) -> bool:
    """Whether the polygon and the box share area."""
    centre = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    return _inside(centre, poly) or any(
        _crosses(a, b, box) for a, b in zip(poly, (*poly[1:], poly[0]), strict=True))


def _zone(area: KeepoutArea, layers: list[str], *, bar_pads: bool) -> list:
    def rule(name: str, barred: bool) -> list:
        return [name, "not_allowed" if barred else "allowed"]
    points = ["pts", *(["xy", round(x, 4), round(y, 4)] for x, y in area.polygon)]
    return ["zone", ["layers", *layers], ["name", area.name], ["hatch", "full", 0.508],
            ["connect_pads", ["clearance", 0]], ["min_thickness", 0.254],
            ["keepout", rule("tracks", area.tracks), rule("vias", area.vias),
             rule("pads", bar_pads), rule("copperpour", area.copperpour),
             rule("footprints", area.footprints)],
            ["fill", ["thermal_gap", 0.508], ["thermal_bridge_width", 0.508]],
            ["polygon", points]]


def add_keepouts(fp: Footprint, areas: Sequence[KeepoutArea],
                 own_pads: Sequence[tuple[str, Box]] = ()) -> list[str]:
    """Attach every area to ``fp``; returns what a reader should know about them.

    A height limit has no rule KiCad could check, so it is drawn on Cmts.User and
    said in a note."""
    notes: list[str] = []
    zones = list(getattr(fp, "kicad_zones", ()))
    for area in areas:
        if len(area.polygon) < 3 or _area(area.polygon) < 1e-4:
            notes.append(f"keepout {area.name!r} has no area and was left out")
            continue
        layers = [x for x in area.layers if _LAYER.match(x)]
        if len(layers) < len(area.layers):
            unknown = sorted(set(area.layers) - set(layers))
            notes.append(f"keepout {area.name!r}: {', '.join(unknown)} is no copper layer; "
                         + (f"kept on {', '.join(layers)}" if layers else "applied to all layers"))
        layers = ["F.Cu", "B.Cu"] if layers == ["F&B.Cu"] else layers or ["*.Cu"]
        hit = [n for n, box in own_pads if polygon_meets_box(area.polygon, box)]
        if area.pads and hit:
            notes.append(f"keepout {area.name!r} covers the part's own pads "
                         f"({', '.join(n or 'hole' for n in hit[:6])}), so pads stay allowed in it")
        if area.tracks or area.vias or area.pads or area.copperpour or area.footprints:
            zones.append(_zone(area, layers, bar_pads=area.pads and not hit))
        if area.max_height_mm is not None:
            _draw_height_limit(fp, area)
            notes.append(f"height limit {area.max_height_mm:g} mm in {area.name!r}: drawn on "
                         f"Cmts.User, no DRC rule checks it")
    fp.kicad_zones = zones
    return notes


def _draw_height_limit(fp: Footprint, area: KeepoutArea) -> None:
    ring = [list(p) for p in (*area.polygon, area.polygon[0])]
    fp.append(PolygoneLine(polygone=ring, layer="Cmts.User", width=0.1))
    xs, ys = [p[0] for p in area.polygon], [p[1] for p in area.polygon]
    text = f"max height {area.max_height_mm:g} mm"
    size = round(min(1.0, max(0.3, (max(xs) - min(xs)) / len(text))), 2)
    fp.append(Text(type="user", text=text, layer="Cmts.User", size=[size, size],
                   thickness=round(0.15 * size, 3),
                   at=[(max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2]))


@dataclass(frozen=True)
class Hole:
    """A hole that is no pin; ``drill`` has two equal sides unless it is a slot."""
    x: float
    y: float
    drill: tuple[float, float]
    plated: bool = False
    pad: tuple[float, float] | None = None
    number: str = ""


def add_holes(fp: Footprint, holes: Sequence[Hole]) -> list[str]:
    """Append every hole as a non-plated or plated pad. Raises ``ValueError`` for
    a hole without a size or a plated one without a ring."""
    notes = []
    for hole in holes:
        if min(hole.drill) <= 0:
            msg = f"mechanical hole at ({hole.x:g}, {hole.y:g}) has no drill size"
            raise ValueError(msg)
        slot = abs(hole.drill[0] - hole.drill[1]) > 1e-6
        size = hole.drill
        if hole.plated:
            size = hole.pad or tuple(d + 2 * DEFAULT_RING_MM for d in hole.drill)
            if hole.pad is None:
                notes.append(f"plated hole at ({hole.x:g}, {hole.y:g}) has no copper size; "
                             f"a {DEFAULT_RING_MM:g} mm ring was added")
            if min(s - d for s, d in zip(size, hole.drill, strict=True)) <= 0:
                msg = f"plated hole at ({hole.x:g}, {hole.y:g}) has no copper ring"
                raise ValueError(msg)
        round_pad = abs(size[0] - size[1]) < 1e-6
        fp.append(Pad(
            number=hole.number if hole.plated else "",
            type=Pad.TYPE_THT if hole.plated else Pad.TYPE_NPTH,
            shape=Pad.SHAPE_CIRCLE if round_pad else Pad.SHAPE_OVAL,
            at=[hole.x, hole.y], size=list(size),
            drill=list(hole.drill) if slot else hole.drill[0], layers=["*.Cu", "*.Mask"]))
    return notes


__all__ = ["Hole", "KeepoutArea", "add_holes", "add_keepouts", "polygon_meets_box"]
