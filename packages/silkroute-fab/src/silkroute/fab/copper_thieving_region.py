"""Where copper thieving may go, as zone outlines (SR-2630).

The thieving tool decides its region on the same bitmap the copper-balance report
measures on (:mod:`kicad_mcp.copper_raster`): sparse cells, minus everything the
thieving must keep away from, each exclusion drawn GROWN by its keep-away distance.
Growing a shape by ``d`` is its Minkowski sum with a disk of radius ``d``; for the
report's shapes that is exact without a polygon library (a circle's radius, a
capsule's half-width and a round-rect's corner radius each grow by ``d``; a polygon
is its fill plus a capsule of width ``2d`` along every edge).

The allowed pixels are then snapped DOWN to a coarse tile grid (a tile is kept only
when every pixel in it is allowed, so snapping never re-admits an excluded pixel),
opened to drop one-tile slivers, cleared of diagonal pinch points, and traced into
rectilinear loops: one outer loop per 4-connected component plus its holes, which is
exactly what a KiCad zone holds (its first ``(polygon …)`` is the outline, every
later one a hole). Two components are always at least one tile apart.
"""
from __future__ import annotations

from collections import deque

import numpy as np
from silkroute.core.copper_geometry import Shape
from silkroute.core.copper_raster import Point, Raster


def draw_grown(raster: Raster, mask: np.ndarray, shapes: list[Shape], d: float) -> None:
    """OR ``shapes`` grown by ``d`` mm (``d`` ≥ 0) into ``mask``."""
    for sh in shapes:
        a = sh.args
        if sh.op == "circle":
            raster.circle(mask, a[0], a[1], a[2] + d)
        elif sh.op == "capsule":
            raster.capsule(mask, a[0], a[1], a[2] + 2.0 * d)
        elif sh.op == "rrect":
            cx, cy, w, h, radius, ang = a
            raster.round_rect(mask, cx, cy, w + 2.0 * d, h + 2.0 * d, radius + d, ang)
        elif sh.op == "poly":
            grow_polygon(raster, mask, a[0], d)


def grow_polygon(raster: Raster, mask: np.ndarray, pts: list[Point], d: float) -> None:
    raster.polygon(mask, pts)
    if d > 0:
        for p, q in zip(pts, pts[1:] + pts[:1], strict=True):
            raster.capsule(mask, p, q, 2.0 * d)


def to_tiles(mask: np.ndarray, tile_px: int) -> np.ndarray:
    """``True`` for a tile only when EVERY pixel in it is set (partial tiles: off)."""
    h, w = mask.shape
    th, tw = h // tile_px, w // tile_px
    if th == 0 or tw == 0:
        return np.zeros((max(th, 0), max(tw, 0)), dtype=bool)
    m = mask[:th * tile_px, :tw * tile_px].reshape(th, tile_px, tw, tile_px)
    return m.all(axis=(1, 3))


def _shift(t: np.ndarray, dj: int, di: int) -> np.ndarray:
    out = np.zeros_like(t)
    h, w = t.shape
    out[max(0, dj):h + min(0, dj), max(0, di):w + min(0, di)] = \
        t[max(0, -dj):h - max(0, dj), max(0, -di):w - max(0, di)]
    return out


def open_tiles(t: np.ndarray) -> np.ndarray:
    """Morphological opening with a 3×3 square: every kept tile lies in a solid 3×3
    block of tiles, so slivers narrower than three tiles are dropped."""
    er = t.copy()
    for dj in (-1, 0, 1):
        for di in (-1, 0, 1):
            er &= _shift(t, dj, di)
    out = np.zeros_like(t)
    for dj in (-1, 0, 1):
        for di in (-1, 0, 1):
            out |= _shift(er, dj, di)
    return out & t


def remove_pinches(t: np.ndarray) -> np.ndarray:
    """Clear tiles until no 2×2 block is a checkerboard (two tiles touching only at a
    corner), so every traced loop is simple and components never touch."""
    t = t.copy()
    while True:
        a, b = t[:-1, :-1], t[:-1, 1:]
        c, d = t[1:, :-1], t[1:, 1:]
        p1 = a & d & ~b & ~c
        p2 = b & c & ~a & ~d
        if not (p1.any() or p2.any()):
            return t
        if p1.any():
            js, is_ = np.nonzero(p1)
            t[js + 1, is_ + 1] = False
        else:
            js, is_ = np.nonzero(p2)
            t[js + 1, is_] = False


def components(t: np.ndarray) -> list[np.ndarray]:
    """4-connected components of ``t``, each as its own boolean grid, largest first."""
    seen = np.zeros_like(t)
    out: list[np.ndarray] = []
    h, w = t.shape
    for j0, i0 in zip(*np.nonzero(t), strict=True):
        if seen[j0, i0]:
            continue
        comp = np.zeros_like(t)
        q = deque([(int(j0), int(i0))])
        seen[j0, i0] = True
        while q:
            j, i = q.popleft()
            comp[j, i] = True
            for nj, ni in ((j - 1, i), (j + 1, i), (j, i - 1), (j, i + 1)):
                if 0 <= nj < h and 0 <= ni < w and t[nj, ni] and not seen[nj, ni]:
                    seen[nj, ni] = True
                    q.append((nj, ni))
        out.append(comp)
    out.sort(key=lambda c: -int(c.sum()))
    return out


def trace_loops(comp: np.ndarray) -> list[list[tuple[int, int]]]:
    """Boundary loops of one pinch-free component, in tile-corner coordinates
    ``(col, row)``, collinear corners dropped. The loop with the largest area is the
    outline; the rest are holes."""
    h, w = comp.shape
    p = np.zeros((h + 2, w + 2), dtype=bool)
    p[1:-1, 1:-1] = comp
    nxt: dict[tuple[int, int], tuple[int, int]] = {}
    # Directed edges with the inside on the RIGHT when walking in a y-down frame.
    for jj, ii in zip(*np.nonzero(comp), strict=True):
        j, i = int(jj), int(ii)
        if not p[j, i + 1]:          # tile above is outside: top edge, left → right
            nxt[(i, j)] = (i + 1, j)
        if not p[j + 1, i + 2]:      # right neighbour outside: down the right edge
            nxt[(i + 1, j)] = (i + 1, j + 1)
        if not p[j + 2, i + 1]:      # below outside: bottom edge, right → left
            nxt[(i + 1, j + 1)] = (i, j + 1)
        if not p[j + 1, i]:          # left outside: up the left edge
            nxt[(i, j + 1)] = (i, j)
    loops: list[list[tuple[int, int]]] = []
    while nxt:
        start = next(iter(nxt))
        loop = [start]
        cur = nxt.pop(start)
        while cur != start:
            loop.append(cur)
            cur = nxt.pop(cur)
        loops.append(_drop_collinear(loop))
    loops.sort(key=lambda lp: -_area(lp))
    return loops


def _drop_collinear(loop: list[tuple[int, int]]) -> list[tuple[int, int]]:
    n = len(loop)
    keep = []
    for k in range(n):
        a, b, c = loop[k - 1], loop[k], loop[(k + 1) % n]
        if (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) != 0:
            keep.append(b)
    return keep


def _area(loop) -> float:
    s = 0.0
    for k in range(len(loop)):
        x1, y1 = loop[k - 1]
        x2, y2 = loop[k]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def region_polygons(allowed: np.ndarray, raster: Raster, tile_px: int,
                    min_area_mm2: float) -> list[dict]:
    """Zone outlines covering (a subset of) ``allowed``: ``[{outline, holes, area_mm2}]``
    in board mm, largest first; components under ``min_area_mm2`` are dropped."""
    tiles = remove_pinches(open_tiles(to_tiles(allowed, tile_px)))
    tile_mm = tile_px * raster.px
    out: list[dict] = []
    for comp in components(tiles):
        area = float(comp.sum()) * tile_mm * tile_mm
        if area < min_area_mm2:
            continue
        loops = trace_loops(comp)

        def mm(lp):
            return [(round(raster.x0 + i * tile_mm, 4), round(raster.y0 + j * tile_mm, 4))
                    for i, j in lp]
        out.append({"outline": mm(loops[0]), "holes": [mm(lp) for lp in loops[1:]],
                    "area_mm2": round(area, 3)})
    return out


__all__ = ["components", "draw_grown", "grow_polygon", "open_tiles", "region_polygons",
           "remove_pinches", "to_tiles", "trace_loops"]
