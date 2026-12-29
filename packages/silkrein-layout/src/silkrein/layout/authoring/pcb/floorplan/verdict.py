"""The parts of a placed circuit as KiCad compares them, for the checks that judge a placement of
the floorplan. The default placer's checks take one box per part, with room for its reference: by
that box a placement of real shapes would be refused where KiCad accepts it.
"""

from __future__ import annotations

from ...net_settings import _board_net_settings
from .. import clearance_rules
from ..footprint_geom import aabb_overlap_area
from .drawn import DUST_MM, Shape, clash, gap
from .shapes import Rect, around, turned
from .spec_part import part_of

#: What touches is not in it: a position has 0.0001 mm, an outline 0.001.
TOUCH_MM = 1e-3


def by_shape(circuit) -> Placed | None:
    """For a circuit whose spec has a ``placement`` block, or that was placed by one; ``None`` for
    any other."""
    return Placed(circuit) if circuit.by_shape or circuit.placement is not None else None


class Placed:
    """``stuck``: the pairs the placer could not part, ``(ref, ref, ...)``."""

    def __init__(self, circuit, positions=None, rotations=None, stuck=()):
        self.part, self.at = {}, {}
        net_of = {(ref, str(pad)): n.name for n in circuit.nets for ref, pad in n.nodes}
        for spec in circuit.parts:
            turn = spec.pcb_rotation_deg if spec.pcb_rotation_deg is not None else spec.rotation_deg
            x, y = (positions or {}).get(spec.ref) or spec.pcb_at_mm or spec.at_mm
            self.part[spec.ref] = part_of(spec, net_of)
            self.at[spec.ref] = (x, y, (rotations or {}).get(spec.ref, turn))
        self.stuck = {frozenset(pair[:2]) for pair in stuck}
        self.nets = {r: {q.num: q.net for q in p.pads} for r, p in self.part.items()}
        self.rules = clearance_rules.from_net_settings(_board_net_settings(circuit), source="build")
        self.widest = max(self.rules.min_clearance, *self.rules.classes.values())
        self._here: dict[str, list[Shape]] = {}

    def here(self, ref: str) -> list[Shape]:
        """What the part has on its side of the board."""
        if ref not in self._here:
            self._here[ref] = self.part[ref].drawn.here(self.at[ref])
        return self._here[ref]

    def box(self, ref: str) -> Rect:
        box = around([p for s in self.here(ref) for p in (s.box[:2], s.box[2:])])
        return tuple(round(v, 4) for v in box)

    def depth_in(self, ref: str, obstacle) -> float:
        """How deep the part is in an :class:`~..keepout_field.Obstacle`; 0.0 when clear."""
        deep = max(
            -gap(s, Shape(piece.poly or _corners(piece.box), obstacle.margin))
            for s in self.here(ref)
            for piece in obstacle.pieces
        )
        return deep if deep > TOUCH_MM else 0.0

    def on_board(self, ref: str, inside, edges) -> bool:
        """Whether all of the part is on the board: ``inside(x, y)`` says it of a point, ``edges``
        are the polygons of the outline and the cutouts."""
        shapes = self.here(ref)
        if not all(inside(*p) for s in shapes for p in s.points):
            return False
        lines = [Shape([a, b]) for p in edges for a, b in zip(p, [*p[1:], p[0]], strict=True)]
        return all(gap(s, line) >= -TOUCH_MM for s in shapes for line in lines)

    def apart(self, a: str, b: str) -> bool:
        """Whether KiCad has nothing to say of the two, by the clearances of this board."""
        ours, theirs = self.nets[a], self.nets[b]

        def need(m, n):
            one, other = ours.get(m) or None, theirs.get(n) or None
            # copper of one net may touch for KiCad; :func:`~..outline_fit.placement_collisions`
            # says what it is when two parts share their lands
            return 0.0 if one and one == other else self.rules.between(one, other)

        deep, _ = clash(
            self.part[a].drawn, self.at[a], self.part[b].drawn, self.at[b], need, self.widest
        )
        return deep <= DUST_MM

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


def _corners(r: Rect) -> list:
    return [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]
