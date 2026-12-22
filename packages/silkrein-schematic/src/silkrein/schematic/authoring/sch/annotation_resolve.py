"""The collision walk: ``resolve_annotation_collisions``, the per-item shift / stub-extend /
rotation search, co-rotation rescue and the overlap score.

Split out of :mod:`annotation_collisions` (SR-1815); re-exported there.
"""
from __future__ import annotations

import warnings
from dataclasses import replace
from typing import Optional

from .annotation_model import (
    _CARDINALS,
    _OCTANTS,
    _ROTATION_CANDIDATES,
    _SHIFT_DISTANCES_MM,
    ANNOTATION_CLEAR_RADIUS_MM,
    MAX_ANNOTATION_SHIFT_ITERS,
    AnnotationItem,
    _collides_with_any,
    _padded,
    _shifted_bbox,
    _sort_key,
)
from .bbox_touch import overlap_area as _overlap_area  # SR-2400: was a strict private copy
from .geometry import bbox_overlap, segment_crosses_bbox


def resolve_annotation_collisions(
    items: list[AnnotationItem],
    body_bboxes: list[tuple[float, float, float, float]],
    *,
    hard_body_bboxes: list[tuple[float, float, float, float]] | None = None,
) -> list[AnnotationItem]:
    """Iteratively resolve text-vs-text and text-vs-body collisions.

    Algorithm (Decision #5 — iterate, don't optimize):

    1. Sort items deterministically (pinned first, then priority).
    2. For each non-pinned item:

       a. Build a transient obstacle list = ``body_bboxes`` + every
          OTHER item's current bbox + ``ANNOTATION_CLEAR_RADIUS_MM``
          padding on each.
       b. If this item's current bbox doesn't overlap any obstacle:
          keep its anchor / direction.
       c. Otherwise try the 4 cardinals at distances ``_SHIFT_DISTANCES_MM``
          from the original anchor. Pick the first clear position.
       d. If no clear position: ``warnings.warn`` and keep the
          original anchor.

    3. Repeat up to ``MAX_ANNOTATION_SHIFT_ITERS`` outer passes — each
       pass may free space for items that bailed.
    4. Return a new list (the input list is never mutated; each
       returned item is a fresh ``AnnotationItem`` via ``dataclasses.replace``
       so callers can rely on positional preservation).

    Pinned items keep their anchor verbatim — their bboxes still
    appear in the obstacle list for every other item.
    """
    # Stable order. Pinned first; then by priority (lower number = wins);
    # then by uuid + index for determinism.
    indexed = sorted(enumerate(items), key=lambda p: _sort_key(*p))

    # Working state: current (anchor, direction, bbox) keyed by original index.
    current: dict[int, AnnotationItem] = {i: it for i, it in enumerate(items)}

    # Pre-pad SOFT body bboxes so we don't repad on every collision
    # check. HARD body bboxes are NOT padded — labels are allowed to
    # sit flush against the body edge (text-direction touching the
    # edge exactly). Padding hard bodies turns a "label-flush-with-
    # body-edge" rot=180 into a 0.5 mm hard overlap, which loses
    # to a vertical rot=90 candidate that cuts through many pin
    # rows but technically misses the (padded) body bbox.
    padded_bodies = [_padded(bb, ANNOTATION_CLEAR_RADIUS_MM) for bb in body_bboxes]
    padded_hard_bodies = list(hard_body_bboxes or [])

    for _ in range(MAX_ANNOTATION_SHIFT_ITERS):
        # ``placed_indexed`` mirrors ``placed_obstacles`` but carries
        # the *original index* of each obstacle so we can locate the
        # item it belongs to in ``current`` (needed for co-rotation
        # rescue: rotating an already-placed item to free space for
        # a stuck one).
        placed_obstacles: list[tuple[float, float, float, float]] = []
        placed_indexed: list[tuple[int, tuple[float, float, float, float]]] = []
        # Fully pinned items are obstacles for everyone.
        for j, it in current.items():
            if it.is_pinned:
                bb = _padded(it.text_bbox, ANNOTATION_CLEAR_RADIUS_MM)
                placed_obstacles.append(bb)
                placed_indexed.append((j, bb))
        moved_any = False
        for orig_idx, _it in indexed:
            item = current[orig_idx]
            if item.is_pinned:
                continue

            soft = list(padded_bodies) + placed_obstacles
            obstacles = soft + padded_hard_bodies

            # Fast path: current position is clear of already-placed
            # higher-priority items + bodies (hard AND soft).
            if not _collides_with_any(item.text_bbox, obstacles):
                bb = _padded(item.text_bbox, ANNOTATION_CLEAR_RADIUS_MM)
                placed_obstacles.append(bb)
                placed_indexed.append((orig_idx, bb))
                continue

            resolution = _resolve_one_item(item, soft, padded_hard_bodies)
            if resolution is None:
                # Greedy failed. Try co-rotation rescue: for each
                # already-placed item that's blocking us, attempt to
                # rotate it to a position that (a) doesn't collide
                # with anything else, (b) doesn't collide with us
                # at our current rotation. If we find such a swap,
                # apply it and re-check ourself.
                rescue = _try_co_rotation_rescue(
                    item, current, indexed, placed_indexed,
                    padded_bodies + padded_hard_bodies,
                )
                if rescue is not None:
                    co_idx, _co_old, co_new = rescue
                    # Apply the rescuer's new placement.
                    current[co_idx] = co_new
                    new_padded = _padded(co_new.text_bbox, ANNOTATION_CLEAR_RADIUS_MM)
                    # Rebuild placed_obstacles to reflect the swap.
                    placed_obstacles = []
                    placed_indexed_new: list[tuple[int, tuple[float, float, float, float]]] = []
                    for pi, _pb in placed_indexed:
                        new_bb = _padded(current[pi].text_bbox, ANNOTATION_CLEAR_RADIUS_MM)
                        placed_obstacles.append(new_bb)
                        placed_indexed_new.append((pi, new_bb))
                    placed_indexed = placed_indexed_new
                    # Now re-try ourselves at rot=0 (and via the
                    # normal resolver chain).
                    new_soft = list(padded_bodies) + placed_obstacles
                    new_obstacles = new_soft + padded_hard_bodies
                    if not _collides_with_any(item.text_bbox, new_obstacles):
                        bb = _padded(item.text_bbox, ANNOTATION_CLEAR_RADIUS_MM)
                        placed_obstacles.append(bb)
                        placed_indexed.append((orig_idx, bb))
                        moved_any = True
                        continue
                    resolution = _resolve_one_item(
                        item, new_soft, padded_hard_bodies,
                    )
            if resolution is None:
                snippet = item.name[:40] + ("..." if len(item.name) > 40 else "")
                warnings.warn(
                    f"annotation-dedup: couldn't deconflict "
                    f"{item.kind} '{snippet}' (uuid={item.uuid}); "
                    f"emitting at original anchor "
                    f"({item.anchor[0]:.2f}, {item.anchor[1]:.2f})",
                    stacklevel=2,
                )
                bb = _padded(item.text_bbox, ANNOTATION_CLEAR_RADIUS_MM)
                placed_obstacles.append(bb)
                placed_indexed.append((orig_idx, bb))
                continue

            new_anchor, new_rotation, new_bbox = resolution
            current[orig_idx] = replace(
                item,
                anchor=new_anchor,
                rotation_deg=new_rotation,
                text_bbox=new_bbox,
            )
            bb = _padded(new_bbox, ANNOTATION_CLEAR_RADIUS_MM)
            placed_obstacles.append(bb)
            placed_indexed.append((orig_idx, bb))
            moved_any = True

        # User directive: iterate until no boundary overlap, not just
        # until items stop moving. Walk the final-bbox state, count
        # overlaps; bail out only when every item is clear OR we hit
        # the iteration cap. ``moved_any=False`` alone means the
        # resolver got stuck — but the same set of moves *might* find
        # a different equilibrium next round when item ordering or
        # priority interactions shift, especially after my acceptance
        # loosening — so keep iterating until residual=0 is achieved
        # or we exhaust the cap.
        body_obstacles_for_check = padded_bodies + padded_hard_bodies
        residual_now = 0
        final_bboxes_check = [
            (i, _padded(current[i].text_bbox, ANNOTATION_CLEAR_RADIUS_MM))
            for i in range(len(items))
        ]
        for orig_idx, my_bb in final_bboxes_check:
            if current[orig_idx].is_pinned:
                continue
            if any(
                bbox_overlap(my_bb, ob, margin=0.01)
                for ob in body_obstacles_for_check
            ):
                residual_now += 1
                continue
            for other_idx, other_bb in final_bboxes_check:
                if other_idx != orig_idx and bbox_overlap(my_bb, other_bb, margin=0.01):
                    residual_now += 1
                    break
        if residual_now == 0:
            break
        if not moved_any:
            # No item moved this round AND residual still > 0 — we're
            # truly stuck in this strategy. Break out of the cap loop
            # so we don't burn iterations on a stable bad state.
            break

    # Post-resolver residual check — iterate one more time over the
    # final state and count items whose padded bbox still overlaps
    # any other item's padded bbox or any padded body. Emit a single
    # summary warning so callers can see the residual count without
    # scanning a per-item warning torrent.
    residual: list[tuple[str, str, int]] = []
    final_bboxes = [
        (i, _padded(current[i].text_bbox, ANNOTATION_CLEAR_RADIUS_MM))
        for i in range(len(items))
    ]
    body_obstacles = padded_bodies + padded_hard_bodies
    for orig_idx, my_bb in final_bboxes:
        my_item = current[orig_idx]
        if my_item.is_pinned:
            continue
        # Count overlaps with bodies + peer items.
        overlap_count = sum(
            1 for ob in body_obstacles
            if bbox_overlap(my_bb, ob, margin=0.01)
        )
        for other_idx, other_bb in final_bboxes:
            if other_idx == orig_idx:
                continue
            if bbox_overlap(my_bb, other_bb, margin=0.01):
                overlap_count += 1
        if overlap_count > 0:
            residual.append((my_item.kind, my_item.name, overlap_count))
    if residual:
        # Sort worst-first so the summary's first names are the
        # biggest offenders.
        residual.sort(key=lambda r: -r[2])
        worst = residual[:5]
        worst_str = ", ".join(
            f"{kind} '{name}' (x{n})" for kind, name, n in worst
        )
        warnings.warn(
            f"annotation-dedup: {len(residual)} item(s) still overlap "
            f"after {MAX_ANNOTATION_SHIFT_ITERS} iterations; worst: "
            f"{worst_str}",
            stacklevel=2,
        )

    return [current[i] for i in range(len(items))]


def _try_co_rotation_rescue(
    stuck_item: AnnotationItem,
    current: dict[int, AnnotationItem],
    indexed: list[tuple[int, AnnotationItem]],
    placed_indexed: list[tuple[int, tuple[float, float, float, float]]],
    padded_bodies: list[tuple[float, float, float, float]],
) -> Optional[tuple[int, AnnotationItem, AnnotationItem]]:
    """When greedy fails for ``stuck_item``, try rotating an
    already-placed item to free space.

    For each placed item that overlaps ``stuck_item``'s current bbox:
    if that item ``can_rotate``, walk its rotation candidates looking
    for one that (a) doesn't collide with the rest of the placed pool,
    (b) doesn't collide with ``stuck_item``'s ORIGINAL bbox. Return
    the first match as ``(orig_idx, old_item, new_item)`` so the
    caller can apply the swap.

    Returns ``None`` if no swap is possible.
    """
    stuck_bb = _padded(stuck_item.text_bbox, ANNOTATION_CLEAR_RADIUS_MM)
    for pi, pbb in placed_indexed:
        # Does this placed item actually collide with the stuck item?
        if not bbox_overlap(stuck_bb, pbb, margin=0.01):
            continue
        placed_item = current[pi]
        if placed_item.is_pinned or placed_item.rotation_locked:
            continue
        table = placed_item.text_bbox_at_rotation
        if not table:
            continue
        # Build the obstacle set for the rescuer = everything else
        # placed (minus itself) + bodies + the stuck item's bbox.
        others = [bb for opi, bb in placed_indexed if opi != pi]
        others.append(stuck_bb)
        others.extend(padded_bodies)
        ax, ay = placed_item.anchor
        for rot in _ROTATION_CANDIDATES:
            if rot == placed_item.rotation_deg:
                continue
            if rot not in table:
                continue
            cand_bb = table[rot]
            cand_padded = _padded(cand_bb, ANNOTATION_CLEAR_RADIUS_MM)
            if _collides_with_any(cand_padded, others):
                continue
            # Found a rescue rotation that clears everything else
            # and gives stuck_item room at its current rotation.
            new_item = replace(
                placed_item, rotation_deg=rot, text_bbox=cand_bb,
            )
            return (pi, placed_item, new_item)
    return None


def _resolve_one_item(
    item: AnnotationItem,
    obstacles: list[tuple[float, float, float, float]],
    hard_obstacles: list[tuple[float, float, float, float]] | None = None,
) -> Optional[tuple[tuple[float, float], int, tuple[float, float, float, float]]]:
    """Find a non-overlapping placement for ``item``.

    Returns ``(new_anchor, new_rotation, new_bbox)`` or ``None`` if no
    placement strictly improves the current one (overlap-count-wise).

    Moves tried, in priority order (translation first, rotation last):

    1. **Stub extension along ``outward``, NO rotation**
       (``can_extend_stub``). Try lengthening the wire stub
       (and optionally shortening into the inward-cap region) at
       the item's CURRENT rotation only. Cheapest visual change —
       the label stays horizontal/vertical the way it already is,
       just lands at a different X (or Y).
    2. **Free cardinal shift, NO rotation** (``can_shift_anchor``).
       FULLY_MUTABLE items get the four cardinals at the same
       rotation.
    3. **Rotation only at the original anchor** (``can_rotate``).
       Last resort that keeps the wire endpoint put but flips the
       label axis. Reliably creates new collisions when the
       neighbors are at fine pin pitch, so escalated to here from
       the original Stage 1 position.
    4. **Combined shift + rotation** (everything together). When
       pure translation and pure rotation both failed, search the
       full grid as a final attempt.

    All stages use the *minimum-overlap* criterion (see
    :func:`_try_rotations`): pick whichever candidate has the fewest
    obstacle overlaps. Only return a result if STRICTLY better than
    the item's current placement.
    """
    # Stage 1 — stub extension along outward, NO rotation.
    if item.can_extend_stub:
        extended = _try_outward_shifts(
            item, obstacles, hard_obstacles=hard_obstacles,
            try_rotations=False,
        )
        if extended is not None:
            new_anchor, new_rot, new_bbox = extended
            return (new_anchor, new_rot, new_bbox)

    # Stage 2 — free cardinal shift for fully-mutable, NO rotation.
    if item.can_shift_anchor:
        for dist in _SHIFT_DISTANCES_MM:
            for dx_u, dy_u in _CARDINALS:
                cand_anchor = (
                    item.anchor[0] + dx_u * dist,
                    item.anchor[1] + dy_u * dist,
                )
                cand_bb = _shifted_bbox(item, cand_anchor)
                all_obs = obstacles + (hard_obstacles or [])
                if not _collides_with_any(cand_bb, all_obs):
                    return (cand_anchor, item.rotation_deg, cand_bb)

    # Stage 3 — rotation only at the original anchor (LAST RESORT 1).
    # Gated on the item currently having HARD-body overlap. Soft
    # overlaps (label-vs-label, label-vs-pin_text) don't justify a
    # rotation: rotating a horizontal label to vertical swaps a
    # 1.5 mm-tall band of overlap for a ~20 mm-tall vertical bar
    # that almost always collides with adjacent pin rows (the
    # BQ25622-cluster failure). Keep horizontal text horizontal
    # unless we'd otherwise render it INSIDE a body.
    has_hard_overlap = bool(hard_obstacles) and any(
        _overlap_area(item.text_bbox, hb) > 0.0 for hb in hard_obstacles
    )
    if item.can_rotate and has_hard_overlap:
        rotated = _try_rotations(
            item, item.anchor, obstacles, hard_obstacles=hard_obstacles,
        )
        if rotated is not None:
            new_rot, new_bbox = rotated
            return (item.anchor, new_rot, new_bbox)

    # Stage 4 — body-escape min-overlap fallback (labels-as-linkages).
    # Solar_charger comeback measured body × label = 73 on
    # mcu_touch_display: Stages 1-3 above search for a FULLY clear
    # candidate (no overlap with any obstacle). On dense schematics
    # no such candidate exists — every shift direction is blocked
    # by either a body or a peer label — so the resolver returns
    # None and `resolve_annotation_collisions` emits the label at
    # its original (body-overlapping) position.
    #
    # The fix: when no fully-clear translation exists, walk the
    # shift grid and pick the candidate with the LOWEST _score()
    # — `(hard_count, hard_area, soft_count, soft_area)` lex-tuple
    # weights body overlap above peer-label overlap. A candidate
    # that escapes the body (hard_count=0) but lands on a peer
    # label (soft_count>0) ALWAYS beats the original-inside-body
    # placement. That trades a peer-label overlap for a body
    # escape — visually less catastrophic, and the resolver's
    # outer iteration may rescue the peer overlap on a later pass.
    #
    # Gated on the item currently having HARD-body overlap, same
    # rationale as Stage 3: if the current placement is body-clear,
    # don't move it to introduce new soft overlaps.
    has_hard = bool(hard_obstacles) and any(
        _overlap_area(item.text_bbox, hb) > 0.0 for hb in hard_obstacles
    )
    if item.can_shift_anchor and has_hard:
        current_score = _score(item.text_bbox, obstacles, hard_obstacles)
        best_score = current_score
        best_anchor: Optional[tuple[float, float]] = None
        best_bbox: Optional[tuple[float, float, float, float]] = None
        best_rot = item.rotation_deg
        # Direction set: cardinals only when the shift will emit a
        # connecting wire stub (pin-bonded labels — stub from pin
        # tip to new anchor must be axis-aligned, KiCad's wire
        # crossing checks only handle horizontal/vertical segments).
        # Use the full 8-octant set when the label is truly free-
        # shifting (no stub emission) — diagonal candidates expand
        # the body-escape space for labels stuck between adjacent
        # bodies along all four cardinal axes.
        directions = _CARDINALS if item.pin_tip_bond is not None else _OCTANTS

        # Validation helper: for pin_tip_bond shifts, the resolver
        # emits a wire stub from the pin to the new anchor. If that
        # stub would cross a hard body, the shift trades a body × label
        # overlap for a body × wire overlap — worse on every audit.
        # Reject such candidates so the resolver keeps the original.
        def _stub_crosses_body(cand: tuple[float, float]) -> bool:
            if item.pin_tip_bond is None or hard_obstacles is None:
                return False
            from .geometry import segment_crosses_bbox as _seg_x
            px, py = item.pin_tip_bond
            for bb in hard_obstacles:
                if _seg_x((px, py), cand, bb, margin=0.01):
                    return True
            return False
        # Translation + rotation combinations: at each translation
        # candidate, try all rotations from the bbox table when
        # item.can_rotate. Stages 4-5's prior removal (combined
        # shift + rotation) targeted FIRST-CLEAR behavior; Stage 4's
        # strict min-overlap criterion + the `score < best_score`
        # gate rules out the BQ25622 "rotation that doesn't escape"
        # case by construction — a rotation that doesn't strictly
        # improve the lex tuple loses to the alternative.
        rot_table = item.text_bbox_at_rotation if item.can_rotate else None
        for dist in _SHIFT_DISTANCES_MM:
            for dx_u, dy_u in directions:
                cand_anchor = (
                    item.anchor[0] + dx_u * dist,
                    item.anchor[1] + dy_u * dist,
                )
                # Reject candidates whose stub wire would cross a
                # hard body — trading a body × label for a body × wire
                # loses on every audit metric.
                if _stub_crosses_body(cand_anchor):
                    continue
                # Try the item's current rotation first.
                cand_bb = _shifted_bbox(item, cand_anchor)
                score = _score(cand_bb, obstacles, hard_obstacles)
                if score < best_score:
                    best_score = score
                    best_anchor = cand_anchor
                    best_bbox = cand_bb
                    best_rot = item.rotation_deg
                # Then try other rotations at the same anchor when
                # the table is available.
                if rot_table is not None:
                    dx_t = cand_anchor[0] - item.anchor[0]
                    dy_t = cand_anchor[1] - item.anchor[1]
                    for rot, rbb in rot_table.items():
                        if rot == item.rotation_deg:
                            continue
                        rot_bb = (rbb[0] + dx_t, rbb[1] + dy_t,
                                  rbb[2] + dx_t, rbb[3] + dy_t)
                        score = _score(rot_bb, obstacles, hard_obstacles)
                        if score < best_score:
                            best_score = score
                            best_anchor = cand_anchor
                            best_bbox = rot_bb
                            best_rot = rot
        if best_anchor is not None and best_bbox is not None:
            return (best_anchor, best_rot, best_bbox)

    # Stage 5 (removed alongside Stage 4). Free cardinal shift WITH
    # rotation for fully-mutable items was the symmetric path; same
    # logic, same removal.
    if False and item.can_shift_anchor and has_hard_overlap:
        for dist in _SHIFT_DISTANCES_MM:
            for dx_u, dy_u in _CARDINALS:
                cand_anchor = (
                    item.anchor[0] + dx_u * dist,
                    item.anchor[1] + dy_u * dist,
                )
                if item.can_rotate:
                    rotated = _try_rotations(
                        item, cand_anchor, obstacles,
                        hard_obstacles=hard_obstacles,
                    )
                    if rotated is not None:
                        new_rot, new_bbox = rotated
                        return (cand_anchor, new_rot, new_bbox)
                else:
                    cand_bb = _shifted_bbox(item, cand_anchor)
                    all_obs = obstacles + (hard_obstacles or [])
                    if not _collides_with_any(cand_bb, all_obs):
                        return (cand_anchor, item.rotation_deg, cand_bb)

    # Stage 4 — dangling-label rescue. A label with NO wire bonded
    # is already disconnected per ERC — its anchor lock protects
    # nothing real. If it currently overlaps a HARD body (would be
    # visually rendered inside a chip), try free anchor shifts in
    # all cardinals to escape. Gated on `dangling_label` AND a
    # current hard-body overlap so test fixtures (no bodies) don't
    # trigger it; only the real-schematic case where the parser
    # found a wire-less label inside a chip body fires this path.
    if item.dangling_label and hard_obstacles:
        if any(
            _overlap_area(item.text_bbox, hb) > 0.0 for hb in hard_obstacles
        ):
            for dist in _SHIFT_DISTANCES_MM:
                for dx_u, dy_u in _CARDINALS:
                    cand_anchor = (
                        item.anchor[0] + dx_u * dist,
                        item.anchor[1] + dy_u * dist,
                    )
                    if item.can_rotate:
                        rotated = _try_rotations(
                            item, cand_anchor, obstacles,
                            hard_obstacles=hard_obstacles,
                        )
                        if rotated is not None:
                            new_rot, new_bbox = rotated
                            return (cand_anchor, new_rot, new_bbox)
                    cand_bb = _shifted_bbox(item, cand_anchor)
                    all_obs = obstacles + list(hard_obstacles)
                    if not _collides_with_any(cand_bb, all_obs):
                        return (cand_anchor, item.rotation_deg, cand_bb)

    return None


# Phase 4e sub-slice 6: hard cap on resulting wire length
# (pin_tip → label anchor). Above this the wire reads as a stray
# bus across the sheet — sandbox-observed +VSYS stubs reached
# 187 mm before this cap (multi-iteration drift via the lateral-
# move-at-same-score branch). 50.8 mm = 20 grid units, matches the
# original distance budget without the cumulative drift across
# resolver iterations. Items without ``wire_other_endpoint``
# (interior attachments, free-text) bypass the check.
_MAX_STUB_LENGTH_MM = 50.8


# Distances (mm) the stub-extension stage tries, along the label's
# outward direction. Step pattern: 1.27 mm steps to 12.7 (fine
# grain for typical cases), then 2.54 mm steps to 38.1, then 5.08
# mm steps to 50.8. Combined with ``_MAX_STUB_LENGTH_MM`` to prevent
# multi-iteration drift past the budget.
_STUB_EXTEND_DISTANCES_MM: tuple[float, ...] = (
    # Fine: 1.27 mm × 1-10
    1.27, 2.54, 3.81, 5.08, 6.35, 7.62, 8.89, 10.16, 11.43, 12.7,
    # Medium: 2.54 mm × 6-15 → 15.24 .. 38.1
    15.24, 17.78, 20.32, 22.86, 25.4, 27.94, 30.48, 33.02, 35.56, 38.1,
    # Coarse: 5.08 mm × 9-10 → 43.18, 50.8
    43.18, 50.8,
)


def _score(
    bbox: tuple[float, float, float, float],
    soft_obstacles: list[tuple[float, float, float, float]],
    hard_obstacles: list[tuple[float, float, float, float]] | None = None,
) -> tuple[int, float, int, float]:
    """``(hard_count, hard_area, soft_count, soft_area)`` — lexicographic.

    Bodies are HARD obstacles: a label's bbox should NEVER lie inside
    a part body. Pin-name text and other label/annotation bboxes are
    SOFT: avoiding them is preferred but a small overlap is tolerable.

    Without splitting hard from soft, the previous count-based score
    couldn't tell that "label inside body, no pin_text overlap" was
    worse than "label outside body, 5 pin_text overlaps". A vertical
    label that cut THROUGH a body but missed pin_text rows scored
    better than a horizontal label that sat outside the body but
    grazed a few pin_text bboxes. The hard/soft split fixes that:
    any body overlap dominates the score.

    Returns lexicographic 4-tuple. Comparison: smaller hard_count
    always wins; among ties, smaller hard_area; then soft_count;
    finally soft_area as the deepest tiebreak. Callers that want
    "strictly better" use direct ``<`` comparison.
    """
    hard_count = 0
    hard_area = 0.0
    if hard_obstacles is not None:
        for ob in hard_obstacles:
            a = _overlap_area(bbox, ob)
            if a > 0.0:
                hard_count += 1
                hard_area += a
    soft_count = 0
    soft_area = 0.0
    for ob in soft_obstacles:
        a = _overlap_area(bbox, ob)
        if a > 0.0:
            soft_count += 1
            soft_area += a
    return (hard_count, hard_area, soft_count, soft_area)


def _try_outward_shifts(
    item: AnnotationItem,
    obstacles: list[tuple[float, float, float, float]],
    *,
    hard_obstacles: list[tuple[float, float, float, float]] | None = None,
    try_rotations: bool = True,
) -> Optional[tuple[tuple[float, float], int, tuple[float, float, float, float]]]:
    """Try extending the wire stub by 1.27 → 12.7 mm × outward.

    For each shift distance, score every rotation at the shifted
    anchor (or only the item's current rotation when
    ``try_rotations=False``) and pick the minimum-overlap candidate.
    If it's strictly better than the current placement (no shift),
    return ``(new_anchor, rotation, bbox)``; otherwise ``None``.

    ``try_rotations=False`` is the "pure translation" pass — the
    resolver's first attempt is to find a clear position WITHOUT
    rotating, since a stuck horizontal label that escapes via a
    longer outward stub keeps its 1.5 mm vertical footprint and
    doesn't collide with adjacent pin rows. A rotation to 90° would
    swap height (~1.5 mm) for length (~20 mm) and routinely overlap
    every neighbor — that's the BQ25622-cluster failure pattern.

    For wire-interior labels (``bidirectional_outward=True``), also
    tries ``-outward`` distances since both perpendicular sides of
    the bus are valid candidates.

    Score is ``(hard_count, hard_area, soft_count, soft_area)`` —
    a label that escapes a body bbox (hard_count drops) ALWAYS beats
    one that didn't, regardless of soft overlaps.
    """
    if item.outward is None:
        return None
    ox, oy = item.outward
    table = item.text_bbox_at_rotation or {
        item.rotation_deg: item.text_bbox,
    }

    # Phase 4e sub-slice 6: extending the wire stub past a body to
    # land the label in clear space STILL routes the wire through
    # that body. _STUB_EXTEND_DISTANCES_MM goes to 50.8 mm so a
    # 30 mm-wide IC body in the outward path is easily straddled.
    # Augment the score with the count of bodies the wire
    # (pin_tip → new_anchor) crosses as a SECONDARY hard priority:
    # escaping a label-vs-body still dominates, but ties on
    # label-vs-body break in favor of fewer wire crossings. Lex
    # order: (label_hard, wire_hard, hard_area, soft_count, soft_area).
    wire_other = item.wire_other_endpoint

    def _wire_body_crossings(
        anchor_xy: tuple[float, float],
    ) -> int:
        if wire_other is None or not hard_obstacles:
            return 0
        return sum(
            1 for hb in hard_obstacles
            if segment_crosses_bbox(wire_other, anchor_xy, hb, margin=0.01)
        )

    def _wire_too_long(anchor_xy: tuple[float, float]) -> bool:
        if wire_other is None:
            return False
        dx = anchor_xy[0] - wire_other[0]
        dy = anchor_xy[1] - wire_other[1]
        return (dx * dx + dy * dy) > (_MAX_STUB_LENGTH_MM ** 2)

    def _augmented_score(
        bbox: tuple[float, float, float, float],
        anchor_xy: tuple[float, float],
    ) -> tuple[int, int, float, int, float]:
        # Lex: (label_hard, wire_hard, label_hard_area, soft_count,
        # soft_area). Wire-vs-body crossings rank SECOND — escaping a
        # label-vs-body still dominates, but among shifts with equal
        # label_hard, the one with fewer wire-vs-body crossings wins.
        h_c, h_a, s_c, s_a = _score(bbox, obstacles, hard_obstacles)
        wx = _wire_body_crossings(anchor_xy)
        return (h_c, wx, h_a, s_c, s_a)

    current_score = _augmented_score(item.text_bbox, item.anchor)

    # Build the signed-distance set:
    #   - +outward always (extend the wire stub).
    #   - -outward for ``bidirectional_outward`` (interior labels —
    #     wire continues past the anchor on the OTHER side too via
    #     the new junction+stub).
    #   - -outward for endpoint labels with ``inward_shift_cap_mm > 0``
    #     (escape-hatch: shift TOWARD the wire's other endpoint when
    #     +outward lands inside a hard body), capped so the wire
    #     doesn't shrink to zero length.
    pos = tuple(d for d in _STUB_EXTEND_DISTANCES_MM)
    if item.bidirectional_outward:
        signed_dists: tuple[float, ...] = pos + tuple(
            -d for d in _STUB_EXTEND_DISTANCES_MM
        )
    elif item.inward_shift_cap_mm > 0:
        cap = item.inward_shift_cap_mm
        neg = tuple(-d for d in _STUB_EXTEND_DISTANCES_MM if d <= cap)
        signed_dists = pos + neg
    else:
        signed_dists = pos

    best: Optional[
        tuple[tuple[int, float, int, float], tuple[float, float], int,
              tuple[float, float, float, float]]
    ] = None
    rot_candidates: tuple[int, ...] = (
        _ROTATION_CANDIDATES if try_rotations else (item.rotation_deg,)
    )
    for dist in signed_dists:
        new_anchor = (item.anchor[0] + ox * dist, item.anchor[1] + oy * dist)
        # Hard cap on resulting wire length: each resolver iteration
        # could otherwise add another step to the wire (the lateral-
        # move-at-same-score branch). Across MAX_ANNOTATION_SHIFT_ITERS
        # this compounds to 100+ mm stubs that span the whole sheet.
        if _wire_too_long(new_anchor):
            continue
        dx = new_anchor[0] - item.anchor[0]
        dy = new_anchor[1] - item.anchor[1]
        for rot in rot_candidates:
            if rot not in table:
                continue
            bx0, by0, bx1, by1 = table[rot]
            shifted = (bx0 + dx, by0 + dy, bx1 + dx, by1 + dy)
            score = _augmented_score(shifted, new_anchor)
            if best is None or score < best[0]:
                best = (score, new_anchor, rot, shifted)

    if best is None:
        return None
    score, anchor, rot, bbox = best
    # Outward shifts: switch if (hard_count, hard_area, soft_count,
    # soft_area) strictly improves — area-improvement counts so a
    # deeper shift reducing visual overlap still wins. Body-clear
    # always beats body-overlapping regardless of soft costs.
    #
    # ``> current_score`` (strictly worse only) instead of
    # ``>= current_score`` (strictly better required): when an item
    # has ongoing overlap, a lateral move at the SAME score is still
    # useful — it can free space for a NEXT-iteration peer move that
    # actually reduces total overlap. The 4e-sub-slice-6 wire-length
    # cap on candidate distances prevents the lateral-move drift
    # that earlier versions of this loop could compound into 100+ mm
    # stubs.
    if score > current_score:
        return None
    if score == current_score and anchor == item.anchor and rot == item.rotation_deg:
        return None
    return (anchor, rot, bbox)


def _try_rotations(
    item: AnnotationItem,
    anchor: tuple[float, float],
    obstacles: list[tuple[float, float, float, float]],
    *,
    hard_obstacles: list[tuple[float, float, float, float]] | None = None,
) -> Optional[tuple[int, tuple[float, float, float, float]]]:
    """Pick the rotation candidate with the FEWEST obstacle overlaps.

    Previously this returned the first rotation that cleared every
    obstacle. On dense schematics zero-overlap is often impossible —
    the label's anchor coord lies within ~3 mm of pin-text from a
    neighbouring part regardless of which rotation you choose. The
    binary "any overlap = fail" criterion made the resolver give up
    and keep its (worse) current rotation, leaving labels visibly
    overlapping pin names.

    The new criterion: **minimise overlap (hard_count, hard_area,
    soft_count, soft_area)** — body-clear placements ALWAYS beat
    body-overlapping placements regardless of soft cost. Returns
    whichever candidate strictly improves on (hard_count, soft_count);
    ``hard_area`` and ``soft_area`` are tiebreaks among count-
    improving candidates. The hard-improvement gate ALSO triggers
    rotation switches even when soft_count ties — getting out of a
    body always beats matching count counts.
    """
    table = item.text_bbox_at_rotation or {}
    if not table:
        return None
    dx = anchor[0] - item.anchor[0]
    dy = anchor[1] - item.anchor[1]

    # Score the current rotation as the baseline to beat.
    # Score is (hard_count, hard_area, soft_count, soft_area) — see :func:`_score`.
    current_bbox = table.get(item.rotation_deg)
    BAD_SCORE: tuple[int, float, int, float] = (10**9, float("inf"), 10**9, float("inf"))
    current_score: tuple[int, float, int, float] = (
        _score((current_bbox[0] + dx, current_bbox[1] + dy,
                current_bbox[2] + dx, current_bbox[3] + dy),
               obstacles, hard_obstacles)
        if current_bbox is not None else BAD_SCORE
    )

    best: Optional[
        tuple[tuple[int, float, int, float], int, tuple[float, float, float, float]]
    ] = None
    for rot in _ROTATION_CANDIDATES:
        if rot == item.rotation_deg:
            continue
        if rot not in table:
            continue
        bx0, by0, bx1, by1 = table[rot]
        translated = (bx0 + dx, by0 + dy, bx1 + dx, by1 + dy)
        score = _score(translated, obstacles, hard_obstacles)
        # For pure rotations (no anchor shift): allow a switch only
        # when a COUNT strictly drops — either hard_count (escaping
        # a body, always worth it) or soft_count at equal hard_count.
        # Pure-area improvements alone don't trigger a rotation —
        # that would let the resolver flip two co-located labels
        # (which carry connectivity at their shared anchor) just to
        # nudge area, breaking ERC.
        # Rotation is gated as last-resort (see _resolve_one_item
        # Stage 3 docstring). We only allow rotation when it
        # ESCAPES a hard-body collision — rotating to reduce
        # label-vs-label overlap at the cost of keeping the label
        # inside a body (or creating new perpendicular overlaps) is
        # never a win. The previous ``soft_drops_at_same_hard``
        # branch encouraged that exact failure: a rotation that
        # didn't escape the body but happened to graze fewer peer
        # labels was preferred over staying horizontal.
        # Rotation must produce a FULLY CLEAR placement — zero hard
        # overlaps AND zero soft overlaps. Anything less makes the
        # rendered output worse: the resolver escapes one constraint
        # by shoving the item into others, and once anchor-locked
        # items are rotated to vertical they're stuck (Stage 1 shifts
        # along outward, not perpendicular). Better to leave the
        # item at its original rotation with its original overlap
        # than rotate into a different overlap pattern.
        if score[0] != 0 or score[2] != 0:
            continue
        # Track best-so-far. ``_ROTATION_CANDIDATES`` is ordered
        # (0, 180, 90, 270) so earlier entries win ties — preserving
        # the natural "extend text in the pin's outward direction"
        # preference that ``direction_aware_labels`` set up.
        if best is None or score < best[0]:
            best = (score, rot, translated)

    if best is None:
        return None
    score, rot, bbox = best
    return (rot, bbox)
