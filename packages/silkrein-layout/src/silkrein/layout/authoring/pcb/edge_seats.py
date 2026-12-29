"""#1079: parts pinned to one board edge stand side by side.

A pinned ``edge`` names the edge and not the place along it: without an ``edge_pos``
the part goes to the middle (:func:`.placer_constraints._resolve_edge_anchor`), so two
parts on one edge were put on the same spot. The place is the placer's choice, so it
makes room: such parts become one row, in the order of the spec, about the middle of
the edge, clear of the parts the user did place, of mounting holes and of cutouts.

An edge whose parts are clear of the other locked parts is left as it is, also with one
of them on a hole: :mod:`.placer_keepouts` reports that. A part there is no
room for stays in the middle and is named: it is not where the user put it, so its
overlap counts as parts that do not fit the outline, not as two locked parts colliding
(SR-1968).
"""
from __future__ import annotations

import warnings

from . import footprint_geom as geom
from .connector_edges import EDGES
from .keepout_field import TOL_MM, KeepoutField, box_depth, depth_in, side_of
from .placer_constraints import _explicit_outline_rect, _resolve_constraints
from .placer_keepouts import _Slider

_EPS = 1e-6
#: How far a part moves on at a time past what is in its way.
_STEP_MM = 0.25


def resolve_anchors(p, constraints, board, by_ref, rotations) -> tuple[dict, dict, dict]:
    """``_resolve_constraints`` with the parts pinned to one edge side by side. ``p`` is
    the cascade's pass; its ``edge_full`` gets the parts their edge has no room for."""
    inset = p.cfg.edge_anchor_inset_mm
    locked, soft, regions = _resolve_constraints(
        constraints, board, by_ref, rotations, edge_margin=inset)
    rows = _rows(constraints, locked)
    p.edge_full = frozenset()
    if rows:
        s = _Slider(p.keepouts or KeepoutField(()), by_ref, locked, rotations,
                    _explicit_outline_rect(board), None)
        full = _seat_rows(s, rows, p.cfg, inset)
        p.edge_full = frozenset(r for left in full.values() for r in left)
        if full:
            warnings.warn(_no_room(full), stacklevel=2)
    return locked, soft, regions


def _no_room(full: dict[str, list[str]]) -> str:
    return ("connector edge: no room for "
            + "; ".join(f"{', '.join(refs)} on the {e} edge" for e, refs in full.items())
            + ", beside the other parts pinned there. Give the board more room, or pin "
              "one of them to another edge.")


def _rows(constraints, locked) -> dict[str, list[str]]:
    """Per edge, the parts pinned to it with no place along it."""
    rows: dict[str, list[str]] = {}
    for ref, c in (constraints.fixed.items() if constraints is not None else ()):
        if (ref in locked and c.edge is not None and c.edge_pos is None
                and c.region is None and (c.x_mm is None or c.y_mm is None)):
            rows.setdefault(c.edge, []).append(ref)
    return rows


def _seat_rows(s, rows, cfg, inset: float) -> dict[str, list[str]]:
    """:func:`_spread` every edge. Returns, per edge, the parts there is no room for.

    Two rows can want one corner. When an edge is full that way, the rows are seated
    again with each edge blind to those not seated yet, which then make way for it."""
    start, best = dict(s.positions), None
    for order, blind in ((EDGES, False), (EDGES, True), (EDGES[::-1], True)):
        s.positions.update(start)
        todo, full = [e for e in order if e in rows], {}
        while todo:
            edge = todo.pop(0)
            later = [r for e in todo for r in rows[e]] if blind else []
            if left := _spread(s, edge, rows[edge], cfg, inset, later):
                full[edge] = left
        count = sum(map(len, full.values()))
        if best is None or count < best[0]:
            best = (count, full, dict(s.positions))
        if not count:
            break
    s.positions.update(best[2])
    return best[1]


def _spread(s, edge: str, row: list[str], cfg, inset: float, later=()) -> list[str]:
    """Seat ``row`` along ``edge`` when one of it stands on a locked part, whatever the
    parts in ``later`` stand on. Moves ``s.positions``; returns the parts there is no
    room for."""
    held = {r: at for r, at in s.positions.items() if r not in later}
    if not any(_clash(s, r, held, 2 * geom.COURTYARD_CLEARANCE_MM) for r in row):
        return []
    axis = 0 if edge in ("top", "bottom") else 1
    room = (s.outline[axis] + inset, s.outline[axis + 2] - inset)
    field, best = s.field, {}
    # With the usual room to holes and cutouts and between the parts, else with less.
    for walls in (field.with_margin(inset), field):
        s.field = walls
        for gap in (cfg.cluster_gap_mm, cfg.cluster_gap_mm / 2.0, 0.0):
            if len(best) < len(row):
                best = max(best, _seats(s, row, axis, room, gap, later), key=len)
    s.field = field
    s.positions.update(best)
    return [r for r in row if r not in best]


def _clash(s, ref: str, at: dict, spacing: float = 0.0) -> bool:
    """Is ``ref`` on another part of ``at`` (``{ref: position}``) by more than
    ``spacing``, or one of the two in a rule area of the other's footprint that bars it?"""
    rects = {r: s.rect(r, pos) for r, pos in at.items() if r in s.by_ref}
    if any(o != ref and not s.apart(ref, o) and box_depth(rects[ref], b) > spacing
           for o, b in rects.items()):
        return True
    for ob in s.field.obstacles(s.by_ref, at, s.rotations):
        others = [ref] if ob.owner != ref else [o for o in rects if o != ref]
        if ob.owner and any(side_of(s.by_ref[o]) in ob.sides and depth_in(rects[o], ob) > 0.0
                            for o in others):
            return True
    return False


def _free(s, ref: str, at: dict) -> bool:
    """Is ``ref`` clear of the other parts of ``at``, of the holes, cutouts and areas of
    the board, and inside its outline?"""
    rect, side = s.rect(ref, at[ref]), side_of(s.by_ref[ref])
    return not (s.overhang(rect) > TOL_MM
                or any(side in ob.sides and depth_in(rect, ob) > 0.0 for ob in s.field.fixed)
                or _clash(s, ref, at))


def _seats(s, row: list[str], axis: int, room, gap: float,
           later=()) -> dict[str, tuple]:
    """``{ref: position}`` of ``row`` in its order, ``gap`` apart, between the ends
    ``room``: about the middle, moved on or back past what is in the way, whichever
    moves it less, else packed from the start. A part with no place is left out."""
    rects = {r: s.rect(r) for r in row}
    size = {r: b[axis + 2] - b[axis] for r, b in rects.items()}
    at = (room[0] + room[1] - sum(size.values()) - gap * (len(row) - 1)) / 2.0
    wish = {}
    for r in row:
        wish[r], at = at, at + size[r] + gap

    held = {r: pos for r, pos in s.positions.items() if r not in row and r not in later}

    def pose(ref, start: float) -> tuple:
        pos = list(s.positions[ref])
        pos[axis] += start - rects[ref][axis]
        return tuple(pos)

    def line(order, way: int, wished) -> dict[str, float]:
        starts, last, at = {}, None, dict(held)
        for r in order:
            if way > 0:
                start = max(room[0] if last is None else starts[last] + size[last] + gap,
                            wished.get(r, room[0]))
            else:
                start = min((room[1] if last is None else starts[last] - gap) - size[r],
                            wished.get(r, room[1]))
            while (room[0] - _EPS <= start <= room[1] - size[r] + _EPS
                   and not _free(s, r, {**at, r: pose(r, start)})):
                start += way * _STEP_MM
            if room[0] - _EPS <= start <= room[1] - size[r] + _EPS:
                starts[r], last, at[r] = start, r, pose(r, start)
        return starts

    def rank(starts) -> tuple:
        return len(starts), -sum(abs(v - wish[r]) for r, v in starts.items())

    best = max((line(row, 1, wish), line(row[::-1], -1, wish), line(row, 1, {})), key=rank)
    return {r: pose(r, start) for r, start in best.items()}
