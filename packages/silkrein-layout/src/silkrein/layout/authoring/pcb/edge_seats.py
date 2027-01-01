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

A connector whose spec names no edge is on the left one by default only. When that has no
room, :func:`_relieve` sends it to the edge with the most room left (#1170). One that was
told an edge is never moved off it.

:func:`with_edge_connectors` says which parts the spec puts on an edge. An entry of another
source that names no place for such a part adds to that and does not undo it (#1241).
"""
from __future__ import annotations

import warnings
from dataclasses import replace
from pathlib import Path

from silkrein.core.constraints import Constraint, Constraints

from . import footprint_geom as geom
from .connector_edges import EDGES
from .keepout_field import TOL_MM, KeepoutField, box_depth, depth_in, side_of
from .placer_constraints import (
    UNNAMED_EDGE,
    _edge_connector_constraints,
    _explicit_outline_rect,
    _orient_pads_outward,
    _resolve_constraints,
)
from .placer_keepouts import _Slider

_EPS = 1e-6
#: How far a part moves on at a time past what is in its way.
_STEP_MM = 0.25


def with_edge_connectors(circuit, constraints) -> Constraints | None:
    """``constraints`` with the edge connectors of the spec (``edge``, ``role:
    edge_connector``, ``placement_prefs.edge_connectors``) held to their edges.

    An entry that places the part (a point, an edge, a region, another part's pin) wins over
    the spec's edge. One that only turns it, as the spec's own ``pcb_rotation_deg`` becomes,
    or that says nothing of its pose leaves it on that edge (#1241)."""
    synth = _edge_connector_constraints(circuit)
    if not synth:
        return constraints
    said = constraints.fixed if constraints is not None else {}
    held = {ref: _on_its_edge(synth[ref], c) if ref in synth else c for ref, c in said.items()}
    return Constraints(version=constraints.version if constraints is not None else 1,
                       path=constraints.path if constraints is not None else Path(),
                       fixed={**synth, **held})


def _on_its_edge(own: Constraint, said: Constraint) -> Constraint:
    """What holds an edge connector: ``said`` where that places it, else its ``own`` edge at the
    rotation ``said`` gives. Its reason is then no longer :data:`UNNAMED_EDGE`: on another
    edge it would be turned again, so :func:`_relieve` leaves it."""
    if (said.edge is not None or said.region is not None or said.relative_to is not None
            or (said.x_mm is not None and said.y_mm is not None)):
        return said
    if said.rotation_deg is None:
        return replace(said, edge=own.edge, lock=True, rotation_deg=own.rotation_deg,
                       reason=own.reason)
    return replace(said, edge=own.edge, lock=True)


def resolve_anchors(p, constraints, board, by_ref, rotations) -> tuple[dict, dict, dict]:
    """``_resolve_constraints`` with the parts pinned to one edge side by side. ``p`` is
    the cascade's pass; its ``edge_full`` gets the parts their edge has no room for, and
    its ``edge_seats`` what the report says of them and of the parts sent to another edge."""
    def seat(picky=()):
        got = _resolve_constraints(constraints, board, by_ref, rotations,
                                   edge_margin=p.cfg.edge_anchor_inset_mm)
        rows, full = _rows(constraints, got[0]), {}
        s = None
        if rows:
            s = _Slider(p.keepouts or KeepoutField(()), by_ref, got[0], rotations,
                        _explicit_outline_rect(board), None)
            full = _seat_rows(s, rows, p.cfg, p.cfg.edge_anchor_inset_mm, picky)
        return got, s, full

    got, s, full = seat()
    moved: dict[str, str] = {}
    if _in_trouble(s, constraints, full, moved):
        got, s, full = _relieve(constraints, by_ref, seat, moved, (got, s, full))
    p.edge_full = frozenset(r for left in full.values() for r in left)
    p.edge_seats = {"moved": moved} if moved else {}
    if full:
        said = _no_room(full, _unnamed(constraints))
        p.edge_seats.update(no_room=full, message=said)
        warnings.warn(said, stacklevel=2)
    return got


def _unnamed(constraints) -> list[str]:
    """The edge connectors nobody named an edge for that are still on the left one."""
    return [r for r, c in constraints.fixed.items()
            if c.reason == UNNAMED_EDGE and c.edge == "left"]


def _in_trouble(s, constraints, full, moved) -> list[str]:
    """The parts with no seat: those their edge is too full for; of the connectors that
    name no edge also one that is longer than the left edge, or, once moved, not free."""
    if s is None:
        return []
    out = [r for left in full.values() for r in left]
    out += [r for r in _unnamed(constraints)
            if r in s.positions and r not in out and s.overhang(s.rect(r)) > TOL_MM]
    return out + [r for r in moved if r not in out and not _free(s, r, s.positions)]


def _relieve(constraints, by_ref, seat, moved, got):
    """Send connectors that name no edge from the left one to the edge with the most room
    left, or the next that takes them, while that leaves fewer parts without a seat.
    ``got`` is what ``seat``, which seats every row anew, gave; ``moved`` gets who went where."""
    todo = _unnamed(constraints)
    while todo and (bad := _in_trouble(got[1], constraints, got[2], moved)):
        # one that found no seat; else the last beside a part that was told this edge
        ref = next((r for r in reversed(todo) if r in bad), todo[-1])
        todo.remove(ref)
        if ref not in bad and "left" not in got[2]:
            continue
        was = constraints.fixed[ref]
        for edge in _by_room(got[1], constraints, ref):
            constraints.fixed[ref] = replace(
                was, edge=edge, rotation_deg=_orient_pads_outward(by_ref[ref], edge))
            trial = {**moved, ref: edge}
            new = seat(trial)
            if len(_in_trouble(new[1], constraints, new[2], trial)) < len(bad):
                got, moved[ref] = new, edge
                break
        else:
            constraints.fixed[ref] = was
            got = seat(moved)
    return got


def _by_room(s, constraints, ref) -> list[str]:
    """The edges but the left one, the one with the most room beside its parts first."""
    x0, y0, x1, y1 = s.outline
    room = {"right": y1 - y0, "top": x1 - x0, "bottom": x1 - x0}
    for other, c in constraints.fixed.items():
        if other != ref and other in s.positions and c.edge in room:
            box, axis = s.rect(other), 0 if c.edge in ("top", "bottom") else 1
            room[c.edge] -= box[axis + 2] - box[axis]
    return sorted(room, key=lambda e: -round(room[e], 3))


def _no_room(full: dict[str, list[str]], unnamed=()) -> str:
    said = ("connector edge: no room for "
            + "; ".join(f"{', '.join(refs)} on the {e} edge" for e, refs in full.items())
            + ", beside the other parts pinned there. Give the board more room, or pin "
              "one of them to another edge.")
    free = [r for r in full.get("left", ()) if r in unnamed]
    if free:
        said += f" No edge was named for {', '.join(free)}, and no other edge has room either."
    return said


def _rows(constraints, locked) -> dict[str, list[str]]:
    """Per edge, the parts pinned to it with no place along it."""
    rows: dict[str, list[str]] = {}
    for ref, c in (constraints.fixed.items() if constraints is not None else ()):
        if (ref in locked and c.edge is not None and c.edge_pos is None
                and c.region is None and (c.x_mm is None or c.y_mm is None)):
            rows.setdefault(c.edge, []).append(ref)
    return rows


def _seat_rows(s, rows, cfg, inset: float, picky=()) -> dict[str, list[str]]:
    """:func:`_spread` every edge. Returns, per edge, the parts there is no room for.

    Two rows can want one corner. When an edge is full that way, the rows are seated
    again with each edge blind to those not seated yet, which then make way for it.
    ``picky``: parts that are seated anew also when only a hole or a cutout is in the way."""
    start, best = dict(s.positions), None
    for order, blind in ((EDGES, False), (EDGES, True), (EDGES[::-1], True)):
        s.positions.update(start)
        todo, full = [e for e in order if e in rows], {}
        while todo:
            edge = todo.pop(0)
            later = [r for e in todo for r in rows[e]] if blind else []
            if left := _spread(s, edge, rows[edge], cfg, inset, later, picky):
                full[edge] = left
        count = sum(map(len, full.values()))
        if best is None or count < best[0]:
            best = (count, full, dict(s.positions))
        if not count:
            break
    s.positions.update(best[2])
    return best[1]


def _spread(s, edge: str, row: list[str], cfg, inset: float, later=(),
            picky=()) -> list[str]:
    """Seat ``row`` along ``edge`` when one of it stands on a locked part, whatever the
    parts in ``later`` stand on. Moves ``s.positions``; returns the parts there is no
    room for."""
    held = {r: at for r, at in s.positions.items() if r not in later}
    if not any(_clash(s, r, held, 2 * geom.COURTYARD_CLEARANCE_MM)
               or (r in picky and not _free(s, r, held)) for r in row):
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
