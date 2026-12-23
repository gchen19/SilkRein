"""What the cascade does besides on a board with mounting holes or an outline
polygon (#633): the passes that :mod:`.placer_keepouts`, which keeps parts off
such *walls*, needs round it.

* :func:`edge_losses`, :func:`line_up_connectors`: the connectors the placer puts on
  an edge make room for a hole or a notch there together, in their order.
* :func:`keep_soft_inside`: a part the user anchored softly may move, so on these
  boards it gets the outline as a keep-in box like every other loose part.
* :func:`apart_from_ic` / :func:`bring_caps_back`: a wall pushes a decoupler and its
  IC each its own way, so the cap is seated at its IC again.
* :func:`unstack`: parts the legalizer left on each other go to a free place.
* :func:`really_on_hole`: a part is reported on a hole when its drawn courtyard or
  its copper is, not when only its bounding box is.

``p`` is the cascade's ``_CascadePass``. Every function is a no-op on a board
without walls, whose placement does not change.
"""
from __future__ import annotations

import math
import warnings
from itertools import pairwise

from silkrein.core import sexpr
from silkrein.parts.authoring.pcb.back_side import is_back

from . import footprint_geom as geom
from .board_score import OVERLAP_EPS_MM2
from .board_walls import hole_name
from .courtyard_outline import courtyard_pieces
from .keepout_field import AREA, HOLE, TOL_MM, box_depth, depth_in, grown, side_of
from .placer_constraints import _part_center_half
from .placer_keepouts import _roomy, _Slider, _step

#: A decoupler this much further from its IC than it was seated has been torn off.
_TORN_MM = 1.0


def walled(p) -> bool:
    """Does the board have a mounting hole or an outline polygon?"""
    return p.keepouts is not None and any(ob.kind != AREA for ob in p.keepouts.fixed)


def _slider(p, positions=None) -> _Slider:
    return _Slider(p.keepouts, p.by_ref, p.positions if positions is None else positions,
                   p.rotations, p.expl, p.regions)


# --- connectors on an edge -------------------------------------------------------


def edge_losses(p) -> dict[str, float] | None:
    """How much of each edge of the requested outline (mm) has a wall where a connector
    on it would be; ``None`` when nothing has. The planner takes the connectors
    off the left edge when what remains of it is too short for them."""
    if not walled(p) or p.expl is None or not p.connectors:
        return None
    x0, y0, x1, y1 = p.expl
    deep = p.cfg.edge_anchor_inset_mm + min(2.0 * min(p.box_half[c.ref]) for c in p.connectors)
    bands = {"left": (x0, y0, x0 + deep, y1), "right": (x1 - deep, y0, x1, y1),
             "top": (x0, y0, x1, y0 + deep), "bottom": (x0, y1 - deep, x1, y1)}
    walls = [grown(piece.box, ob.margin) for ob in _roomy(p).fixed if ob.kind != AREA
             for piece in ob.pieces]
    out = {}
    for edge, band in bands.items():
        axis = 0 if edge in ("top", "bottom") else 1
        taken, reached = 0.0, band[axis]
        for w in sorted(walls, key=lambda w, axis=axis: w[axis]):
            if box_depth(band, w) > 0.0:
                end = min(w[axis + 2], band[axis + 2])
                taken += max(0.0, end - max(w[axis], reached))
                reached = max(reached, end)
        out[edge] = taken
    return out if any(out.values()) else None


def line_up_connectors(p) -> None:
    """Move the placer's own connectors along their edge until none is on a hole, in
    a notch or on a part the user locked, before the others are pushed off them.
    One its edge has no room for goes to the nearest free place inboard, and is
    named in a warning. A connector the user placed stays."""
    if not walled(p):
        return
    edges = p.edge_plan.edges if p.edge_plan is not None else {}
    runs: dict[str, list[str]] = {}
    for c in p.connectors:
        if c.ref not in p.anchored and c.ref in p.positions:
            runs.setdefault(edges.get(c.ref, "left"), []).append(c.ref)
    inboard: list[str] = []
    for edge, run in sorted(runs.items()):
        others = {r: at for r, at in p.positions.items()
                  if r in p.anchored or (r not in run and any(r in o for o in runs.values()))}
        s = _slider(p, others | {r: p.positions[r] for r in run})
        s.field = _roomy(p)
        locked = [r for r in p.locked_refs if r in others]
        if not any(_walled_in(s, r) or _meets(s, r, locked) for r in run):
            continue
        axis = 0 if edge in ("top", "bottom") else 1
        run.sort(key=lambda r, s=s, axis=axis: (s.rect(r)[axis], r))
        seats = _line_up(s, run, axis, _step(p))
        s.positions.update(seats)
        inboard += [r for r in run if r not in seats
                    and s.slide(r, _step(p), (_roomy(p), p.keepouts), strict=True)]
        p.positions.update({r: s.positions[r] for r in run})
    if inboard:
        warnings.warn("connector edge: no room clear of the mounting holes and the outline "
                      f"for {', '.join(sorted(inboard))}, seated inboard. Move a hole, give "
                      "the board more room or place the connector by hand.", stacklevel=2)


def _walled_in(s, ref) -> bool:
    return any(depth_in(s.rect(ref), ob) > 0.0 for ob in s.field.fixed
               if ob.kind != AREA and side_of(s.by_ref[ref]) in ob.sides)


def _meets(s, ref, others) -> bool:
    rect = s.rect(ref)
    return any(box_depth(rect, s.rect(o)) > 0.0 and not s.apart(ref, o) for o in others)


def _line_up(s, run, axis: int, step: float) -> dict:
    """``{ref: position}`` for ``run`` in its order along ``axis``: pushed on from
    where they are, else pushed back, else packed from the start of the edge, with
    less and less room between them. The last may leave some out."""
    rects = {r: s.rect(r) for r in run}
    gaps = [rects[b][axis] - rects[a][axis + 2] for a, b in pairwise(run)]
    usual = max(0.0, min(gaps, default=0.0))
    others = [(o, s.rect(o)) for o in s.refs if o not in run]
    outline = s.outline or (-math.inf, -math.inf, math.inf, math.inf)
    lo, hi = outline[axis], outline[axis + 2]
    if s.outline is None:            # a fitted board grows round them, but starts here
        lo = min(r[axis] for r in rects.values())
        hi = lo + 2.0 * (sum(r[axis + 2] - r[axis] + usual for r in rects.values())
                         + sum(ob.box[axis + 2] - ob.box[axis] for ob in s.field.fixed))

    def fits(ref, rect) -> bool:
        side = side_of(s.by_ref[ref])
        return (not any(side in ob.sides and depth_in(rect, ob) > 0.0 for ob in s.field.fixed)
                and not any(box_depth(rect, r) > 0.0 and not s.apart(ref, o) for o, r in others))

    def pack(order, sign: int, home: bool, gap: float) -> dict:
        seats, edge = {}, None
        for ref in order:
            near, far = (axis, axis + 2) if sign > 0 else (axis + 2, axis)
            rect0 = rects[ref]
            floor = (lo if sign > 0 else hi) if edge is None else edge + sign * gap
            shift = (floor - rect0[near]) * sign       # along the way we pack, in mm
            n = math.ceil(shift / step - 1e-6) if not home else max(
                0, math.ceil(shift / step - 1e-6))
            while True:
                d = sign * n * step
                rect = tuple(v + (d if i % 2 == axis else 0.0) for i, v in enumerate(rect0))
                if (rect[far] - (hi if sign > 0 else lo)) * sign > TOL_MM:
                    break
                if fits(ref, rect):
                    x, y = s.positions[ref]
                    seats[ref] = (x + d, y) if axis == 0 else (x, y + d)
                    edge = rect[far]
                    break
                n += 1
        return seats

    for order, sign, home, gap in (
            (run, 1, True, usual), (run[::-1], -1, True, usual),
            (run, 1, False, usual), (run, 1, False, usual / 2.0), (run, 1, False, 0.0)):
        seats = pack(order, sign, home, gap)
        if len(seats) == len(run):
            break
    return seats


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


def unstack(p, held) -> None:
    """Round a wall the legalizer can run out of sweeps with parts still on top of
    each other, on a board with plenty of room elsewhere: the smaller of such a
    pair goes to the nearest free place."""
    s = _slider(p)
    fields = (_roomy(p), p.keepouts)
    boxes = {r: s.rect(r) for r in s.refs}
    size = {r: ((b[2] - b[0]) * (b[3] - b[1]), r) for r, b in boxes.items()}
    for ref in sorted((r for r in s.refs if r not in held), key=size.get):
        if any(geom.aabb_overlap_area(boxes[ref], boxes[o]) > OVERLAP_EPS_MM2
               for o in s.refs if o != ref and not s.apart(ref, o)):
            s.slide(ref, _step(p), fields, strict=True)
            boxes[ref] = s.rect(ref)


# --- the verdict --------------------------------------------------------------


def really_on_hole(rows, by_ref, positions, rotations, board) -> list[dict]:
    """``rows`` (``KeepoutField.intrusions``) without the parts that are on a hole
    only with the corner of their bounding box: a round capacitor's courtyard, or
    a SOIC's stepped one, leaves room there and KiCad reports nothing."""
    holes = {hole_name(i, h): h
             for i, h in enumerate(getattr(board, "mounting_holes", None) or ())}

    def touches(row) -> bool:
        part, hole = by_ref[row["ref"]], holes[row["keepout"]]
        r = max(hole.diameter_mm, (hole.pad_diameter_mm or 0.0) if hole.plated else 0.0) / 2.0
        rot = rotations.get(part.ref, part.rotation_deg)
        return any(_distance(hole.at_mm, poly) < r - TOL_MM
                   for poly in _drawn_shapes(part, positions[part.ref], rot))

    return [row for row in rows if row.get("kind") != HOLE or touches(row)]


def _drawn_shapes(part, at, rot: float) -> list[list]:
    """The convex pieces of the courtyard ``part`` draws, and its pads' boxes, on the
    board. A part that draws none has its spacing box."""
    cat = geom.catalog_entry(part)
    src = cat.get("library_source_text")
    pieces = None
    if src:
        pieces = courtyard_pieces([
            n for n in sexpr.loads(src) if isinstance(n, list)
            and (sexpr.tag_of(n) or "").startswith("fp_")
            and geom._graphic_layer(n) == "F.CrtYd"])
        flip = -1.0 if is_back(part) else 1.0
        pieces = pieces and [[(x, flip * y) for x, y in poly] for poly in pieces]
    if not pieces:
        x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=at, rot_deg=rot)
        return [[(x0, y0), (x1, y0), (x1, y1), (x0, y1)]]
    pieces += [[(x - w / 2, y - h / 2), (x + w / 2, y - h / 2),
                (x + w / 2, y + h / 2), (x - w / 2, y + h / 2)]
               for _n, (x, y), (w, h) in geom.copper_pads(cat)]
    return [[(at[0] + dx, at[1] + dy) for dx, dy in (geom._rotate2(x, y, rot) for x, y in poly)]
            for poly in pieces]


def _distance(pt, poly) -> float:
    """How far ``pt`` is from the convex polygon ``poly``; 0 inside it."""
    sides = list(zip(poly, poly[1:] + poly[:1], strict=True))
    turns = [(b[0] - a[0]) * (pt[1] - a[1]) - (b[1] - a[1]) * (pt[0] - a[0]) for a, b in sides]
    if all(t >= 0 for t in turns) or all(t <= 0 for t in turns):
        return 0.0
    best = math.inf
    for a, b in sides:
        dx, dy = b[0] - a[0], b[1] - a[1]
        length2 = dx * dx + dy * dy
        t = 0.0 if length2 == 0 else max(0.0, min(1.0, (
            (pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / length2))
        best = min(best, math.hypot(pt[0] - a[0] - t * dx, pt[1] - a[1] - t * dy))
    return best
