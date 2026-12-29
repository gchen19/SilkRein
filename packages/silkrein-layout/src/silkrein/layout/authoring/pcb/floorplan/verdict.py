"""The parts of a placed circuit in the shapes the floorplan placed them by, for the checks that
judge it afterwards. The default placer's checks take one box per part, with room for its
reference: by that box a placement of real shapes would be refused where KiCad accepts it.
"""

from __future__ import annotations

from .shapes import Rect, around, clash, turned
from .spec_part import part_of

#: KiCad reports two courtyards from this depth on.
DEPTH_MM = 0.01
#: Copper of two parts nearer than twice this is for the build to judge by its clearance rules.
NEAR_MM = 0.23


def by_shape(circuit, report) -> Placed | None:
    """For a circuit the floorplan placed, as its ``report`` says; ``None`` for any other."""
    if (report or {}).get("strategy") != "floorplan":
        return None
    return Placed(circuit.parts)


class Placed:
    """``overlaps``: the pairs the placer could not part; all other pairs are apart, except for
    those in ``locked``, which it was told to leave where they are."""

    def __init__(self, parts, positions=None, rotations=None, overlaps=(), locked=()):
        self.part, self.at = {}, {}
        for spec in parts:
            turn = spec.pcb_rotation_deg if spec.pcb_rotation_deg is not None else spec.rotation_deg
            x, y = (positions or {}).get(spec.ref) or spec.pcb_at_mm or spec.at_mm
            self.part[spec.ref] = part_of(spec)
            self.at[spec.ref] = (x, y, (rotations or {}).get(spec.ref, turn))
        self.stuck = {frozenset(pair[:2]) for pair in overlaps}
        self.locked = frozenset(locked)

    def rects(self, ref: str) -> list[Rect]:
        """What the part takes of its side, on the board."""
        x, y, turn = self.at[ref]
        return [
            (x + a, y + b, x + c, y + d)
            for a, b, c, d in (turned(r, turn) for r in self.part[ref].solids)
        ]

    def box(self, ref: str) -> Rect:
        return around([p for r in self.rects(ref) for p in (r[:2], r[2:])])

    def apart(self, a: str, b: str) -> bool:
        """Whether two parts whose boxes overlap are clear of each other all the same."""
        if not {a, b} <= self.locked:
            return frozenset((a, b)) not in self.stuck
        deep = clash(self.part[a].drawn, self.at[a], self.part[b].drawn, self.at[b], NEAR_MM)
        return deep <= DEPTH_MM
