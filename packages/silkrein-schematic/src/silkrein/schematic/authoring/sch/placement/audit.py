"""K22 — final body-overlap audit.

Phase 4c-keepout-1 / Decision #5/#6. After every push-out pass has
run, walk all pairs at their FINAL post-snap, post-offset positions
and emit a warning if any bodies still interpenetrate. This is the
exit criterion: when FR + K13 + K23 + K30 can't find a clean layout
(typically because the parts have no subsystem grouping for K23 to
engage), surface the count so the agent can iterate (split a sheet,
add subsystem hints, pin a layout).

Audit is **observation-only** — it does *not* move parts. The
``finalize`` stage applies the same recenter + grid-snap transform
when it emits the output; we replicate it here so the audit sees the
real final coordinates.
"""
from __future__ import annotations

import warnings

from ..constants import PLACEMENT_GRID
from ..geometry import snap


def _final_xy(
    ref: str,
    positions: dict[str, list[float]],
    pinned_positions: dict,
    hard_constrained: set[str],
    offset_x: float,
    offset_y: float,
) -> tuple[float, float]:
    """Reproduce :mod:`finalize`'s coord transform for a single ref.

    Pinned refs: emitted verbatim, no offset, no snap.
    Hard-constrained refs: no offset, but snapped to grid.
    Everyone else: offset applied, snapped to grid.
    """
    is_pinned = ref in pinned_positions
    is_hard = ref in hard_constrained
    x = positions[ref][0] if (is_pinned or is_hard) else positions[ref][0] + offset_x
    y = positions[ref][1] if (is_pinned or is_hard) else positions[ref][1] + offset_y
    if not is_pinned:
        x = snap(x, PLACEMENT_GRID)
        y = snap(y, PLACEMENT_GRID)
    return x, y


def final_overlap_pairs(
    positions: dict[str, list[float]],
    refs: list[str],
    half_extents: dict[str, tuple[float, float]],
    pinned_positions: dict,
    hard_constrained: set[str],
    offset_x: float,
    offset_y: float,
) -> list[tuple[str, str]]:
    """Return the list of ``(a, b)`` pairs whose keepout bboxes still
    interpenetrate at their final emit coordinates."""
    final_xy = {
        r: _final_xy(r, positions, pinned_positions, hard_constrained,
                     offset_x, offset_y)
        for r in refs
    }
    overlaps: list[tuple[str, str]] = []
    for i, a in enumerate(refs):
        ha_w, ha_h = half_extents.get(a, (5.0, 5.0))
        ax, ay = final_xy[a]
        for b in refs[i + 1:]:
            hb_w, hb_h = half_extents.get(b, (5.0, 5.0))
            bx, by = final_xy[b]
            if (ha_w + hb_w) > abs(ax - bx) and (ha_h + hb_h) > abs(ay - by):
                overlaps.append((a, b))
    return overlaps


def warn_on_overlaps(
    overlaps: list[tuple[str, str]],
    n_refs: int,
) -> None:
    """Single-warning emission. No-op if ``overlaps`` is empty."""
    if not overlaps:
        return
    warnings.warn(
        f"could not satisfy keepout for {n_refs} parts on sheet — "
        f"{len(overlaps)} body-overlap pair(s) remain after FR + "
        f"K13 + intra-subsystem passes "
        f"(first: {overlaps[:3]}). Consider splitting the sheet, "
        f"adding subsystem hints, or pinning a layout.",
        stacklevel=2,
    )


def audit_final_overlaps(
    positions: dict[str, list[float]],
    refs: list[str],
    half_extents: dict[str, tuple[float, float]],
    pinned_positions: dict,
    hard_constrained: set[str],
    offset_x: float,
    offset_y: float,
) -> list[tuple[str, str]]:
    """Compute the residual-overlap list and emit a warning if any.
    Returns the list (callers can use it for telemetry or assertions)."""
    overlaps = final_overlap_pairs(
        positions, refs, half_extents,
        pinned_positions, hard_constrained, offset_x, offset_y,
    )
    warn_on_overlaps(overlaps, len(refs))
    return overlaps
