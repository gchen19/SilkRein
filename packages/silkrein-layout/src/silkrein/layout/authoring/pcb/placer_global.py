"""Adaptive global-placement clearance and enclosure height-awareness.

Split out of :mod:`board_placer` (SR-604); re-exported there.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

from ..pcb_writer import PartSpec
from . import footprint_geom as geom
from .placer_legalize import _legalize
from .two_sides import side_map

# --- Phase 15 slice 4 P2: self-tuning global-placement clearance -----------

def _count_courtyard_overlaps(parts, positions, rotations) -> int:
    """Number of part-pairs whose *bare* world courtyard AABBs overlap — exactly
    what ``score_board`` flags as ``courtyard_overlaps`` (same rect + eps), so it
    is the authoritative post-legalize legality signal the adaptive global placer
    escalates against."""
    from .board_score import OVERLAP_EPS_MM2
    rects = {p.ref: geom.courtyard_rect_world(
        p, at=positions[p.ref], rot_deg=rotations.get(p.ref, p.rotation_deg))
        for p in parts}
    plist = list(parts)
    sides = side_map(plist)
    n = 0
    for i in range(len(plist)):
        ra = rects[plist[i].ref]
        for j in range(i + 1, len(plist)):
            if sides is not None and sides.apart(plist[i].ref, plist[j].ref):
                continue
            if geom.aabb_overlap_area(ra, rects[plist[j].ref]) > OVERLAP_EPS_MM2:
                n += 1
    return n


def _total_courtyard_overlap_area(parts, positions, rotations) -> float:
    """Σ pairwise world-courtyard AABB overlap area (mm²) — the *magnitude*
    companion to ``_count_courtyard_overlaps`` (which counts pairs).

    ``score_board``'s HARD tier only counts overlapping *pairs*, so once a pair
    grazes (area > ``OVERLAP_EPS_MM2``) its area is otherwise free to balloon: a
    refine move that rotates/pulls two parts already grazing at the seed can grow
    a 0.4 mm² graze into a 4 mm² body overlap (measured — same-net SYS caps
    shorting after an intent/HPWL rotation move) without ever raising the pair
    count, so the lex tier never rejects it. The refine guards on this total so a
    move can never make courtyard overlap worse than the seed. Lower = better."""
    rects = {p.ref: geom.courtyard_rect_world(
        p, at=positions[p.ref], rot_deg=rotations.get(p.ref, p.rotation_deg))
        for p in parts}
    plist = list(parts)
    sides = side_map(plist)
    total = 0.0
    for i in range(len(plist)):
        ra = rects[plist[i].ref]
        for j in range(i + 1, len(plist)):
            if sides is not None and sides.apart(plist[i].ref, plist[j].ref):
                continue
            total += geom.aabb_overlap_area(ra, rects[plist[j].ref])
    return total


def _keep_or_fall_back(first, got, cfg, expl):
    """SR-1914 — a requested outline the relaxation could not legalize inside.

    ``place_board`` runs its stages once; this decides whether that is the
    answer. Returns ``(placement, done)``.

    The force-directed arm spreads parts for routability; inside a tight
    requested outline (rp2040_min at 64 x 36 mm: 7 courtyard overlaps with the
    connectors already on the edges) the legalizer's outline keep-in then
    stacks what the spread pushed out. The cascade packs — it fits that board
    with none. So when the global result (``first is None``: this is the first
    pass) is physically illegal — courtyard overlaps / off-board courtyards —
    inside a requested outline, ``done`` is False and the caller runs the
    cascade on the same inputs; that second ``got`` is taken iff its
    ``(constraint, overlap, off-board)`` tiers are strictly better, and
    ``report["global_place"]`` then says so. A legal global placement, a free
    outline (nothing to stack against) and the cascade itself are always
    ``done`` on the first pass."""
    if first is None:
        lex = got.score.lex_tuple()
        retry = cfg.global_place and expl is not None and bool(lex[1] or lex[2])
        return got, not retry
    lex = first.score.lex_tuple()
    if got.score.lex_tuple()[:3] >= lex[:3]:
        return first, True
    got.report["global_place"] = {
        "enabled": True, "fell_back_to": "cascade",
        "reason": ("the force-directed placement did not fit the requested "
                   f"outline ({lex[1]} courtyard overlap(s), {lex[2]} part(s) "
                   "off the board); the cascade does better"),
        "global_lex_tuple": list(lex)}
    return got, True


# Share of its bounding square a relaxed interior fills — only used to size the
# interior for the outline-FREE edge arrangement (a requested outline gives the
# frame itself). Measured on rp2040_min: 0.6 leaves the interior taller than the
# ring (one connector 10 mm inside the outline), 0.45 and 0.35 are clean
# (55 x 62 / 58 x 64 mm), 0.25 only grows the board (68 x 71).
_INTERIOR_FILL = 0.45


def _global_connector_edges(connectors, interior, locked, *, cfg, expl,
                            clearance_mm: float, tables):
    """SR-1914 — the global placer's connector step, shared with the cascade.

    The force-directed arm kept its own policy: every connector in one column
    left of the interior. On rp2040_min at 64 x 36 mm that put 61 pads off the
    board (reported since SR-1899, not arranged). This asks the cascade's planner
    (:func:`connector_edges.plan_connector_edges`) the same question with the
    same thresholds — is one column the problem? — and when it is, writes the
    plan's rotations / boxes into ``tables`` (``rotations, box_half, offsets,
    half``) and returns ``(plan, fixed, seed_centre)``: the user's ``locked``
    poses plus the connectors' — what the relaxation holds as fixed anchors —
    and the middle of the region the connectors leave, where the interior's
    seed belongs.

    ``(None, locked, None)`` ⇒ the column is kept and nothing was touched, so
    every board the column already serves is byte-identical.
    """
    from .connector_edges import apply_edge_plan, plan_connector_edges
    box_half = tables[1]
    boxes = [box_half[p.ref] for p in interior]
    side = (sum(4.0 * hw * hh for hw, hh in boxes) / _INTERIOR_FILL) ** 0.5
    dims = (max([side, *(2 * hw for hw, _ in boxes)]),
            max([side, *(2 * hh for _, hh in boxes)]))
    plan = plan_connector_edges(
        connectors, cfg=cfg, clearance_mm=clearance_mm, interior_dims=dims,
        interior_boxes=boxes, expl=expl)
    if plan is None:
        return None, locked, None
    apply_edge_plan(plan, connectors, *tables)
    x0, y0, x1, y1 = plan.region
    return plan, {**locked, **plan.positions}, ((x0 + x1) / 2.0, (y0 + y1) / 2.0)


def _global_place_adaptive(circuit, cfg, half, rotations, parts, connectors,
                           locked_positions=None, offsets=None, seed_centre=None):
    """Slice-4 P2 self-tuning clearance. Re-relax the force-directed layout at a
    growing repulsion band and judge each by the *post-legalize* courtyard
    overlaps (the authoritative legality signal). Stop at the first band that
    legalizes cleanly (0 overlaps); a small board clears at the default band and
    is returned unescalated (keeps the slice-3 tight win), while a crowded large
    board — whose accumulated spring pull defeats the default band and the
    legalizer (slice-3 mcu: 4 residual overlaps, routed dirty 118) — escalates
    until its courtyards have room. If none clear within ``fd_adaptive_tries``,
    keep the band with the fewest overlaps. Returns the (un-legalized) FD
    positions for the chosen band; the caller legalizes as usual.

    ``offsets`` (SR-1804): courtyard-centre offsets of the parts whose box is not
    centred on its footprint origin; ``half`` is then their true half-size."""
    from .force_directed import force_directed_layout
    locked_positions = dict(locked_positions or {})
    fixed = frozenset(c.ref for c in connectors) | frozenset(locked_positions)
    clearance = cfg.fd_clearance_mm
    schedule: list[tuple[float, int]] = []
    best = None    # fewest-overlap fallback for a board that never clears
    chosen = None  # most-margin *0-overlap* band (the 5c extra-margin pick)
    zero_clear = None
    eff_margin = 0          # margin bands actually applied (escalated boards only)
    margin = max(0, cfg.fd_adaptive_margin_bands)
    g = cfg.grid_mm
    for _ in range(max(1, cfg.fd_adaptive_tries) + margin):
        positions, report = force_directed_layout(
            circuit, replace(cfg, fd_clearance_mm=clearance), half, rotations,
            fixed_positions=locked_positions, offsets=offsets,
            seed_centre=seed_centre)
        # Mirror the caller's finishing steps (legalize → grid-snap) so the
        # overlap count is the authoritative one the final score will report —
        # the 0.5 mm snap can nudge a tight pair back into overlap, so a pre-snap
        # check would stop a band too early.
        trial = dict(positions)
        _legalize(parts, trial, half, cfg, fixed=fixed, offsets=offsets)
        for r in list(trial):
            tx, ty = trial[r]
            trial[r] = (round(tx / g) * g, round(ty / g) * g)
        ov = _count_courtyard_overlaps(parts, trial, rotations)
        schedule.append((round(clearance, 3), ov))
        if best is None or ov < best[0]:
            best = (ov, clearance, positions, report)
        if ov == 0:
            # Latest 0-overlap band = most channel margin; only 0-overlap bands
            # update `chosen`, so a re-overlapped larger band can never be picked.
            chosen = (ov, clearance, positions, report)
            if zero_clear is None:
                zero_clear = clearance
                # 5c: the extra routing-margin bands apply ONLY to a board that
                # had to ESCALATE past the default band to become legal (crowded
                # / large). A board legal at the default band is already
                # comfortably spread (slice-3's tight win) and keeps margin 0 →
                # byte-identical. Oracle (47-part mcu): +1 band turns its lone
                # residual route clean (dirty 1→0) at −36% vs cascade; +2
                # over-spreads (dirty 2). So 1 band is the validated sweet spot.
                escalated = clearance > cfg.fd_clearance_mm + 1e-9
                eff_margin = margin if escalated else 0
            # Stop once we are `eff_margin` bands past the first legal band.
            if clearance >= zero_clear + eff_margin * cfg.fd_clearance_step_mm - 1e-9:
                break
        clearance += cfg.fd_clearance_step_mm
    ov, clearance, positions, report = chosen or best
    report = dict(report)
    report["adaptive"] = {"clearance_mm": round(clearance, 3),
                          "overlaps": ov, "schedule": schedule,
                          "margin_bands": eff_margin}
    return positions, report


# --- enclosure height-awareness (issue SR-90 slice 2) ------------------------

def _resolve_enclosure_heights(
    parts: list[PartSpec],
    positions: dict[str, tuple[float, float]],
    rotations: dict[str, float],
    outline: tuple[float, float, float, float],
    backside_refs: frozenset,
    enclosure,
    part_heights: Optional[dict[str, float]],
    board_thickness_mm: float,
) -> tuple[frozenset, dict]:
    """Height-aware side assignment against an enclosure (tractable half).

    Given the final XY placement, for each part whose height exceeds the head
    room its **current** side allows — the global cavity budget or the ceiling
    of any height zone its courtyard overlaps — flip it to the **bottom** when
    the bottom budget accommodates it (the ``side="opposite"`` backside
    mechanism ``BoardPlacement`` already exposes). Parts that fit neither side
    are surfaced as an ``unresolved`` penalty rather than silently kept.

    This is the *rejection/penalty* term the issue-SR-90 objective calls for,
    applied as a bounded post-pass (no re-architecture of the annealer): a
    default-``None`` ``enclosure`` leaves the placement byte-identical. Only
    top→bottom flips are applied (expressible via ``backside_refs``); optimal
    cross-side height splitting stays research-grade (see the PR note).

    Returns ``(new_backside_refs, report)``.
    """
    from silkrein.core.enclosure_spec import (  # core since SR-3091: no fab import
        EnclosureSpec,
        _Frame,
        _rect_overlap,
        parse_enclosure_spec,
    )
    from silkrein.parts.threed.heights import heuristic_height_mm

    enc = (enclosure if isinstance(enclosure, EnclosureSpec)
           else parse_enclosure_spec(enclosure))
    ex, ey, ez = enc.internal_size_mm
    board_bottom = enc.standoff_height_mm
    board_top = board_bottom + board_thickness_mm
    top_budget = ez - board_top - enc.top_clearance_mm
    bottom_budget = board_bottom - enc.bottom_clearance_mm

    bw = outline[2] - outline[0]
    bh = outline[3] - outline[1]
    offset = (enc.board_offset_mm if enc.board_offset_mm is not None
              else ((ex - bw) / 2.0, (ey - bh) / 2.0))
    frame = _Frame(outline, offset)
    heights = part_heights or {}

    def _ceiling(side: str, rect_c) -> float:
        c = top_budget if side == "top" else bottom_budget
        for zone in enc.zones:
            if zone.side not in (side, "both"):
                continue
            if _rect_overlap(rect_c, zone.rect_mm) is not None:
                c = min(c, zone.max_height_mm)
        return c

    new_backside = set(backside_refs)
    flipped: list[str] = []
    unresolved: list[dict] = []
    penalty = 0.0
    for p in parts:
        if p.ref not in positions:
            continue
        h = heights.get(p.ref)
        if h is None:
            hh, _note = heuristic_height_mm(p.footprint)
            h = hh
        if h is None:
            continue  # unverifiable height → nothing to decide (checker flags it)
        cur_side = ("bottom" if (p.ref in new_backside or p.layer == "B.Cu")
                    else "top")
        rect_w = geom.courtyard_rect_world(
            p, at=positions[p.ref], rot_deg=rotations.get(p.ref, p.rotation_deg))
        rect_c = frame.to_cavity_rect(rect_w)
        if h <= _ceiling(cur_side, rect_c) + 1e-9:
            continue
        # Current side busts its ceiling — try the other side.
        other = "bottom" if cur_side == "top" else "top"
        if h <= _ceiling(other, rect_c) + 1e-9 and other == "bottom":
            new_backside.add(p.ref)
            flipped.append(p.ref)
        else:
            over = h - _ceiling(cur_side, rect_c)
            penalty += max(0.0, over)
            unresolved.append({"ref": p.ref, "side": cur_side,
                               "height_mm": round(h, 4),
                               "over_mm": round(max(0.0, over), 4)})

    report = {
        "enabled": True,
        "flipped_to_bottom": sorted(flipped),
        "unresolved": unresolved,
        "penalty_mm": round(penalty, 4),
        "top_budget_mm": round(top_budget, 4),
        "bottom_budget_mm": round(bottom_budget, 4),
    }
    return frozenset(new_backside), report

