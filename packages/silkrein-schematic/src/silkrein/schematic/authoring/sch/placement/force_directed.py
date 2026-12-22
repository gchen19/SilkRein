"""Fruchterman-Reingold relaxation loop.

A simple spring simulation. Each iteration accumulates four force
sources, then displacement is clipped by a cooling temperature:

1. **Soft point-repulsion** — every pair contributes a 1/d^2 push.
   This preserves chain-net Y-alignment on small canaries (the prior
   FR behaviour from 4b-2).
2. **Bbox-aware escape** (K22 in-loop) — when keepout half-extents
   interpenetrate, add a smaller-overlap-axis push proportional to the
   overlap, capped at ``k``. Catches *some* body collisions in-loop;
   deeper / dense overlaps leak through to K13/K23/K30 post-passes or
   the final audit.
3. **Attractive edges** — ``w·d²/k`` per edge. Pulls connected refs
   together.
4. **Role-zone restoring pull** (4c-1c) — roled refs feel a soft pull
   toward their seed coord. Strength ramps from weak early to dominant
   late so net-attractive forces still draw decoupling caps toward
   their consumers before the zone wins.

After integration each iteration ends with a *hard* clamp of roled
refs to their zone bounds. Pinned refs absorb no displacement but
still emit forces.

Mutates ``positions`` in place.
"""
from __future__ import annotations

import math

from ..constants import MIN_SYMBOL_SPACING


def _grid_iterations_and_temperature(grid_cols: int) -> tuple[int, float]:
    """Larger grid-seeded circuits get fewer iterations + cooler temp.

    The grid seed already pre-distributes parts sensibly; a hot pass
    tends to pull chain-connected groups off the page into tight
    clusters. Small circuits (single column) still run the full
    relaxation.
    """
    if grid_cols == 1:
        return 40, 10.0
    return 15, 3.0


def _accumulate_repulsion(
    forces: dict[str, list[float]],
    refs: list[str],
    positions: dict[str, list[float]],
    half_extents: dict[str, tuple[float, float]],
    k: float,
) -> None:
    """Pairwise soft repulsion + K22 bbox-overlap escape."""
    for i, a in enumerate(refs):
        ha_w, ha_h = half_extents[a]
        ax, ay = positions[a]
        for b in refs[i + 1:]:
            hb_w, hb_h = half_extents[b]
            bx, by = positions[b]
            dx = ax - bx
            dy = ay - by
            dist2 = dx * dx + dy * dy
            if dist2 < 0.01:
                dx, dy, dist2 = 0.1, 0.0, 0.01
            dist = math.sqrt(dist2)
            rep = (k * k) / dist
            forces[a][0] += (dx / dist) * rep
            forces[a][1] += (dy / dist) * rep
            forces[b][0] -= (dx / dist) * rep
            forces[b][1] -= (dy / dist) * rep

            ox = (ha_w + hb_w) - abs(dx)
            oy = (ha_h + hb_h) - abs(dy)
            if ox > 0 and oy > 0:
                # Smaller-overlap-axis push, capped at k. The 0.05
                # cross-axis nudge breaks coincident overlaps where the
                # smaller axis would otherwise have zero displacement.
                if ox <= oy:
                    sign_x = 1.0 if dx >= 0 else -1.0
                    sign_y = 1.0 if dy > 0 else (-1.0 if dy < 0 else 0.0)
                    push = min(ox, k)
                    ex = sign_x * push
                    ey = sign_y * push * 0.05
                else:
                    sign_y = 1.0 if dy >= 0 else -1.0
                    sign_x = 1.0 if dx > 0 else (-1.0 if dx < 0 else 0.0)
                    push = min(oy, k)
                    ex = sign_x * push * 0.05
                    ey = sign_y * push
                forces[a][0] += ex
                forces[a][1] += ey
                forces[b][0] -= ex
                forces[b][1] -= ey


def _accumulate_attraction(
    forces: dict[str, list[float]],
    edges: list[tuple[str, str, float]],
    positions: dict[str, list[float]],
    k: float,
) -> None:
    for a, b, w in edges:
        dx = positions[a][0] - positions[b][0]
        dy = positions[a][1] - positions[b][1]
        dist = math.sqrt(dx * dx + dy * dy) or 1.0
        att = w * (dist * dist) / k
        forces[a][0] -= (dx / dist) * att
        forces[a][1] -= (dy / dist) * att
        forces[b][0] += (dx / dist) * att
        forces[b][1] += (dy / dist) * att


def _accumulate_zone_pull(
    forces: dict[str, list[float]],
    role_seeds: dict[str, tuple[float, float]],
    positions: dict[str, list[float]],
    step: int,
    iterations: int,
) -> None:
    # Strength ramps from 0.2 → 1.7 over the iteration count.
    zone_strength = 1.5 * (step / iterations) ** 2 + 0.2
    for ref, (sx, sy) in role_seeds.items():
        forces[ref][0] += (sx - positions[ref][0]) * zone_strength
        forces[ref][1] += (sy - positions[ref][1]) * zone_strength


def _apply_displacement(
    positions: dict[str, list[float]],
    forces: dict[str, list[float]],
    refs: list[str],
    pinned_positions: dict,
    step: int,
    iterations: int,
    temperature: float,
) -> None:
    t = temperature * (1.0 - step / iterations) + 0.5
    for ref in refs:
        if ref in pinned_positions:
            continue
        fx, fy = forces[ref]
        fmag = math.sqrt(fx * fx + fy * fy) or 1.0
        positions[ref][0] += (fx / fmag) * min(fmag, t)
        positions[ref][1] += (fy / fmag) * min(fmag, t)


def _clamp_to_zones(
    positions: dict[str, list[float]],
    role_bounds: dict[str, tuple[float, float, float, float]],
) -> None:
    for ref, (x_lo, y_lo, x_hi, y_hi) in role_bounds.items():
        positions[ref][0] = max(x_lo, min(x_hi, positions[ref][0]))
        positions[ref][1] = max(y_lo, min(y_hi, positions[ref][1]))


def run_force_directed(
    *,
    positions: dict[str, list[float]],
    refs: list[str],
    edges: list[tuple[str, str, float]],
    half_extents: dict[str, tuple[float, float]],
    pinned_positions: dict,
    role_seeds: dict[str, tuple[float, float]],
    role_bounds: dict[str, tuple[float, float, float, float]],
    grid_cols: int,
) -> None:
    """Run the FR loop. Mutates ``positions`` in place.

    ``k`` (natural edge length) = :data:`MIN_SYMBOL_SPACING`; lower
    means tighter clustering. Iteration count and starting temperature
    depend on ``grid_cols`` — see :func:`_grid_iterations_and_temperature`.
    """
    k = MIN_SYMBOL_SPACING
    iterations, temperature = _grid_iterations_and_temperature(grid_cols)

    for step in range(iterations):
        forces: dict[str, list[float]] = {r: [0.0, 0.0] for r in refs}
        _accumulate_repulsion(forces, refs, positions, half_extents, k)
        _accumulate_attraction(forces, edges, positions, k)
        _accumulate_zone_pull(forces, role_seeds, positions, step, iterations)
        _apply_displacement(
            positions, forces, refs, pinned_positions,
            step, iterations, temperature,
        )
        _clamp_to_zones(positions, role_bounds)
