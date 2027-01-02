"""The parts of a placed circuit as KiCad compares them, for the checks that judge a placement of
the floorplan. The default placer's checks take one box per part, with room for its reference: by
that box a placement of real shapes would be refused where KiCad accepts it.
"""

from __future__ import annotations

import math
from copy import copy
from dataclasses import replace
from functools import cache, cached_property
from itertools import combinations

from silkrein.parts.authoring.symbol_text import symbol_snapshot

from .. import clearance_rules
from ..board_walls import hole_name
from ..drawn_courtyards import curve_reach
from ..footprint_geom import aabb_overlap_area, catalog_entry
from ..keepout_field import AREA, HOLE, box_depth
from ..outline_fit import _BUILD_FATAL
from .drawn import (
    CLEARANCE,
    COPPER,
    COURTS,
    DRILL_MM,
    DUST_MM,
    HOLES,
    LANDS,
    Shape,
    clash,
    gap,
)
from .shapes import Rect, around, turned
from .spec_part import part_of

#: What touches is not in it: a position has 0.0001 mm, an outline 0.001.
TOUCH_MM = 1e-3
#: As :func:`~..outline_fit.placement_collisions` names them.
KINDS = {
    COURTS: "courtyards_overlap",
    HOLES: "courtyards_overlap",
    COPPER: "pads_short",
    CLEARANCE: "pads_clearance",
    LANDS: "pads_overlap",
}


def by_shape(circuit, rules=None) -> Placed | None:
    """For a circuit whose spec has a ``placement`` block, or that was placed by one; ``None`` for
    any other. ``rules``: the :class:`~..clearance_rules.ClearanceRules` the board is held to."""
    if not circuit.by_shape and circuit.placement is None:
        return None
    return Placed(circuit, rules=rules)


def _depth(shapes, obstacle) -> float:
    pieces = [Shape(p.poly or _corners(p.box), obstacle.margin) for p in obstacle.pieces]
    deep = max((-gap(s, piece) for s in shapes for piece in pieces), default=0.0)
    return deep if deep > TOUCH_MM else 0.0


class Courtyards:
    """The ``parts`` by the courtyards they draw and nothing else, as KiCad holds them against a
    rule area that bars footprints: not their pads and holes, and no part that draws none."""

    def __init__(self, parts, positions, rotations):
        self.own, self.both = {}, {}
        with symbol_snapshot():
            for p in parts:
                one, at = part_of(p).drawn, (*positions[p.ref], rotations[p.ref])
                own, backs = (
                    [(s.at(*at), s.at(*at).box) for s in shapes]
                    for shapes in ((*one.courts, *one.filled), (*one.backs, *one.filled_back))
                )
                self.own[p.ref], self.both[p.ref] = own, own + backs

    def depth_in(self, ref: str, obstacle) -> float:
        """As :meth:`Placed.depth_in`."""
        mine = self.both[ref] if len(obstacle.sides) > 1 else self.own[ref]
        return _depth([s for s, box in mine if box_depth(box, obstacle.box) > 0], obstacle)


def drawn_in(circuit, positions, rotations):
    """``(ref, obstacle)``: how deep the part is in it as drawn, its pads, holes and courtyard.
    A curve is cut into chords here, and one this near to the area is in it."""
    rules = cache(lambda: clearance_rules.from_circuit(circuit))

    @cache
    def placed(ref):
        with symbol_snapshot():
            parts = [p for p in circuit.parts if p.ref == ref][-1:]
            source = (catalog_entry(parts[0]) or {}).get("library_source_text")
            one = Placed(replace(circuit, parts=parts), positions, rotations, rules=rules())
            return one, curve_reach(source) if source else 0.0

    def inside(ref, obstacle):
        shapes, curve = placed(ref)
        return shapes.depth_in(ref, obstacle._replace(kind=AREA, margin=curve))

    return inside


class Placed:
    """``stuck``: the pairs the placer could not part, ``(ref, ref, ...)``; ``rules``: the
    clearances, those the build writes when not given."""

    def __init__(self, circuit, positions=None, rotations=None, stuck=(), rules=None):
        self.part, self.at = {}, {}
        net_of = {(ref, str(pad)): n.name for n in circuit.nets for ref, pad in n.nodes}
        for spec in circuit.parts:
            turn = spec.pcb_rotation_deg if spec.pcb_rotation_deg is not None else spec.rotation_deg
            x, y = (positions or {}).get(spec.ref) or spec.pcb_at_mm or spec.at_mm
            self.part[spec.ref] = part_of(spec, net_of)
            self.at[spec.ref] = (x, y, (rotations or {}).get(spec.ref, turn))
        self.stuck = {frozenset(pair[:2]) for pair in stuck}
        self.nets = {r: {q.num: q.net for q in p.pads} for r, p in self.part.items()}
        self.rules = rules or clearance_rules.from_circuit(circuit)
        self.widest = max(self.rules.min_clearance, *self.rules.classes.values())
        self.drilled = self.rules.hole, self.rules.edge
        self.holes = list(getattr(circuit.board, "mounting_holes", None) or ())
        self._whole: dict[str, list[Shape]] = {}

    def whole(self, ref: str) -> list[Shape]:
        """What the part has on either side of the board."""
        if ref not in self._whole:
            self._whole[ref] = self.part[ref].drawn.whole(self.at[ref])
        return self._whole[ref]

    def box(self, ref: str) -> Rect:
        return tuple(round(v, 4) for v in self.part[ref].drawn.box_at(self.at[ref]))

    def depth_in(self, ref: str, obstacle) -> float:
        """How deep the part is in an :class:`~..keepout_field.Obstacle`; 0.0 when clear."""
        if obstacle.kind == HOLE and self.holes:
            a, b, c, d = obstacle.box  # two holes may have one name, or one place
            there = (a + c) / 2, (b + d) / 2

            def off(hole):
                far = math.dist(hole.at_mm, there)
                return round(far, 3), abs(hole.blocked_diameter_mm - (c - a))

            return self._on_hole(ref, min(self.holes, key=off))
        both = len(obstacle.sides) > 1
        mine = self.whole(ref) if both else self.part[ref].drawn.here(self.at[ref])
        if obstacle.kind == AREA:
            mine = [*mine, *self._filled(ref, both)]
        return _depth(mine, obstacle)

    def _filled(self, ref: str, both: bool) -> list[Shape]:
        """The courtyard with its opening, on its own side or on ``both``, where it is a frame."""
        own = self.part[ref].drawn
        filled = [*own.filled, *(own.filled_back if both else ())]
        return [s.at(*self.at[ref]) for s in filled]

    def _on_hole(self, ref: str, hole) -> float:
        """A mounting hole goes through the board, and copper keeps away from it."""
        there = [tuple(hole.at_mm)]
        whole = Shape(there, hole.blocked_diameter_mm / 2)
        # its keep-out is a rule area, the hole is none
        mine = self._filled(ref, both=True) if hole.has_keepout else ()
        deep = max(-gap(s, whole) for s in (*self.whole(ref), *mine))
        deep = deep if deep > DRILL_MM else 0.0
        drill, ring = (Shape(there, d / 2) for d in (hole.diameter_mm, hole.copper_diameter_mm))
        for land in self.part[ref].drawn.lands:
            shape = land.shape.at(*self.at[ref])
            if not land.bare:
                deep = max(deep, self.rules.hole - gap(shape, drill))
            if ring.radius > drill.radius:
                net = self.nets[ref].get(land.num) or None
                asked = land.ask(*self.drilled) if land.bare else land.own
                asked = asked or self.rules.between(net, None)
                deep = max(deep, asked - gap(shape, ring))
        return deep if deep > TOUCH_MM else 0.0

    def _in_hole(self, ref: str, hole) -> float:
        """How deep a courtyard is in the drill, or copper or a hole in the ring round it."""
        own, there = self.part[ref].drawn, [tuple(hole.at_mm)]
        drill, ring = (Shape(there, d / 2) for d in (hole.diameter_mm, hole.copper_diameter_mm))
        solid = [*(n.shape for n in own.lands), *own.drills]
        pairs = [(s, drill) for s in (*own.courts, *own.backs)] + [(s, ring) for s in solid]
        deep = max((-gap(s.at(*self.at[ref]), h) for s, h in pairs), default=0.0)
        return deep if deep > DRILL_MM else 0.0

    def at_holes(self, touching: bool = False) -> list[dict]:
        """The parts too near to a mounting hole of the board, or in its keep-out; ``touching``:
        only those in the hole itself, or with copper or a hole on its ring."""
        out = []
        for ref in sorted(self.part):
            for n, hole in enumerate(self.holes):
                deep = (self._in_hole if touching else self._on_hole)(ref, hole)
                if deep > 0:
                    row = {"ref": ref, "hole": hole_name(n, hole), "depth_mm": round(deep, 3)}
                    out.append(row)
        return out

    def on_board(self, ref: str, inside, edges) -> bool:
        """Whether all of the part is on the board: ``inside(x, y)`` says it of a point, ``edges``
        are the polygons of the outline and the cutouts."""
        return self._on_board(self._under(ref), inside, edges)

    def art_over(self, ref: str, inside, edges) -> tuple[list[str], list[str]]:
        """The copper of the part that is no pad: what is off the board, and what is over its
        edge."""
        art = [n.shape for n in self.part[ref].drawn.lands if not n.num and not n.bare]
        off, on, over = [], [], False
        for one in [s.at(*self.at[ref]) for s in art]:
            if self._on_board([one], inside, edges):
                on.append(one)
            elif any(inside(*p) for p in one.points) or any(
                gap(one, line) < -TOUCH_MM for line in _lines(edges)
            ):
                on.append(one)
                over = True
            else:
                off.append(one)
        # a circle is many pieces: those beyond the edge are of the copper that crosses it
        for one in on:
            joined = [s for s in off if gap(one, s) <= 0]
            on += joined
            off = [s for s in off if s not in joined]
        return ["drawn copper"] * bool(off), ["drawn copper"] * over

    def _under(self, ref: str) -> list[Shape]:
        return self.part[ref].drawn.whole(self.at[ref], backs=False)

    @staticmethod
    def _on_board(shapes, inside, edges) -> bool:
        if not all(inside(*p) for s in shapes for p in s.points):
            return False
        return all(gap(s, line) >= -TOUCH_MM for s in shapes for line in _lines(edges))

    def apart(self, a: str, b: str) -> bool:
        """Whether KiCad has nothing to say of the two, by the clearances of this board, and they
        do not stand on the same lands."""
        return self._clash(a, b)[0] <= DUST_MM

    def touch(self, a: str, b: str) -> bool:
        """Whether the two are in each other, or on the same lands, whatever the clearances."""
        one, two = self.part[a], self.part[b]
        same = one.side == two.side
        his = two.drawn.plain if same else two.drawn.plain.other

        def need(m, n):
            net = self.nets[a].get(m)
            return None if net and net == self.nets[b].get(n) else 0.0

        plain = {"lands": same, "drilled": (0.0, 0.0)}
        return clash(one.drawn.plain, self.at[a], his, self.at[b], need, **plain)[0] > DUST_MM

    def _clash(self, a: str, b: str) -> tuple[float, str]:
        ours, theirs = self.nets[a], self.nets[b]

        def need(m, n):
            one, other = ours.get(m) or None, theirs.get(n) or None
            return None if one and one == other else self.rules.between(one, other)

        rules = self.widest, self.rules.min_clearance
        one, two = self.part[a], self.part[b]
        same = one.side == two.side
        his = two.drawn if same else two.drawn.other

        def live(m, n):
            return bool(ours.get(m) and theirs.get(n))

        more = {"lands": same, "live": live, "drilled": self.drilled}
        return clash(one.drawn, self.at[a], his, self.at[b], need, *rules, **more)

    @cached_property
    def met(self) -> list[tuple[str, str]]:
        """All pairs that are not :meth:`apart`."""
        return [pair for pair in combinations(sorted(self.part), 2) if not self.apart(*pair)]

    @cached_property
    def faults(self) -> int:
        """How many pairs are not :meth:`apart`, and parts too near to a mounting hole."""
        return len(self.met) + len(self.at_holes())

    def short_of_room(self, hole: float, fixed=()) -> frozenset:
        """The refs and the numbers of the mounting holes where only a clearance of a hole wider
        than ``hole`` is broken, and not between ``fixed`` ones."""
        other = copy(self)
        other.rules = replace(self.rules, hole=hole)
        other.drilled = hole, self.rules.edge
        pairs = [p for p in self.met if not set(p) <= set(fixed) and other.apart(*p)]
        free = [r for r in self.part if r not in fixed]
        holes = {
            n
            for n, one in enumerate(self.holes)
            if any(self._on_hole(r, one) > 0 and not other._on_hole(r, one) for r in free)
        }
        return frozenset(r for p in pairs for r in p) | holes

    def collisions(self, pairs, known=()) -> list[dict]:
        """Those of ``pairs`` that are not apart, as the rows ``known`` of
        :func:`~..outline_fit.placement_collisions` where it saw them too: by their kind, unless
        that lets a build pass which the shapes fail (#1207)."""
        rows = {frozenset(row["refs"]): row for row in known}
        out = []
        for a, b in pairs:
            deep, what = self._clash(a, b)
            if deep > DUST_MM:
                mine = {"refs": [a, b], "kind": KINDS[what], "pads": [], "depth_mm": round(deep, 3)}
                seen = rows.get(frozenset((a, b)), mine)
                if mine["kind"] in _BUILD_FATAL and seen["kind"] not in _BUILD_FATAL:
                    seen = {**mine, **seen, "kind": mine["kind"]}
                elif what in (CLEARANCE, LANDS) and seen["kind"] == KINDS[COURTS]:
                    seen = mine  # a courtyard counts before these: it is not in the other
                out.append(seen)
        return out

    def overlap(self, a: str, b: str, least: float = 0.0) -> float:
        """The area two parts share by the room the placer gives them, ``least`` at least, for a
        pair it could not part or KiCad would report; 0.0 for all others."""
        if frozenset((a, b)) not in self.stuck and self.apart(a, b):
            return 0.0
        return max(least, aabb_overlap_area(self._room(a), self._room(b)))

    def _room(self, ref: str) -> Rect:
        x, y, turn = self.at[ref]
        rects = [turned(r, turn) for r in self.part[ref].solids]
        a, b, c, d = around([p for r in rects for p in (r[:2], r[2:])])
        return x + a, y + b, x + c, y + d


def _lines(edges) -> list[Shape]:
    return [Shape([a, b]) for p in edges for a, b in zip(p, [*p[1:], p[0]], strict=True)]


def _corners(r: Rect) -> list:
    return [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]
