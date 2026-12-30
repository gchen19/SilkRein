"""What the cascade does besides on a board with mounting holes or an outline
polygon (#633): the passes that :mod:`.placer_keepouts`, which keeps parts off
such *walls*, needs round it.

* :func:`line_up_connectors`: the connectors the placer put on an edge make room
  for a hole or a notch there together, in their order, or go to another edge.
* :func:`keep_soft_inside`: a part the user anchored softly may move, so on these
  boards it gets the outline as a keep-in box like every other loose part.
* :func:`torn_off` / :func:`bring_caps_back`: a wall pushes a decoupler and its
  IC each its own way, so the cap is seated at its IC again.
* :func:`unstack`: parts the legalizer left on each other go to a free place.

``p`` is the cascade's ``_CascadePass``. Every function is a no-op on a board
without walls, whose placement does not change; but :func:`line_up_connectors` also
runs where a connector was put on a part the user locked (#1079), and :func:`unstack`
where another part was left on one (#1107).
"""
from __future__ import annotations

import math
import warnings
from itertools import pairwise

from . import footprint_geom as geom
from .board_score import OVERLAP_EPS_MM2
from .connector_edges import EDGES, facing_rotation
from .keepout_field import AREA, TOL_MM, KeepoutField, box_depth, depth_in, side_of
from .placer_constraints import _part_center_half
from .placer_keepouts import _roomy, _Slider, _step

_EPS = 1e-6
#: A decoupler this much further from its IC than it was seated has been torn off.
_TORN_MM = 1.0
#: How many grid lines from the edge a connector still counts as on it.
_DEPTHS = 3
#: The areas and walls of a board that has none.
_OPEN = KeepoutField(())


def walled(p) -> bool:
    """Does the board have a mounting hole or an outline polygon?"""
    return p.keepouts is not None and any(ob.kind != AREA for ob in p.keepouts.fixed)


def on_a_lock(p) -> bool:
    """Did the placer put a connector on a part the user locked? The column and the
    edge plan are laid out without looking at those (#1079)."""
    if not p.locked_refs or not p.connectors:
        return False
    s = _slider(p)
    return any(geom.aabb_overlap_area(s.rect(c.ref), s.rect(o)) > OVERLAP_EPS_MM2
               for c in p.connectors if c.ref in p.positions and c.ref not in p.anchored
               for o in p.locked_refs if o in p.positions and not s.apart(c.ref, o))


def _slider(p, positions=None) -> _Slider:
    return _Slider(p.keepouts or _OPEN, p.by_ref, p.positions if positions is None else positions,
                   p.rotations, p.expl, p.regions)


def _fields(p) -> tuple[KeepoutField, ...]:
    """What a part is moved clear of: with the usual room to it, else without."""
    return (_OPEN,) if p.keepouts is None else (_roomy(p), p.keepouts)


# --- connectors on an edge -------------------------------------------------------


def line_up_connectors(p) -> None:
    """Move the placer's own connectors along their edge until none is on a hole, in
    a notch, past the outline or on a part the user locked, before the other parts
    are pushed off them. One its edge has no room for goes to another edge, else to
    the nearest free place on the board, and a warning names it. A connector the
    user placed stays."""
    if not (walled(p) or on_a_lock(p)):
        return
    edges = p.edge_plan.edges if p.edge_plan is not None else {}
    runs: dict[str, list[str]] = {}
    for c in p.connectors:
        if c.ref not in p.anchored and c.ref in p.positions:
            runs.setdefault(edges.get(c.ref, "left"), []).append(c.ref)
    s = _slider(p, {r: at for r, at in p.positions.items()
                    if r in p.anchored or any(r in run for run in runs.values())})
    s.field = _roomy(p) or _OPEN
    homeless: list[str] = []
    for edge, run in sorted(runs.items()):
        if any(_misplaced(s, r, p.locked_refs) for r in run):
            homeless += _line_up(p, s, edge, run)
    inboard = []
    for i, ref in enumerate(homeless):
        if not _seat_on_another_edge(p, s, ref, but=homeless[i:]):
            inboard.append(ref)
            _seat_inboard(p, s, ref)
    # after all of them, so that none loses its near place to one from further off
    for ref in inboard:
        s.slide(ref, _step(p), _fields(p), strict=True, stay=True, whole=True)
    p.positions.update({r: s.positions[r] for run in runs.values() for r in run
                        if r in s.positions})
    if inboard:
        warnings.warn("connector edge: no edge has room clear of the mounting holes, the "
                      "outline and the parts placed by hand for "
                      f"{', '.join(sorted(inboard))}, not seated on one. Move a "
                      "hole, give the board more room or place the connector by hand.",
                      stacklevel=2)


def _misplaced(s, ref, locked) -> bool:
    rect, side = s.rect(ref), side_of(s.by_ref[ref])
    return (s.overhang(rect) > TOL_MM
            or any(ob.kind != AREA and side in ob.sides and depth_in(rect, ob) > 0.0
                   for ob in s.field.fixed)
            or any(box_depth(rect, s.rect(o)) > 0.0 and not s.apart(ref, o)
                   for o in locked if o in s.refs))


def _spots(p, s, ref, edge: str, but=()) -> list[tuple[float, float, tuple]]:
    """The free places of ``ref`` along ``edge``, as ``(start, end, position)`` in order:
    on the placement grid, so that the grid snap leaves them, and clear of
    everything except the parts in ``but``."""
    axis, step = _axis(edge), _step(p)
    rect, at = s.rect(ref), s.positions[ref]
    room = s.outline or _unbounded(p, s)
    inset = p.cfg.edge_anchor_inset_mm
    across = 1 - axis
    low_side = edge in ("left", "top")
    # the grid lines nearest the edge that keep the usual room to it: a curved edge
    # leaves the first of them only where it is flat enough
    if s.outline is None:
        lines = [round(at[across] / step) * step]
    elif low_side:
        reach = at[across] - rect[across]
        line = math.ceil((room[across] + inset + reach) / step - _EPS)
        lines = [(line + k) * step for k in range(_DEPTHS)]
    else:
        reach = rect[across + 2] - at[across]
        line = math.floor((room[across + 2] - inset - reach) / step + _EPS)
        lines = [(line - k) * step for k in range(_DEPTHS)]
    before, behind = at[axis] - rect[axis], rect[axis + 2] - at[axis]
    first = math.ceil((room[axis] + before) / step - _EPS)
    last = math.floor((room[axis + 2] - behind) / step + _EPS)
    out = []
    for n in range(first, last + 1):
        poses = ((n * step, y) if axis == 0 else (y, n * step) for y in lines)
        if (pos := next((q for q in poses if s.free(ref, q, but)), None)) is not None:
            out.append((n * step - before, n * step + behind, pos))
    return out


def _axis(edge: str) -> int:
    return 0 if edge in ("top", "bottom") else 1


def _unbounded(p, s) -> tuple:
    """Room enough for every connector, on a board that is fitted round its parts."""
    boxes = [s.rect(r) for r in s.refs] + [ob.box for ob in s.field.fixed]
    far = sum(max(b[2] - b[0], b[3] - b[1]) + 2.0 for b in boxes)
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    return (min(x0, 0.0), min(y0, 0.0), max(b[2] for b in boxes) + far,
            max(b[3] for b in boxes) + far)


def _line_up(p, s, edge: str, run: list[str]) -> list[str]:
    """Seat ``run`` along its edge in its order: pushed on from where they are, else
    pushed back, else packed from the start with less and less room between them.
    Returns those there is no room for."""
    axis = _axis(edge)
    rects = {r: s.rect(r) for r in run}
    run = sorted(run, key=lambda r: (rects[r][axis], r))
    gaps = [rects[b][axis] - rects[a][axis + 2] for a, b in pairwise(run)]
    usual = max(0.0, min(gaps, default=0.0))
    spots = {r: _spots(p, s, r, edge, but=run) for r in run}

    def on(gap: float, home: bool) -> dict:
        seats, end = {}, -math.inf
        for r in run:
            least = max(end + gap, rects[r][axis] - _step(p) / 2.0 if home else -math.inf)
            if (spot := next((x for x in spots[r] if x[0] >= least - _EPS), None)) is not None:
                seats[r], end = spot[2], spot[1]
        return seats

    def back() -> dict:
        seats, start = {}, math.inf
        for r in reversed(run):
            most = min(start - usual, rects[r][axis + 2] + _step(p) / 2.0)
            spot = next((x for x in reversed(spots[r]) if x[1] <= most + _EPS), None)
            if spot is not None:
                seats[r], start = spot[2], spot[0]
        return seats

    for attempt in (lambda: on(usual, True), back, lambda: on(usual, False),
                    lambda: on(usual / 2.0, False), lambda: on(0.0, False)):
        seats = attempt()
        if len(seats) == len(run):
            break
    s.positions.update(seats)
    return [r for r in run if r not in seats]


def _seat_on_another_edge(p, s, ref: str, but) -> bool:
    """Seat ``ref`` at the nearest free place on any edge of a requested outline,
    turned to face out of it. The connectors in ``but`` have no place yet."""
    if s.outline is None:
        return False
    part, was = p.by_ref[ref], s.rotations.get(ref)
    clearance = geom.COURTYARD_CLEARANCE_MM + p.channel
    here, best = s.positions[ref], None
    for edge in EDGES:
        s.rotations[ref] = facing_rotation(part, edge, clearance)
        for _lo, _hi, pos in _spots(p, s, ref, edge, but):
            far = math.dist(pos, here)
            if best is None or far < best[0] - _EPS:
                best = (far, edge, s.rotations[ref], pos)
    if best is None:
        s.rotations[ref] = was if was is not None else part.rotation_deg
        return False
    _far, edge, rot, s.positions[ref] = best
    s.rotations[ref] = rot
    off, (hw, hh) = _part_center_half(part, rot, clearance)
    p.half[ref] = (abs(off[0]) + hw, abs(off[1]) + hh)
    p.box_half[ref] = (hw, hh)
    p.offsets.pop(ref, None)
    if off != (0.0, 0.0):
        p.offsets[ref] = off
    if p.edge_plan is not None:
        p.edge_plan.edges[ref], p.edge_plan.rotations[ref] = edge, rot
    return True


def _seat_inboard(p, s, ref: str) -> None:
    """Move ``ref`` to the nearest free place, when there is one near."""
    here, step = s.positions[ref], _step(p)
    rect = s.rect(ref)
    if s.outline is not None:                    # start from a place on the board
        here = tuple(at + max(0.0, s.outline[i] - rect[i])
                     - max(0.0, rect[i + 2] - s.outline[i + 2]) for i, at in enumerate(here))
    start = tuple(round(v / step) * step for v in here)
    s.positions[ref] = start
    s.slide(ref, step, _fields(p), strict=True, stay=True)
    s.field = _roomy(p) or _OPEN


# --- the parts round them -----------------------------------------------------


def clear_the_walls(p, fixed) -> dict[str, float]:
    """Before the legalizer. Returns how far each decoupler is from its IC now, for
    :func:`torn_off`."""
    keep_soft_inside(p, fixed)
    line_up_connectors(p)
    return ic_gaps(p, p.decoupled)


def keep_soft_inside(p, fixed) -> None:
    """Give the softly anchored parts the requested outline as their keep-in box."""
    if not walled(p) or p.expl is None:
        return
    inset = p.cfg.edge_anchor_inset_mm
    keep_edge = (p.expl[0] + inset, p.expl[1] + inset, p.expl[2] - inset, p.expl[3] - inset)
    for ref in p.positions:
        if ref in p.anchored and ref not in fixed and ref not in p.regions:
            p.regions[ref] = (keep_edge, _part_center_half(
                p.by_ref[ref], p.rotations.get(ref, p.by_ref[ref].rotation_deg))[1])


def ic_gaps(p, caps) -> dict[str, float]:
    """``{cap: gap}``: how far each of ``caps`` is from the IC it decouples, box to
    box (mm). Empty on a board without walls."""
    if not walled(p):
        return {}
    s, out = _slider(p), {}
    for ref in caps or ():
        ic = p.by_ref[ref].decouples.split(".", 1)[0]
        if ic in p.positions and ref in p.positions:
            out[ref] = geom.rect_gap(s.rect(ref), s.rect(ic))
    return out


def torn_off(p, seated: dict[str, float]) -> bool:
    """Is a decoupler further from its IC than ``seated`` (:func:`ic_gaps`) says?"""
    now = ic_gaps(p, seated)
    return any(now[r] > gap + _TORN_MM for r, gap in seated.items() if r in now)


def bring_caps_back(p, seat, held) -> None:
    """Seat each decoupler that is still away from its IC at the free place nearest
    to where ``seat()`` (the snap, on ``p.positions``) wants it, when that is
    nearer than where it is. Nothing else moves for it."""
    gaps = {r: g for r, g in ic_gaps(p, p.decoupled).items() if g > _TORN_MM and r not in held}
    if not gaps:
        return
    was = dict(p.positions)
    seat()
    wanted = {r: p.positions[r] for r in gaps}
    p.positions.update(was)
    s, step = _slider(p), _step(p)
    for ref in sorted(gaps, key=lambda r: (-gaps[r], r)):
        here = was[ref]
        # on the grid the part is on now
        p.positions[ref] = tuple(h + round((w - h) / step) * step
                                 for h, w in zip(here, wanted[ref], strict=True))
        s.slide(ref, step, (_roomy(p), p.keepouts), strict=True, stay=True)
        if not s.free(ref) or ic_gaps(p, [ref])[ref] >= gaps[ref]:
            p.positions[ref] = here


def stuck_on_a_lock(p, held) -> bool:
    """Did the legalizer leave a part on one the user locked (#1107)? It pushes a
    part off a large one a side at a time, and what stands there pushes it back.

    Not asked of a placement that is made again when parts overlap
    (``_keep_or_fall_back``): the second one often has no such part."""
    if not p.locked_refs or (p.cfg.global_place and p.expl is not None):
        return False
    s = _slider(p)
    return any(geom.aabb_overlap_area(s.rect(r), s.rect(o)) > OVERLAP_EPS_MM2
               for o in p.locked_refs if o in s.refs
               for r in s.refs if r not in held and not s.apart(r, o))


def unstack(p, held) -> None:
    """Round a wall or a locked part the legalizer can run out of sweeps with parts
    still on top of each other, on a board with plenty of room elsewhere: the smaller
    of such a pair goes to the nearest free place."""
    s, fields = _slider(p), _fields(p)
    boxes = {r: s.rect(r) for r in s.refs}
    size = {r: ((b[2] - b[0]) * (b[3] - b[1]), r) for r, b in boxes.items()}
    for ref in sorted((r for r in s.refs if r not in held), key=size.get):
        if any(geom.aabb_overlap_area(boxes[ref], boxes[o]) > OVERLAP_EPS_MM2
               for o in s.refs if o != ref and not s.apart(ref, o)):
            s.slide(ref, _step(p), fields, strict=True, whole=True)
            boxes[ref] = s.rect(ref)
