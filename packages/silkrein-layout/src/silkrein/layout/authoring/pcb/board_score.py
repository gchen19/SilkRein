"""Board placement scorer — the PCB-side mirror of ``sch/boundary_score.py``.

A :class:`BoardScore` bundles tiered violation lists plus a lexicographic
acceptance key, so a placement-move loop can use the same "strictly decrease
the tuple, never trade up a tier" discipline the schematic scorer uses.

Tiers (highest severity first):

- ``constraint_violations`` — HARD, topmost. An infeasible *user* placement
  constraint (Phase 16 A1): two user-locked parts whose courtyards overlap, or
  a locked part whose courtyard escapes the board outline. The placer can't
  resolve these by moving parts (both/all are pinned), so they sit above the
  placer-controllable tiers — they signal "your constraints conflict", not "the
  placer did badly". Empty unless ``score_board`` is given ``locked_refs``.
- ``courtyard_overlaps`` — HARD. Any two part courtyards whose world AABBs
  (the pieces of a stepped one, :mod:`.stepped_shape`)
  overlap by more than :data:`OVERLAP_EPS_MM2`. Two parts physically can't
  occupy the same copper. (A locked/locked overlap is reported in
  ``constraint_violations`` instead, never double-counted here.)
- ``off_board_parts`` — a part courtyard not fully inside the board outline.
  (A locked part off-board is reported in ``constraint_violations`` instead.)
- ``keepout_violations`` — a sensitive part inside a switching-regulator
  quiet zone, or a connector whose courtyard isn't on a board edge.

``hpwl`` (node-count-weighted half-perimeter wirelength over pad world
positions) is the continuous tie-breaker — it never gates acceptance on its
own but orders moves that are tier-equal.

All geometry goes through :mod:`footprint_geom`, so courtyard/pad math matches
what ``pcb_writer`` emits. Positions are passed explicitly; the scorer only
reads ``part.pcb_at_mm`` / ``part.at_mm`` as a fallback when a ref is missing
from the ``positions`` map.

Units are millimetres throughout.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import footprint_geom, stepped_shape
from .keepout_field import OUTLINE, KeepoutField, describe
from .two_sides import side_map

# Courtyard AABB overlaps below this area are sub-pixel noise, not violations.
OVERLAP_EPS_MM2 = 0.01

# SR-2022: what the "courtyard" of every tier below actually is, for the notes.
# ``footprint_geom.courtyard_rect_world`` is the placer's SPACING ENVELOPE — the
# bounding box of the pads, the drawn ``*.CrtYd`` of a library footprint and,
# for a through-hole one, its silkscreen (stroke included) and Reference text,
# grown 0.25 mm a side. It is never smaller than the drawn courtyard and for a
# through-hole connector it is visibly larger (a 1x06 pin header: F.CrtYd
# 3.54 x 16.24 mm, envelope 4.09 x 18.33 mm), so a note that said "courtyards
# overlap" was reporting an overlap KiCad does not see for two parts whose
# F.CrtYd outlines were 1.6 mm apart.
ENVELOPE_NOUN = "spacing envelope"


@dataclass
class Violation:
    """One classified board-placement violation.

    ``refs`` are the component references involved (one for a single-part
    issue like off-board / keepout, two for a pairwise courtyard overlap).
    ``value`` carries the salient magnitude (overlap area mm², distance mm)
    for debugging and per-kind fixtures.
    """
    kind: str
    refs: list[str]
    detail: str = ""
    value: float = 0.0

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "refs": list(self.refs),
            "detail": self.detail,
            "value": round(self.value, 4),
        }


@dataclass
class BoardScore:
    """Tiered placement-violation buckets + lexicographic acceptance key.

    Use :meth:`acceptance_key` as the move-accept criterion: a candidate
    placement improves the board iff its key compares strictly less than the
    incumbent's. The leading :meth:`lex_tuple` enforces tier-strict
    improvement (never reduce a lower tier by introducing a higher one);
    ``hpwl`` breaks ties within an identical tuple.
    """
    constraint_violations: list[Violation] = field(default_factory=list)
    courtyard_overlaps: list[Violation] = field(default_factory=list)
    off_board_parts: list[Violation] = field(default_factory=list)
    keepout_violations: list[Violation] = field(default_factory=list)
    hpwl: float = 0.0
    #: SR-3528 — a part inside a rule area that bars footprints (another part's
    #: own, or the board's). A KiCad DRC error like a courtyard overlap, and
    #: counted in that tier of :meth:`lex_tuple`, so the refine never trades one
    #: in; listed apart, so a ``courtyard_overlaps`` row is always a pair.
    footprints_in_keepout: list[Violation] = field(default_factory=list)
    #: #377 — the same-side pairs whose envelopes overlap by a positive area at
    #: or under :data:`OVERLAP_EPS_MM2`, so in no tier. Not a violation and not
    #: in :meth:`lex_tuple` (the refine's key, and so every placement, is
    #: unchanged) or :meth:`to_dict`: KiCad's ``courtyards_overlap`` fires on
    #: 0.01 mm of DEPTH, and two courtyards meeting 0.01 mm deep along an edge
    #: overlap by ~0.008 mm². ``outline_fit.placement_legality`` judges them.
    courtyard_contacts: list[list[str]] = field(default_factory=list)

    def lex_tuple(self) -> tuple[int, int, int, int]:
        return (
            len(self.constraint_violations),
            len(self.courtyard_overlaps) + len(self.footprints_in_keepout),
            len(self.off_board_parts),
            len(self.keepout_violations),
        )

    def acceptance_key(self) -> tuple[tuple[int, int, int, int], float]:
        return (self.lex_tuple(), self.hpwl)

    def total_violations(self) -> int:
        return sum(self.lex_tuple())

    def to_dict(self) -> dict:
        out = self._tiers_dict()
        if self.footprints_in_keepout:
            # only when there is one: every other board keeps its stored shape
            out["summary"]["footprints_in_keepout"] = len(self.footprints_in_keepout)
            out["violations"]["footprints_in_keepout"] = [
                v.to_dict() for v in self.footprints_in_keepout]
        return out

    def _tiers_dict(self) -> dict:
        return {
            "summary": {
                "constraint_violations": len(self.constraint_violations),
                "courtyard_overlaps": len(self.courtyard_overlaps),
                "off_board_parts": len(self.off_board_parts),
                "keepout_violations": len(self.keepout_violations),
                "total": self.total_violations(),
                "hpwl": round(self.hpwl, 4),
            },
            "lex_tuple": list(self.lex_tuple()),
            "violations": {
                "constraint_violations": [v.to_dict() for v in self.constraint_violations],
                "courtyard_overlaps": [v.to_dict() for v in self.courtyard_overlaps],
                "off_board_parts": [v.to_dict() for v in self.off_board_parts],
                "keepout_violations": [v.to_dict() for v in self.keepout_violations],
            },
        }


def _resolve_position(part, positions: dict[str, tuple[float, float]]) -> tuple[float, float]:
    """Board position for ``part``: ``positions`` wins, else ``pcb_at_mm``, else ``at_mm``."""
    pos = positions.get(part.ref)
    if pos is not None:
        return pos
    return getattr(part, "pcb_at_mm", None) or part.at_mm


def _resolve_rotation(part, rotations: dict[str, float]) -> float:
    """Board rotation for ``part``: ``rotations`` wins, else ``part.rotation_deg``."""
    rot = rotations.get(part.ref)
    if rot is not None:
        return rot
    return part.rotation_deg


def _refs_on_nets(nets, net_names) -> set[str]:
    """All component refs appearing on any net whose name is in ``net_names``."""
    wanted = set(net_names)
    refs: set[str] = set()
    for net in nets or ():
        if net.name in wanted:
            for (ref, _pad) in net.nodes:
                refs.add(ref)
    return refs


def board_hpwl(parts, positions, rotations, nets) -> float:
    """Node-count-weighted HPWL over pad world positions.

    Port of ``cluster_autoplacer.compute_hpwl``, but the per-node coordinate
    is a *pad* world position (via :func:`footprint_geom.pad_world_positions`)
    rather than a schematic pin. Per-net HPWL is
    ``(maxx - minx) + (maxy - miny)`` over the net's placed pad coords, divided
    by ``max(1, node_count - 1)`` so every connection-pair weighs equally (the
    same rationale as ``compute_hpwl``). Nets with no placed nodes are skipped.
    Returns ``0.0`` when ``nets is None``.
    """
    if nets is None:
        return 0.0
    parts_by_ref = {p.ref: p for p in parts}
    pad_cache: dict[str, dict[str, tuple[float, float]]] = {}
    total = 0.0
    for net in nets:
        xs: list[float] = []
        ys: list[float] = []
        for (ref, pad) in net.nodes:
            part = parts_by_ref.get(ref)
            if part is None:
                continue
            pads = pad_cache.get(ref)
            if pads is None:
                pads = footprint_geom.pad_world_positions(
                    part,
                    at=_resolve_position(part, positions),
                    rot_deg=_resolve_rotation(part, rotations),
                )
                pad_cache[ref] = pads
            tip = pads.get(pad)
            if tip is None:
                # Pad not in the footprint catalog entry — fall back to anchor.
                tip = _resolve_position(part, positions)
            xs.append(tip[0])
            ys.append(tip[1])
        if not xs:
            continue
        net_hpwl = (max(xs) - min(xs)) + (max(ys) - min(ys))
        net_hpwl /= max(1, len(net.nodes) - 1)
        total += net_hpwl
    return total


def _footprints_in_keepout(parts, positions, rotations, back_refs,
                           keepouts: KeepoutField | None, shapes=None) -> list[Violation]:
    """SR-3528 — the parts inside a rule area that bars footprints on their side."""
    field_ = keepouts if keepouts is not None else KeepoutField(parts)
    if not field_:
        return []
    rows = field_.intrusions(
        {p.ref: p for p in parts},
        {p.ref: _resolve_position(p, positions) for p in parts},
        {p.ref: _resolve_rotation(p, rotations) for p in parts},
        back_refs=back_refs, shapes=shapes)
    return [Violation(kind="footprint_in_keepout",
                      refs=[r["ref"]] + ([r["keepout_of"]] if r["keepout_of"] else []),
                      detail=(describe(r) if r.get("kind") else
                              f"{describe(r)}: a rule area that bars footprints"),
                      value=r["depth_mm"]) for r in rows if r.get("kind") != OUTLINE]


def _past_the_polygon(parts, positions, rotations, locked, listed,
                      keepouts: KeepoutField | None) -> tuple[list, list]:
    """#633 — ``(off_board, locked_off_board)`` for the parts inside the outline's
    bounding box but outside its polygon; ``listed`` are already off the box."""
    if keepouts is None or not any(ob.kind == OUTLINE for ob in keepouts.fixed):
        return [], []
    rows = keepouts.intrusions(
        {p.ref: p for p in parts},
        {p.ref: _resolve_position(p, positions) for p in parts},
        {p.ref: _resolve_rotation(p, rotations) for p in parts})
    split: tuple[list, list] = ([], [])
    for r in rows:
        if r.get("kind") == OUTLINE and r["ref"] not in listed:
            pinned = r["ref"] in locked
            split[pinned].append(Violation(
                kind="locked_off_board" if pinned else "off_board", refs=[r["ref"]],
                detail=("locked part " if pinned else "") + describe(r),
                value=r["depth_mm"]))
    return split


def score_board(
    parts,
    positions: dict[str, tuple[float, float]],
    rotations: dict[str, float],
    outline_bbox: tuple[float, float, float, float],
    *,
    switcher_keepouts: list | None = None,
    nets: list | None = None,
    edge_tolerance_mm: float = 1.0,
    locked_refs: frozenset[str] | set[str] | None = None,
    regions: dict[str, tuple[float, float, float, float]] | None = None,
    relative_anchors: dict[str, tuple[str, str, float]] | None = None,
    back_refs: frozenset[str] | set[str] | None = None,
    keepouts: KeepoutField | None = None,
    shapes=None,
) -> BoardScore:
    """Score a board placement into tiered violations + HPWL.

    ``parts`` is a list of ``PartSpec``. ``positions[ref]`` / ``rotations[ref]``
    give each part's board placement; a missing ref falls back to
    ``part.pcb_at_mm`` then ``part.at_mm`` (rotation falls back to
    ``part.rotation_deg``).

    ``locked_refs`` (Phase 16 A1) is the set of refs the user pinned to an
    absolute pose via a ``.constraints.json`` anchor. When given, a courtyard
    overlap between two locked refs, or a locked ref off-board, is an infeasible
    *user constraint* — it is reported in ``constraint_violations`` (the topmost
    tier) and **excluded** from ``courtyard_overlaps`` / ``off_board_parts`` so
    it is never double-counted. ``None`` / empty ⇒ no constraint tier and the
    lower tiers behave exactly as before.

    ``regions`` (Phase 16 A2) maps a ref → ``(x0, y0, x1, y1)`` keep-in box; a
    part whose courtyard escapes its region is a ``region_violation`` in the
    constraint tier (an infeasible/unsatisfied user keep-in).

    ``relative_anchors`` (Phase 17 D2) maps a companion ref → ``(anchor_ref,
    anchor_pin, max_dist_mm)``; the companion's *nearest pad* must sit within
    ``max_dist_mm`` of the anchor part's pad, else a ``relative_anchor_violation``
    (constraint tier). The distance is measured here — post-legalize/refine — so
    a companion the legalizer had to shove off its pin is caught.

    ``back_refs`` (SR-2926) names the parts on B.Cu. When given, a courtyard
    overlap counts only between two parts on the same side, which is what
    KiCad's ``courtyards_overlap`` grades: a decoupler under a BGA on the back
    does not collide with the BGA. A part with holes, or copper on the other
    side, counts on both (#634, :mod:`.two_sides`): KiCad reports those against a
    part under it as a short or a hole clearance. ``None`` means every part is on one side.

    ``keepouts`` (SR-3528) is the circuit's :class:`~.keepout_field.KeepoutField`
    when the caller has one (the placer's carries the board's own rule areas);
    ``None`` reads each part's own areas from the catalog. A part inside an
    area that bars its side is a ``footprint_in_keepout``
    (``footprints_in_keepout``, counted with the courtyard tier).

    ``shapes`` (#162): the :class:`~.floorplan.verdict.Placed` of a circuit placed by its real
    shapes, which are then what is off the board, in a keepout or too near, not the boxes.

    Tiers:

    - **constraint_violations**: locked/locked courtyard overlap, a locked part
      off-board, or a region keep-in escape (see ``locked_refs`` / ``regions``).
    - **courtyard_overlaps**: every part-pair whose world courtyard AABBs
      overlap by more than :data:`OVERLAP_EPS_MM2` (excluding locked/locked).
    - **off_board_parts**: each part whose courtyard AABB is not fully inside
      ``outline_bbox`` (excluding locked parts).
    - **keepout_violations**: for each :class:`SwitcherKeepout`, the loop
      centroid is the mean of its placed ``loop_components``; any part deemed
      *sensitive* (its ref appears on a net named in ``sensitive_nets`` —
      requires ``nets``; skipped when ``nets is None``) within
      ``keepout_radius_mm`` of that centroid is flagged. Plus every
      ``role == "connector"`` part whose courtyard rect isn't within
      ``edge_tolerance_mm`` of any ``outline_bbox`` edge.
    """
    locked: frozenset[str] = frozenset(locked_refs or ())
    constraint_viol: list[Violation] = []
    courtyard_overlaps: list[Violation] = []
    contacts: list[list[str]] = []
    off_board: list[Violation] = []
    keepout: list[Violation] = []

    # Precompute each part's world courtyard AABB once.
    rects: dict[str, tuple[float, float, float, float]] = {}
    for part in parts:
        rects[part.ref] = footprint_geom.courtyard_rect_world(
            part,
            at=_resolve_position(part, positions),
            rot_deg=_resolve_rotation(part, rotations),
        ) if shapes is None else shapes.box(part.ref)

    # #1152: a radio module leaves room beside its T-shaped courtyard
    pieces = {} if shapes is not None else {part.ref: stepped_shape.pieces_world(
        part, _resolve_position(part, positions), _resolve_rotation(part, rotations))
        for part in parts}

    # Tier 0 — pairwise courtyard overlaps. A locked/locked pair is an
    # infeasible user constraint (neither can move): it is hoisted to the
    # constraint tier instead, never reported here.
    plist = list(parts)
    sides = None if back_refs is None else side_map(plist, back_refs, vias=False)
    for i in range(len(plist)):
        a = plist[i]
        ra = rects[a.ref]
        for j in range(i + 1, len(plist)):
            b = plist[j]
            if sides is not None and sides.apart(a.ref, b.ref):
                continue
            area = (stepped_shape.overlap_area(ra, pieces[a.ref], rects[b.ref], pieces[b.ref])
                    if shapes is None
                    else shapes.overlap(a.ref, b.ref, 2 * OVERLAP_EPS_MM2))
            if area > OVERLAP_EPS_MM2:
                if a.ref in locked and b.ref in locked:
                    constraint_viol.append(Violation(
                        kind="locked_overlap",
                        refs=[a.ref, b.ref],
                        detail=(f"locked parts {a.ref}/{b.ref} {ENVELOPE_NOUN}s overlap "
                                f"{area:.3f} mm² — both pinned, cannot separate"),
                        value=area,
                    ))
                else:
                    courtyard_overlaps.append(Violation(
                        kind="courtyard_overlap",
                        refs=[a.ref, b.ref],
                        detail=f"{a.ref}/{b.ref} {ENVELOPE_NOUN}s overlap {area:.3f} mm²",
                        value=area,
                    ))
            elif area > 0.0:
                contacts.append([a.ref, b.ref])

    # Tier 1 — each courtyard AABB must sit fully inside the board outline. A
    # locked part off-board is an infeasible user constraint (it can't be moved
    # back in) → hoisted to the constraint tier.
    ox0, oy0, ox1, oy1 = outline_bbox
    bx0, bx1 = min(ox0, ox1), max(ox0, ox1)
    by0, by1 = min(oy0, oy1), max(oy0, oy1)
    for part in parts:
        x0, y0, x1, y1 = rects[part.ref]
        if x0 < bx0 or y0 < by0 or x1 > bx1 or y1 > by1:
            if part.ref in locked:
                constraint_viol.append(Violation(
                    kind="locked_off_board",
                    refs=[part.ref],
                    detail=(f"locked part {part.ref} {ENVELOPE_NOUN} "
                            f"({x0:.2f},{y0:.2f})-({x1:.2f},{y1:.2f}) escapes outline "
                            f"({bx0:.2f},{by0:.2f})-({bx1:.2f},{by1:.2f})"),
                ))
            else:
                off_board.append(Violation(
                    kind="off_board",
                    refs=[part.ref],
                    detail=(f"{part.ref} {ENVELOPE_NOUN} ({x0:.2f},{y0:.2f})-({x1:.2f},{y1:.2f}) "
                            f"escapes outline ({bx0:.2f},{by0:.2f})-({bx1:.2f},{by1:.2f})"),
                ))

    loose, pinned = _past_the_polygon(
        parts, positions, rotations, locked,
        {r for v in (*off_board, *constraint_viol) if v.kind.endswith("off_board")
         for r in v.refs}, keepouts)
    off_board += loose
    constraint_viol += pinned

    # Constraint tier — region keep-in: each region-constrained part's courtyard
    # must sit fully inside its box. An escape is an infeasible/unsatisfied user
    # keep-in (region too small, or a hard anchor pinned outside its region).
    for ref, (rx0, ry0, rx1, ry1) in (regions or {}).items():
        if ref not in rects:
            continue
        x0, y0, x1, y1 = rects[ref]
        if x0 < rx0 or y0 < ry0 or x1 > rx1 or y1 > ry1:
            constraint_viol.append(Violation(
                kind="region_violation",
                refs=[ref],
                detail=(f"{ref} {ENVELOPE_NOUN} ({x0:.2f},{y0:.2f})-({x1:.2f},{y1:.2f}) "
                        f"escapes keep-in region "
                        f"({rx0:.2f},{ry0:.2f})-({rx1:.2f},{ry1:.2f})"),
            ))

    # Constraint tier — relative-to-pin anchors (Phase 17 D2): each companion's
    # nearest pad must land within ``max_dist_mm`` of its anchor part's pad.
    parts_by_ref = {p.ref: p for p in parts}
    for ref, (anchor_ref, anchor_pin, max_dist) in (relative_anchors or {}).items():
        comp = parts_by_ref.get(ref)
        anchor = parts_by_ref.get(anchor_ref)
        if comp is None or anchor is None:
            continue
        try:
            anchor_pads = footprint_geom.pad_world_positions(
                anchor, at=_resolve_position(anchor, positions),
                rot_deg=_resolve_rotation(anchor, rotations))
            comp_pads = footprint_geom.pad_world_positions(
                comp, at=_resolve_position(comp, positions),
                rot_deg=_resolve_rotation(comp, rotations))
        except KeyError:
            continue  # footprint not in catalog — can't measure, skip
        pad = anchor_pads.get(str(anchor_pin))
        if pad is None or not comp_pads:
            continue
        nearest = min(math.hypot(px - pad[0], py - pad[1])
                      for (px, py) in comp_pads.values())
        if nearest > max_dist:
            constraint_viol.append(Violation(
                kind="relative_anchor_violation",
                refs=[ref, anchor_ref],
                detail=(f"{ref} nearest pad {nearest:.2f} mm from "
                        f"{anchor_ref}.{anchor_pin} exceeds max_dist {max_dist:.2f} mm"),
                value=nearest,
            ))

    # Tier 2 — switcher keepouts + connector-on-edge.
    parts_by_ref = {p.ref: p for p in parts}
    for ko in (switcher_keepouts or ()):
        # Loop centroid from the placed loop components.
        cxs: list[float] = []
        cys: list[float] = []
        for ref in ko.loop_components:
            part = parts_by_ref.get(ref)
            if part is None:
                continue
            px, py = _resolve_position(part, positions)
            cxs.append(px)
            cys.append(py)
        if not cxs:
            continue
        cx = sum(cxs) / len(cxs)
        cy = sum(cys) / len(cys)

        if nets is not None and ko.sensitive_nets:
            sensitive_refs = _refs_on_nets(nets, ko.sensitive_nets)
            # The switcher's own loop components are expected to be near the
            # centroid — only foreign sensitive parts are violations.
            sensitive_refs -= set(ko.loop_components)
            for ref in sorted(sensitive_refs):
                part = parts_by_ref.get(ref)
                if part is None:
                    continue
                px, py = _resolve_position(part, positions)
                dist = ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5
                if dist < ko.keepout_radius_mm:
                    keepout.append(Violation(
                        kind="sensitive_in_keepout",
                        refs=[ref, ko.ref],
                        detail=(f"{ref} ({dist:.2f} mm from {ko.ref} switch loop) "
                                f"inside {ko.keepout_radius_mm:.2f} mm quiet zone"),
                        value=dist,
                    ))

    # Connector-on-edge: a connector's courtyard must touch a board edge.
    for part in parts:
        if getattr(part, "role", None) != "connector":
            continue
        x0, y0, x1, y1 = rects[part.ref]
        near_edge = (
            abs(x0 - bx0) <= edge_tolerance_mm
            or abs(x1 - bx1) <= edge_tolerance_mm
            or abs(y0 - by0) <= edge_tolerance_mm
            or abs(y1 - by1) <= edge_tolerance_mm
        )
        if not near_edge:
            keepout.append(Violation(
                kind="connector_off_edge",
                refs=[part.ref],
                detail=(f"{part.ref} (connector) courtyard "
                        f"({x0:.2f},{y0:.2f})-({x1:.2f},{y1:.2f}) "
                        f"not within {edge_tolerance_mm:.2f} mm of any board edge"),
            ))

    score = BoardScore(
        constraint_violations=constraint_viol,
        courtyard_overlaps=courtyard_overlaps,
        courtyard_contacts=contacts,
        off_board_parts=off_board,
        keepout_violations=keepout,
        footprints_in_keepout=_footprints_in_keepout(
            parts, positions, rotations, back_refs, keepouts, shapes),
    )
    score.hpwl = board_hpwl(parts, positions, rotations, nets)
    return score
