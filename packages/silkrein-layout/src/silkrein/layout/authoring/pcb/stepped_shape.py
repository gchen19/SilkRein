"""#1152: the room a part with a stepped courtyard leaves free, for the default placer.

The placer keeps one box per part (:func:`.footprint_geom.courtyard_rect_world`). A radio
module's courtyard is a T, wide over the antenna and narrow beside the pads, and fills 68 to
83 % of its box: its bypass capacitor belongs into the rest, where KiCad lets it stand, and
the box called that an overlap.

Only a part that leaves at least :data:`MIN_FREE_MM2` free is read by its pieces. A SOIC's
courtyard has corner notches too, of a few square millimetres. Placing by those would move
boards that are right as they are.

The packer and the legalizer still keep every part off the box. Two readers use the pieces:
the board score, which decides what is an overlap, and the re-seat of a capacitor far from
its pin (:mod:`.placer_function_groups`).
"""
from __future__ import annotations

from . import footprint_geom as geom

Rect = tuple[float, float, float, float]

#: The free area (mm2) in the box of a courtyard from which on it is read by its pieces.
MIN_FREE_MM2 = 50.0
#: Drawings are rounded to less than this.
_EPS_MM = 0.01
#: The pieces of a footprint, turned, about its origin: a board is scored many times.
_LOCAL: dict[tuple, tuple[Rect, ...]] = {}


def pieces_world(part, at, rot_deg: float) -> list[Rect] | None:
    """The boxes ``part`` takes at a pose, with the spacing its one box has, or ``None``
    for a part that is read as its one box."""
    source = (geom.FOOTPRINT_CATALOG.get(part.footprint) or {}).get("library_source_text")
    if not source:
        return None
    key = (part.footprint, source, geom.is_back(part), rot_deg % 360.0)
    local = _LOCAL.get(key)
    if local is None:
        local = _LOCAL[key] = _pieces(part, rot_deg)
    return [(at[0] + x0, at[1] + y0, at[0] + x1, at[1] + y1)
            for x0, y0, x1, y1 in local] or None


def is_stepped(part) -> bool:
    return pieces_world(part, (0.0, 0.0), 0.0) is not None


def _pieces(part, rot_deg: float) -> tuple[Rect, ...]:
    drawn = geom.library_courtyard_rects(part, rot_deg)
    if not drawn or len(drawn) < 2:
        return ()
    x0, y0 = min(r[0] for r in drawn), min(r[1] for r in drawn)
    x1, y1 = max(r[2] for r in drawn), max(r[3] for r in drawn)
    if (x1 - x0) * (y1 - y0) - sum(map(_area, drawn)) < MIN_FREE_MM2:
        return ()
    # the spacing its box has round the drawn courtyard: none for a surface mount part, whose
    # box is that courtyard. So a piece is never outside the box.
    a0, b0, a1, b1 = geom.courtyard_offset_rect(part, rot_deg=rot_deg)
    more = min(geom.COURTYARD_CLEARANCE_MM, x0 - a0, y0 - b0, a1 - x1, b1 - y1)
    if more < -_EPS_MM:
        return ()
    out = [(a - more, b - more, c + more, d + more) for a, b, c, d in drawn]
    pads = (geom.pad_rect_world(part, num, xy, rot_deg) for num, xy in
            geom.pad_world_positions(part, at=(0.0, 0.0), rot_deg=rot_deg).items())
    # with copper outside its courtyard, what is free beside that is not known
    if any(p is not None and _area(p) > _EPS_MM + sum(geom.aabb_overlap_area(p, r) for r in drawn)
           for p in pads):
        return ()
    return tuple(out)


def overlap_area(box_a: Rect, pieces_a, box_b: Rect, pieces_b) -> float:
    """The most (mm2) a piece of one part is on a piece of the other; a part without
    pieces is its box."""
    if pieces_a is None and pieces_b is None:
        return geom.aabb_overlap_area(box_a, box_b)
    return max(geom.aabb_overlap_area(a, b)
               for a in pieces_a or (box_a,) for b in pieces_b or (box_b,))


def _area(r: Rect) -> float:
    return (r[2] - r[0]) * (r[3] - r[1])
