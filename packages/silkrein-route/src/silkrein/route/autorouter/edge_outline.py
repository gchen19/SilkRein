"""#491 — the board-edge band and the edge nudge on an outline of any shape.

:mod:`edge_keepout` walls Freerouting off the board edge and :mod:`edge_nudge` moves
routed copper off it. Both knew one shape, an axis-aligned rectangle, and left every
other board with its edge errors: 25 of the 50 real two-layer boards of the pr50 set.

The outline is the DSN's own ``(boundary (path pcb …))`` in mm, where KiCad has already
turned arcs into short chords. The band of an edge is a strip along it, and at an inside
corner a wedge fills the gap between two strips. Every piece is convex.

Pure functions, y down as in KiCad. The rectangle keeps its own code in the two modules,
so what those boards are given does not change.
"""
from __future__ import annotations

import math

#: How far a strip's bounding octagon may reach past the strip. Freerouting stores a
#: keep-out as the octagon around it in 45 degree mode, so a long strip at another
#: angle would wall off a wedge of the board; it is cut into pieces this true.
OCTAGON_SLACK_MM = 0.05

#: KiCad turns an arc into chords up to 5 um off it. On an arc that bites into the
#: board the chords lie outside the real edge, so a nudged point is given this too.
CHORD_ERROR_MM = 0.005

_EPS = 1e-9


def outline_ring(pts) -> list[tuple[float, float]] | None:
    """``pts`` as a ring with the board on its left (positive area), closing point,
    repeated points and points on a straight edge dropped. ``None`` when it encloses
    nothing or crosses itself: there is no inside to work from."""
    ring: list[tuple[float, float]] = []
    for x, y in pts:
        p = (float(x), float(y))
        if not ring or math.dist(p, ring[-1]) > 1e-6:
            ring.append(p)
    while len(ring) > 1 and math.dist(ring[0], ring[-1]) <= 1e-6:
        ring.pop()
    ring = [p for a, p, b in zip([ring[-1], *ring[:-1]], ring, [*ring[1:], ring[0]], strict=True)
            if abs(_cross(a, p, b)) > 1e-7] if len(ring) > 2 else []
    if len(ring) < 3 or _crosses_itself(ring):
        return None
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in _edges(ring))
    if abs(area) < 1e-6:
        return None
    return ring if area > 0 else ring[::-1]


def _edges(ring):
    return list(zip(ring, [*ring[1:], ring[0]], strict=True))


def _cross(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])


def _crosses_itself(ring) -> bool:
    ed = _edges(ring)
    n = len(ed)
    for i in range(n):
        (a, b) = ed[i]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            (c, d) = ed[j]
            if max(a[0], b[0]) < min(c[0], d[0]) or max(c[0], d[0]) < min(a[0], b[0]) \
                    or max(a[1], b[1]) < min(c[1], d[1]) or max(c[1], d[1]) < min(a[1], b[1]):
                continue
            if _cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0:
                return True
    return False


def _nearest(a, b, x: float, y: float) -> tuple[float, float]:
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy)))
    return a[0] + t * dx, a[1] + t * dy


def edge_distance(ring, x: float, y: float) -> tuple[float, bool]:
    """``(distance to the outline, whether the point is on the board)``."""
    within = False
    best = math.inf
    for a, b in _edges(ring):
        best = min(best, math.dist((x, y), _nearest(a, b, x, y)))
        if (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
            within = not within
    return best, within


def clear_point(ring, x: float, y: float, inset: float) -> tuple[float, float] | None:
    """The point ``inset`` clear of every edge that is reached from ``(x, y)`` by
    stepping off the nearest edge until none is too near; ``(x, y)`` itself when it
    is clear. ``None`` where the board has no such room."""
    for _ in range(60):
        d, within = edge_distance(ring, x, y)
        if within and d >= inset - _EPS:
            return x, y
        a, b = min(_edges(ring), key=lambda e: math.dist((x, y), _nearest(*e, x, y)))
        qx, qy = _nearest(a, b, x, y)
        if within and d > 1e-6:
            ux, uy = (x - qx) / d, (y - qy) / d
        else:                                       # on the edge, or off the board
            length = math.dist(a, b)
            ux, uy = -(b[1] - a[1]) / length, (b[0] - a[0]) / length
        x, y = qx + ux * (inset + 1e-7), qy + uy * (inset + 1e-7)
    return None


def _pieces(length: float, ux: float, uy: float) -> int:
    """Into how many pieces a strip is cut so its bounding octagon stays true."""
    off = math.degrees(math.atan2(uy, ux)) % 45.0
    lean = math.sin(math.radians(min(off, 45.0 - off)))
    return 1 if lean < 1e-6 else max(1, math.ceil(length * lean / OCTAGON_SLACK_MM))


def _open_spans(length: float, windows, min_len: float) -> list[tuple[float, float]]:
    """``[0, length]`` without the windows. A remainder shorter than ``min_len`` (a
    sliver between two pads) is dropped, unless the windows left the edge whole."""
    cuts = sorted((max(0.0, a), min(length, b)) for a, b in windows if b > 0 and a < length)
    if not cuts:
        return [(0.0, length)]
    out, cur = [], 0.0
    for a, b in cuts:
        if a > cur:
            out.append((cur, a))
        cur = max(cur, b)
    out.append((cur, length))
    return [(a, b) for a, b in out if b - a > min_len]


def _wedge(v, n1, n2, band: float) -> list[list[tuple[float, float]]]:
    """Convex pieces that fill the band around the inside corner ``v`` between two
    strips with inward normals ``n1`` and ``n2``."""
    turn = math.atan2(n1[0] * n2[1] - n1[1] * n2[0], n1[0] * n2[0] + n1[1] * n2[1])
    k = max(1, math.ceil(abs(turn) / (math.pi / 4) - 1e-9))
    half = turn / k / 2
    a0, reach = math.atan2(n1[1], n1[0]), band / math.cos(half)
    out = []
    for i in range(k):
        s, m, e = (a0 + turn * i / k, a0 + turn * i / k + half, a0 + turn * (i + 1) / k)
        out.append([v, (v[0] + band * math.cos(s), v[1] + band * math.sin(s)),
                    (v[0] + reach * math.cos(m), v[1] + reach * math.sin(m)),
                    (v[0] + band * math.cos(e), v[1] + band * math.sin(e)), v])
    return out


def band_areas(ring, band: float, halo: float, gap: float,
               pads) -> tuple[list[dict], list[str]]:
    """``(areas, spared)`` — ``{name, polygon}`` keep-outs that cover the board within
    ``band`` of its edge, and the pads that opened a window in them.

    ``pads`` are ``(name, x0, y0, x1, y1)``. One that comes within ``halo`` of an edge
    is inside the wall or in violation against it, so it opens a window of its own
    extent along that edge plus ``gap`` either way."""
    areas: list[dict] = []
    spared: set[str] = set()
    ed = _edges(ring)
    normals = []
    for a, b in ed:
        length = math.dist(a, b)
        normals.append((-(b[1] - a[1]) / length, (b[0] - a[0]) / length))
    boxes = [(name, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]) for name, x0, y0, x1, y1 in pads]
    for i, (a, b) in enumerate(ed):
        length, (nx, ny) = math.dist(a, b), normals[i]
        ux, uy = ny, -nx
        windows = []
        for name, corners in boxes:
            along = [(x - a[0]) * ux + (y - a[1]) * uy for x, y in corners]
            depth = [(x - a[0]) * nx + (y - a[1]) * ny for x, y in corners]
            if min(depth) < halo - _EPS and max(depth) > -_EPS \
                    and min(along) < length + halo and max(along) > -halo:
                windows.append((min(along) - gap, max(along) + gap))
                spared.add(name)
        for lo, hi in _open_spans(length, windows, band):
            n = _pieces(hi - lo, ux, uy)
            for k in range(n):
                s, e = lo + (hi - lo) * k / n, lo + (hi - lo) * (k + 1) / n
                p = (a[0] + ux * s, a[1] + uy * s)
                q = (a[0] + ux * e, a[1] + uy * e)
                areas.append({"name": f"edge_clearance_{i}_{len(areas)}", "polygon": [
                    p, q, (q[0] + nx * band, q[1] + ny * band),
                    (p[0] + nx * band, p[1] + ny * band), p]})
        prev, nxt = normals[i], normals[(i + 1) % len(ed)]
        if prev[0] * nxt[1] - prev[1] * nxt[0] < -1e-9 and not any(
                x0 - halo < b[0] < x1 + halo and y0 - halo < b[1] < y1 + halo
                for _, x0, y0, x1, y1 in pads):
            areas.extend({"name": f"edge_clearance_{i}_{len(areas) + k}", "polygon": poly}
                         for k, poly in enumerate(_wedge(b, prev, nxt, band)))
    return areas, sorted(spared)
