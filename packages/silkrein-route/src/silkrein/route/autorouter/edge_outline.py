"""#491 — the board-edge band and the edge nudge on an outline of any shape.

:mod:`edge_keepout` walls Freerouting off the board edge and :mod:`edge_nudge` moves
routed copper off it. Both knew one shape, an axis-aligned rectangle, and left every
other board with its edge errors: 25 of the 50 real two-layer boards of the pr50 set.

The outline is what the DSN says (:func:`.edge_keepout.board_rings`), in mm, where KiCad
has already turned arcs into short chords: a list of rings, the board's own and one for
each cut-out. The band of an edge is a strip along it, and at an inside corner a wedge
fills the gap between two strips. Every piece is convex.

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
_COS16 = math.cos(math.pi / 16)


def outline_ring(pts) -> list[tuple[float, float]] | None:
    """``pts`` as a ring with its inside on the left (positive area), closing point,
    repeated points and points on a straight edge dropped. ``None`` when it encloses
    nothing, crosses itself or runs back along itself: there is no inside to work from.
    A cut-out is such a ring reversed, so the board is on the left of every ring."""
    ring: list[tuple[float, float]] = []
    for x, y in pts:
        p = (float(x), float(y))
        if not ring or math.dist(p, ring[-1]) > 1e-6:
            ring.append(p)
    while len(ring) > 1 and math.dist(ring[0], ring[-1]) <= 1e-6:
        ring.pop()
    around = list(zip([*ring[-1:], *ring[:-1]], ring, [*ring[1:], *ring[:1]], strict=True))
    straight = {p for a, p, b in around if abs(_cross(a, p, b)) <= 1e-7}
    if any(p in straight and (p[0] - a[0]) * (b[0] - p[0]) + (p[1] - a[1]) * (b[1] - p[1]) < 0
           for a, p, b in around):
        return None
    ring = [p for p in ring if p not in straight]
    if len(ring) < 3 or _crosses_itself(ring):
        return None
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in _edges(ring))
    if abs(area) < 1e-6:
        return None
    return ring if area > 0 else ring[::-1]


def _edges(ring):
    return list(zip(ring, [*ring[1:], ring[0]], strict=True))


def _all_edges(rings):
    return [e for ring in rings for e in _edges(ring)]


def track_distance(rings, a, b) -> float:
    """From a track's centre line to the nearest edge; 0 where it crosses one."""
    if a == b:
        return edge_distance(rings, *a)[0]
    best = math.inf
    for c, d in _all_edges(rings):
        if _cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0:
            return 0.0
        best = min(best, math.dist(a, _nearest(c, d, *a)), math.dist(b, _nearest(c, d, *b)),
                   math.dist(c, _nearest(a, b, *c)), math.dist(d, _nearest(a, b, *d)))
    return best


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


def edge_distance(rings, x: float, y: float) -> tuple[float, bool]:
    """``(distance to the nearest edge, whether the point is on the board)``."""
    within = False
    best = math.inf
    for a, b in _all_edges(rings):
        best = min(best, math.dist((x, y), _nearest(a, b, x, y)))
        if (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
            within = not within
    return best, within


def _offsets(edges, inset: float) -> list[tuple]:
    """What bounds the room ``inset`` clear of ``edges``: ``(x, y, ux, uy)`` for the line
    beside each edge, ``(x, y)`` for the circle around each corner."""
    out: list[tuple] = []
    for a, b in edges:
        length = math.dist(a, b)
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        out.append((a[0] - uy * inset, a[1] + ux * inset, ux, uy))
    return out + list(dict.fromkeys(p for e in edges for p in e))


def _meets(e, f, inset: float) -> list[tuple[float, float]]:
    """Where two of :func:`_offsets` cross."""
    if len(e) < len(f):
        e, f = f, e
    if len(f) == 4:
        det = e[2] * f[3] - e[3] * f[2]
        if abs(det) < _EPS:
            return []
        s = ((f[0] - e[0]) * f[3] - (f[1] - e[1]) * f[2]) / det
        return [(e[0] + s * e[2], e[1] + s * e[3])]
    if len(e) == 4:                                 # a line and a circle
        x, y, ux, uy = e
    else:                                           # two circles: along their common chord
        gap = math.dist(e, f)
        x, y = (e[0] + f[0]) / 2, (e[1] + f[1]) / 2
        ux, uy = (e[1] - f[1]) / gap, (f[0] - e[0]) / gap
    s = (f[0] - x) * ux + (f[1] - y) * uy
    fx, fy = x + s * ux, y + s * uy
    rest = inset * inset - (fx - f[0]) ** 2 - (fy - f[1]) ** 2
    if rest < 0:
        return []
    h = math.sqrt(rest)
    return [(fx + h * ux, fy + h * uy), (fx - h * ux, fy - h * uy)]


def _feet(e, x: float, y: float, inset: float) -> tuple[float, float]:
    """The point of one of :func:`_offsets` nearest to ``(x, y)``."""
    if len(e) == 4:
        s = (x - e[0]) * e[2] + (y - e[1]) * e[3]
        return e[0] + s * e[2], e[1] + s * e[3]
    d = math.dist(e, (x, y)) or 1.0
    return e[0] + (x - e[0]) * inset / d, e[1] + (y - e[1]) * inset / d


def _over_an_edge(edges, a, b) -> bool:
    return any(_cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0
               for c, d in edges)


def clear_point(rings, x: float, y: float, inset: float,
                reach: float = 1.0) -> tuple[float, float] | None:
    """The nearest point to ``(x, y)`` that is ``inset`` clear of every edge; ``(x, y)``
    itself when it is clear. ``None`` when there is none within ``reach``, or none that
    is reached without crossing an edge: past a slot is another part of the board.

    That point lies on the offset of one edge or corner, or where two of them cross, so
    those are all the places there are to look."""
    here = (x, y)
    d, within = edge_distance(rings, x, y)
    if within and d >= inset - _EPS:
        return here
    far = inset + 1e-7
    edges = [e for e in _all_edges(rings) if math.dist(here, _nearest(*e, x, y)) <= reach + far]
    offs = _offsets(edges, far)
    spots = [_feet(o, x, y, far) for o in offs]
    spots += [p for i, e in enumerate(offs) for f in offs[:i] for p in _meets(e, f, far)]
    for spot in sorted((p for p in spots if math.dist(here, p) <= reach),
                       key=lambda p: math.dist(here, p)):
        if min(math.dist(spot, _nearest(*e, *spot)) for e in edges) >= inset - _EPS \
                and edge_distance(rings, *spot)[1] \
                and not (within and _over_an_edge(edges, here, spot)):
            return spot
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


def _within(corners, axis: int, lo: float, hi: float) -> list[tuple[float, float]]:
    """The part of a convex polygon with ``lo <= coordinate <= hi`` on one axis."""
    for sign, limit in ((1, lo), (-1, -hi)):
        out = []
        for p, q in zip(corners, [*corners[1:], *corners[:1]], strict=True):
            sp, sq = sign * p[axis] - limit, sign * q[axis] - limit
            if sp >= 0:
                out.append(p)
            if (sp < 0) != (sq < 0):
                t = sp / (sp - sq)
                out.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
        corners = out
    return corners


def pad_polygon(discs) -> list[tuple[float, float]]:
    """The convex shape around a pad's ``(x, y, radius)`` discs, each as a 16-sided figure
    around it, so at most 2 % of the radius too large."""
    pts = {(x + r / _COS16 * math.cos(math.pi * k / 8), y + r / _COS16 * math.sin(math.pi * k / 8))
           for x, y, r in discs for k in range(16 if r > 0 else 1)}
    out: list[tuple[float, float]] = []
    for run in (sorted(pts), sorted(pts, reverse=True)):
        start = len(out)
        for p in run:
            while len(out) - start > 1 and _cross(out[-2], out[-1], p) <= 0:
                out.pop()
            out.append(p)
        out.pop()
    return out or list(pts)


def _from_polygon(poly, x: float, y: float) -> float:
    """From a point to a convex polygon; 0 inside it."""
    if len(poly) < 2:
        return math.dist(poly[0], (x, y))
    d, within = edge_distance([poly], x, y)
    return 0.0 if within else d


def band_areas(ring, band: float, halo: float, gap: float,
               pads) -> tuple[list[dict], list[str]]:
    """``(areas, spared)`` — ``{name, polygon}`` keep-outs that cover the board within
    ``band`` of its edge, and the pads that opened a window in them.

    ``pads`` are ``(name, polygon)`` (:func:`pad_polygon`). One that comes within ``halo``
    of an edge is inside the wall or in violation against it, so it opens a window along that edge
    of the extent of the part that is that near, plus ``gap`` either way."""
    areas: list[dict] = []
    spared: set[str] = set()
    ed = _edges(ring)
    normals = []
    for a, b in ed:
        length = math.dist(a, b)
        normals.append((-(b[1] - a[1]) / length, (b[0] - a[0]) / length))
    boxed = [(name, poly, (*map(min, zip(*poly, strict=True)), *map(max, zip(*poly, strict=True))))
             for name, poly in pads]
    for i, (a, b) in enumerate(ed):
        length, (nx, ny) = math.dist(a, b), normals[i]
        ux, uy = ny, -nx
        windows = []
        for name, corners, (x0, y0, x1, y1) in boxed:
            if x0 > max(a[0], b[0]) + halo or x1 < min(a[0], b[0]) - halo \
                    or y0 > max(a[1], b[1]) + halo or y1 < min(a[1], b[1]) - halo:
                continue
            pad = [((x - a[0]) * ux + (y - a[1]) * uy, (x - a[0]) * nx + (y - a[1]) * ny)
                   for x, y in corners]
            near = _within(_within(pad, 1, 0.0, halo - _EPS), 0, _EPS - halo, length + halo - _EPS)
            if near:
                along = [s for s, _ in near]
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
                _from_polygon(poly, *b) < halo for _, poly, _ in boxed):
            areas.extend({"name": f"edge_clearance_{i}_{len(areas) + k}", "polygon": poly}
                         for k, poly in enumerate(_wedge(b, prev, nxt, band)))
    return areas, sorted(spared)
