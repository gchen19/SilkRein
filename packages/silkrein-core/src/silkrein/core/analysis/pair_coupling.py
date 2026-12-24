"""How much of a differential pair runs side by side, measured off the copper (#687).

A pair's impedance formula takes a gap; whether the legs hold one is a fact of
the routed board. Each leg is walked in short steps and the distance to the
nearest copper of the other leg on the same layer is read at each: a step is
*coupled* when that edge-to-edge gap is within the limit.
"""
from __future__ import annotations

import math
from itertools import pairwise
from statistics import median

#: Walking step (mm). A segment is always read at two points or more.
STEP_MM = 0.1


def _chords(tracks, net_id: int) -> list[tuple]:
    """``(x1, y1, x2, y2, half width, layer)`` of a net's tracks, arcs as chords."""
    out = []
    for t in tracks:
        if t.net_id != net_id or t.width_mm <= 0:
            continue
        pts = t.path()
        out += [(*a, *b, t.width_mm / 2.0, t.layer) for a, b in pairwise(pts)]
    return out


def _distance(x: float, y: float, c: tuple) -> float:
    x1, y1, x2, y2 = c[:4]
    dx, dy = x2 - x1, y2 - y1
    sq = dx * dx + dy * dy
    t = 0.0 if sq == 0 else min(1.0, max(0.0, ((x - x1) * dx + (y - y1) * dy) / sq))
    return math.hypot(x - x1 - t * dx, y - y1 - t * dy)


def _walk(leg: list[tuple], other: list[tuple]) -> list[tuple[float, float]]:
    """``[(length of the step, edge gap to the other leg there) …]``; the gap is
    ``inf`` where the other leg has no copper on the layer."""
    out = []
    for c in leg:
        length = math.hypot(c[2] - c[0], c[3] - c[1])
        if length == 0:
            continue
        facing = [o for o in other if o[5] == c[5]]
        n = max(2, math.ceil(length / STEP_MM))
        for i in range(n):
            f = (i + 0.5) / n
            x, y = c[0] + f * (c[2] - c[0]), c[1] + f * (c[3] - c[1])
            gap = min((_distance(x, y, o) - o[4] for o in facing), default=math.inf)
            out.append((length / n, max(gap - c[4], 0.0)))
    return out


def measure_pair(tracks, p_id: int, n_id: int, max_gap_mm: float) -> dict | None:
    """The coupling of a routed pair, or ``None`` when a leg has no track.

    ``measured_gap_mm`` is the median edge-to-edge gap over the coupled steps —
    over all of them when none is coupled, ``None`` when the legs share no
    layer. ``coupled_fraction`` and ``uncoupled_length_mm`` are the worse leg's.
    """
    p, n = _chords(tracks, p_id), _chords(tracks, n_id)
    walks = [_walk(p, n), _walk(n, p)]
    if not all(walks):
        return None
    fractions, uncoupled = [], []
    for walk in walks:
        total = sum(length for length, _ in walk)
        near = sum(length for length, gap in walk if gap <= max_gap_mm + 1e-6)
        fractions.append(near / total)
        uncoupled.append(total - near)
    steps = [gap for walk in walks for _, gap in walk if gap < math.inf]
    coupled = [gap for gap in steps if gap <= max_gap_mm + 1e-6]
    typical = median(coupled or steps) if steps else None
    return {"measured_gap_mm": None if typical is None else round(typical, 3),
            "coupled_fraction": round(min(fractions), 3),
            "uncoupled_length_mm": round(max(uncoupled), 3),
            "max_gap_mm": round(max_gap_mm, 4)}
