"""What KiCad compares of two parts, and how it compares them.

The placer keeps parts apart with room to spare, by a few rectangles each (:mod:`.shapes`). Whether
two parts may stay where somebody put them, and whether a finished placement is legal, is asked
here: courtyards of either side, holes in a courtyard, and copper of two nets nearer than its
clearance. A round courtyard is a polygon of 36 sides, as ``check_placement`` has it: KiCad may
report two circles of 5 mm radius that this finds 0.02 mm apart. Copper lines of two footprints in
each other are a short here; KiCad has nothing to say of them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from functools import cached_property
from itertools import pairwise
from typing import NamedTuple

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import _num, _parse_at
from silkrein.parts.authoring.pcb.back_side import mirror_points

from ..clearance_rules import KICAD_DEFAULT_EDGE_MM, KICAD_DEFAULT_HOLE_MM
from ..courtyard_outline import polygon_pieces
from ..footprint_geom import _rotate2
from ..outline_fit import _COURTYARD_EPS_MM as COURTYARDS_MM
from .shapes import Rect, around

#: What KiCad keeps between a hole and the copper of others, and between a slot without a plating
#: and that copper, where the board has no rule of its own: such a slot is an edge to it.
HOLE_MM, EDGE_MM = KICAD_DEFAULT_HOLE_MM, KICAD_DEFAULT_EDGE_MM
#: The names of both outer layers in one.
THROUGH = ("*.Cu", "F&B.Cu")
#: A hole may be this deep in a courtyard.
DRILL_MM = 0.00505
#: Less than this is the rounding of a position.
DUST_MM = 1e-4


#: What :func:`clash` finds two parts to meet with.
COURTS, HOLES = "courtyards", "a hole in a courtyard"
COPPER, CLEARANCE, LANDS = "copper", "copper and its clearance", "the same lands"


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
    own: float  # the clearance it asks for itself, 0.0 for none
    bare: bool = False  # a hole without copper
    hole: Shape | None = None  # the drill of one with copper
    slot: bool = False  # its drill is a slot without a plating

    def ask(self, hole: float, edge: float) -> float:
        """What copper of others keeps from its drill, 0.0 when it has none, by the board's
        clearance of a hole and of an edge."""
        least = max(hole, edge) if self.slot else hole
        return max(self.own, least) if self.bare or self.hole else 0.0

    def box_at(self, at) -> Rect:
        shape = self.shape.at(*at)
        return _round([shape, self.hole.at(*at)]) if self.hole else shape.box


@dataclass
class Drawn:
    """In the frame of the footprint. ``backs``: the courtyard of the other side. ``filled`` and
    ``filled_back``: the same two with their opening, where they are a frame. KiCad holds that
    against a rule area, and other parts against the frame alone."""

    courts: list[Shape]
    backs: list[Shape]
    lands: list[Land]
    drills: list[Shape]
    filled: list[Shape] = field(default_factory=list)
    filled_back: list[Shape] = field(default_factory=list)

    @cached_property
    def box(self) -> Rect:
        """Round all of it, on either side."""
        every = [*self.courts, *self.backs, *(n.shape for n in self.lands), *self.drills]
        return _round(every)

    @cached_property
    def own(self) -> float:
        return max((n.own for n in self.lands), default=0.0)

    @cached_property
    def other(self) -> Drawn:
        """The same seen from the other side, as a part there meets it."""
        lands = [n._replace(here=n.behind, behind=n.here) for n in self.lands]
        return Drawn(
            self.backs, self.courts, lands, self.drills, self.filled_back, self.filled
        )

    @cached_property
    def plain(self) -> Drawn:
        """The same without the clearances its pads ask for."""
        lands = [n._replace(own=0.0) for n in self.lands]
        return replace(self, lands=lands)

    def mirrored(self) -> Drawn:
        """As the board file has it on the back (:mod:`silkrein.parts.authoring.pcb.back_side`)."""
        lands = [
            n._replace(shape=_mirror(n.shape), hole=n.hole and _mirror(n.hole)) for n in self.lands
        ]
        courts, backs, *rest = (
            list(map(_mirror, x))
            for x in (self.courts, self.backs, self.drills, self.filled, self.filled_back)
        )
        return Drawn(courts, backs, lands, *rest)

    def here(self, at) -> list[Shape]:
        """What it has on its own side, on the board; all it has when that is nothing."""
        lands = [n.shape for n in self.lands if n.here]
        mine = [*self.courts, *lands, *self.drills]
        return [s.at(*at) for s in mine] or self.whole(at)

    def whole(self, at, backs=True) -> list[Shape]:
        """What it has on either side, on the board; without ``backs`` what the board has to be
        under: a courtyard of the other side may hang over its edge."""
        every = [*self.courts, *(n.shape for n in self.lands), *self.drills]
        every += self.backs if backs or not every else []
        return [s.at(*at) for s in every or [Shape([(0.0, 0.0)])]]

    def box_at(self, at) -> Rect:
        return _round(self.whole(at, backs=False))


def _mirror(s: Shape) -> Shape:
    return Shape(mirror_points(s.points), s.radius)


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


def _wanted(m: Land, n: Land, asked: float, least: float, drilled) -> float:
    if m.bare or n.bare:
        # two holes: KiCad has no rule for them, but they may not be one
        return 0.0 if m.bare and n.bare else (m if m.bare else n).ask(*drilled)
    # what a pad asks for itself is in place of the rule of its net, also when it is less
    return max(m.own, n.own, least) if m.own or n.own else asked


def _from_hole(m: Land, at, n: Land, copper: Shape, drilled) -> float:
    if not m.hole or n.bare:
        return 0.0
    return max(m.ask(*drilled), n.own) - gap(m.hole.at(*at), copper)


def clash(
    a: Drawn,
    at_a,
    b: Drawn,
    at_b,
    need,
    widest: float = 0.0,
    least: float = 0.0,
    lands=False,
    live=None,
    drilled=(HOLE_MM, EDGE_MM),
) -> tuple[float, str]:
    """How far two parts of one side are in each other as KiCad sees it, and with what: a clearance
    only when there is nothing worse; ``(0.0, "")`` when it has nothing to say. ``at_a`` and
    ``at_b``: x, y and the turn. ``need(pad of a, pad of b)``: the clearance of their nets,
    ``widest`` at most, or ``None`` for one net, whose copper may touch; ``least``: the one of the
    whole board. ``lands``: tell also of two parts on the same lands, which KiCad does not see where
    one of them draws no courtyard. ``live(pad of a, pad of b)``: whether both have a net, without
    which it is no short to KiCad. ``drilled``: what the board keeps from a hole and an edge."""
    room = max(a.own, b.own, widest, *drilled)
    if gap(rect(a.box).at(*at_a), rect(b.box).at(*at_b)) > room:
        return 0.0, ""
    (ca, ba, da), (cb, bb, db) = (
        [[s.at(*at) for s in some] for some in (d.courts, d.backs, d.drills)]
        for d, at in ((a, at_a), (b, at_b))
    )
    worst = (0, 0.0, "")
    for p, q, what, least_deep in (
        *((p, q, COURTS, COURTYARDS_MM) for u, v in ((ca, cb), (ba, bb)) for p in u for q in v),
        *((p, q, HOLES, DRILL_MM) for p in da for q in (*cb, *bb)),
        *((p, q, HOLES, DRILL_MM) for p in (*ca, *ba) for q in db),
    ):
        deep = -gap(p, q)
        if deep > least_deep:
            worst = max(worst, (2, deep, what))
    theirs = [(n, n.shape.at(*at_b), n.box_at(at_b)) for n in b.lands]
    for m in a.lands:
        p = m.shape.at(*at_a)
        x0, y0, x1, y1 = m.box_at(at_a)
        for n, q, (u0, v0, u1, v1) in theirs:
            if u0 - x1 > room or x0 - u1 > room or v0 - y1 > room or y0 - v1 > room:
                continue
            meet = (m.here and n.here) or (m.behind and n.behind)
            if not (meet or m.hole or n.hole):
                continue
            if (asked := need(m.num, n.num)) is None:
                bare = lands and meet and not (a.courts and b.courts)
                if bare and (deep := -gap(p, q)) > DUST_MM:
                    worst = max(worst, (0, deep, LANDS))
                continue
            far = gap(p, q)
            short = _wanted(m, n, asked, least, drilled) - far if meet else 0.0
            # a drill goes through both sides, and may be nearer to the edge of its pad than what
            # copper keeps from it
            holes = _from_hole(m, at_a, n, q, drilled), _from_hole(n, at_b, m, p, drilled)
            short = max(short, *holes)
            if short > DUST_MM:
                touch = bool(far < 0 and m.num and n.num and (not live or live(m.num, n.num)))
                worst = max(worst, (1 + touch, short, COPPER if touch else CLEARANCE))
    return worst[1:]


def as_box(box: Rect, pads, cores, meta) -> Drawn:
    """A footprint of the catalog, whose courtyard is written as its box. ``cores``: its pads as
    :func:`~..pad_clash.pad_shapes_world` has them; ``meta``: the catalog's ``pad_meta``."""
    lands, drills = [], []
    for q, (num, core, radius) in zip(pads, cores, strict=True):
        shape = rect((q.x - q.w / 2, q.y - q.h / 2, q.x + q.w / 2, q.y + q.h / 2))
        if isinstance(core, tuple):
            shape = _bar(core[2], core[3], radius).at(core[0], core[1], core[4])
        drill = (meta.get(num) or {}).get("drill_mm")
        hole = Shape([(q.x, q.y)], drill / 2) if q.through and drill else None
        lands.append(Land(q.num, shape, True, q.through, 0.0, hole=hole))
        drills += [hole] if hole else []
    return Drawn([rect(box)], [], lands, drills)


def as_drawn(bp) -> Drawn:
    """A part read from a board or from a library (:class:`~..placement_board.BoardPart`)."""
    here, there = ("B", "F") if bp.side == "B" else ("F", "B")
    lands = [_land(bp, q, here, there) for q in bp.pads]
    lands += [
        Land("", Shape(piece, half), layer == f"{here}.Cu", layer == f"{there}.Cu", 0.0)
        for layer, p, half in bp.copper_art_local
        for piece in (polygon_pieces(p) if len(p) > 2 else [p])
    ]
    whole, frames = bp.courtyard_by_side, bp.courtyard_frames
    courts, backs, filled, filled_back = (
        [Shape(list(map(tuple, p))) for p in pieces or ()]
        for pieces in (
            *(frames.get(s) or whole.get(s) for s in (here, there)),
            *(s in frames and whole[s] for s in (here, there)),
        )
    )
    return Drawn(
        courts,
        backs,
        [n for n in lands if n.here or n.behind],
        [_drill(q) for q in bp.pads if q.drill_mm > 0],
        filled,
        filled_back,
    )


def _land(bp, q, here, there) -> Land:
    x, y = q.copper_local_at
    (w, h), radius, turn, corners = q.local_size, q.radius, 0.0, None
    kind = str(q.node[3]) if q.node and len(q.node) > 3 else ""
    size = sexpr.first(q.node, "size") if q.node else None
    bare = is_bare(q)
    if size is not None and kind in ("rect", "roundrect", "oval", "circle", "trapezoid"):
        turned = _parse_at(q.node)[2]
        askew = turned - bp.rot
        delta = sexpr.first(q.node, "rect_delta") if kind == "trapezoid" else None
        if delta is not None:
            u, v = _num(size[1]) / 2, _num(size[2]) / 2
            a, b = _num(delta[2]) / 2, _num(delta[1]) / 2
            corners = [(-u - a, v + b), (u + a, v - b), (u - a, -v + b), (-u + a, -v - b)]
            turn = askew
        # the box of a pad that lies askew is larger than the pad
        elif any(abs(a / 90 - round(a / 90)) > 1e-6 for a in (askew, turned)):
            w, h, turn = _num(size[1]), _num(size[2]), askew
            ratio = _num(sexpr.value_of(q.node, "roundrect_rratio", 0.0) or 0.0)
            ratio = {"rect": 0.0, "roundrect": ratio}.get(kind, 0.5)
            radius = ratio * min(w, h)
    on = [bare or not {*THROUGH, f"{s}.Cu"}.isdisjoint(q.layers) for s in (here, there)]
    own = q.own_clearance_mm or 0.0
    if bare:
        return Land("", _drill(q), *on, own, True, slot=is_slot(q))
    shape = Shape(corners) if corners else _bar(w / 2 - radius, h / 2 - radius, radius)
    hole = _drill(q) if q.drill_mm > 0 else None
    if hole and q.kind == "thru_hole":
        on = [True, True]  # KiCad compares its ring on both sides, wherever that is drawn
    return Land(q.num, shape.at(x, y, turn), *on, own, hole=hole, slot=is_slot(q))


def is_slot(q) -> bool:
    """Whether the hole of a pad is a slot without a plating, which is an edge to KiCad."""
    return q.kind == "np_thru_hole" and math.hypot(*q.slot_local) > 1e-9


def ring_of(q) -> float:
    """How far the copper of a pad reaches round its hole on every side, 0.0 where that is not
    plain: round a slot, or beside a hole that is not in the middle."""
    size = sexpr.first(q.node, "size") if q.node else None
    if size is None or math.hypot(*q.slot_local) or math.dist(q.local_at, q.copper_local_at) > 1e-6:
        return 0.0
    return max(0.0, (min(map(_num, size[1:3])) - q.drill_mm) / 2)


def is_bare(q) -> bool:
    """Whether a pad of a board or a library is a hole without copper."""
    size = sexpr.first(q.node, "size") if q.node else None
    # as it is written: the box of a round one that is turned is larger
    short, long = sorted(map(_num, size[1:3]) if size is not None else q.local_size)
    narrow = q.drill_mm - 2 * math.hypot(*q.slot_local)
    if q.node and str(q.node[3]) not in ("circle", "oval"):
        long = math.hypot(short, long)  # its corners
    if q.kind != "np_thru_hole" or math.dist(q.local_at, q.copper_local_at) > 1e-6:
        return False
    return short <= narrow + 1e-6 and long <= q.drill_mm + 1e-6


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
