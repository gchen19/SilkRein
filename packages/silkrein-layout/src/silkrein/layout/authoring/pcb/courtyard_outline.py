"""SR-2779 — a footprint's courtyard as the outline it is drawn as, not its box.

``check_placement`` used to test courtyards on the bounding box of a
footprint's ``*.CrtYd`` graphics. A courtyard that is not a rectangle — a
QFN/QFP outline with its corners cut back — is over-covered by its box, so a
decoupling cap sitting in the corner notch was reported as overlapping while
KiCad's own ``courtyards_overlap`` (which tests the drawn polygon) said
nothing.

This module turns the ``*.CrtYd`` graphics of one footprint into closed
polygons (``fp_rect``, ``fp_poly``, ``fp_circle``, and ``fp_line`` / ``fp_arc``
chains), then into CONVEX pieces that tile each polygon, so the existing
separating-axis test (:func:`placement_check._sat_depth`) applies piece by
piece. A rectangle stays one piece, so a rectangular courtyard gives exactly
the depth it gave before.

When the graphics do not close into an outline (a dangling segment, KiCad's
``malformed_courtyard``), :func:`courtyard_pieces` returns ``None`` and the
caller falls back to the bounding box — and says so (``method: "bbox"``).
"""
from __future__ import annotations

import math
from itertools import pairwise

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import _num
from silkrein.core.arc_geometry import arc_circle

Pt = tuple[float, float]

# Endpoints closer than this chain into one outline (KiCad chains courtyard
# segments with a small epsilon too; drawn library outlines meet exactly).
_CHAIN_EPS_MM = 0.01
_ARC_SEG_DEG = 10.0
_CIRCLE_SEGS = 36
_EPS = 1e-9


def _xy(node, key) -> Pt | None:
    v = sexpr.first(node, key)
    if v is None or len(v) < 3:
        return None
    return (_num(v[1]), _num(v[2]))


def _arc_points(a: Pt, m: Pt, b: Pt) -> list[Pt]:
    """Polyline through a three-point arc, start to end inclusive."""
    arc = arc_circle(a, m, b, collinear_eps=_EPS)
    if arc is None:
        return [a, b]
    if arc.whole:
        # start == end: KiCad's whole circle on the diameter start-mid (SR-3346),
        # cut like an ``fp_circle``. First and last point are both the start.
        pts = arc.fan(_CIRCLE_SEGS)
    else:
        pts = arc.fan(max(2, math.ceil(abs(math.degrees(arc.sweep)) / _ARC_SEG_DEG)))
    pts[0], pts[-1] = a, b
    return pts


def _poly_pts(node) -> list[Pt]:
    pts: list[Pt] = []
    block = sexpr.first(node, "pts")
    for item in (block or [])[1:]:
        if not isinstance(item, list):
            continue
        tag = sexpr.tag_of(item)
        if tag == "xy" and len(item) >= 3:
            pts.append((_num(item[1]), _num(item[2])))
        elif tag == "arc":
            s, m, e = _xy(item, "start"), _xy(item, "mid"), _xy(item, "end")
            if s and m and e:
                pts.extend(_arc_points(s, m, e))
    return pts


def _closed_shape(node) -> list[Pt] | None:
    tag = sexpr.tag_of(node) or ""
    if tag.endswith("_rect"):
        s, e = _xy(node, "start"), _xy(node, "end")
        if s and e:
            return [(s[0], s[1]), (e[0], s[1]), (e[0], e[1]), (s[0], e[1])]
    elif tag.endswith("_poly"):
        return _poly_pts(node)
    elif tag.endswith("_circle"):
        c, e = _xy(node, "center"), _xy(node, "end")
        if c and e:
            r = math.hypot(e[0] - c[0], e[1] - c[1])
            return [(c[0] + r * math.cos(2 * math.pi * i / _CIRCLE_SEGS),
                     c[1] + r * math.sin(2 * math.pi * i / _CIRCLE_SEGS))
                    for i in range(_CIRCLE_SEGS)]
    elif tag.endswith("_arc"):
        # An arc whose start is its end closes on itself: KiCad draws the whole
        # circle and ``courtyards_overlap`` tests its disc (SR-3346). ``_chain``
        # would drop it as a zero-length segment, so it is a shape, not a path.
        s, m, e = _xy(node, "start"), _xy(node, "mid"), _xy(node, "end")
        if s and m and e:
            arc = arc_circle(s, m, e, collinear_eps=_EPS)
            if arc is not None and arc.whole:
                return _arc_points(s, m, e)[:-1]
    return None


def _open_path(node) -> list[Pt] | None:
    tag = sexpr.tag_of(node) or ""
    s, e = _xy(node, "start"), _xy(node, "end")
    if not (s and e):
        return None
    if tag.endswith("_arc"):
        m = _xy(node, "mid")
        return _arc_points(s, m, e) if m else [s, e]
    if tag.endswith("_line"):
        return [s, e]
    return None


def _near(a: Pt, b: Pt) -> bool:
    return abs(a[0] - b[0]) <= _CHAIN_EPS_MM and abs(a[1] - b[1]) <= _CHAIN_EPS_MM


def _chain(paths: list[list[Pt]]) -> list[list[Pt]] | None:
    """Join open polylines end to end into closed loops; ``None`` if any
    polyline is left dangling (an outline that does not close)."""
    # A zero-length segment (KiCad libraries carry them) joins nothing to nothing.
    todo = [p for p in paths if len(p) >= 2 and not _near(p[0], p[-1])]
    loops: list[list[Pt]] = []
    while todo:
        loop = list(todo.pop(0))
        while not (len(loop) > 2 and _near(loop[0], loop[-1])):
            for i, p in enumerate(todo):
                if _near(p[0], loop[-1]):
                    loop.extend(todo.pop(i)[1:])
                    break
                if _near(p[-1], loop[-1]):
                    loop.extend(reversed(todo.pop(i)[:-1]))
                    break
            else:
                return None
        loops.append(loop[:-1])
    return loops


def courtyard_loops(nodes: list) -> list[list[Pt]] | None:
    """Closed outlines (local frame) drawn by one footprint's ``*.CrtYd``
    graphics, or ``None`` when they do not close into any outline."""
    loops: list[list[Pt]] = []
    paths: list[list[Pt]] = []
    for node in nodes:
        if "text" in (sexpr.tag_of(node) or ""):
            continue                     # a label on the layer draws no outline
        shape = _closed_shape(node)
        if shape is not None:
            loops.append(shape)
            continue
        path = _open_path(node)
        if path is None:
            return None
        paths.append(path)
    chained = _chain(paths)
    if chained is None:
        return None
    loops = [_clean(lp) for lp in loops + chained]
    loops = [lp for lp in loops if len(lp) >= 3 and abs(_area2(lp)) > _EPS]
    return loops or None


# --- convex decomposition --------------------------------------------------

def _area2(poly: list[Pt]) -> float:
    return sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1]
               for i in range(len(poly)))


def _cross(o: Pt, a: Pt, b: Pt) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _clean(poly: list[Pt]) -> list[Pt]:
    """Drop repeated and collinear vertices; orient counter-clockwise (math
    sense); start at the lexicographically lowest vertex."""
    pts: list[Pt] = []
    for p in poly:
        if not pts or math.dist(p, pts[-1]) > 1e-6:
            pts.append(p)
    if len(pts) > 1 and math.dist(pts[0], pts[-1]) <= 1e-6:
        pts.pop()
    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            if abs(_cross(pts[i - 1], pts[i], pts[(i + 1) % len(pts)])) < 1e-9:
                pts.pop(i)
                changed = True
                break
    pts = pts[::-1] if _area2(pts) < 0 else pts
    # Start at the lowest vertex, so the decomposition (and so ``depth_mm``)
    # does not depend on where the file happened to start the outline.
    k = min(range(len(pts)), key=lambda i: (round(pts[i][0], 6), round(pts[i][1], 6)))
    return pts[k:] + pts[:k]


def _is_convex(poly: list[Pt]) -> bool:
    n = len(poly)
    return all(_cross(poly[i - 1], poly[i], poly[(i + 1) % n]) >= -1e-9 for i in range(n))


def _in_triangle(p: Pt, a: Pt, b: Pt, c: Pt) -> bool:
    return _cross(a, b, p) >= -1e-12 and _cross(b, c, p) >= -1e-12 and _cross(c, a, p) >= -1e-12


def _triangulate(poly: list[Pt]) -> list[list[int]]:
    """Ear clipping of a simple CCW polygon; triangles as vertex indices."""
    idx = list(range(len(poly)))
    tris: list[list[int]] = []
    guard = 0
    while len(idx) > 3 and guard < 10 * len(poly) ** 2:
        guard += 1
        for k in range(len(idx)):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = poly[i0], poly[i1], poly[i2]
            if _cross(a, b, c) <= 1e-12:
                continue
            # a ring with a hole joined to it passes some corners twice (#1069)
            if any(_in_triangle(poly[j], a, b, c) for j in idx if poly[j] not in (a, b, c)):
                continue
            tris.append([i0, i1, i2])
            idx.pop(k)
            break
        else:
            break
    if len(idx) == 3:
        tris.append(idx)
    return tris


def _merge(pa: list[int], pb: list[int], u: int, v: int) -> list[int] | None:
    """Join two CCW index polygons along their shared edge (u -> v in ``pa``)."""
    ia = pa.index(u)
    ib = pb.index(v)
    if pb[(ib + 1) % len(pb)] != u:
        return None
    a_rest = pa[ia + 1:] + pa[:ia + 1]          # v ... u
    b_rest = pb[ib + 1:] + pb[:ib + 1]          # u ... v
    return a_rest[:-1] + b_rest[:-1]


def _convex_pieces(poly: list[Pt]) -> list[list[Pt]]:
    """Hertel-Mehlhorn: triangulate, then drop diagonals while the union stays
    convex. A convex polygon is returned whole."""
    if _is_convex(poly):
        return [poly]
    pieces = _triangulate(poly)
    merged = True
    while merged:
        merged = False
        for i, pa in enumerate(pieces):
            for k in range(len(pa)):
                u, v = pa[k], pa[(k + 1) % len(pa)]
                for j, pb in enumerate(pieces):
                    if j == i or v not in pb or u not in pb:
                        continue
                    m = _merge(pa, pb, u, v)
                    if m is not None and _is_convex([poly[t] for t in m]):
                        pieces[i] = m
                        pieces.pop(j)
                        merged = True
                        break
                if merged:
                    break
            if merged:
                break
    return [[poly[t] for t in p] for p in pieces]


def courtyard_pieces(nodes: list) -> list[list[Pt]] | None:
    """Convex pieces (local frame) tiling the drawn courtyard of one
    footprint, or ``None`` when its ``*.CrtYd`` graphics draw no closed outline."""
    loops = courtyard_loops(nodes)
    if loops is None:
        return None
    return [piece for loop in loops for piece in _convex_pieces(loop)]


def _inside(p: Pt, ring: list[Pt]) -> bool:
    x, y = p
    return sum(x < _x_at((a, b), y) for a, b in pairwise([*ring, ring[0]])
               if (a[1] > y) != (b[1] > y)) % 2 == 1


def _cross_over(one: list[Pt], two: list[Pt]) -> bool:
    return any(_cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0
               for a, b in pairwise([*one, one[0]]) for c, d in pairwise([*two, two[0]]))


def framed_pieces(nodes: list) -> list[list[Pt]] | None:
    """As :func:`courtyard_pieces`, without the openings of a courtyard drawn as a frame, one
    outline in another, which KiCad does not count to it: the parts under a shield stand there.
    ``None`` when no outline is in another one."""
    loops = courtyard_loops(nodes) or []
    within = {i: [j for j, out in enumerate(loops) if j != i and all(_inside(p, out) for p in lp)
                  and not _cross_over(lp, out)] for i, lp in enumerate(loops)}
    if not any(within.values()):
        return None
    out = []
    for i, loop in enumerate(loops):
        if not within[i]:
            inner = [loops[j] for j in within if i in within[j]]
            out += _bands_of([loop, *inner]) if inner else _convex_pieces(loop)
    return out


def _bands(poly: list[Pt]) -> list[list[Pt]]:
    """``poly`` cut at the height of every corner: three- and four-sided pieces, for any ring
    whose sides do not cross, also one that touches itself."""
    return _bands_of([poly])


def _bands_of(rings: list[list[Pt]]) -> list[list[Pt]]:
    """:func:`_bands` of what lies in an odd number of ``rings``."""
    out = []
    sides = [(a, b) if a[1] < b[1] else (b, a) for ring in rings
             for a, b in pairwise([*ring, ring[0]]) if a[1] != b[1]]
    for lo, hi in pairwise(sorted({y for ring in rings for _x, y in ring})):
        spans = sorted(((_x_at(s, lo), _x_at(s, hi)) for s in sides
                        if s[0][1] <= lo and s[1][1] >= hi), key=sum)
        for (l0, l1), (r0, r1) in zip(spans[::2], spans[1::2], strict=True):
            piece = _clean([(l0, lo), (r0, lo), (r1, hi), (l1, hi)])
            if len(piece) >= 3 and _area2(piece) > 1e-9:
                out.append(piece)
    return out


def _x_at(side: tuple[Pt, Pt], y: float) -> float:
    (ax, ay), (bx, by) = side
    return ax + (y - ay) * (bx - ax) / (by - ay)


def polygon_pieces(poly: list[Pt]) -> list[list[Pt]]:
    """Convex pieces tiling one polygon given in any winding, from any start vertex
    (SR-3528: a rule area's outline). It is simple, or has its holes joined to it (#1069).
    Fewer than three distinct corners give no piece."""
    loop = _clean(list(poly))
    if len(loop) < 3:
        return []
    pieces = _convex_pieces(loop)
    # ear clipping can lose its way in a ring that touches itself
    if abs(sum(abs(_area2(p)) for p in pieces) - _area2(loop)) > 1e-6:
        return _bands(loop)
    return pieces
