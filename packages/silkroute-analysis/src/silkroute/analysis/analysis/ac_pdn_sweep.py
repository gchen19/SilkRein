"""Frequency sweep and grading for the AC PDN solve (#285).

``|Z(f)|`` of parallel R-L-C branches has sharp anti-resonances, and a peak
read off a log grid is as high as the nearest grid point happens to be. Here
the grid only finds the neighbourhood: the anti-resonances of the lossless
network are solved for and added to it, then every local maximum is refined by
golden section. The graded peak no longer depends on ``points_per_decade``.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from itertools import pairwise

import numpy as np

_SAME_FREQ = 1e-6      # relative spacing below which two sweep points are one


def target_points(points: Sequence[Sequence[float]] | None) -> list[tuple[float, float]]:
    """Check and sort out a ``Z_target(f)`` list of ``[freq_hz, ohm]`` pairs.

    Raises ``ValueError`` unless the frequencies rise and every number is
    positive and finite."""
    out = [(float(f), float(z)) for f, z in points or []]
    bad = any(not (math.isfinite(f) and math.isfinite(z) and f > 0 and z > 0)
              for f, z in out)
    if bad or any(b[0] <= a[0] for a, b in pairwise(out)):
        msg = ("z_target_points must be [freq_hz, ohm] pairs, all positive, "
               "with rising frequencies")
        raise ValueError(msg)
    return out


def target_curve(flat_ohm: float, points: Sequence[tuple[float, float]],
                 f: np.ndarray) -> np.ndarray:
    """``Z_target`` at ``f``: straight lines between the points on log-log axes,
    held level outside them; ``flat_ohm`` everywhere with no points."""
    if not points:
        return np.full_like(f, flat_ohm, dtype=float)
    fp, zp = np.log(np.asarray(points, float)).T
    return np.exp(np.interp(np.log(f), fp, zp))


def anti_resonance_freqs(branches: list[dict]) -> np.ndarray:
    """Anti-resonances (Hz) of the branches with their resistances removed.

    A lossless branch has the susceptance ``B = -1/(ωL - 1/ωC)``. The sum over
    parallel branches only ever rises with frequency between two neighbouring
    series resonances, from ``-inf`` to ``+inf``, so there is exactly one zero
    in between, found by bisection. A VRM (no C) resonates at 0 Hz and a cap
    without ESL at infinity."""
    lc = [(float(b.get("l", b.get("esl")) or 0.0), float(b.get("c", math.inf)))
          for b in branches]
    lc = [(ind, cap) for ind, cap in lc if cap > 0 and not (ind <= 0 and math.isinf(cap))]
    if len(lc) < 2:
        return np.empty(0)
    ind, inv_c = np.array([(a, 1.0 / c) for a, c in lc]).T
    real = (ind > 0) & (inv_c > 0)
    poles = np.unique(np.sqrt(inv_c[real] / ind[real]))
    if not poles.size:          # inductors against ideal capacitors
        poles = np.sqrt([inv_c[inv_c > 0].min() / ind[ind > 0].max()])
    poles = poles[np.concatenate([[True], np.diff(poles) > 1e-9 * poles[1:]])]
    ends = [poles]
    if np.any(inv_c == 0):
        ends.insert(0, [poles[0] * 1e-9])
    if np.any(ind <= 0):
        ends.append([poles[-1] * 1e9])
    edges = np.log(np.concatenate(ends))
    lo, hi = edges[:-1].copy(), edges[1:].copy()
    for _ in range(45):
        mid = 0.5 * (lo + hi)
        w = np.exp(mid)[:, None]
        with np.errstate(divide="ignore", invalid="ignore"):
            b = np.sum(-1.0 / (w * ind - inv_c / w), axis=1)
        below = b < 0
        lo, hi = np.where(below, mid, lo), np.where(below, hi, mid)
    return np.exp(0.5 * (lo + hi)) / (2.0 * math.pi)


def merge_freqs(grid: np.ndarray, keep: np.ndarray) -> np.ndarray:
    """``grid`` with ``keep`` inserted; where two coincide, ``keep`` stays."""
    keep = np.unique(keep)
    if not keep.size:
        return grid
    keep = keep[np.concatenate([[True], np.diff(keep) > _SAME_FREQ * keep[1:]])]
    at = np.searchsorted(keep, grid)
    near = np.minimum(np.abs(grid - keep[np.maximum(at - 1, 0)]),
                      np.abs(grid - keep[np.minimum(at, keep.size - 1)]))
    return np.sort(np.concatenate([grid[near > _SAME_FREQ * grid], keep]))


def local_maxima(z: np.ndarray) -> np.ndarray:
    """Interior local-maximum indices of ``z``."""
    return np.flatnonzero((z[1:-1] > z[:-2]) & (z[1:-1] >= z[2:])) + 1


def refine_maxima(fn: Callable[[np.ndarray], np.ndarray], f: np.ndarray) -> np.ndarray:
    """Frequencies of every local maximum of ``fn`` on the grid ``f``, refined
    by golden section between the neighbouring grid points."""
    idx = local_maxima(fn(f))
    if not idx.size:
        return np.empty(0)
    g = (math.sqrt(5.0) - 1.0) / 2.0
    a, b = np.log(f[idx - 1]), np.log(f[idx + 1])
    c, d = b - g * (b - a), a + g * (b - a)
    zc, zd = fn(np.exp(c)), fn(np.exp(d))
    for _ in range(28):
        left = zc >= zd
        a, b = np.where(left, a, c), np.where(left, d, b)
        new = np.where(left, b - g * (b - a), a + g * (b - a))
        z_new = fn(np.exp(new))
        c, d, zc, zd = (np.where(left, new, d), np.where(left, c, new),
                        np.where(left, z_new, zd), np.where(left, zc, z_new))
    best = np.exp(0.5 * (a + b))
    # A bracket can hold two maxima; never return less than the grid had.
    return np.where(fn(best) >= fn(f[idx]), best, f[idx])


def sweep_grid(f_start_hz: float, f_stop_hz: float, points_per_decade: int) -> np.ndarray:
    """The plain log grid, ends exact."""
    n = max(2, int(points_per_decade * math.log10(f_stop_hz / f_start_hz)) + 1)
    f = np.logspace(math.log10(f_start_hz), math.log10(f_stop_hz), n)
    f[0], f[-1] = f_start_hz, f_stop_hz
    return f


def graded_sweep(branches: list[dict], zmag: Callable[[np.ndarray], np.ndarray],
                 z_target: Callable[[np.ndarray], np.ndarray], grid: np.ndarray,
                 ceiling_hz: float, corners_hz: Sequence[float]) -> dict:
    """Sweep, refine and grade ``zmag`` against ``z_target`` below the ceiling.

    ``corners_hz`` are points the curve must hit exactly (target breakpoints);
    the ceiling is one too, so the graded band ends at it and not at the last
    grid point below it. ``anti`` / ``anti_oom`` are the refined local maxima of
    ``|Z|`` in and above the model's band; ``worst`` is the in-band point
    closest to (or furthest over) its target and sets the verdict. With no
    in-band point the verdict is ``None``, not a pass."""
    special = np.concatenate([anti_resonance_freqs(branches), corners_hz, [ceiling_hz]])
    f = merge_freqs(grid, special[(special > grid[0]) & (special < grid[-1])])
    peaks = refine_maxima(zmag, f)
    flat = not len(corners_hz)
    over = peaks if flat else refine_maxima(lambda x: zmag(x) / z_target(x), f)
    f = merge_freqs(f, np.concatenate([peaks, over]))
    z, zt = zmag(f), z_target(f)

    limit = ceiling_hz * (1.0 + 1e-9)

    def point(i: int) -> dict:
        return {"freq_hz": round(float(f[i]), 2), "z_ohm": float(z[i]),
                "z_target_ohm": float(zt[i]), "breaches_target": bool(z[i] > zt[i])}

    anti, anti_oom = [], []
    for fp in np.unique(peaks):
        i = int(np.argmin(np.abs(f - fp)))
        (anti if f[i] <= limit else anti_oom).append(point(i))
    for group in (anti, anti_oom):
        group.sort(key=lambda a: a["z_ohm"], reverse=True)
    out = {"anti": anti[:6], "anti_oom": anti_oom[:6], "peak": None, "worst": None,
           "within_target": None, "margin": None}
    inside = np.flatnonzero(f <= limit)
    marks = [a["freq_hz"] for a in out["anti"] + out["anti_oom"]]
    if inside.size:
        top = int(inside[np.argmax(z[inside])])
        worst = top if flat else int(inside[np.argmax(z[inside] / zt[inside])])
        out["peak"] = {"freq_hz": round(float(f[top]), 2), "z_ohm": round(float(z[top]), 6)}
        out["worst"] = point(worst)
        out["within_target"] = bool(z[worst] <= zt[worst])
        out["margin"] = round(float(zt[worst] / z[worst]) if z[worst] > 0 else math.inf, 3)
        marks += [out["peak"]["freq_hz"], out["worst"]["freq_hz"]]
    # The reported curve: about 60 grid points, both ends, every reported peak.
    stride = max(1, grid.size // 60)
    thin = np.append(grid[::stride], grid[-1])
    marked = f[[int(np.argmin(np.abs(f - m))) for m in marks]] if marks else np.empty(0)
    curve = merge_freqs(np.unique(thin), marked)
    out["curve"] = {"freq_hz": [round(float(x), 2) for x in curve],
                    "z_ohm": [float(x) for x in zmag(curve)],
                    "out_of_model": [bool(x > limit) for x in curve]}
    out["n_oom"] = int(np.count_nonzero(grid > limit))
    return out
