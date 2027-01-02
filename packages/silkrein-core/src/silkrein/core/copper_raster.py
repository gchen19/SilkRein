"""A small numpy rasteriser for board copper (SR-2594).

The copper-balance report needs the area of a UNION — tracks over pads over pours —
and the core install has no polygon-clipping library, so the union is taken on a
bitmap: every shape sets the pixels whose CENTRE it covers. Centre sampling is
unbiased (a shape's pixel count times the pixel area converges on its area with no
systematic over- or under-count), and a rectangle whose edges sit on pixel boundaries
is counted exactly.

Coordinates are board millimetres in KiCad's frame (y down). Pixel ``(row j, col i)``
has its centre at ``(x0 + (i + 0.5)·px, y0 + (j + 0.5)·px)``.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from itertools import pairwise

import numpy as np
from silkrein.core.arc_geometry import arc_circle, plotted_arc_circle

Point = tuple[float, float]


def rot(dx: float, dy: float, deg: float) -> Point:
    """Rotate ``(dx, dy)`` by ``deg`` counter-clockwise in a y-up frame.

    KiCad's board frame is y-down and its angles turn the other way on screen, so a
    footprint or pad at ``(at … angle)`` maps a local offset with ``rot(dx, dy, -angle)``.
    """
    if not deg:
        return dx, dy
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return dx * c - dy * s, dx * s + dy * c


def arc_points(start: Point, mid: Point, end: Point, max_err: float, *,
               plotted: str | None = None) -> list[Point]:
    """Points along the circular arc ``start → mid → end``, chord error ≤ ``max_err``.

    ``plotted`` (``"shape"`` for a graphic arc, ``"track"`` for a track arc, ``"pad"``
    for a pad primitive, in the pad's frame): an arc whose mid point is one of its ends
    is read the way KiCad's gerber plot draws it
    (:func:`~silkrein.core.arc_geometry.plotted_arc_circle`, SR-3480) instead of as
    the straight run start → end.
    """
    # start == end is KiCad's whole circle on the diameter start–mid (SR-3325): its
    # plotter draws that circle and its outline builder closes on it. That rule, and
    # the three-point construction, live in ``arc_geometry`` (SR-3346).
    arc = plotted_arc_circle(start, mid, end, track=plotted == "track",
                             pad=plotted == "pad") if plotted \
        else arc_circle(start, mid, end)
    if arc is None:
        return [start, end]
    return _sweep_points(arc.cx, arc.cy, arc.r, arc.a0, arc.sweep, max_err)


def _sweep_points(cx, cy, r, a1, sweep, max_err) -> list[Point]:
    step = 2.0 * math.acos(max(0.0, 1.0 - max_err / r)) if r > max_err else math.pi / 2
    n = max(2, math.ceil(abs(sweep) / max(step, 1e-3)))
    return [(cx + r * math.cos(a1 + sweep * k / n), cy + r * math.sin(a1 + sweep * k / n))
            for k in range(n + 1)]


def circle_points(cx: float, cy: float, r: float, max_err: float) -> list[Point]:
    return _sweep_points(cx, cy, r, 0.0, 2.0 * math.pi, max_err)[:-1]


def bezier_points(p0: Point, c1: Point, c2: Point, p3: Point, max_err: float) -> list[Point]:
    """Points along the cubic bezier ``p0, c1, c2, p3``, chord error ≤ ``max_err``.

    Even steps of the parameter. A chord over a step ``h`` strays from the curve by
    at most ``h² · max|B″| / 8``, and ``|B″| ≤ 6 · max(|p0 − 2·c1 + c2|,
    |c1 − 2·c2 + p3|)``, so the step count is a bound, not an estimate.
    """
    bend = 6.0 * max(math.hypot(p0[0] - 2.0 * c1[0] + c2[0], p0[1] - 2.0 * c1[1] + c2[1]),
                     math.hypot(c1[0] - 2.0 * c2[0] + p3[0], c1[1] - 2.0 * c2[1] + p3[1]))
    n = max(1, math.ceil(math.sqrt(bend / (8.0 * max_err)))) if max_err > 0 else 1
    out: list[Point] = []
    for k in range(n + 1):
        t = k / n
        u = 1.0 - t
        a, b, c, d = u * u * u, 3.0 * u * u * t, 3.0 * u * t * t, t * t * t
        out.append((a * p0[0] + b * c1[0] + c * c2[0] + d * p3[0],
                    a * p0[1] + b * c1[1] + c * c2[1] + d * p3[1]))
    return out


def shoelace(points: Sequence[Point]) -> float:
    """Signed-less polygon area in mm²."""
    n = len(points)
    if n < 3:
        return 0.0
    acc = 0.0
    for k in range(n):
        xa, ya = points[k]
        xb, yb = points[(k + 1) % n]
        acc += xa * yb - xb * ya
    return abs(acc) / 2.0


class Raster:
    """A boolean bitmap over the rectangle ``(x0, y0) … (x0 + w·px, y0 + h·px)``."""

    def __init__(self, x0: float, y0: float, width_mm: float, height_mm: float, px: float):
        self.x0, self.y0, self.px = float(x0), float(y0), float(px)
        self.w = max(1, math.ceil(width_mm / px - 1e-9))
        self.h = max(1, math.ceil(height_mm / px - 1e-9))

    def new(self) -> np.ndarray:
        return np.zeros((self.h, self.w), dtype=bool)

    @property
    def pixel_area(self) -> float:
        return self.px * self.px

    # -- windows ---------------------------------------------------------------
    def _window(self, xmin, ymin, xmax, ymax):
        """Pixel range whose centres can lie in the box, plus their coordinates."""
        i0 = max(0, math.floor((xmin - self.x0) / self.px - 0.5))
        i1 = min(self.w, math.ceil((xmax - self.x0) / self.px + 0.5))
        j0 = max(0, math.floor((ymin - self.y0) / self.px - 0.5))
        j1 = min(self.h, math.ceil((ymax - self.y0) / self.px + 0.5))
        if i0 >= i1 or j0 >= j1:
            return None
        xs = self.x0 + (np.arange(i0, i1) + 0.5) * self.px
        ys = self.y0 + (np.arange(j0, j1) + 0.5) * self.px
        return i0, i1, j0, j1, xs, ys

    # -- shapes ----------------------------------------------------------------
    def circle(self, mask: np.ndarray, cx: float, cy: float, r: float) -> None:
        if r <= 0:
            return
        win = self._window(cx - r, cy - r, cx + r, cy + r)
        if win is None:
            return
        i0, i1, j0, j1, xs, ys = win
        mask[j0:j1, i0:i1] |= ((xs[None, :] - cx) ** 2 + (ys[:, None] - cy) ** 2) <= r * r

    def capsule(self, mask: np.ndarray, a: Point, b: Point, width: float) -> None:
        """A stroke with round ends — a track, an oval pad, a stroked graphic line."""
        r = width / 2.0
        if r <= 0:
            return
        (ax, ay), (bx, by) = a, b
        win = self._window(min(ax, bx) - r, min(ay, by) - r, max(ax, bx) + r, max(ay, by) + r)
        if win is None:
            return
        i0, i1, j0, j1, xs, ys = win
        dx, dy = bx - ax, by - ay
        ll = dx * dx + dy * dy
        px_ = xs[None, :] - ax
        py_ = ys[:, None] - ay
        if ll < 1e-18:
            d2 = px_ ** 2 + py_ ** 2
        else:
            t = np.clip((px_ * dx + py_ * dy) / ll, 0.0, 1.0)
            d2 = (px_ - t * dx) ** 2 + (py_ - t * dy) ** 2
        mask[j0:j1, i0:i1] |= d2 <= r * r

    def arc_stroke(self, mask: np.ndarray, cx: float, cy: float, r: float, a0: float,
                   sweep: float, width: float) -> None:
        """A circular arc stroked with a round pen, exactly: every pixel whose centre is
        within ``width / 2`` of the arc.

        The arc has centre ``(cx, cy)`` and radius ``r``, starts at angle ``a0``
        (radians, ``atan2(y - cy, x - cx)`` in this raster's frame) and turns through
        ``sweep`` (signed; ``±2π`` or more is the whole circle). Nothing is assumed
        about ``width`` against ``r`` (SR-3307): a pen at least as wide as the diameter
        closes the hole, and a whole circle under it is a disc of radius
        ``r + width / 2``; ``r == 0`` is the pen put down once.
        """
        half = width / 2.0
        if half <= 0:
            return
        win = self._window(cx - r - half, cy - r - half, cx + r + half, cy + r + half)
        if win is None:
            return
        i0, i1, j0, j1, xs, ys = win
        dx = xs[None, :] - cx
        dy = ys[:, None] - cy
        tau = 2.0 * math.pi
        on = np.abs(np.hypot(dx, dy) - r) <= half
        if abs(sweep) < tau - 1e-12:
            turned = (np.arctan2(dy, dx) - a0) % tau if sweep > 0 else \
                (a0 - np.arctan2(dy, dx)) % tau
            on &= turned <= abs(sweep)
            for a in (a0, a0 + sweep):          # the round ends
                ex, ey = r * math.cos(a), r * math.sin(a)
                on |= (dx - ex) ** 2 + (dy - ey) ** 2 <= half * half
        mask[j0:j1, i0:i1] |= on

    def polyline(self, mask: np.ndarray, pts: Sequence[Point], width: float) -> None:
        for a, b in pairwise(pts):
            self.capsule(mask, a, b, width)

    def round_rect(self, mask: np.ndarray, cx: float, cy: float, w: float, h: float,
                   radius: float, angle_deg: float = 0.0) -> None:
        """A rectangle of ``w × h`` with corner ``radius`` (0 = square corners), turned
        by KiCad's ``angle_deg`` about its centre."""
        if w <= 0 or h <= 0:
            return
        radius = max(0.0, min(radius, w / 2.0, h / 2.0))
        reach = math.hypot(w, h) / 2.0
        win = self._window(cx - reach, cy - reach, cx + reach, cy + reach)
        if win is None:
            return
        i0, i1, j0, j1, xs, ys = win
        dx = xs[None, :] - cx
        dy = ys[:, None] - cy
        if angle_deg:
            # world = rot(local, -angle)  ⇒  local = rot(world, +angle)
            r = math.radians(angle_deg)
            c, s = math.cos(r), math.sin(r)
            u = dx * c - dy * s
            v = dx * s + dy * c
        else:
            u, v = dx + 0.0 * dy, dy + 0.0 * dx
        qx = np.abs(u) - (w / 2.0 - radius)
        qy = np.abs(v) - (h / 2.0 - radius)
        if radius > 0:
            outside = np.hypot(np.maximum(qx, 0.0), np.maximum(qy, 0.0)) > radius
            inside = ~outside
        else:
            inside = (qx <= 0.0) & (qy <= 0.0)
        mask[j0:j1, i0:i1] |= inside

    def polygon(self, mask: np.ndarray, pts: Sequence[Point]) -> None:
        """Even-odd fill of one closed outline (OR-ed into ``mask``)."""
        self.polygons_even_odd(mask, [pts])

    def polygons_even_odd(self, mask: np.ndarray, loops: Iterable[Sequence[Point]]) -> None:
        """Even-odd fill of several outlines TOGETHER, so a loop inside another is a
        hole. The result is OR-ed into ``mask``."""
        arrs = [np.asarray(p, dtype=float) for p in loops if len(p) >= 3]
        if not arrs:
            return
        allp = np.vstack(arrs)
        win = self._window(allp[:, 0].min(), allp[:, 1].min(), allp[:, 0].max(), allp[:, 1].max())
        if win is None:
            return
        i0, i1, j0, j1, _xs, _ys = win
        nw, nh = i1 - i0, j1 - j0
        flat: list[np.ndarray] = []
        for arr in arrs:
            a = arr
            b = np.roll(arr, -1, axis=0)
            ya, yb = a[:, 1], b[:, 1]
            keep = ya != yb
            a, b, ya, yb = a[keep], b[keep], ya[keep], yb[keep]
            if not len(a):
                continue
            ylo, yhi = np.minimum(ya, yb), np.maximum(ya, yb)
            # rows whose centre yc satisfies ylo <= yc < yhi
            r0 = np.ceil((ylo - self.y0) / self.px - 0.5).astype(np.int64)
            r1 = np.ceil((yhi - self.y0) / self.px - 0.5).astype(np.int64)
            r0 = np.clip(r0, j0, j1)
            r1 = np.clip(r1, j0, j1)
            cnt = r1 - r0
            ok = cnt > 0
            if not ok.any():
                continue
            a, b, r0, cnt = a[ok], b[ok], r0[ok], cnt[ok]
            edge = np.repeat(np.arange(len(a)), cnt)
            offs = np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt)
            rows = r0[edge] + offs
            yc = self.y0 + (rows + 0.5) * self.px
            ea, eb = a[edge], b[edge]
            xc = ea[:, 0] + (yc - ea[:, 1]) * (eb[:, 0] - ea[:, 0]) / (eb[:, 1] - ea[:, 1])
            cols = np.ceil((xc - self.x0) / self.px - 0.5).astype(np.int64)
            cols = np.clip(cols, i0, i1) - i0          # i1 → the spill column
            flat.append((rows - j0) * (nw + 1) + cols)
        if not flat:
            return
        hits = np.bincount(np.concatenate(flat), minlength=nh * (nw + 1))
        tog = (hits & 1).astype(np.uint8).reshape(nh, nw + 1)
        inside = (np.cumsum(tog, axis=1, dtype=np.uint8) & 1).astype(bool)[:, :nw]
        mask[j0:j1, i0:i1] |= inside


def cell_sums(mask: np.ndarray, cell_px: int) -> np.ndarray:
    """Per-cell pixel counts of ``mask`` on a grid of ``cell_px``-pixel squares."""
    h, w = mask.shape
    rows = np.arange(0, h, cell_px)
    cols = np.arange(0, w, cell_px)
    by_row = np.add.reduceat(mask, rows, axis=0, dtype=np.int64)
    return np.add.reduceat(by_row, cols, axis=1)


__all__ = ["Point", "Raster", "arc_points", "bezier_points", "cell_sums", "circle_points",
           "rot", "shoelace"]
