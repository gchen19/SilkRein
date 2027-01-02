"""#1179: do the courtyards of two placed parts overlap, as they are drawn?

:func:`~.footprint_geom.library_courtyard_rects` has a courtyard of straight sides along the
axes only. A round or slanted one is compared here: a circle as a circle, any other outline cut
into the convex pieces ``check_placement`` uses (:func:`~.courtyard_outline.courtyard_pieces`),
each side of the board for itself as KiCad does.

An arc is cut into steps of 10 degrees here, whose chords lie up to ``r * (1 - cos 5 deg)``
inside it: 0.016 mm for a radius of 4.25 mm. KiCad cuts arcs and circles too, finer and a little
outside them: it reports two circles that are 0.0007 mm in each other, and a circle 0.0075 mm in
a straight side, where straight sides may be 0.01 mm in each other (measured, KiCad 10). Two
parts nearer to the limit than that are not told apart, and the answer is ``None``.
"""
from __future__ import annotations

import math
from functools import lru_cache

from silkrein.core import sexpr
from silkrein.core.arc_geometry import arc_circle
from silkrein.parts.authoring.pcb.back_side import is_back, mirror_points

from . import footprint_geom as geom
from .courtyard_outline import _ARC_SEG_DEG, _xy, courtyard_pieces, framed_pieces
from .emit_geom import _effective_pose

# How far inside its arc a chord of one step lies, per mm of radius.
_SAGITTA = 1.0 - math.cos(math.radians(_ARC_SEG_DEG / 2.0))
# How far outside a circle or an arc KiCad's own outline may reach; positions are rounded.
_KICAD_CURVE_MM = 0.005
_ROUNDED_MM = 1e-4


def _circle(node) -> tuple | None:
    """``(centre, radius)`` of a circle."""
    centre, end = _xy(node, "center"), _xy(node, "end")
    return (centre, math.dist(centre, end)) if centre and end else None


def _arc_radius(node) -> float:
    """The largest radius ``node`` draws, 0.0 for one of straight lines."""
    ends = [_xy(node, key) for key in ("start", "mid", "end")]
    arc = arc_circle(*ends, collinear_eps=1e-9) if all(ends) else None
    circle = _circle(node)
    return max([arc.r if arc else 0.0, circle[1] if circle else 0.0,
                *(_arc_radius(a) for a in sexpr.first(node, "pts") or [] if isinstance(a, list))])


def _side_shapes(nodes: list) -> tuple[list, float] | None:
    """The convex shapes the courtyard graphics of one side draw, and how far its curves may
    reach past them; ``None`` when they close no outline."""
    from .floorplan.drawn import Shape
    framed = framed_pieces(nodes)           # one outline in another: a shield, open inside
    circles = [] if framed else [c for n in nodes if (c := _circle(n))]
    others = [n for n in nodes if framed or not _circle(n)]
    pieces = framed or (courtyard_pieces(others) if others else [])
    if pieces is None:
        return None
    radius = max(map(_arc_radius, others), default=0.0)
    return ([*(Shape([at], r) for at, r in circles), *map(Shape, pieces)],
            _SAGITTA * radius + (_KICAD_CURVE_MM if circles or radius else 0.0))


@lru_cache(maxsize=512)
def _library_courtyard(source_text: str) -> tuple[dict[str, list], float] | None:
    """``({"F" / "B": shapes}, how far the curves reach past them)`` of a library footprint in
    its own frame; ``None`` when a side closes no outline, or none is drawn."""
    nodes: dict[str, list] = {}
    for node in sexpr.loads(source_text):
        tag = (sexpr.tag_of(node) or "") if isinstance(node, list) else ""
        if tag.startswith("fp_") and "text" not in tag:
            layer = geom._graphic_layer(node)
            if layer.endswith(".CrtYd"):
                nodes.setdefault(layer[0], []).append(node)
    sides = {side: _side_shapes(of) for side, of in nodes.items()}
    if not sides or not all(sides.values()):
        return None
    return {s: shapes for s, (shapes, _far) in sides.items()}, max(f for _s, f in sides.values())


def _placed(part) -> tuple[dict[str, list], float] | None:
    """As :func:`_library_courtyard`, where ``part`` stands on the board."""
    from .floorplan.drawn import Shape
    x, y, rot = _effective_pose(part)
    back = is_back(part)
    source = (geom.FOOTPRINT_CATALOG.get(part.footprint) or {}).get("library_source_text")
    if not source:          # a catalog footprint: its box, at a multiple of 90 degrees only
        rects = geom.library_courtyard_rects(part, rot)
        return rects and ({"B" if back else "F": [
            Shape([(x + a, y + b), (x + c, y + b), (x + c, y + d), (x + a, y + d)])
            for a, b, c, d in rects]}, 0.0)
    drawn = _library_courtyard(source)
    if drawn is None:
        return None
    sides, far = drawn
    if back:
        sides = {"FB"[s == "F"]: [Shape(mirror_points(p), r) for p, r in of]
                 for s, of in sides.items()}
    return {s: [one.at(x, y, rot) for one in of] for s, of in sides.items()}, far


@lru_cache(maxsize=512)
def curve_reach(source_text: str) -> float:
    """How far a circle or an arc of a library footprint's courtyard may reach past its chords,
    where each is cut into chords; 0.0 for a courtyard of straight lines."""
    radius = max((_arc_radius(n) for n in sexpr.loads(source_text) if isinstance(n, list)
                  and geom._graphic_layer(n).endswith(".CrtYd")), default=0.0)
    return _SAGITTA * radius + _KICAD_CURVE_MM if radius else 0.0


def courtyards_overlap(a, b, least_mm: float) -> bool | None:
    """Whether the drawn courtyards of parts ``a`` and ``b`` are more than ``least_mm`` in each
    other; ``None`` when that cannot be said (see the module's docstring)."""
    from .floorplan.drawn import gap
    one, two = _placed(a), _placed(b)
    if not one or not two:
        return None
    depth = max((-gap(p, q) for side in one[0].keys() & two[0].keys()
                 for p in one[0][side] for q in two[0][side]), default=-math.inf)
    if depth > least_mm:
        return True
    return None if depth + one[1] + two[1] > least_mm + _ROUNDED_MM else False
