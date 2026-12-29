"""What KiCad compares of two parts, and how it compares them.

The placer keeps parts apart with room to spare, by a few rectangles each (:mod:`.shapes`). Whether
two parts may stay where somebody put them, and whether a finished placement is legal, is asked
here: courtyards of either side, holes in a courtyard, and copper of two nets nearer than its
clearance. A round courtyard is a polygon of 36 sides, as ``check_placement`` has it: KiCad may
report two circles of 5 mm radius that this finds 0.02 mm apart.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise
from typing import NamedTuple

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import _num, _parse_at

from ..courtyard_outline import polygon_pieces
from ..footprint_geom import _rotate2
from ..outline_fit import _COURTYARD_EPS_MM as COURTYARDS_MM
from .shapes import Rect, around

#: What KiCad keeps between a hole without copper and the copper of others.
HOLE_MM = 0.25
#: Less than this is the rounding of a position.
DUST_MM = 1e-4


class Shape(NamedTuple):
    """All that lies within ``radius`` of a convex polygon, a line or a point."""

    points: list
    radius: float = 0.0

    def at(self, x: float, y: float, turn: float) -> Shape:
        return Shape(
            [(x + u, y + v) for u, v in (_rotate2(*p, turn) for p in self.points)], self.radius
        )

    @property
    def box(self) -> Rect:
        r = self.radius
        a, b, c, d = around(self.points)
        return a - r, b - r, c + r, d + r


class Land(NamedTuple):
    num: str
    shape: Shape
    here: bool  # on the side of its part
    behind: bool
    own: float  # the clearance it asks for itself


@dataclass
class Drawn:
    """In the frame of the footprint. ``backs``: the courtyard of the other side."""

    courts: list[Shape]
    backs: list[Shape]
    lands: list[Land]
    drills: list[Shape]

    @cached_property
    def box(self) -> Rect:
        """Round all of it, on either side."""
        every = [*self.courts, *self.backs, *(n.shape for n in self.lands), *self.drills]
        return _round(every)

    @cached_property
    def own(self) -> float:
        return max((n.own for n in self.lands), default=0.0)

    def here(self, at) -> list[Shape]:
        """What it has on its own side, on the board; all it has when that is nothing."""
        lands = [n.shape for n in self.lands if n.here]
        mine = [*self.courts, *lands, *self.drills] or [*self.backs, *(n.shape for n in self.lands)]
        return [s.at(*at) for s in mine or [Shape([(0.0, 0.0)])]]

    def box_at(self, at) -> Rect:
        return _round(self.here(at))


def _round(shapes) -> Rect:
    return around([p for s in shapes for p in (s.box[:2], s.box[2:])]) if shapes else (0,) * 4


def rect(r: Rect) -> Shape:
    return Shape([(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])])


def gap(a: Shape, b: Shape) -> float:
    """How far apart two shapes are; below 0 how far one must move to be clear of the other."""
    p, q = a.points, b.points
    best = None
    for poly in (p, q):
        for (x0, y0), (x1, y1) in pairwise([*poly, poly[0]] if len(poly) > 2 else poly):
            u, v = x1 - x0, y1 - y0
            if not (size := math.hypot(u, v)):
                continue
            # two lines may be apart along themselves only
            for m, n in ((-v, u), (u, v)) if len(poly) == 2 else ((-v, u),):
                s = [(x * m + y * n) / size for x, y in p]
                t = [(x * m + y * n) / size for x, y in q]
                far = max(min(s) - max(t), min(t) - max(s))
                best = far if best is None else max(best, far)
    if best is None or best > 0:
        best = min(_to_edges(p, q), _to_edges(q, p))
    return best - a.radius - b.radius


def _to_edges(points, poly) -> float:
    edges = list(zip(poly, [*poly[1:], poly[0]], strict=True))
    return min(_to_line(at, *edge) for at in points for edge in edges)


def _to_line(at, a, b) -> float:
    u, v = b[0] - a[0], b[1] - a[1]
    long = u * u + v * v
    k = min(1.0, max(0.0, ((at[0] - a[0]) * u + (at[1] - a[1]) * v) / long)) if long else 0.0
    return math.hypot(at[0] - a[0] - k * u, at[1] - a[1] - k * v)


def clash(a: Drawn, at_a, b: Drawn, at_b, need, widest: float = 0.0) -> tuple[float, str]:
    """How far two parts of one side are in each other as KiCad sees it, and with what; ``(0.0,
    "")`` when it has nothing to say. ``at_a`` and ``at_b``: x, y and the turn. ``need(pad of a,
    pad of b)``: the clearance of their nets, ``widest`` at most, or ``None`` where KiCad does not
    compare the two."""
    room = max(a.own, b.own, widest)
    if gap(rect(a.box).at(*at_a), rect(b.box).at(*at_b)) > room:
        return 0.0, ""
    (ca, ba, da), (cb, bb, db) = (
        [[s.at(*at) for s in some] for some in (d.courts, d.backs, d.drills)]
        for d, at in ((a, at_a), (b, at_b))
    )
    worst = (0.0, "")
    for p, q, what in (
        *((p, q, "courtyards") for us, them in ((ca, cb), (ba, bb)) for p in us for q in them),
        *((p, q, "a hole in a courtyard") for p in da for q in (*cb, *bb)),
        *((p, q, "a hole in a courtyard") for p in (*ca, *ba) for q in db),
    ):
        deep = -gap(p, q)
        if deep > COURTYARDS_MM:
            worst = max(worst, (deep, what))
    theirs = [(n, s := n.shape.at(*at_b), s.box) for n in b.lands]
    for m in a.lands:
        p = m.shape.at(*at_a)
        x0, y0, x1, y1 = p.box
        for n, q, (u0, v0, u1, v1) in theirs:
            if u0 - x1 > room or x0 - u1 > room or v0 - y1 > room or y0 - v1 > room:
                continue
            if not ((m.here and n.here) or (m.behind and n.behind)):
                continue
            if (asked := need(m.num, n.num)) is None:
                continue
            far = gap(p, q)
            short = max(asked, m.own, n.own) - far
            if short > DUST_MM:
                worst = max(worst, (short, "copper" if far < 0 else "copper and its clearance"))
    return worst


def as_box(box: Rect, pads) -> Drawn:
    """A footprint of the catalog, whose courtyard is written as its box."""
    lands = [
        Land(q.num, rect((q.x - q.w / 2, q.y - q.h / 2, q.x + q.w / 2, q.y + q.h / 2)), *on, 0.0)
        for q in pads
        for on in ((True, q.through),)
    ]
    return Drawn([rect(box)], [], lands, [])


def as_drawn(bp) -> Drawn:
    """A part read from a board or from a library (:class:`~..placement_board.BoardPart`)."""
    here, there = ("B", "F") if bp.side == "B" else ("F", "B")
    lands = [_land(bp, q, here, there) for q in bp.pads]
    lands += [
        Land("", Shape(piece), layer == f"{here}.Cu", layer == f"{there}.Cu", 0.0)
        for layer, p in bp.copper_art_local
        for piece in polygon_pieces(p)
    ]
    courts, backs = (bp.courtyard_by_side.get(s) or [] for s in (here, there))
    return Drawn(
        [Shape(list(map(tuple, p))) for p in courts],
        [Shape(list(map(tuple, p))) for p in backs],
        [n for n in lands if n.here or n.behind],
        [_drill(q) for q in bp.pads if q.drill_mm > 0],
    )


def _land(bp, q, here, there) -> Land:
    x, y = q.copper_local_at
    (w, h), radius, turn = q.local_size, q.radius, 0.0
    kind = str(q.node[3]) if q.node and len(q.node) > 3 else ""
    if q.node and kind in ("rect", "roundrect", "oval", "circle"):
        # the box of a pad that lies askew is larger than the pad
        askew = _parse_at(q.node)[2] - bp.rot
        size = sexpr.first(q.node, "size")
        if abs(askew / 90 - round(askew / 90)) > 1e-6 and size is not None:
            w, h, turn = _num(size[1]), _num(size[2]), askew
            ratio = _num(sexpr.value_of(q.node, "roundrect_rratio", 0.0) or 0.0)
            ratio = {"rect": 0.0, "roundrect": ratio}.get(kind, 0.5)
            radius = ratio * min(w, h)
    bare = q.kind == "np_thru_hole" and max(q.local_size) <= q.drill_mm + 1e-6
    on = [bare or not {"*.Cu", f"{s}.Cu"}.isdisjoint(q.layers) for s in (here, there)]
    own = max(q.own_clearance_mm or 0.0, HOLE_MM if bare else 0.0)
    if bare:
        return Land("", _drill(q), *on, own)
    return Land(q.num, _bar(w / 2 - radius, h / 2 - radius, radius).at(x, y, turn), *on, own)


def _bar(a: float, b: float, radius: float) -> Shape:
    """The rectangle ``2 a`` by ``2 b`` round the origin, a line or a point where one is 0."""
    a, b = max(a, 0.0), max(b, 0.0)
    if min(a, b) < 1e-9:
        ends = [(-a, -b), (a, b)] if max(a, b) > 1e-9 else [(0.0, 0.0)]
        return Shape(ends, radius)
    return Shape([(-a, -b), (a, -b), (a, b), (-a, b)], radius)


def _drill(q) -> Shape:
    (x, y), (a, b) = q.local_at, q.slot_local
    ends = [(x - a, y - b), (x + a, y + b)] if math.hypot(a, b) > 1e-9 else [(x, y)]
    return Shape(ends, q.drill_mm / 2 - math.hypot(a, b))
