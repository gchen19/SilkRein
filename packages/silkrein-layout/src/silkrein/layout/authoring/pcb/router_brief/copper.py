"""The true shape of a pad, which pads touch, and what is drawn in copper (#1054)."""
from __future__ import annotations

import itertools
import math

import numpy as np
from silkrein.core import sexpr
from silkrein.core.pad_copper import pad_node_copper
from silkrein.core.pad_outline import copper_polygons

from ..placement_board import BoardPad, BoardPart
from ..quench_copper import read_drawings
from .region import covers, ends, holds

Pt = tuple[float, float]
#: Copper as polygons, each grown by the radius.
Copper = tuple[list[list[Pt]], float]
TOUCH_MM = 1e-6
BLOCK = 512


def pad_copper(pad: BoardPad, part: BoardPart | None) -> Copper:
    """A circle is a point grown by its radius, an oval a line, a pad with round corners a
    smaller rectangle; a custom pad and a trapezoid are their own polygons."""
    if pad.node is None or part is None:
        x0, y0, x1, y1 = pad.rect
        return [[(x0, y0), (x1, y0), (x1, y1), (x0, y1)]], 0.0
    cu = pad_node_copper((*part.at, part.rot), pad.node)
    if cu.is_custom or cu.outline:
        return copper_polygons(cu, 0.005), 0.0
    r, rect, small = 0.0, cu.rect, min(cu.rect.w, cu.rect.h)
    if cu.shape in ("circle", "oval"):
        r = small / 2
    elif cu.shape == "roundrect":
        r = small * float(sexpr.value_of(pad.node, "roundrect_rratio", 0.0) or 0.0)
    ax, ay = _unit(rect.corners(), 0), _unit(rect.corners(), 1)
    w, h = rect.w / 2 - r, rect.h / 2 - r
    return [[(rect.cx + s * w * ax[0] + t * h * ay[0], rect.cy + s * w * ax[1] + t * h * ay[1])
             for s, t in ((-1, -1), (1, -1), (1, 1), (-1, 1))]], r


def _unit(corners: list[Pt], k: int) -> Pt:
    """The direction of side ``k`` of a rectangle."""
    a, b = corners[k], corners[(k + 1) % 4]
    d = math.dist(a, b) or 1.0
    return (b[0] - a[0]) / d, (b[1] - a[1]) / d


def _sides(poly: list[Pt]) -> tuple[np.ndarray, np.ndarray]:
    a = np.array(poly, float)
    return a, np.roll(a, -1, axis=0)


def _points_to_sides(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    d = b - a
    t = np.einsum("ijk,jk->ij", p[:, None] - a[None], d) / np.maximum((d * d).sum(1), 1e-18)
    near = a[None] + np.clip(t, 0, 1)[..., None] * d[None]
    return float(np.hypot(*np.moveaxis(p[:, None] - near, -1, 0)).min())


def _cross(a, b, c, d) -> bool:
    """Does a side ``a-b`` cross a side ``c-d``?"""
    def turn(p, q, r):
        return ((q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1])
                - (q[..., 1] - p[..., 1]) * (r[..., 0] - p[..., 0]))
    a, b, c, d = a[:, None], b[:, None], c[None], d[None]
    return bool(((turn(a, b, c) * turn(a, b, d) < 0) & (turn(c, d, a) * turn(c, d, b) < 0)).any())


def copper_gap(p: Copper, q: Copper) -> float:
    """The space between two pieces of copper; 0 or less where they touch."""
    best = math.inf
    for m, n in itertools.product(p[0], q[0]):
        (a, b), (c, d) = _sides(m), _sides(n)
        if holds([m], n[0]) or holds([n], m[0]) or _cross(a, b, c, d):
            return -p[1] - q[1]
        best = min(best, _points_to_sides(a, c, d), _points_to_sides(c, a, b))
    return best - p[1] - q[1]


def touching(pads: list[BoardPad], copper) -> list[list[BoardPad]]:
    """``pads`` in groups whose copper touches; a hole joins every layer. ``copper(pad)`` is
    :func:`pad_copper`."""
    rect = np.array([p.rect for p in pads])
    near = ((rect[:, None, 0] <= rect[None, :, 2] + TOUCH_MM)
            & (rect[None, :, 0] <= rect[:, None, 2] + TOUCH_MM)
            & (rect[:, None, 1] <= rect[None, :, 3] + TOUCH_MM)
            & (rect[None, :, 1] <= rect[:, None, 3] + TOUCH_MM))
    group = list(range(len(pads)))

    def root(k: int) -> int:
        while group[k] != k:
            k = group[k]
        return k
    for i, j in zip(*np.nonzero(np.triu(near, 1)), strict=True):
        a, b = pads[i], pads[j]
        if (a.through or b.through or a.shares_layer(b)) and root(i) != root(j) \
                and copper_gap(copper(a), copper(b)) <= TOUCH_MM:
            group[max(root(i), root(j))] = min(root(i), root(j))
    out: dict[int, list[BoardPad]] = {}
    for k, pad in enumerate(pads):
        out.setdefault(root(k), []).append(pad)
    return list(out.values())


def drawings(doc: list, names: dict[int, str], ids: dict[str, int]) -> list[dict]:
    """Copper that is drawn, letters too: ``{layers, net, outline, width, solid}``, a line of
    ``width`` along ``outline``, and all that lies inside it where ``solid``. A text is a box
    somewhat larger than itself."""
    lines, areas = read_drawings(doc, names, ids)
    of: dict[tuple, list] = {}
    for t in lines:
        of.setdefault(t.item, []).append(t)
    solid = {a.item for a in areas}
    out = [{"layers": of[a.item][0].layers, "net": of[a.item][0].net, "solid": True,
            "outline": list(a.corners), "width": 2 * max(t.half_width for t in of[a.item])}
           for a in areas if a.item in of]
    for item, runs in of.items():
        if item in solid:
            continue
        path = [runs[0].start]
        for t, after in itertools.zip_longest(runs, runs[1:]):
            path.append(t.end)
            if after is None or after.start != t.end:
                out.append({"layers": t.layers, "net": t.net, "solid": False, "outline": path,
                            "width": 2 * t.half_width})
                path = [after.start] if after is not None else []
    return out


def shapes_meet(s: list, t: list) -> bool:
    """Do two pours, each an outline and its holes, share a point?"""
    (a, b), (c, d) = ends(s), ends(t)
    lo = np.maximum(a.min(0), c.min(0)) - TOUCH_MM
    hi = np.minimum(a.max(0), c.max(0)) + TOUCH_MM
    if (lo > hi).any():
        return False
    # only what lies in the box they share can meet
    near_s, near_t = (((np.minimum(p, q) <= hi) & (np.maximum(p, q) >= lo)).all(1)
                      for p, q in ((a, b), (c, d)))
    for k in range(0, int(near_s.sum()), BLOCK):
        p, q = a[near_s][k:k + BLOCK], b[near_s][k:k + BLOCK]
        for n in range(0, int(near_t.sum()), BLOCK):
            x, y = c[near_t][n:n + BLOCK], d[near_t][n:n + BLOCK]
            if _cross(p, q, x, y) or min(_points_to_sides(p, x, y),
                                         _points_to_sides(x, p, q)) <= TOUCH_MM:
                return True
    return bool(covers((a, b), c[:len(t[0])]).any() or covers((c, d), a[:len(s[0])]).any())
