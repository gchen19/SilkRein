"""One part of a spec as the floorplan sees it.

A footprint of a library is written to the board as it is drawn, so it is read as a saved board's
is: its courtyard in its own shape, its leads, and every hole, also one without a number. A
footprint of the catalog is written with its box as courtyard, and that box is what it takes.
"""

from __future__ import annotations

from functools import lru_cache

from silkrein.parts.authoring.pcb.back_side import is_back, mirror_rects

from .. import footprint_geom as geom
from ..decap_infer import _pin_info
from ..keepout_field import library_areas
from ..pad_clash import pad_shapes_world
from ..placement_board import read_footprint
from .brief import corners
from .drawn import HOLE_MM, THROUGH, as_box
from .problem import COURTYARD_MM, Pad, Part, takes
from .shapes import around


@lru_cache(maxsize=512)
def _shapes(source: str, hole: float) -> dict:
    """What a library footprint takes of each side, with the room the default placer gives a pad."""
    bp = read_footprint(source)
    pads = [
        Pad(
            q.num,
            "",
            *q.copper_local_at,
            *q.local_size,
            q.drill_mm > 0 or not {*THROUGH, "B.Cu"}.isdisjoint(q.layers),
        )
        for q in bp.pads
    ]
    return takes(bp, pads, COURTYARD_MM, hole)


def _mirrored(what, shapes):
    return shapes.mirrored() if what == "drawn" else mirror_rects(shapes)


def part_of(spec, net_of=None, hole: float = HOLE_MM) -> Part:
    """``net_of``: ``{(ref, pad): net}``; ``hole``: what the board keeps from a hole."""
    entry = geom.catalog_entry(spec)
    through = geom._is_through_hole(entry)
    pads = []
    # every land, so that a tab with its lead's number counts where it is
    for name_or_number, (x, y), (w, h) in entry["pads"]:
        num = str(name_or_number)
        net = (net_of or {}).get((spec.ref, num), "")
        pads.append(Pad(num, net, x, y, w, h, through, *_pin_info(spec.symbol or "", num)))
    lands = [(p.x - p.w / 2, p.y - p.h / 2, p.x + p.w / 2, p.y + p.h / 2) for p in pads]
    court = geom._drawn_courtyard_bbox(spec.footprint) or geom.emitted_courtyard_local(spec)
    if source := entry.get("library_source_text"):
        took = _shapes(source, hole)
        if is_back(spec):
            took = {k: v and _mirrored(k, v) for k, v in took.items()}
        # the room a hole asks for itself is of the other parts, not of the board
        box = _box_round(*map(corners, took["bounds"] or took["solids"]))
    else:
        box = geom.courtyard_offset_rect(spec, rot_deg=0.0)
        cores = pad_shapes_world(spec, (0.0, 0.0), 0.0)
        took = {"drawn": as_box(box, pads, cores, entry.get("pad_meta") or {})}
    rot = spec.pcb_rotation_deg if spec.pcb_rotation_deg is not None else spec.rotation_deg
    return Part(
        spec.ref,
        spec.footprint,
        pads,
        box,
        tuple(spec.pcb_at_mm or (0.0, 0.0)),
        float(rot) % 360,
        "B" if is_back(spec) else "F",
        str(spec.value or ""),
        body=_box_round(corners(court), *map(corners, lands)),
        bars=_box_round(*(a.outline for a in library_areas(spec.footprint) if "F" in a.sides)),
        symbol=spec.symbol or "",
        connector=spec.role == "connector",
        **took,
    )


def _box_round(*shapes) -> tuple[float, float, float, float] | None:
    """The box round every point of the shapes."""
    points = [at for shape in shapes for at in shape]
    return around(points) if points else None
