"""Which parts may lie over each other because they are on opposite sides (#634).

A surface-mount part takes room on its own side only, so one on ``B.Cu`` may lie
under one on ``F.Cu``: KiCad compares courtyards per side and nothing collides.
Until #634 the placer compared every pair of parts. Moving half the parts of a
board to the back freed no room on the front, and an overlap across the board
counted as a courtyard overlap in the score.

* :func:`side_map` says which refs of a placement never meet. The legalizer, the
  grid-snap repair, the pad-short / clearance / envelope guards, the refine and
  the score ask it before they compare two parts.
* :func:`pack_by_side` packs the interior parts of each side on their own.
* :class:`Packings` has the board placed that way and with all parts packed
  together, and keeps the better of the two finished boards.

A part takes BOTH sides (:func:`sides_taken`) when

* it is there: a drilled pad, numbered or not (a locating peg), a cut-out in the
  board (a reverse-mount LED), or copper or a courtyard on the other side (an
  edge-mount connector); or
* its vias are: a ball array fans out through the board, and an exposed pad takes
  a via field. Only the placer keeps that room; the score does not, because a
  decoupler under a ball grid is a good place for it.

The whole envelope is kept, which is more than leads or pegs need.

Three opt-in arrangers still keep parts clear of the other side as well: the
force-directed global placement, the pin-order arrangement round a hub and the
half-bridge cluster. That costs room, never legality.

A board on which every two parts share a side has no :class:`SideMap` (``None``),
and its placement does not change.
"""
from __future__ import annotations

import warnings
from contextlib import contextmanager
from functools import lru_cache

from silkrein.core import sexpr
from silkrein.parts.authoring.pcb.back_side import is_back

from . import footprint_geom as geom
from .back_side_settle import planned_back_refs

FRONT, BACK, BOTH = frozenset("F"), frozenset("B"), frozenset("FB")


@lru_cache(maxsize=512)
def _reaches_across(source_text: str) -> bool:
    """Does the footprint drawn (front-side) in ``source_text`` have a hole or a
    cut-out in the board, or copper or a courtyard on the back? The catalog entry
    cannot say: it leaves out pads without a number, which is what locating pegs
    are, and pad layers."""
    root = sexpr.loads(source_text)
    for pad in sexpr.find_all(root, "pad"):
        layers = {str(x) for x in (sexpr.first(pad, "layers") or [None])[1:]}
        if str(pad[2]) in ("thru_hole", "np_thru_hole") or layers & {"B.Cu", "*.Cu"}:
            return True
    return any(str(sexpr.value_of(node, "layer")) in ("B.CrtYd", "Edge.Cuts") for node in root
               if isinstance(node, list) and str(node[0]).startswith("fp_"))


def _vias_come_through(cat: dict) -> bool:
    return _array_or_exposed(tuple((str(n), tuple(at), tuple(size))
                                   for n, at, size in cat["pads"]))


@lru_cache(maxsize=512)
def _array_or_exposed(numbered: tuple) -> bool:
    """Are these pads a ball array, or is one an exposed pad (a land over four times
    the usual one)? The rules are ``board_craft``'s."""
    from .board_craft import _thermal, array_geometry
    from .decap_underside import _Pad
    # the largest land of a number: a DFN's exposed pad can share its with small tabs
    pads = {n: _Pad(n, at, size)
            for n, at, size in sorted(numbered, key=lambda p: p[2][0] * p[2][1]) if n}
    lands = list(pads.values())
    return bool(_thermal(lands)) or (len(lands) >= 8 and array_geometry(lands)[2])


def sides_taken(part, back: bool | None = None, *, vias: bool = True) -> frozenset:
    """The sides ``part`` takes room on (module docstring). ``back`` overrides the
    side it is on; ``vias=False`` leaves out the room for its vias. A footprint
    the catalog does not know is taken to have leads."""
    try:
        cat = geom.catalog_entry(part)
    except KeyError:
        return BOTH
    text = cat.get("library_source_text")
    if (geom._is_through_hole(cat) or (text and _reaches_across(text))
            or (vias and _vias_come_through(cat))):
        return BOTH
    return BACK if (is_back(part) if back is None else back) else FRONT


class SideMap:
    """``apart(a, b)``: do the parts ``a`` and ``b`` share no side? A ref it does
    not know shares every side."""

    def __init__(self, sides: dict[str, frozenset]):
        self.sides = sides

    def apart(self, a: str, b: str) -> bool:
        return self.sides.get(a, BOTH).isdisjoint(self.sides.get(b, BOTH))


def side_map(parts, back_refs=None, *, vias: bool = True) -> SideMap | None:
    """The :class:`SideMap` of ``parts``, or ``None`` when every two of them share a
    side. ``back_refs``, when given, says which are on the back; otherwise each
    part's own ``layer`` does. ``vias`` as for :func:`sides_taken`."""
    def on_back(p) -> bool:
        return is_back(p) if back_refs is None else p.ref in back_refs

    if len({on_back(p) for p in parts}) < 2:
        return None
    sides = {p.ref: sides_taken(p, on_back(p), vias=vias) for p in parts}
    return SideMap(sides) if {FRONT, BACK} <= set(sides.values()) else None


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


# --- the interior pack ----------------------------------------------------------


class Packings:
    """The one or two boards ``place_board`` makes of a circuit, and the better one.

    Which pack ends in the better board shows only when the board is done: a
    smaller block can be the taller one, and not go into a requested outline, or
    end larger once the connectors and decouplers are seated. So when
    :func:`pack_by_side` had a block to offer, the cascade runs again with all parts
    packed together. The board with fewer constraint violations, overlaps and
    parts off it is kept, then the one with fewer parts too tall for the enclosure,
    then the smaller one (when no outline was requested), then the lower score.
    Every other board is made once, as before #634.

    Only what the kept board warned about is raised."""

    def __init__(self, circuit, cfg, constraints=None, enclosure=None):
        by_ref = {p.ref: p for p in circuit.parts}
        # an enclosure may turn parts over, so what it leads to is not known yet
        self.two_sided = enclosure is not None or bool(
            back_refs(circuit.parts) | planned_back_refs(cfg, constraints, by_ref))
        self.by_side, self.split = True, False
        self.made: list = []                    # (key, placement, its warnings)

    def boards(self):
        """Yields once per board to make; the caller hands it to :meth:`add`."""
        yield
        if self.split:
            self.by_side = False
            yield

    def pack(self, pack_interior, cfg, **kw):
        """The interior pack of the board being made."""
        whole = pack_interior(cfg, **{k: v for k, v in kw.items() if k != "by_ref"})
        under = pack_by_side(whole, pack_interior, cfg, **kw) if self.by_side else None
        self.split |= under is not None
        return under or whole

    @contextmanager
    def heard(self):
        """Holds back the warnings of the board being made, when there may be two, or
        a further pass that replaces it."""
        self._said: list = []
        if not self.two_sided:
            yield
            return
        with warnings.catch_warnings(record=True) as self._said:
            warnings.simplefilter("always")
            yield

    def add(self, placement, *, fitted: bool) -> None:
        x0, y0, x1, y1 = placement.outline_bbox
        lex = placement.score.lex_tuple()
        too_tall = len((placement.report.get("enclosure") or {}).get("unresolved", ()))
        key = (lex[:3], too_tall, round((x1 - x0) * (y1 - y0), 3) if fitted else 0.0,
               placement.score.acceptance_key())
        self.made.append((key, placement, self._said))

    def best(self):
        _key, placement, said = min(self.made, key=lambda m: m[0])
        for w in said:
            warnings.warn_explicit(w.message, w.category, w.filename, w.lineno)
        return placement


def pack_by_side(whole, pack_interior, cfg, *, clusters, order, by_ref, box_half, **kw):
    """The interior packed with the parts that are only on the back laid under the ones
    that are only on the front, or ``None`` when no two may overlap or that block
    is no smaller than ``whole``, the pack of all parts together.

    The front is packed as if the back-only parts were not there. They then go
    to the first free place from the top left, in the order their own pack
    has them, clear of every part that takes both sides. The answer has the
    shape of ``pack_interior`` (the cascade's ``_pack_interior``)."""
    def pack(groups):
        return pack_interior(cfg, clusters={n: refs for n, refs in groups.items() if refs},
                             order=[n for n in order if groups[n]], box_half=box_half, **kw)

    sides = side_map([by_ref[r] for refs in clusters.values() for r in refs])
    if sides is None:
        return None
    under = {r for r, taken in sides.sides.items() if taken == BACK}
    packed, origins, dims = pack({n: [r for r in refs if r not in under]
                                  for n, refs in clusters.items()})
    b_packed, _b_origins, b_dims = pack({n: [r for r in refs if r in under]
                                         for n, refs in clusters.items()})
    taken = [_box(at, box_half[r], origins[n]) for n, (centres, _size) in packed.items()
             for r, at in centres.items() if sides.sides[r] == BOTH]
    names = [n for n in order if n in b_packed]
    seats = _first_fit([r for n in names for r in b_packed[n][0]], box_half, taken,
                       max(dims[0], b_dims[0]), cfg.cluster_gap_mm)
    for name in names:
        front, (w, h) = packed.get(name, ({}, (0.0, 0.0)))
        ox, oy = origins.setdefault(name, (0.0, 0.0))
        mine = {r: (seats[r][0] - ox, seats[r][1] - oy) for r in b_packed[name][0]}
        packed[name] = ({**front, **mine},
                        (max(w, *(x + box_half[r][0] for r, (x, _y) in mine.items())),
                         max(h, *(y + box_half[r][1] for r, (_x, y) in mine.items()))))
    boxes = [_box(at, box_half[r]) for r, at in seats.items()]
    dims = (max(dims[0], *(b[2] for b in boxes)), max(dims[1], *(b[3] for b in boxes)))
    if dims[0] * dims[1] >= whole[2][0] * whole[2][1]:
        return None
    return packed, origins, dims


def _box(at, half, origin=(0.0, 0.0)):
    x, y = at[0] + origin[0], at[1] + origin[1]
    return (x - half[0], y - half[1], x + half[0], y + half[1])


def _first_fit(refs, half, taken, width: float, gap: float) -> dict:
    """``{ref: centre}``: each part in turn at the topmost, then leftmost place
    inside ``width`` that keeps ``gap`` to the boxes in ``taken`` and to the parts
    before it. A part wider than ``width`` starts at the left edge."""
    boxes, seats = list(taken), {}
    eps = 1e-9
    for ref in refs:
        w, h = 2 * half[ref][0], 2 * half[ref][1]
        for y in sorted({0.0, *(b[3] + gap for b in boxes)}):
            row = [b for b in boxes if b[1] - gap < y + h - eps and y < b[3] + gap - eps]
            x = 0.0
            while (hit := next((b for b in row if b[0] - gap < x + w - eps
                                and x < b[2] + gap - eps), None)) is not None:
                x = hit[2] + gap
            if x + w <= width + eps or not row:
                break
        seats[ref] = (x + w / 2, y + h / 2)
        boxes.append((x, y, x + w, y + h))
    return seats
