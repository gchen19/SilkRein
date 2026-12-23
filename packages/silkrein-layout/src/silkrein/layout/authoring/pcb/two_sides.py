"""Which parts may lie over each other because they are on opposite sides (#634).

A surface-mount part takes room on its own side only, so one on ``B.Cu`` may lie
under one on ``F.Cu``: KiCad compares courtyards per side and nothing collides.
Until #634 the placer compared every pair of parts. Moving half the parts of a
board to the back freed no room on the front, and an overlap across the board
counted as a courtyard overlap in the score.

* :func:`side_map` says which refs of a placement never meet. The legalizer, the
  grid-snap repair, the pad-short / clearance / envelope guards, the refine and
  the score ask it before they compare two parts.
* :func:`pack_by_side` packs the interior parts of each side on their own, both
  from the same corner.

A part with any drilled pad takes BOTH sides: its leads come out on the other
one. Its whole envelope is kept there, which is more than the leads need.

Three opt-in arrangers still keep parts clear of the other side as well: the
force-directed global placement, the pin-order arrangement round a hub and the
half-bridge cluster. That costs room, never legality.

A board whose parts all share a side has no :class:`SideMap` (``None``), and its
placement does not change.
"""
from __future__ import annotations

from silkrein.parts.authoring.pcb.back_side import is_back

from . import footprint_geom as geom

BOTH = frozenset("FB")


def sides_taken(part, back: bool | None = None) -> frozenset:
    """The sides ``part`` takes room on. ``back`` overrides the side it is on; a
    footprint the catalog does not know is taken to have leads."""
    try:
        drilled = geom._is_through_hole(geom.catalog_entry(part))
    except KeyError:
        drilled = True
    if drilled:
        return BOTH
    return frozenset("B" if (is_back(part) if back is None else back) else "F")


class SideMap:
    """``apart(a, b)``: do the parts ``a`` and ``b`` share no side? A ref it does
    not know shares every side."""

    def __init__(self, sides: dict[str, frozenset]):
        self.sides = sides

    def apart(self, a: str, b: str) -> bool:
        return self.sides.get(a, BOTH).isdisjoint(self.sides.get(b, BOTH))


def side_map(parts, back_refs=None) -> SideMap | None:
    """The :class:`SideMap` of ``parts``, or ``None`` when every two of them share a
    side. ``back_refs``, when given, says which are on the back; otherwise each
    part's own ``layer`` does."""
    def on_back(p) -> bool:
        return is_back(p) if back_refs is None else p.ref in back_refs

    if len({on_back(p) for p in parts}) < 2:
        return None
    sides = {p.ref: sides_taken(p, on_back(p)) for p in parts}
    taken = set(sides.values())
    return SideMap(sides) if {frozenset("F"), frozenset("B")} <= taken else None


def in_the_way(positions: dict, movers, by_ref: dict) -> dict:
    """``positions`` without the parts that share no side with any of ``movers``:
    what a pass that seats ``movers`` has to keep them clear of. ``positions``
    itself when everything is on one side."""
    sides = side_map([by_ref[r] for r in positions if r in by_ref])
    if sides is None:
        return positions
    return {r: at for r, at in positions.items()
            if not all(sides.apart(r, m) for m in movers)}


def back_refs(parts) -> frozenset:
    """The refs of ``parts`` that are on the back."""
    return frozenset(p.ref for p in parts if is_back(p))


def pack_by_side(pack_interior, cfg, *, clusters, order, by_ref, **kw):
    """``pack_interior`` (the cascade's ``_pack_interior``) for each side.

    Parts that take the front (all through-hole ones too) are packed as before,
    then the back-only parts, their clusters in the same order, from the same
    corner. The answer has ``pack_interior``'s shape: a cluster with parts on both
    sides is one entry holding all their centres."""
    back = {r for refs in clusters.values() for r in refs
            if sides_taken(by_ref[r]) == frozenset("B")}
    parted = [{n: [r for r in refs if (r in back) is under] for n, refs in clusters.items()}
              for under in (False, True)]
    if not (any(parted[0].values()) and any(parted[1].values())):
        return pack_interior(cfg, clusters=clusters, order=order, **kw)
    (packed, origins, dims), (b_packed, b_origins, b_dims) = (
        pack_interior(cfg, clusters={n: refs for n, refs in side.items() if refs},
                      order=[n for n in order if side[n]], **kw) for side in parted)
    for name, (centres, size) in b_packed.items():
        if name not in packed:
            packed[name], origins[name] = (centres, size), b_origins[name]
            continue
        dx, dy = (b - f for b, f in zip(b_origins[name], origins[name], strict=True))
        front, (w, h) = packed[name]
        packed[name] = ({**front, **{r: (x + dx, y + dy) for r, (x, y) in centres.items()}},
                        (max(w, size[0] + dx), max(h, size[1] + dy)))
    return packed, origins, (max(dims[0], b_dims[0]), max(dims[1], b_dims[1]))
