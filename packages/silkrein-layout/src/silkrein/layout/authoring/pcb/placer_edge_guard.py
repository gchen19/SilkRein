"""Final board-edge guard: no copper nearer a requested outline than the board's rule (#120).

The legalizer keeps the *courtyard* of every loose part inside a requested outline,
which says nothing of two kinds of part:

* a companion with a hard relative anchor, and its IC, are pinned while it runs. An
  IC against the edge puts the companion past it, and nothing brought it back: the
  score listed it in ``off_board_parts`` and the board shipped.
* a refine step, and the shift that puts the parts' box on the outline's corner,
  leave a courtyard flush with the edge. Its pads are then 0.25 mm from it, where
  KiCad asks for 0.5.

This pass runs last, on the settled poses. A part at fault is brought back by the
smallest move that leaves nothing worse, tried in this order:

1. every part together, when the user pinned none: the layout itself stays as it was;
2. the part alone, or an IC with the companions seated at its pins;
3. a companion with its IC and the IC's other companions;
4. every part the user did not pin.

"Nothing worse" is :func:`~.board_score.score_board`'s tiers, one by one: a move may
not break an anchor's ``max_dist``, overlap a part or take a connector off its edge.
What no such move clears stays where it was and is reported with the reason.

A board with nothing at fault, or with no requested outline, is not touched.
"""
from __future__ import annotations

import math

from silkrein.core.authoring.outline_shape import distance_to_polygon, point_in_polygon
from silkrein.parts.authoring.pcb.footprint_registry import catalog_entry
from silkrein.parts.authoring.pcb.pad_offsets import copper_pads

from . import footprint_geom as geom
from . import pad_clash
from .board_score import score_board
from .outline_fit import _pad_rect_world
from .placement_board import KICAD_DEFAULT_EDGE_CLEARANCE_MM
from .placer_envelope_guard import _depth, _offsets
from .two_sides import back_refs, side_map

#: KiCad's ``min_copper_edge_clearance`` default. The projects this repo writes do not
#: state another, so it is what DRC holds every built board to.
RULE_MM = KICAD_DEFAULT_EDGE_CLEARANCE_MM
_TOL_MM = 1e-4
#: A move is rounded up to this, so the coordinates stay short.
_STEP_MM = 0.05
#: How far past the shortest move that clears the edge a free place is looked for.
_REACH_MM = 5.0
_LATTICE_MM = 0.25


def _round_out(mm: float) -> float:
    """``mm`` away from zero to the next :data:`_STEP_MM`."""
    if abs(mm) <= _TOL_MM:
        return 0.0
    return math.copysign(math.ceil((abs(mm) - 1e-6) / _STEP_MM) * _STEP_MM, mm)


def _side_shape(a, b) -> tuple:
    """One straight side of an outline as a pad shape without width."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    return ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0, math.hypot(dx, dy) / 2.0, 0.0,
            -math.degrees(math.atan2(dy, dx))), 0.0


def _bare_rows(entry: dict) -> list[bool]:
    """Per catalog pad: is it a hole without copper? KiCad holds an unplated hole to no
    edge rule, but the ring round one is copper like any other (#1253).

    ``pad_meta`` has one record a number and one size of a slot, so a pad that shares its
    number with one of another size, and a slot, count as copper."""
    meta = entry.get("pad_meta") or {}
    sizes: dict[str, set] = {}
    for num, _at, size in entry["pads"]:
        sizes.setdefault(str(num), set()).add(tuple(size))

    def bare(num, size) -> bool:
        hole = meta.get(str(num)) or meta.get(num) or {}
        if hole.get("pad_type") != "np_thru_hole" or len(sizes[str(num)]) > 1:
            return False
        return (min(size) == max(size) <= (hole.get("drill_mm") or 0.0) + _TOL_MM
                or not any(str(layer).endswith(".Cu") for layer in hole.get("layers") or ["*.Cu"]))
    return [bare(num, size) for num, _at, size in entry["pads"]]


class _EdgeGuard:
    """State for one :func:`clear_the_edge` run. ``p`` is the ``_CascadePass``."""

    def __init__(self, p):
        self.p, self.by_ref, self.outline = p, p.by_ref, p.expl
        self.parts = list({q.ref: q for q in p.parts if q.ref in p.positions}.values())
        self.refs = [q.ref for q in self.parts]
        board = p.board
        polygon = [tuple(c) for c in board.outline_polygon or ()]
        self.polygon, self.cutouts = polygon, [list(c.polygon) for c in board.cutouts or ()]
        self.sides = [_side_shape(a, b) for poly in (polygon, *self.cutouts)
                      for a, b in zip(poly, poly[1:] + poly[:1], strict=True) if a != b]
        self.pinned = frozenset(p.locked_refs)
        self.layers = side_map(self.parts)
        self.host = {ref: t[0] for ref, t in (p.rel_targets or {}).items()}
        for q in self.parts:
            ic = (q.decouples or "").split(".")[0]
            if ic in self.by_ref and ic != q.ref:
                self.host.setdefault(q.ref, ic)

    # --- what is at fault ------------------------------------------------------

    def rot(self, ref):
        return self.p.rotations.get(ref, self.by_ref[ref].rotation_deg)

    def courtyard(self, ref, pos=None):
        return geom.courtyard_rect_world(
            self.by_ref[ref], at=pos or self.p.positions[ref], rot_deg=self.rot(ref))

    def _bare(self, ref) -> list[bool]:
        return _bare_rows(catalog_entry(self.by_ref[ref]))

    def copper(self, ref):
        """The boxes round the part's pads that carry copper."""
        entry = catalog_entry(self.by_ref[ref])
        at, rot = self.p.positions[ref], self.rot(ref)
        return [_pad_rect_world(pad, at, rot, copper)[0]
                for pad, copper, bare in zip(entry["pads"], copper_pads(entry),
                                             self._bare(ref), strict=True) if not bare]

    def _shape_gap(self, ref) -> float:
        """The least board between the part's copper and a side of the outline polygon
        or a cutout; minus the distance for a pad on the wrong side of it."""
        best = math.inf
        shapes = [shape for shape, bare in zip(pad_clash.pad_shapes_world(
            self.by_ref[ref], at=self.p.positions[ref], rot=self.rot(ref)),
            self._bare(ref), strict=True) if not bare]
        for shape, box in zip(shapes, self.copper(ref), strict=True):
            mid = ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
            for poly, inside in ((self.polygon, True), *((c, False) for c in self.cutouts)):
                if poly and point_in_polygon(mid, poly) != inside:
                    best = min(best, -distance_to_polygon(mid, poly))
            best = min(best, *(pad_clash.pad_gap(shape[1:], side) for side in self.sides))
        return best

    def gap(self, ref) -> float:
        """The least board between the part's copper and the edge (mm, negative past it)."""
        x0, y0, x1, y1 = self.outline
        best = min((g for b in self.copper(ref)
                    for g in (b[0] - x0, b[1] - y0, x1 - b[2], y1 - b[3])), default=math.inf)
        return min(best, self._shape_gap(ref)) if self.sides else best

    def score(self):
        p = self.p
        return score_board(
            p.parts, p.positions, p.rotations, p.outline,
            switcher_keepouts=p.switcher_keepouts, nets=p.circuit.nets,
            edge_tolerance_mm=p.cfg.edge_tolerance_mm, locked_refs=p.locked_refs,
            regions=p.region_rects, relative_anchors=p.rel_targets, keepouts=p.keepouts,
            back_refs=back_refs(p.parts))

    def faults(self) -> dict[str, float]:
        """``{ref: gap}`` of every part too near the edge, and of every part the user did
        not pin whose courtyard is past it."""
        off = {r for v in self.score().off_board_parts for r in v.refs}
        gaps = {r: self.gap(r) for r in self.refs}
        return {r: g for r, g in gaps.items() if g < RULE_MM - _TOL_MM or r in off}

    # --- moves -----------------------------------------------------------------

    @staticmethod
    def _tiers(score) -> tuple:
        return (len(score.constraint_violations), len(score.courtyard_overlaps),
                sum(v.value for v in score.courtyard_overlaps),
                len(score.off_board_parts), len(score.keepout_violations),
                len(score.footprints_in_keepout))

    def _inward(self, group) -> tuple[float, float] | None:
        """The shortest move that takes the group's copper and courtyards inside the
        outline's box, or None when the box is too small for it."""
        out = []
        for axis in (0, 1):
            low, high = -math.inf, math.inf
            for ref in group:
                boxes = [(self.courtyard(ref), 0.0), *((b, RULE_MM) for b in self.copper(ref))]
                for box, room in boxes:
                    low = max(low, self.outline[axis] + room - box[axis])
                    high = min(high, self.outline[axis + 2] - room - box[axis + 2])
            if low > high + _TOL_MM:
                return None
            move = _round_out(low if low > _TOL_MM else high if high < -_TOL_MM else 0.0)
            out.append(move if low - _TOL_MM <= move <= high + _TOL_MM
                       else min(max(move, low), high))
        return out[0], out[1]

    def _clear_of_others(self, group, dx, dy) -> bool:
        """Would the group, moved, overlap no part it does not overlap now?"""
        for ref in group:
            was = self.courtyard(ref)
            now = (was[0] + dx, was[1] + dy, was[2] + dx, was[3] + dy)
            for other in self.refs:
                if other in group or (self.layers and self.layers.apart(ref, other)):
                    continue
                box = self.courtyard(other)
                if _depth(now, box) > max(_depth(was, box), 1e-6):
                    return False
        return True

    def _try(self, group, offsets) -> tuple[float, float] | None:
        """Move the group by the first of ``offsets`` (from its shortest move) that clears
        its parts and makes nothing worse; None, and nothing moved, when none does."""
        inward = self._inward(group)
        if inward is None:
            return None
        was = {r: self.p.positions[r] for r in group}
        before = self._tiers(self.score())
        x0, y0, x1, y1 = self.outline
        boxes = [self.courtyard(r) for r in group]
        for ox, oy in offsets:
            dx, dy = inward[0] + ox, inward[1] + oy
            if (dx, dy) == (0.0, 0.0) or any(
                    b[0] + dx < x0 - _TOL_MM or b[1] + dy < y0 - _TOL_MM
                    or b[2] + dx > x1 + _TOL_MM or b[3] + dy > y1 + _TOL_MM for b in boxes):
                continue
            if not self._clear_of_others(group, dx, dy):
                continue
            for r in group:
                self.p.positions[r] = (was[r][0] + dx, was[r][1] + dy)
            if (all(self.gap(r) >= RULE_MM - _TOL_MM for r in group)
                    and all(b <= a + _TOL_MM for a, b in zip(
                        before, self._tiers(self.score()), strict=True))):
                return dx, dy
            self.p.positions.update(was)
        return None

    def _groups(self, ref) -> list[frozenset]:
        """What may move for ``ref``, in the order of the module docstring."""
        def family(ic):
            return frozenset({ic, *(r for r, h in self.host.items() if h == ic)})
        free = frozenset(self.refs) - self.pinned
        out = [family(ref), frozenset({ref})]
        if ref in self.host:
            out.append(family(self.host[ref]))
        return [g for g in dict.fromkeys([*out, free]) if ref in g and g <= free]

    def _record(self, moved, group, step) -> None:
        for r in group:
            was = moved.get(r, (0.0, 0.0))
            moved[r] = (was[0] + step[0], was[1] + step[1])

    def run(self) -> dict | None:
        before = self.faults()
        if not before:
            return None
        moved: dict[str, tuple[float, float]] = {}
        everything = frozenset(self.refs)
        user_placed = self.pinned or self.p.soft_refs or self.p.region_rects
        if not user_placed and (step := self._try(everything, [(0.0, 0.0)])):
            self._record(moved, everything, step)
        near = [(0.0, 0.0), *_offsets(_REACH_MM, _LATTICE_MM)]
        for ref in sorted(self.faults(), key=lambda r: (before.get(r, 0.0), r)):
            if ref in self.pinned or ref not in self.faults():
                continue                    # held, or an earlier move took it along
            for group in self._groups(ref):
                if step := self._try(group, near):
                    self._record(moved, group, step)
                    break
        left = self.faults()
        return {
            "rule_mm": RULE_MM,
            "moved": {r: [round(dx, 4), round(dy, 4)] for r, (dx, dy) in sorted(moved.items())},
            "cleared": sorted(set(before) - set(left)),
            "unresolved": [{"ref": r,
                            "copper_to_edge_mm": round(g, 4) if math.isfinite(g) else None,
                            "why": "locked" if r in self.pinned else "no_legal_pose"}
                           for r, g in sorted(left.items(), key=lambda x: (x[1], x[0]))]}


def clear_the_edge(p) -> None:
    """The cascade's call, after every pass that can move a part. ``p.edge_clearance`` is
    set when something was too near the edge: ``{"rule_mm", "moved": {ref: [dx, dy]},
    "cleared": [refs], "unresolved": [{"ref", "copper_to_edge_mm", "why"}]}``;
    ``copper_to_edge_mm`` is None for a part without copper, whose courtyard is over the edge."""
    if p.expl is not None:
        p.edge_clearance = _EdgeGuard(p).run()


def edge_warnings(placement_report: dict) -> list[str]:
    """The parts :func:`clear_the_edge` had to leave too near the edge, for ``warnings``."""
    report = placement_report.get("edge_clearance") or {}
    rows = report.get("unresolved")
    if not rows:
        return []
    why = {"locked": "locked in place", "no_legal_pose": "no legal pose found"}
    named = "; ".join(
        f"{r['ref']} ({_distance(r['copper_to_edge_mm'])}, {why[r['why']]})" for r in rows)
    return [(f"copper to board edge: UNRESOLVED — {len(rows)} part(s) left nearer the "
            f"requested outline than the {report['rule_mm']:g} mm rule or over it (KiCad "
            f"DRC: copper_edge_clearance): {named}. Move or unlock the part, or give the "
            "board more room.")]


def _distance(gap: float | None) -> str:
    if gap is None:
        return "no copper, courtyard over the edge"
    return f"copper {gap:g} mm from the edge" if gap >= 0 else f"copper {-gap:g} mm past the edge"
