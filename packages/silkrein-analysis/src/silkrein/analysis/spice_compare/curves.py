"""#596 — a long waveform as a short one that keeps its extremes.

The run is cut into equal spans of time; of each span the lowest and the highest sample of
every series stay, with the first and the last sample of the run. A spike one step wide is
therefore in the short curve too. What is lost is the shape between two extremes.
"""
from __future__ import annotations

import json
import math

import numpy as np

METHOD = "lowest and highest sample of each of {n} equal spans of the {axis} axis, per series"
#: Digits a shortened curve keeps.
DIGITS = 7


def keep(x: np.ndarray, series: list[np.ndarray], buckets: int, *,
         log: bool = False) -> np.ndarray:
    """The sample numbers a short form of the curves keeps, in order."""
    axis = np.log(x) if log and x[0] > 0 else x
    span = axis[-1] - axis[0]
    if span == 0:
        return np.arange(x.size)
    at = np.minimum(((axis - axis[0]) / span * buckets).astype(int), buckets - 1)
    starts = np.flatnonzero(np.concatenate(([True], np.diff(at) != 0)))
    kept = {0, x.size - 1}
    for a, b in zip(starts, [*starts[1:], x.size], strict=True):
        for s in series:
            kept.add(a + int(np.argmin(s[a:b])))
            kept.add(a + int(np.argmax(s[a:b])))
    return np.asarray(sorted(kept))


def rounded(values, digits: int = DIGITS) -> list[float]:
    return [float(f"{v:.{digits}g}") for v in values]


def json_size(value) -> int:
    """Bytes of ``value`` as the server sends it, which is with an indent of two."""
    return len(json.dumps(value, indent=2, default=str).encode())


def shorten(x, series: dict[str, list], most_points: int, *, axis: str,
            log: bool = False) -> tuple[list, dict[str, list], dict]:
    """``(x, series, note)`` with at most about ``most_points`` samples."""
    ax = np.asarray(x, dtype=float)
    ys = {k: np.asarray(v, dtype=float) for k, v in series.items()}
    if ax.size <= most_points or not ys:
        return list(x), dict(series), {"reduced": False, "points": int(ax.size)}
    buckets = max(math.floor((most_points - 2) / (2 * len(ys))), 1)
    at = keep(ax, list(ys.values()), buckets, log=log)
    return (rounded(ax[at], 10), {k: rounded(y[at]) for k, y in ys.items()},
            {"reduced": True, "points": int(at.size), "of": int(ax.size),
             "method": METHOD.format(n=buckets, axis=axis),
             "significant_digits": DIGITS})


__all__ = ["json_size", "keep", "rounded", "shorten"]
