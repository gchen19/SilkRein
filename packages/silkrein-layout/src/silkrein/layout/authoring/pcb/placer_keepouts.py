"""The board placer keeps parts out of rule areas that bar footprints (SR-3528).

The placer models a part as one spacing box. A footprint's own "no footprints"
rule areas (:mod:`.keepout_field`) are not part of that box: they bar OTHER
parts, on the side(s) the area is on, and move with their owner. Before this a
loose part could be seated in a module's antenna keep-out or a card connector's
slot, which KiCad reports as ``items_not_allowed`` and a fab cannot build.

Three placer stages read the areas here, and one guard runs after the last
pass that can move a part:

* **legalizer** — :class:`LegalizeKeepouts`: each sweep, a part whose courtyard
  is in an area is pushed apart from it with the legalizer's own pair rule
  (the area standing in for its owner: a held owner's area is a wall, a free
  owner shares the push and carries its areas along);
* **grid snap** — :func:`snap_blocker` keeps a snap-repair step from landing in
  an area, and :func:`resolve_intrusions` (grid steps) takes out what the
  rounding itself put in;
* **refine score** — ``score_board`` counts an intrusion in its courtyard tier
  (``BoardScore.footprints_in_keepout``), so the refine never trades one in;
* **final guard** — :func:`resolve_intrusions` again, after the companion
  re-seats, the pad-short / envelope guards and the enclosure flip. What is
  left then has no legal pose the guard could reach, and the placer says so:
  ``report["footprint_keepouts"]["unresolved"]`` and a
  ``footprint keep-out: UNRESOLVED`` warning (:func:`unresolved_warning`).

#633: a mounting hole and the off-board side of an ``outline_polygon`` are
obstacles in the same field. A part is asked to leave them the same room as a
rectangular edge (:func:`_roomy`), and judged on being off them. A part past the
outline is the score's ``off_board`` finding, not a rule-area one.

Nothing here runs for a circuit with no such area (:func:`keepout_field`
returns ``None``), so those boards place byte-identically.
"""
from __future__ import annotations

import math
import warnings

from . import footprint_geom as geom
from .board_score import OVERLAP_EPS_MM2
from .keepout_field import (
    AREA,
    HOLE,
    OUTLINE,
    TOL_MM,
    KeepoutField,
    box_depth,
    depth_in,
    describe,
    grown,
    piece_depth,
    side_of,
)
from .placer_constraints import _part_center_half
from .placer_legalize import _clamp_to_region, _compute_outline, _push_apart
from .two_sides import side_map

#: The guard looks no further than this for a clear pose (mm).
_REACH_CAP_MM = 60.0
#: On a board with holes or an outline polygon it looks this far on the grid, then
#: over the whole board on a lattice of this many steps each way (#633).
_NEAR_MM = 12.0
_FAR_STEPS = 60
_AREA_KEY = "\0rule-area"


def keepout_field(parts, board) -> KeepoutField | None:
    """The circuit's footprint-barring rule areas, or ``None`` when it has none."""
    return KeepoutField(parts, board) or None


class LegalizeKeepouts:
    """One legalize call's view of the areas (:func:`_legalize`'s ``keepouts``).

    The legalizer works on courtyard CENTRES and on boxes grown by the routing
    channel; an area is tested against the part's bare courtyard (what KiCad
    tests), so a part may sit against an area's edge."""

    def __init__(self, field: KeepoutField, by_ref: dict, rotations: dict,
                 offsets: dict | None):
        self.field, self.by_ref = field, by_ref
        self.offsets = offsets or {}
        self.rot = {r: rotations.get(r, p.rotation_deg) for r, p in by_ref.items()}
        self.half = {r: _part_center_half(p, self.rot[r])[1] for r, p in by_ref.items()}
        self.side = {r: side_of(p) for r, p in by_ref.items()}

    def _origin(self, ref: str, centre) -> tuple[float, float]:
        ox, oy = self.offsets.get(ref, (0.0, 0.0))
        return (centre[0] - ox, centre[1] - oy)

    def _rect(self, ref: str, centre):
        hw, hh = self.half[ref]
        return (centre[0] - hw, centre[1] - hh, centre[0] + hw, centre[1] + hh)

    def _obstacles(self, positions: dict):
        """``(owner, obstacle)`` for every area, the owners where they are now."""
        out = [("", ob) for ob in self.field.fixed]
        for ref in sorted(self.field.local):
            if ref in positions and ref in self.by_ref:
                out.extend((ref, ob) for ob in self.field.owned(
                    ref, self.by_ref[ref], self._origin(ref, positions[ref]),
                    self.rot[ref]))
        return out

    def blocked(self, ref: str, centre, positions: dict) -> bool:
        """Would ``ref`` with its courtyard centre at ``centre`` be in an area,
        or put one of its own areas over another part?"""
        rect = self._rect(ref, centre)
        for owner, ob in self._obstacles(positions):
            if owner != ref and self.side[ref] in ob.sides and depth_in(rect, ob) > 0.0:
                return True
        if ref in self.field.local:
            mine = self.field.owned(ref, self.by_ref[ref], self._origin(ref, centre),
                                    self.rot[ref])
            return any(o != ref and o in self.half and self.side[o] in ob.sides
                       and depth_in(self._rect(o, positions[o]), ob) > 0.0
                       for ob in mine for o in positions)
        return False

    def _areas(self, owner: str, positions: dict) -> list:
        """``owner``'s areas where it is now (``""``: the board's)."""
        if not owner:
            return list(self.field.fixed)
        return self.field.owned(owner, self.by_ref[owner],
                                self._origin(owner, positions[owner]), self.rot[owner])

    def sweep(self, positions: dict, fixed: frozenset, escapes, eps: float) -> bool:
        """Push every part that is in an area apart from it. ``positions`` are
        courtyard centres (mutated); returns whether anything moved."""
        moved = False
        refs = [r for r in positions if r in self.half]
        for owner in ["", *sorted(self.field.local)]:
            if owner and (owner not in positions or owner not in self.by_ref):
                continue
            areas = self._areas(owner, positions)
            for ref in refs:
                if ref == owner:
                    continue
                for i in range(len(areas)):
                    if self._push(owner, ref, areas[i], positions, fixed, escapes, eps):
                        moved = True
                        areas = self._areas(owner, positions)   # it may have moved
        return moved

    def _push(self, owner, ref, area, positions, fixed, escapes, eps) -> bool:
        """Push ``ref`` and one area apart, piece by piece, until a push moves
        the owner (its pieces are stale then; the next sweep goes on)."""
        if self.side[ref] not in area.sides:
            return False
        moved = False
        for piece in area.pieces:
            if piece_depth(grown(self._rect(ref, positions[ref]), area.margin), piece) <= 0.0:
                continue
            was = positions.get(owner)
            moved |= self._push_pair(owner, ref, grown(piece.box, area.margin),
                                     positions, fixed, escapes, eps)
            if owner and positions[owner] != was:
                break
        return moved

    def _push_pair(self, owner, ref, box, positions, fixed, escapes, eps) -> bool:
        """The legalizer's pair rule between ``ref`` and one area box."""
        kc = ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
        pos = {ref: positions[ref], _AREA_KEY: kc}
        half = {ref: self.half[ref],
                _AREA_KEY: ((box[2] - box[0]) / 2.0, (box[3] - box[1]) / 2.0)}
        held = frozenset(k for k, pinned in (
            (ref, ref in fixed), (_AREA_KEY, not owner or owner in fixed)) if pinned)
        oc = positions[owner] if owner else kc

        def esc(key, at):
            if key != _AREA_KEY:
                return escapes(ref, at)
            return bool(owner) and escapes(
                owner, (oc[0] + at[0] - kc[0], oc[1] + at[1] - kc[1]))

        if not _push_apart(ref, _AREA_KEY, pos, half, held, esc, eps):
            return False
        positions[ref] = pos[ref]
        if owner and pos[_AREA_KEY] != kc:
            positions[owner] = (oc[0] + pos[_AREA_KEY][0] - kc[0],
                                oc[1] + pos[_AREA_KEY][1] - kc[1])
        return True


# --- the cascade's four calls (``p`` is its ``_CascadePass``) ------------------


def _roomy(p) -> KeepoutField | None:
    """The areas as parts are MOVED by them: a hole or an outline side asks for the
    room the legalizer keeps at a rectangular edge."""
    return None if p.keepouts is None else p.keepouts.with_margin(p.cfg.edge_anchor_inset_mm)


def cascade_blocker(p):
    """The snap repair's ``blocked`` at the poses now (:func:`snap_blocker`)."""
    return snap_blocker(_roomy(p), p.by_ref, p.positions, p.rotations)


def cascade_legalize(p, offsets) -> LegalizeKeepouts | None:
    """The ``keepouts`` argument of one ``_legalize`` call, at the poses now."""
    if p.keepouts is None:
        return None
    _seat_connectors_clear(p)
    return LegalizeKeepouts(_roomy(p), p.by_ref, p.rotations, offsets)


def cascade_snap(p, snapped, fixed) -> None:
    """After the grid snap and its courtyard repair: a part the rounding put in
    an area steps out on the grid. Only parts the snap moved may move."""
    if p.keepouts is None:
        return
    held = frozenset(r for r in p.positions if r not in snapped) | frozenset(fixed)
    walled = _walled(p.keepouts)
    p.keepout_report = merge_reports(p.keepout_report, resolve_intrusions(
        p.keepouts, p.by_ref, p.positions, p.rotations, pinned=held,
        step=_step(p), regions=p.regions, roomy=_roomy(p),
        outline=p.expl if walled else None))
    if walled:
        _unstack(p, held)


def _step(p) -> float:
    return p.cfg.grid_mm if p.cfg.grid_mm > 0 else 0.5


def _walled(field) -> bool:
    """Does the board have a mounting hole or an outline polygon?"""
    return any(ob.kind != AREA for ob in field.fixed)


def _unstack(p, held) -> None:
    """Round a hole or a polygon side the legalizer can run out of sweeps with
    parts still on top of each other, on a board with plenty of room elsewhere:
    the smaller of such a pair goes to the nearest free place (#633)."""
    s = _Slider(p.keepouts, p.by_ref, p.positions, p.rotations, p.expl, p.regions)
    fields = (_roomy(p), p.keepouts)
    boxes = {r: s.rect(r) for r in s.refs}
    size = {r: ((b[2] - b[0]) * (b[3] - b[1]), r) for r, b in boxes.items()}
    for ref in sorted((r for r in s.refs if r not in held), key=size.get):
        if any(geom.aabb_overlap_area(boxes[ref], boxes[o]) > OVERLAP_EPS_MM2
               for o in s.refs if o != ref and not s.apart(ref, o)):
            s.slide(ref, _step(p), fields, strict=True)
            boxes[ref] = s.rect(ref)


def _seat_connectors_clear(p) -> None:
    """A connector the placer put on an edge itself moves along that edge off a
    mounting hole, or out of a notch, before the other parts are pushed off it
    (#633); inboard when the edge has no room. A user-placed one stays."""
    own = sorted(c.ref for c in p.connectors
                 if c.ref not in p.anchored and c.ref in p.positions)
    if not own or not _walled(p.keepouts):
        return
    at = {r: p.positions[r] for r in p.positions if r in own or r in p.anchored}
    s = _Slider(p.keepouts, p.by_ref, at, p.rotations, p.expl, p.regions)
    edges = p.edge_plan.edges if p.edge_plan is not None else {}
    for ref in own:
        if not any(depth_in(s.rect(ref), ob) > 0.0 for ob in p.keepouts.fixed
                   if ob.kind != AREA and side_of(p.by_ref[ref]) in ob.sides):
            continue
        along = "x" if edges.get(ref, "left") in ("top", "bottom") else "y"
        fields = (_roomy(p), p.keepouts)
        if (s.slide(ref, _step(p), fields, strict=True, along=along)
                or s.slide(ref, _step(p), fields, strict=True)):
            p.positions[ref] = at[ref]


def cascade_guard(p) -> None:
    """The last word, after every pass that can move a part: take out what is
    in an area, and say what could not be taken out. User-locked parts,
    connectors and anchor ICs stay where they are; a part with a keep-in region
    stays inside it. A fitted outline is re-fitted round a part that moved."""
    if p.keepouts is None:
        return
    held = (p.locked_refs | frozenset(c.ref for c in p.connectors)
            | frozenset(a.ic_ref for a in p.rel_anchors))
    fitted = p.expl is None
    done = resolve_intrusions(
        p.keepouts, p.by_ref, p.positions, p.rotations, pinned=held,
        step=_step(p),
        outline=None if fitted else p.outline, regions=p.regions, roomy=_roomy(p))
    if done and done["moved"] and fitted:
        p.outline = _compute_outline(p.board, p.parts, p.positions, p.rotations)
    p.keepout_report = merge_reports(p.keepout_report, done)
    note = unresolved_warning((p.keepout_report or {}).get("unresolved"))
    if note:
        warnings.warn(note, stacklevel=2)   # called in place_board's body


class _Slider:
    """Geometry for :func:`resolve_intrusions`: who is where, and what a part
    at a candidate pose would run into."""

    def __init__(self, field, by_ref, positions, rotations, outline, regions):
        self.field, self.by_ref = field, by_ref
        self.positions, self.rotations = positions, rotations
        self.outline, self.regions = outline, regions or {}
        self.refs = [r for r in positions if r in by_ref]
        self.sides = side_map([by_ref[r] for r in self.refs])

    def apart(self, a, b) -> bool:
        return self.sides is not None and self.sides.apart(a, b)      # #634

    def rot(self, ref):
        return self.rotations.get(ref, self.by_ref[ref].rotation_deg)

    def rect(self, ref, pos=None):
        return geom.courtyard_rect_world(
            self.by_ref[ref], at=self.positions[ref] if pos is None else pos,
            rot_deg=self.rot(ref))

    def _overhang(self, rect) -> float:
        o = self.outline
        if o is None:
            return 0.0
        return (max(0.0, o[0] - rect[0]) + max(0.0, o[1] - rect[1])
                + max(0.0, rect[2] - o[2]) + max(0.0, rect[3] - o[3]))

    def _in_region(self, ref, pos) -> bool:
        if ref not in self.regions:
            return True
        region, (hw, hh) = self.regions[ref]
        off = _part_center_half(self.by_ref[ref], self.rot(ref))[0]
        kept = _clamp_to_region(pos, region, hw, hh, off)
        return abs(kept[0] - pos[0]) <= 1e-9 and abs(kept[1] - pos[1]) <= 1e-9

    def reach(self, ref) -> float:
        """How far ``ref`` may have to go: across the areas it is in, or (an
        owner) across its own, plus its own size."""
        x0, y0, x1, y1 = self.rect(ref)
        spans = [ob.box for ob in self.field.obstacles(
            self.by_ref, self.positions, self.rotations)]
        span = max((max(b[2] - b[0], b[3] - b[1]) for b in spans), default=0.0)
        return min(_REACH_CAP_MM, span + max(x1 - x0, y1 - y0) + 1.0)

    def slide(self, ref, step: float, fields, *, strict: bool = False,
              along: str = "") -> tuple[float, float] | None:
        """:meth:`_slide` past the first of ``fields`` that leaves it a pose. A hole
        is small, and with parts packed round it the nearest free pose can be
        further than it is wide; a notch can be wider than the search. So a board
        with holes or an outline polygon is then searched from side to side, on a
        coarser lattice, before the part is given up on (#633)."""
        reach, walled = self.reach(ref), _walled(self.field)
        passes = [(step, min(reach, _NEAR_MM) if walled else reach)]
        if walled:
            boxes = [self.outline] if self.outline else [self.rect(r) for r in self.refs]
            x0, y0, x1, y1 = (f(b[i] for b in (*boxes, self.rect(ref)))
                              for i, f in enumerate((min, min, max, max)))
            far = max(x1 - x0, y1 - y0)
            passes.append((step * math.ceil(far / _FAR_STEPS / step), far))
        for unit, limit in passes:
            for field in fields:
                self.field = field
                if (move := self._slide(ref, unit, limit, strict, along)) is not None:
                    return move
        return None

    def _slide(self, ref, step: float, reach: float, strict: bool = False,
               along: str = "") -> tuple[float, float] | None:
        """Move ``ref`` to the nearest pose on a ``step`` lattice about where it
        is that is legal: in no area, none of its own areas over a part, no
        courtyard it does not already overlap (``strict``: none at all), no
        further over the outline and inside its keep-in region; ``along`` an axis
        only when that is given. Returns the move, or ``None``."""
        part, here = self.by_ref[ref], self.positions[ref]
        rect0 = self.rect(ref)
        others = [(o, self.rect(o)) for o in self.refs if o != ref]
        # A part on the other side is no neighbour (#634), but it may still stand
        # in an area that ``ref`` carries: ``own`` below asks all of them.
        allowed = {o for o, r in others if self.apart(ref, o)
                   or (not strict and box_depth(rect0, r) > 0.0)}
        walls = [ob for ob in self.field.obstacles(
            self.by_ref, self.positions, self.rotations)
                 if ob.owner != ref and side_of(part) in ob.sides]
        over0 = self._overhang(rect0)
        own = ref in self.field.local
        for dx, dy in _lattice(reach, step):
            if (along == "x" and dy) or (along == "y" and dx):
                continue
            rect = (rect0[0] + dx, rect0[1] + dy, rect0[2] + dx, rect0[3] + dy)
            if self._overhang(rect) > over0 + TOL_MM:
                continue
            if any(box_depth(rect, r) > 0.0 and o not in allowed for o, r in others):
                continue
            if any(depth_in(rect, ob) > 0.0 for ob in walls):
                continue
            pos = (here[0] + dx, here[1] + dy)
            if not self._in_region(ref, pos):
                continue
            if own and any(
                    side_of(self.by_ref[o]) in ob.sides and depth_in(r, ob) > 0.0
                    for ob in self.field.owned(ref, part, pos, self.rot(ref))
                    for o, r in others):
                continue
            self.positions[ref] = pos
            return (dx, dy)
        return None


def _lattice(reach: float, step: float):
    """``(dx, dy)`` offsets on a ``step`` lattice out to ``reach``, ring by
    ring, nearest first within a ring, in a fixed order."""
    n = max(1, math.ceil(reach / step))
    for k in range(1, n + 1):
        ring = [(i, j) for i in range(-k, k + 1) for j in range(-k, k + 1)
                if max(abs(i), abs(j)) == k]
        ring.sort(key=lambda c: (c[0] * c[0] + c[1] * c[1], abs(c[1]), c))
        for i, j in ring:
            yield (i * step, j * step)


def resolve_intrusions(field: KeepoutField | None, by_ref: dict, positions: dict,
                       rotations: dict, *, pinned, step: float, outline=None,
                       regions: dict | None = None, sweeps: int = 6,
                       roomy: KeepoutField | None = None) -> dict | None:
    """Take every part out of the rule areas that bar it (mutates ``positions``).

    For each intrusion the intruder moves, to the nearest legal pose
    (:meth:`_Slider.slide`); when it is ``pinned`` or has none, the area's
    owner moves instead. ``roomy`` is the field with its margins on: a pose clear
    of that one is looked for first. Returns ``None`` when nothing was in an area (the
    usual case: nothing is touched), else ``{"moved": {ref: [dx, dy]},
    "cleared": [rows], "unresolved": [rows]}`` with the rows of
    :meth:`KeepoutField.intrusions` — ``unresolved`` is what is still inside."""
    if field is None:
        return None
    before = field.intrusions(by_ref, positions, rotations)
    if not before:
        return None
    s = _Slider(field, by_ref, positions, rotations, outline, regions)
    fields = (field,) if roomy is None or roomy is field else (roomy, field)
    moved: dict[str, list[float]] = {}
    stuck: set[str] = set()
    for _ in range(sweeps):
        rows = field.intrusions(by_ref, positions, rotations)
        progressed = False
        for row in rows:
            if depth_in(s.rect(row["ref"]), _obstacle(field, s, row)) <= 0.0:
                continue                    # an earlier move this sweep cleared it
            for m in (row["ref"], row["keepout_of"]):
                if not m or m in pinned or m in stuck or m not in positions:
                    continue
                move = s.slide(m, step, fields)
                if move is None:
                    stuck.add(m)
                    continue
                was = moved.get(m, [0.0, 0.0])
                moved[m] = [round(was[0] + move[0], 6), round(was[1] + move[1], 6)]
                progressed = True
                break
        if not (rows and progressed):
            break
    left = field.intrusions(by_ref, positions, rotations)
    still = {(r["ref"], r["keepout_of"], r["keepout"]) for r in left}
    return {"moved": dict(sorted(moved.items())),
            "cleared": [r for r in before
                        if (r["ref"], r["keepout_of"], r["keepout"]) not in still],
            "unresolved": left}


def _obstacle(field, s: _Slider, row: dict):
    """The posed area ``row`` names (its deepest, if the owner has two of a name)."""
    rect = s.rect(row["ref"])
    named = [ob for ob in field.obstacles(s.by_ref, s.positions, s.rotations)
             if (ob.owner or None) == row["keepout_of"] and ob.name == row["keepout"]]
    return max(named, key=lambda ob: depth_in(rect, ob))


def snap_blocker(field: KeepoutField | None, by_ref: dict, positions: dict,
                 rotations: dict):
    """``blocked(ref, pos)`` for the snap repair — would a step of ``ref`` to
    ``pos`` put it in an area that bars it? ``None`` with no field."""
    if field is None:
        return None

    def blocked(ref, pos) -> bool:
        part = by_ref.get(ref)
        if part is None:
            return False
        rect = geom.courtyard_rect_world(
            part, at=pos, rot_deg=rotations.get(ref, part.rotation_deg))
        return any(ob.owner != ref and side_of(part) in ob.sides
                   and depth_in(rect, ob) > 0.0
                   for ob in field.obstacles(by_ref, positions, rotations))
    return blocked


def merge_reports(*reports) -> dict | None:
    """One ``footprint_keepouts`` report from the snap stage's and the guard's:
    moves summed, ``cleared`` of both, ``unresolved`` of the last."""
    done = [r for r in reports if r]
    if not done:
        return None
    moved: dict[str, list[float]] = {}
    for r in done:
        for ref, (dx, dy) in r["moved"].items():
            was = moved.get(ref, [0.0, 0.0])
            moved[ref] = [round(was[0] + dx, 6), round(was[1] + dy, 6)]
    return {"moved": dict(sorted(moved.items())),
            "cleared": [row for r in done for row in r["cleared"]],
            "unresolved": done[-1]["unresolved"]}


def unresolved_warning(rows) -> str | None:
    """The placer's refusal, for ``warnings``: the parts it had to leave inside
    a rule area that bars footprints, or on a mounting hole. ``None`` when there
    is none. A part past the outline is not repeated here: the score lists it as
    off the board, and the outline check warns."""
    said = []
    areas = [r for r in rows or () if r.get("kind", AREA) == AREA]
    if areas:
        said.append(
            "footprint keep-out: UNRESOLVED — " + f"{len(areas)} part(s) left inside a rule "
            "area that bars footprints (KiCad DRC: items_not_allowed), no legal pose "
            "found: " + "; ".join(describe(r) for r in areas)
            + ". Move or unlock the part or the area's owner, or give the board more room.")
    holes = [r for r in rows or () if r.get("kind") == HOLE]
    if holes:
        said.append(
            f"mounting hole: UNRESOLVED — {len(holes)} part(s) left over a mounting hole, "
            "either held in place or with no clear pose: "
            + "; ".join(describe(r) for r in holes)
            + ". Move or unlock the part, move the hole, or give the board more room.")
    return " ".join(said) or None


def placed_intrusions(circuit) -> list[dict]:
    """The intrusions of a PLACED circuit (each part at its ``pcb_at_mm`` /
    ``at_mm``, rotation and layer), whichever path placed it."""
    parts = list(circuit.parts)
    field = keepout_field(parts, getattr(circuit, "board", None))
    if field is None:
        return []
    return field.intrusions(
        {p.ref: p for p in parts},
        {p.ref: (getattr(p, "pcb_at_mm", None) or p.at_mm) for p in parts},
        {p.ref: (p.rotation_deg if getattr(p, "pcb_rotation_deg", None) is None
                 else p.pcb_rotation_deg) for p in parts})


def placement_keepout_verdict(report: dict, circuit) -> list[str]:
    """Fold the placed circuit's intrusions into a placement report: with any,
    ``footprints_in_keepout`` lists them and ``legal`` is False. Returns the
    warning to raise (empty when the placement is clear, and ``report`` is
    then untouched)."""
    # past the outline is ``placement_legality``'s verdict: a locked connector may overhang
    rows = [r for r in placed_intrusions(circuit) if r.get("kind") != OUTLINE]
    if not rows:
        return []
    report["footprints_in_keepout"] = rows
    report["legal"] = False
    return [unresolved_warning(rows)]


def emit_keepout_verdict(report: dict, circuit, warnings_out: list) -> bool:
    """``build_pcb``'s call: fold the placed circuit's intrusions into its
    placement ``report`` (:func:`placement_keepout_verdict`, warnings appended
    to ``warnings_out``), and say whether the board carries an area of its own
    that bars footprints — fixed coordinates a recentre must not move away from.
    A mounting hole moves with the parts, so it pins nothing."""
    warnings_out.extend(placement_keepout_verdict(report, circuit))
    own = keepout_field([], getattr(circuit, "board", None))
    return own is not None and any(ob.kind == AREA for ob in own.fixed)
