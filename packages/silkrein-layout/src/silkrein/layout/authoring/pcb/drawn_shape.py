"""The shape a placed part really has round a point: its drawn courtyard and pads (#633).

The placer keeps one bounding box per part. That is right for keeping parts
apart, and too strict for saying that a part is ON a mounting hole: a round
capacitor's courtyard leaves the corners of its box empty, and so does a SOIC's
stepped one. KiCad compares the drawn courtyard and reports nothing there.
"""
from __future__ import annotations

import math
from functools import lru_cache

from silkrein.core import sexpr
from silkrein.parts.authoring.pcb.back_side import is_back

from . import footprint_geom as geom
from .courtyard_outline import courtyard_pieces


@lru_cache(maxsize=512)
def _courtyard(source_text: str) -> tuple:
    """The convex pieces of the front courtyard a library footprint draws."""
    return tuple(courtyard_pieces([
        n for n in sexpr.loads(source_text) if isinstance(n, list)
        and (sexpr.tag_of(n) or "").startswith("fp_")
        and geom._graphic_layer(n) == "F.CrtYd"]) or ())


def distance_to_part(pt, part, at, rot_deg: float) -> float:
    """How far (mm) ``pt`` is from the drawn courtyard and the pads of ``part`` at
    ``at``; 0 inside. A part that draws no courtyard has its spacing box."""
    cat = geom.catalog_entry(part)
    src = cat.get("library_source_text")
    pieces = _courtyard(src) if src else ()
    if not pieces:
        x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=at, rot_deg=rot_deg)
        return _distance(pt, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
    # the point in the footprint's own frame, as the front-side library draws it
    x, y = geom._rotate2(pt[0] - at[0], pt[1] - at[1], -rot_deg)
    pads = geom.copper_pads(cat)
    near = min((math.hypot(max(abs(x - px) - w / 2, 0.0), max(abs(y - py) - h / 2, 0.0))
                for _n, (px, py), (w, h) in pads), default=math.inf)
    flip = -1.0 if is_back(part) else 1.0
    return min(near, *(_distance((x, flip * y), poly) for poly in pieces))


def _distance(pt, poly) -> float:
    """How far ``pt`` is from the convex polygon ``poly``; 0 inside it."""
    sides = list(zip(poly, poly[1:] + poly[:1], strict=True))
    turns = [(b[0] - a[0]) * (pt[1] - a[1]) - (b[1] - a[1]) * (pt[0] - a[0]) for a, b in sides]
    if all(t >= 0 for t in turns) or all(t <= 0 for t in turns):
        return 0.0
    best = math.inf
    for a, b in sides:
        dx, dy = b[0] - a[0], b[1] - a[1]
        length2 = dx * dx + dy * dy
        t = 0.0 if length2 == 0 else max(0.0, min(1.0, (
            (pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / length2))
        best = min(best, math.hypot(pt[0] - a[0] - t * dx, pt[1] - a[1] - t * dy))
    return best
