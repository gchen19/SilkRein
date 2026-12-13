"""Post-FR push-out passes: K13, K23, K30.

Three discrete separation stages, in order of execution. They share a
smaller-overlap-axis push pattern but differ in scope and tolerances:

| Pass | Scope                              | Overlap metric                       | Outer cap |
|------|------------------------------------|--------------------------------------|-----------|
| K13  | Subsystem unions                   | Subsystem bbox + ``SUBSYS_SPREAD_GAP``| 6 iters   |
| K23  | Parts within each subsystem        | Per-part keepout half-extents        | 6 iters   |
| K30  | Global all-pairs (when K23 leaks)  | Per-part keepout half-extents        | 6 iters   |

K23 and K30 share the same per-pair push logic with delta aggregation
(see :func:`_apply_pair_push` / :func:`_run_separation_outer_loop`).
K13 has its own loop because the unit of movement is a whole subsystem,
not a single part.

K23 emits a warning if it doesn't converge in 6 outer passes (Decision
#5). K30 runs only if any pair still overlaps after K23 — that gate
keeps designs that converge cleanly byte-identical with pre-K30 output.

All three mutate ``positions`` in place.
"""
from __future__ import annotations

import warnings

from silkroute.core.authoring.pcb.spec_model import PartSpec
from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

from ..constants import PLACEMENT_GRID
from ..emit import SUBSYSTEM_PIN_ALLOWANCE

# ---------------------------------------------------------------- K13 --

SUBSYS_SPREAD_GAP = 4.0     # mm of clear space between adjacent subsystems
MAX_SUBSYS_SPREAD_ITERS = 6


def _subsystem_bbox(
    sub_refs: list[str],
    positions: dict[str, list[float]],
    parts_by_ref: dict[str, PartSpec],
    catalog: SymbolCatalog,
) -> tuple[float, float, float, float]:
    """Union of every member's symbol bbox + pin allowance.

    Same heuristic as R1's :func:`effective_part_bbox`, but reads
    ``positions`` (live) instead of ``PartSpec.at_mm`` so we react to
    the current FR state.
    """
    xs_min: list[float] = []
    ys_min: list[float] = []
    xs_max: list[float] = []
    ys_max: list[float] = []
    for r in sub_refs:
        part = parts_by_ref[r]
        lib = part.symbol or default_symbol_for(part.ref, part.footprint)
        try:
            bx0, by0, bx1, by1 = catalog.body_bbox(lib)
            px, py = positions[r]
            bx0 += px - SUBSYSTEM_PIN_ALLOWANCE
            by0 += py - SUBSYSTEM_PIN_ALLOWANCE
            bx1 += px + SUBSYSTEM_PIN_ALLOWANCE
            by1 += py + SUBSYSTEM_PIN_ALLOWANCE
        except Exception:
            px, py = positions[r]
            bx0, by0 = px - 5.0, py - 5.0
            bx1, by1 = px + 5.0, py + 5.0
        xs_min.append(bx0)
        ys_min.append(by0)
        xs_max.append(bx1)
        ys_max.append(by1)
    return (min(xs_min), min(ys_min), max(xs_max), max(ys_max))


def _shift_subsystem(
    sub_refs: list[str],
    positions: dict[str, list[float]],
    pinned_positions: dict,
    dx: float,
    dy: float,
) -> None:
    for r in sub_refs:
        if r in pinned_positions:
            continue
        positions[r][0] += dx
        positions[r][1] += dy


def separate_subsystem_bboxes(
    positions: dict[str, list[float]],
    refs: list[str],
    parts_by_ref: dict[str, PartSpec],
    catalog: SymbolCatalog,
    pinned_positions: dict,
) -> None:
    """K13 — push overlapping subsystem unions apart along the
    shorter-overlap axis.

    Subsystems with at least one pinned member are anchors and never
    move (the whole subsystem stays put). When both subsystems in an
    overlapping pair are anchored, the pair is skipped.

    Restarts from fresh bboxes after every move, up to
    :data:`MAX_SUBSYS_SPREAD_ITERS` passes.
    """
    subsys_to_refs: dict[str, list[str]] = {}
    for r in refs:
        sub = parts_by_ref[r].subsystem
        if sub:
            subsys_to_refs.setdefault(sub, []).append(r)
    movable_subs = [
        sub for sub, members in subsys_to_refs.items()
        if not any(m in pinned_positions for m in members)
    ]

    for _ in range(MAX_SUBSYS_SPREAD_ITERS):
        bboxes = {
            sub: _subsystem_bbox(members, positions, parts_by_ref, catalog)
            for sub, members in subsys_to_refs.items()
        }
        moved = False
        sub_names = sorted(bboxes)
        for i, a in enumerate(sub_names):
            ax0, ay0, ax1, ay1 = bboxes[a]
            for b in sub_names[i + 1:]:
                bx0, by0, bx1, by1 = bboxes[b]
                if ax1 + SUBSYS_SPREAD_GAP <= bx0 or bx1 + SUBSYS_SPREAD_GAP <= ax0:
                    continue
                if ay1 + SUBSYS_SPREAD_GAP <= by0 or by1 + SUBSYS_SPREAD_GAP <= ay0:
                    continue
                push_x = min(ax1 - bx0, bx1 - ax0) + SUBSYS_SPREAD_GAP
                push_y = min(ay1 - by0, by1 - ay0) + SUBSYS_SPREAD_GAP
                a_movable = a in movable_subs
                b_movable = b in movable_subs
                if not a_movable and not b_movable:
                    continue
                target = b if b_movable else a
                ref_a, ref_b = (a, b) if target == b else (b, a)
                box_a = bboxes[ref_a]
                box_b = bboxes[ref_b]
                if push_x <= push_y:
                    sign = 1 if (box_a[0] + box_a[2]) < (box_b[0] + box_b[2]) else -1
                    _shift_subsystem(
                        subsys_to_refs[target], positions, pinned_positions,
                        dx=sign * push_x, dy=0.0,
                    )
                else:
                    sign = 1 if (box_a[1] + box_a[3]) < (box_b[1] + box_b[3]) else -1
                    _shift_subsystem(
                        subsys_to_refs[target], positions, pinned_positions,
                        dx=0.0, dy=sign * push_y,
                    )
                moved = True
                break
            if moved:
                break
        if not moved:
            break


# -------------------------------------------------------- K23 + K30 --
# Shared per-pair push helper: each pair contributes a smaller-axis
# push that moves both refs apart (or one ref, when the other is
# anchored). Deltas are aggregated across the inner sweep and applied
# at the end, so cascading pair-pushes don't double-move a single
# ref. ``push`` is overlap + 2 × PLACEMENT_GRID, which guarantees each
# side moves at least one grid step after the final snap.

MAX_PART_SEPARATE_ITERS = 6


def _pair_overlap(
    a: str, b: str,
    positions: dict[str, list[float]],
    half_extents: dict[str, tuple[float, float]],
) -> tuple[float, float, float, float]:
    """Return ``(dx, dy, ox, oy)``. Negative overlap means no collision."""
    ha_w, ha_h = half_extents.get(a, (5.0, 5.0))
    hb_w, hb_h = half_extents.get(b, (5.0, 5.0))
    dx = positions[a][0] - positions[b][0]
    dy = positions[a][1] - positions[b][1]
    ox = (ha_w + hb_w) - abs(dx)
    oy = (ha_h + hb_h) - abs(dy)
    return dx, dy, ox, oy


def _apply_pair_push(
    a: str, b: str,
    dx: float, dy: float, ox: float, oy: float,
    deltas: dict[str, list[float]],
    pinned_positions: dict,
    high_crit_refs: set[str],
) -> bool:
    """Accumulate the smaller-overlap-axis push for one pair into
    ``deltas``. Returns whether a push was queued."""
    a_movable = a not in pinned_positions and a not in high_crit_refs
    b_movable = b not in pinned_positions and b not in high_crit_refs
    if not a_movable and not b_movable:
        return False

    if ox <= oy:
        sign = 1.0 if dx >= 0 else -1.0
        push = ox + 2 * PLACEMENT_GRID
        dax, day = sign * push, 0.0
    else:
        sign = 1.0 if dy >= 0 else -1.0
        push = oy + 2 * PLACEMENT_GRID
        dax, day = 0.0, sign * push

    if a_movable and b_movable:
        deltas[a][0] += dax * 0.5
        deltas[a][1] += day * 0.5
        deltas[b][0] -= dax * 0.5
        deltas[b][1] -= day * 0.5
    elif a_movable:
        deltas[a][0] += dax
        deltas[a][1] += day
    else:
        deltas[b][0] -= dax
        deltas[b][1] -= day
    return True


def _commit_deltas(
    deltas: dict[str, list[float]],
    positions: dict[str, list[float]],
) -> None:
    for ref, (dx, dy) in deltas.items():
        if abs(dx) > 1e-6 or abs(dy) > 1e-6:
            positions[ref][0] += dx
            positions[ref][1] += dy


def _run_inner_sweep(
    members: list[str],
    positions: dict[str, list[float]],
    half_extents: dict[str, tuple[float, float]],
    pinned_positions: dict,
    high_crit_refs: set[str],
) -> bool:
    """One inner sweep over the member list with delta aggregation.

    Returns True if any pair pushed. Caller loops the sweep until no
    pair pushes (or up to ``4 × len(members)`` times).
    """
    inner_sweeps_cap = max(8, 4 * len(members))
    any_moved_outer = False
    for _ in range(inner_sweeps_cap):
        deltas: dict[str, list[float]] = {m: [0.0, 0.0] for m in members}
        inner_moved = False
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                dx, dy, ox, oy = _pair_overlap(a, b, positions, half_extents)
                if ox <= 0 or oy <= 0:
                    continue
                if _apply_pair_push(
                    a, b, dx, dy, ox, oy, deltas,
                    pinned_positions, high_crit_refs,
                ):
                    inner_moved = True
        if not inner_moved:
            break
        _commit_deltas(deltas, positions)
        any_moved_outer = True
    return any_moved_outer


def _residual_overlap_pairs(
    members: list[str],
    positions: dict[str, list[float]],
    half_extents: dict[str, tuple[float, float]],
) -> int:
    count = 0
    for i, a in enumerate(members):
        for b in members[i + 1:]:
            _dx, _dy, ox, oy = _pair_overlap(a, b, positions, half_extents)
            if ox > 0 and oy > 0:
                count += 1
    return count


def separate_intra_subsystem(
    positions: dict[str, list[float]],
    refs: list[str],
    parts_by_ref: dict[str, PartSpec],
    half_extents: dict[str, tuple[float, float]],
    pinned_positions: dict,
    high_crit_refs: set[str],
) -> None:
    """K23 — push apart per-part keepouts *within* each subsystem.

    Mirrors K13's iterative pattern but operates on per-part bboxes,
    not subsystem unions. Skips ``pinned_positions`` and
    ``high_crit_refs``. Hard ``placement_hint`` constraints apply
    AFTER this pass so they still win on collision.

    Emits a single warning naming residual-overlap counts per
    subsystem if the outer loop hits ``MAX_PART_SEPARATE_ITERS``
    without converging (Decision #5 + #6).
    """
    subsys_to_refs: dict[str, list[str]] = {}
    for r in refs:
        sub = parts_by_ref[r].subsystem
        if sub:
            subsys_to_refs.setdefault(sub, []).append(r)

    for _ in range(MAX_PART_SEPARATE_ITERS):
        any_moved = False
        for members in subsys_to_refs.values():
            if len(members) < 2:
                continue
            members_sorted = sorted(members)
            if _run_inner_sweep(
                members_sorted, positions, half_extents,
                pinned_positions, high_crit_refs,
            ):
                any_moved = True
        if not any_moved:
            break
    else:
        # Outer loop ran to completion without breaking — residuals remain.
        residuals: list[tuple[str, int]] = []
        for sub, members in subsys_to_refs.items():
            if len(members) < 2:
                continue
            count = _residual_overlap_pairs(
                sorted(members), positions, half_extents,
            )
            if count > 0:
                residuals.append((sub, count))
        if residuals:
            detail = ", ".join(f"{s}={c}" for s, c in residuals)
            warnings.warn(
                f"intra-subsystem keepout did not converge after "
                f"{MAX_PART_SEPARATE_ITERS} passes; residual body "
                f"overlaps remain ({detail}) — consider splitting the "
                f"subsystem or pinning a layout.",
                stacklevel=2,
            )


def _global_overlap_pairs(
    refs: list[str],
    positions: dict[str, list[float]],
    half_extents: dict[str, tuple[float, float]],
) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for i, a in enumerate(refs):
        for b in refs[i + 1:]:
            _dx, _dy, ox, oy = _pair_overlap(a, b, positions, half_extents)
            if ox > 0 and oy > 0:
                out.append((a, b))
    return out


def separate_globally(
    positions: dict[str, list[float]],
    refs: list[str],
    half_extents: dict[str, tuple[float, float]],
    pinned_positions: dict,
    high_crit_refs: set[str],
) -> None:
    """K30 — push apart any remaining global pairs after K23.

    Only runs when :func:`_global_overlap_pairs` finds any pair —
    that gate is what keeps designs that converged cleanly inside
    their subsystems byte-identical with pre-K30 output. Catches
    untagged parts and cross-subsystem pairs that K23 misses.
    """
    if not _global_overlap_pairs(refs, positions, half_extents):
        return
    for _ in range(MAX_PART_SEPARATE_ITERS):
        moved = _run_inner_sweep(
            refs, positions, half_extents,
            pinned_positions, high_crit_refs,
        )
        if not moved:
            break
