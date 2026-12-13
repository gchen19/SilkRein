"""Initial position assignment.

Three sources of seed coordinates, in priority order:

1. **Pinned positions** — refs handed in by the caller (lock file,
   ``honor_spec_positions``) plus refs with ``criticality="high"``,
   which this module promotes into the pinned set so the rest of the
   pipeline treats them as exact-coord authority.
2. **Role seeds** — refs whose role has a zone in :mod:`.zones`.
   They seed at the zone centre with an X-offset jitter so siblings
   in the same zone don't share a single coord. The FR loop applies a
   soft restoring pull + hard zone-bounds clamp.
3. **Grid seed** — everything else lands in a column (≤12 unpinned
   refs) or a 2-D grid; later FR iterations reshape from there.

The returned :class:`SeedResult` carries the live ``positions`` dict
that subsequent stages mutate in place.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from silkroute.core.authoring.pcb.spec_model import PartSpec

from .zones import role_zone_bounds, role_zone_center


@dataclass
class SeedResult:
    """Outputs of :func:`seed_positions`.

    All later placement stages consume some subset of these fields.
    ``positions`` is the canonical mutable position state — every
    movement pass writes into it directly.
    """
    positions: dict[str, list[float]] = field(default_factory=dict)
    """Live ``ref -> [x_mm, y_mm]`` map. Mutated by every later pass."""

    pinned_positions: dict[str, tuple[tuple[float, float], float]] = field(default_factory=dict)
    """``ref -> ((x_mm, y_mm), rotation_deg)``. Locked refs — they don't move."""

    role_seeds: dict[str, tuple[float, float]] = field(default_factory=dict)
    """``ref -> (seed_x, seed_y)`` for refs whose role has a zone."""

    role_bounds: dict[str, tuple[float, float, float, float]] = field(default_factory=dict)
    """``ref -> (x_lo, y_lo, x_hi, y_hi)`` zone clamp."""

    medium_critical_refs: set[str] = field(default_factory=set)
    """Refs whose criticality is ``"medium"``. Edge builder reads this."""

    grid_cols: int = 1
    """Column count used by the grid seed. FR loop reads it to pick
    iteration count / temperature (sparse single-column gets the full
    relaxation; dense grid gets a cooler pass)."""


def _promote_high_criticality(
    parts_by_ref: dict[str, PartSpec],
    pinned_positions: dict[str, tuple[tuple[float, float], float]],
) -> set[str]:
    """Promote ``criticality="high"`` refs into pinned_positions (in place).

    Returns the set of ``criticality="medium"`` refs for later edge-
    weight boosting. Priority order (highest to lowest): caller-pinned
    → criticality=high → placement_hint hard → role seed → FR.
    """
    medium: set[str] = set()
    for ref, part in parts_by_ref.items():
        if part.criticality == "high" and ref not in pinned_positions:
            pinned_positions[ref] = (
                (float(part.at_mm[0]), float(part.at_mm[1])),
                float(part.rotation_deg),
            )
        elif part.criticality == "medium":
            medium.add(ref)
    return medium


def _grid_dimensions(unpinned_count: int) -> tuple[int, float, float]:
    """Return ``(grid_cols, row_spacing, col_spacing)`` for the grid seed.

    A single column lands ≤10 parts in ~200 mm of Y (fits A4 height),
    but 68 parts would overflow. Wrap into a sqrt-shaped grid when a
    column would run off the page so the placer converges on a layout
    that actually fits.
    """
    if unpinned_count > 12:
        grid_cols = max(1, int(math.ceil(math.sqrt(unpinned_count / 3.0))))
        return grid_cols, 15.0, 20.0
    return 1, 20.0, 20.0


def _build_role_seeds(
    refs: list[str],
    parts_by_ref: dict[str, PartSpec],
    pinned_positions: dict[str, tuple[tuple[float, float], float]],
    sheet_origin: tuple[float, float],
    sheet_size: tuple[float, float],
) -> tuple[dict[str, tuple[float, float]], dict[str, tuple[float, float, float, float]]]:
    """Resolve roled refs to seed coords + zone-bounds clamps.

    Siblings sharing a zone fan out along X in 12 mm steps so multiple
    roled parts don't share a single seed coord.
    """
    role_seeds: dict[str, tuple[float, float]] = {}
    role_bounds: dict[str, tuple[float, float, float, float]] = {}
    role_sibling_count: dict[str, int] = {}

    for ref in refs:
        if ref in pinned_positions:
            continue
        part = parts_by_ref[ref]
        if part.role is None:
            continue
        centre = role_zone_center(part.role, sheet_origin, sheet_size)
        if centre is None:
            continue
        bounds = role_zone_bounds(part.role, sheet_origin, sheet_size)

        sibling_idx = role_sibling_count.get(part.role, 0)
        role_sibling_count[part.role] = sibling_idx + 1
        # Half-step recenter: 0,1,2,3 -> -0,1,1,2 (matches original logic).
        offset_x = (sibling_idx - role_sibling_count.get(part.role, 1) // 2) * 12.0
        role_seeds[ref] = (centre[0] + offset_x, centre[1])
        if bounds is not None:
            role_bounds[ref] = bounds

    return role_seeds, role_bounds


def seed_positions(
    parts: list[PartSpec],
    pinned_positions: Optional[dict[str, tuple[tuple[float, float], float]]],
    sheet_origin: tuple[float, float],
    sheet_size: tuple[float, float],
) -> SeedResult:
    """Build the initial ``positions`` map plus all related state.

    The returned :class:`SeedResult` is consumed by downstream stages
    (FR loop, K11/K13/K23/K30, hint apply, audit, finalize). Caller's
    ``pinned_positions`` is copied into the result and *grown* with
    any criticality="high" refs found in ``parts``.
    """
    parts_by_ref = {p.ref: p for p in parts}
    refs = sorted(parts_by_ref)
    pinned = dict(pinned_positions or {})

    medium = _promote_high_criticality(parts_by_ref, pinned)

    unpinned_count = sum(1 for r in refs if r not in pinned)
    grid_cols, row_spacing, col_spacing = _grid_dimensions(unpinned_count)

    role_seeds, role_bounds = _build_role_seeds(
        refs, parts_by_ref, pinned, sheet_origin, sheet_size,
    )

    positions: dict[str, list[float]] = {}
    unpinned_idx = 0
    for ref in refs:
        if ref in pinned:
            (px, py), _rot = pinned[ref]
            positions[ref] = [float(px), float(py)]
        elif ref in role_seeds:
            sx, sy = role_seeds[ref]
            positions[ref] = [float(sx), float(sy)]
        else:
            col = unpinned_idx % grid_cols
            row = unpinned_idx // grid_cols
            positions[ref] = [101.6 + col * col_spacing, 50.0 + row * row_spacing]
            unpinned_idx += 1

    return SeedResult(
        positions=positions,
        pinned_positions=pinned,
        role_seeds=role_seeds,
        role_bounds=role_bounds,
        medium_critical_refs=medium,
        grid_cols=grid_cols,
    )
