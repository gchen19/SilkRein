"""``parts[].keepout_diameter_mm``: the room a screw head needs round a hole that is a part (#1302).

What ``board.mounting_holes[].keepout_diameter_mm`` is for a hole of the board block: no other
part, track, via or pour may be in the circle, on either side of the board. Here it is a rule area
inside the part's own footprint, so it moves with the part, and KiCad does not count the part
itself as being in it.
"""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.authoring.board_spec import MountingHole
from silkrein.parts.authoring.pcb.back_side import is_back
from silkrein.parts.authoring.pcb.board_frame import local_to_board
from silkrein.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG
from silkrein.parts.footprints.parse import parse_kicad_mod

Pt = tuple[float, float]
_SIDES = 16


def circle_outline(at: Pt, diameter_mm: float) -> list[Pt]:
    """A regular polygon AROUND the circle: every point of the circle is in it."""
    half = math.pi / _SIDES
    r = diameter_mm / 2.0 / math.cos(half)
    x, y = at
    return [(x + r * math.cos((2 * i + 1) * half), y + r * math.sin((2 * i + 1) * half))
            for i in range(_SIDES)]


@lru_cache(maxsize=256)
def _hole_in(source_text: str) -> tuple[Pt, float, float] | None:
    """``(centre, drill, the circle round it that holds every pad)`` of the one largest hole of a
    footprint; ``None`` where it has no hole, or several of that size."""
    pads = parse_kicad_mod(Path("part.kicad_mod"), text=source_text).pads
    drills = [(p.drill_mm, p.position_mm) for p in pads if p.drill_mm]
    largest = max((d for d, _at in drills), default=0.0)
    at = [(float(x), float(y)) for d, (x, y) in drills if d == largest]
    if len(at) != 1:
        return None
    (x0, y0), = at
    reach = max(math.dist((x0, y0), p.position_mm)
                + (max(p.size_mm) if p.shape in ("circle", "oval") else math.hypot(*p.size_mm)) / 2
                for p in pads)
    return (x0, y0), float(largest), round(2 * reach, 6)


def _hole_of(footprint: str) -> tuple[Pt, float, float] | None:
    text = (FOOTPRINT_CATALOG.get(footprint) or {}).get("library_source_text")
    return _hole_in(text) if text else None


def parse_keepout(raw, idx: int, footprint: str) -> float | None:
    """The field as a number. It is checked against the hole where the footprint is known."""
    if raw is None:
        return None
    where = f"parts[{idx}].keepout_diameter_mm"
    if isinstance(raw, bool) or not isinstance(raw, int | float) or not (
            math.isfinite(raw) and raw > 0):
        msg = f"{where} must be a number of mm above 0, got {raw!r}"
        raise ValueError(msg)
    if footprint in FOOTPRINT_CATALOG:
        hole = _hole_of(footprint)
        if hole is None:
            msg = (f"{where} is the room round a mounting hole, and {footprint!r} is none: it has "
                   "no hole, or several alike. Keep an area free with board.keepouts")
            raise ValueError(msg)
        if raw < hole[2]:
            msg = f"{where} ({raw}) must be at least the hole's own {hole[2]:g} mm"
            raise ValueError(msg)
    return float(raw)


def check_wired_holes(parts, nets) -> None:
    """A hole whose pad is in a net has no keep-out beyond that pad: no track and no pour could
    get to it."""
    wired = {ref: net.name for net in nets for ref, _pin in net.nodes}
    for part in parts:
        if part.ref in wired and hole_of_part(part) is not None:
            msg = (f"{part.ref} is in net {wired[part.ref]!r} and has keepout_diameter_mm "
                   f"{part.keepout_diameter_mm:g}: no track and no pour could reach its pad. Leave "
                   "the field out and take a footprint whose pad is as wide as the screw head, or "
                   "take the part out of the net.")
            raise ValueError(msg)


def hole_of_part(part, origin: Pt = (0.0, 0.0), rot_deg: float = 0.0,
                 *, library_frame: bool = False) -> MountingHole | None:
    """The hole of a part that asks for more room than its pads take, with the part at ``origin``
    turned ``rot_deg``; ``None`` for any other. ``library_frame``: as the library draws it, seen
    from the front, whatever side the part is on."""
    asked = getattr(part, "keepout_diameter_mm", None)
    hole = _hole_of(part.footprint) if asked else None
    if hole is None:
        return None
    centre, drill, own = hole
    at = local_to_board(centre, origin, rot_deg, back=is_back(part) and not library_frame)
    found = MountingHole(at_mm=at, diameter_mm=drill, ref=part.ref, plated=True,
                         pad_diameter_mm=own, keepout_diameter_mm=asked)
    return found if found.has_keepout else None


def area_name(part) -> str:
    """As of a hole in the board block."""
    return f"{part.ref} keepout"


def keepout_outline(part) -> list[Pt]:
    """The outline of the area about the part's origin, as a front-side library would draw it."""
    hole = hole_of_part(part, library_frame=True)
    return circle_outline(hole.at_mm, hole.keepout_diameter_mm) if hole else []


def keepout_node(part) -> list | None:
    """The area as a footprint child of a library file: ``(zone (keepout ...) ...)``."""
    points = " ".join(f"(xy {x:.4f} {y:.4f})" for x, y in keepout_outline(part))
    if not points:
        return None
    return sexpr.loads(
        f'(zone (net 0) (net_name "") (layers "*.Cu") (name "{sexpr.escape(area_name(part))}")'
        " (hatch edge 0.5) (keepout (tracks not_allowed) (vias not_allowed) (pads allowed)"
        " (copperpour not_allowed) (footprints not_allowed))"
        f" (polygon (pts {points})))")
