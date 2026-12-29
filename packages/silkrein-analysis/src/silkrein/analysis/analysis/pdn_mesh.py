"""Finite-volume mesh of one poured copper polygon, and contacts onto it (#270).

A pour polygon becomes a grid of nodes joined by resistors. Two things make the
answer close to the sheet's closed form at a coarse step:

* **The grid is closed.** Its outermost lines lie on the polygon's bounding
  box, and the resistor between two nodes is ``R_sheet · length / width`` with
  ``width`` the strip of copper that edge stands for, measured on the polygon.
  A boundary row therefore carries its half strip, so a rectangle meshes to
  ``ρ/t · L/W`` exactly at any step (the half-open grid before it read
  ``step/L`` low).
* **A contact keeps its real size.** A source tied to one grid node behaves as
  a disc of radius ``~0.2 · step`` (Peaceman's well radius), so a finer grid
  reads a higher spreading resistance for the same pad. The edges round the
  tied nodes are rescaled so the contact spreads current as a disc of the
  pad's, via's or spoke's own radius does.

Polygons are KiCad's fractured rings (holes joined to the outer ring by
zero-width slits), tested even-odd.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import networkx as nx
import numpy as np
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components
from silkrein.core.analysis.pdn_constants import _PLANE_STITCH_OHM, _POS_QUANTUM_MM

#: A point this close to the copper's edge is on it (mm).
_EDGE_TOL_MM = 1e-5
#: A grid node tied to a contact spreads current as a disc of this radius, in
#: steps (Peaceman's equivalent well radius of a 5-point grid: e^-γ / √8).
_NODE_RADIUS = 0.1985
#: The square grid's point-to-point resistance at short offsets, where it is
#: not yet the logarithm it tends to: {(near, far) offset: 2π · potential}.
_GRID_KERNEL = {(0, 1): math.pi / 2, (1, 1): 2.0, (0, 2): 2 * math.pi - 4.0,
                (1, 2): 4.0 - math.pi / 2, (2, 2): 8.0 / 3.0}
#: How far, in steps, a contact with no node under it looks for one.
_CONTACT_REACH = 1.5
#: Bounds on the rescaling of the edges round a contact.
_SCALE_RANGE = (0.05, 20.0)


def _qkey(x_mm: float, y_mm: float, layer: str) -> tuple[int, int, str]:
    """Quantize (x, y) to 1 µm precision + bind to a copper layer."""
    return (
        round(x_mm / _POS_QUANTUM_MM),
        round(y_mm / _POS_QUANTUM_MM),
        layer,
    )


def _node_xy(key: tuple[int, int, str]) -> tuple[float, float]:
    """Recover world mm from a quantized graph-node key."""
    return (key[0] * _POS_QUANTUM_MM, key[1] * _POS_QUANTUM_MM)


# --- polygon queries ---------------------------------------------------------


def _points_in_poly(px: np.ndarray, py: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Vectorised even-odd point-in-polygon over many points (#238).

    A KiCad ``filled_polygon`` is *fractured*: its holes (anti-pads, thermal
    reliefs, clearance moats) are joined to the outer ring by zero-width slits,
    so one even-odd ring answers "is this point copper" with the holes taken
    out. Only the edges that span the points' y range are looked at, so a few
    points against a 15 k-vertex fill stay cheap.
    """
    px, py = np.atleast_1d(np.asarray(px, float)), np.atleast_1d(np.asarray(py, float))
    inside = np.zeros(px.shape, dtype=bool)
    if not len(px):
        return inside
    a, b = np.roll(poly, 1, axis=0), poly
    lo, hi = np.minimum(a[:, 1], b[:, 1]), np.maximum(a[:, 1], b[:, 1])
    near = (lo <= py.max()) & (hi > py.min())
    a, b = a[near], b[near]
    if not len(a):
        return inside
    slope = (b[:, 0] - a[:, 0]) / np.where(b[:, 1] == a[:, 1], 1.0, b[:, 1] - a[:, 1])
    chunk = max(1, 4_000_000 // len(a))
    for i in range(0, len(px), chunk):
        x, y = px[i:i + chunk, None], py[i:i + chunk, None]
        crosses = (a[:, 1] > y) != (b[:, 1] > y)
        hit = crosses & (x < slope * (y - a[:, 1]) + a[:, 0])
        inside[i:i + chunk] = hit.sum(axis=1) % 2 == 1
    return inside


def _nearest_on_poly(x: float, y: float, poly: np.ndarray) -> tuple[float, float, float]:
    """``(distance, x, y)`` of the boundary point nearest ``(x, y)``."""
    a = poly
    ab = np.roll(poly, -1, axis=0) - a
    ap = np.array([x, y]) - a
    denom = (ab * ab).sum(axis=1)
    t = np.clip((ap * ab).sum(axis=1) / np.where(denom > 0, denom, 1.0), 0.0, 1.0)
    d = np.hypot(*(ap - ab * t[:, None]).T)
    i = int(d.argmin())
    return float(d[i]), float(a[i, 0] + ab[i, 0] * t[i]), float(a[i, 1] + ab[i, 1] * t[i])


def _spans_inside(p, q, poly: np.ndarray) -> list[tuple[float, float]]:
    """The parts of segment ``p → q`` on the copper, as ``(t0, t1)`` in 0..1."""
    p, q = np.asarray(p, float), np.asarray(q, float)
    a, b = np.roll(poly, 1, axis=0), poly
    lo, hi = np.minimum(p, q), np.maximum(p, q)
    near = ((np.minimum(a, b) <= hi) & (np.maximum(a, b) >= lo)).all(axis=1)
    a, e = a[near], (b - a)[near]
    d = q - p
    cross = d[0] * e[:, 1] - d[1] * e[:, 0]
    ok = np.abs(cross) > 1e-15
    w, e, cross = (a - p)[ok], e[ok], cross[ok]
    t = (w[:, 0] * e[:, 1] - w[:, 1] * e[:, 0]) / cross
    s = (w[:, 0] * d[1] - w[:, 1] * d[0]) / cross
    cuts = t[(t > 0) & (t < 1) & (s >= 0) & (s <= 1)]
    cuts = np.unique(np.concatenate([[0.0], cuts, [1.0]]))
    mid = 0.5 * (cuts[:-1] + cuts[1:])
    ins = _points_in_poly(p[0] + d[0] * mid, p[1] + d[1] * mid, poly)
    out: list[tuple[float, float]] = []
    for t0, t1, good in zip(cuts[:-1], cuts[1:], ins, strict=True):
        if not good:
            continue
        if out and t0 - out[-1][1] < 1e-9:
            out[-1] = (out[-1][0], float(t1))
        else:
            out.append((float(t0), float(t1)))
    return out


class _Runs:
    """The copper intervals along a family of parallel scan lines.

    ``axis`` is the coordinate that varies along a line (0 = lines of constant
    y). Overlapping polygons and zero-width slits are merged, so an interval is
    one unbroken stretch of copper."""

    def __init__(self, polys: list[np.ndarray], lines: np.ndarray, axis: int):
        parts = [self._cross(p, lines, axis) for p in polys]
        line, lo, hi = (np.concatenate(c) for c in zip(*parts, strict=True))
        every = np.concatenate(polys)[:, axis]
        self._base = float(every.min()) - 1.0
        self._span = float(np.ptp(every)) + 3.0
        order = np.lexsort((lo, line))
        line, lo, hi = line[order], lo[order], hi[order]
        far = np.maximum.accumulate(line * self._span + (hi - self._base))
        new = np.ones(len(line), dtype=bool)
        new[1:] = (line * self._span + (lo - self._base))[1:] - far[:-1] > _EDGE_TOL_MM / 10
        start = np.nonzero(new)[0]
        self.line, self.lo = line[start], lo[start]
        self.hi = np.maximum.reduceat(hi, start) if len(start) else hi
        self._sort = self.line * self._span + (self.lo - self._base)

    @staticmethod
    def _cross(poly: np.ndarray, lines: np.ndarray, axis: int):
        """One polygon's ``(line, from, to)`` intervals."""
        a, b = np.roll(poly, 1, axis=0), poly
        u0, u1, c0, c1 = a[:, axis], b[:, axis], a[:, 1 - axis], b[:, 1 - axis]
        first = np.searchsorted(lines, np.minimum(c0, c1), side="left")
        count = np.searchsorted(lines, np.maximum(c0, c1), side="left") - first
        edge = np.repeat(np.arange(len(poly)), count)
        nth = np.arange(len(edge)) - np.repeat(np.cumsum(count) - count, count)
        line = first[edge] + nth
        at = u0[edge] + (u1 - u0)[edge] * (lines[line] - c0[edge]) / (c1 - c0)[edge]
        order = np.lexsort((at, line))
        line, at = line[order], at[order]
        return line[::2], at[::2], at[1::2]

    def locate(self, line: np.ndarray, at: np.ndarray) -> np.ndarray:
        """Index of the run on ``line`` holding ``at`` (ends included); -1 = none."""
        if not len(self.line):
            return np.full(np.shape(line), -1)
        want = line * self._span + (at + _EDGE_TOL_MM - self._base)
        i = np.searchsorted(self._sort, want, side="right") - 1
        j = np.maximum(i, 0)
        ok = (i >= 0) & (self.line[j] == line) & (at <= self.hi[j] + _EDGE_TOL_MM)
        return np.where(ok, j, -1)


# --- the mesh ----------------------------------------------------------------


@dataclass(eq=False)
class PourMesh:
    """One copper polygon's grid. ``ids[i, j]`` is the node number at
    ``(gx[i], gy[j])`` or -1; ``keys[n]`` its graph key; ``frag[n]`` the piece
    of the grid it belongs to (a neck narrower than the step breaks a polygon
    into several). ``along_x[i, j]`` / ``along_y[i, j]`` say whether node
    ``(i, j)`` is joined to its right / lower neighbour."""
    poly: np.ndarray
    layer: str
    basis: str
    gx: np.ndarray
    gy: np.ndarray
    ids: np.ndarray
    ij: np.ndarray
    keys: list
    along_x: np.ndarray
    along_y: np.ndarray
    frag: np.ndarray
    voids: tuple = ()
    #: other copper lying on the polygon (the tracks over the pour), in the grid too
    strips: tuple = ()
    contacts: list = field(default_factory=list)

    def in_void(self, xy: np.ndarray) -> np.ndarray:
        out = np.zeros(len(xy), dtype=bool)
        lo, hi = xy.min(axis=0), xy.max(axis=0)
        for (x0, y0, x1, y1), test in self.voids:
            if x0 <= hi[0] and x1 >= lo[0] and y0 <= hi[1] and y1 >= lo[1]:
                out |= test(xy)
        return out

    @property
    def hx(self) -> float:
        return float(self.gx[1] - self.gx[0])

    @property
    def hy(self) -> float:
        return float(self.gy[1] - self.gy[0])

    @property
    def step(self) -> float:
        return math.sqrt(self.hx * self.hy)

    @property
    def fragments(self) -> int:
        return int(self.frag.max()) + 1 if len(self.frag) else 0

    def near_box(self, x0: float, y0: float, x1: float, y1: float) -> bool:
        return bool(self.gx[0] <= x1 and self.gx[-1] >= x0
                    and self.gy[0] <= y1 and self.gy[-1] >= y0)

    def holds(self, x: float, y: float) -> bool:
        return self.near_box(x, y, x, y) and bool(
            _points_in_poly(np.array([x]), np.array([y]), self.poly)[0])

    def window(self, x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
        """The node numbers inside a box."""
        i0, i1 = np.searchsorted(self.gx, (x0 - _EDGE_TOL_MM, x1 + _EDGE_TOL_MM))
        j0, j1 = np.searchsorted(self.gy, (y0 - _EDGE_TOL_MM, y1 + _EDGE_TOL_MM))
        sub = self.ids[i0:i1, j0:j1].ravel()
        return sub[sub >= 0]

    def xy(self, nodes: np.ndarray) -> np.ndarray:
        ij = self.ij[nodes]
        return np.column_stack([self.gx[ij[:, 0]], self.gy[ij[:, 1]]])

    def reachable_nodes(self, x: float, y: float) -> list[int]:
        """The nearest node of each grid fragment near ``(x, y)`` that a
        straight line over copper reaches. Copper that the grid cut into
        fragments beside a contact is one piece there, so the contact ties each."""
        sx, sy = x, y
        if not self.holds(x, y):
            _d, sx, sy = _nearest_on_poly(x, y, self.poly)
        rx, ry = _CONTACT_REACH * self.hx, _CONTACT_REACH * self.hy
        near = self.window(sx - rx, sy - ry, sx + rx, sy + ry)
        if not len(near):
            return []
        pts = self.xy(near)
        order = np.argsort(np.hypot(pts[:, 0] - sx, pts[:, 1] - sy), kind="stable")
        near, pts = near[order], pts[order]
        # A start on the boundary is neither in nor out; look from just past it.
        f = np.array([0.02, 0.15, 0.3, 0.45, 0.6, 0.75, 0.9, 0.98])
        lx = (sx + np.outer(pts[:, 0] - sx, f)).ravel()
        ly = (sy + np.outer(pts[:, 1] - sy, f)).ravel()
        clear = _points_in_poly(lx, ly, self.poly).reshape(len(near), -1).all(axis=1)
        clear |= np.hypot(pts[:, 0] - sx, pts[:, 1] - sy) < 1e-3
        out: dict[int, int] = {}
        for n in near[clear]:
            out.setdefault(int(self.frag[n]), int(n))
        return list(out.values())

    def carrier(self, pts: np.ndarray) -> np.ndarray:
        """The grid node standing for the copper at each point, or -1 where the
        grid has none within a cell."""
        fi = (pts[:, 0] - self.gx[0]) / self.hx
        fj = (pts[:, 1] - self.gy[0]) / self.hy
        best, best_d = np.full(len(pts), -1), np.full(len(pts), 1.0)
        nx_, ny_ = self.ids.shape
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                i, j = np.rint(fi).astype(int) + di, np.rint(fj).astype(int) + dj
                ok = (i >= 0) & (i < nx_) & (j >= 0) & (j < ny_)
                n = np.where(ok, self.ids[np.clip(i, 0, nx_ - 1), np.clip(j, 0, ny_ - 1)], -1)
                d = np.where(n >= 0, np.hypot(fi - i, fj - j), np.inf)
                better = d < best_d
                best, best_d = np.where(better, n, best), np.where(better, d, best_d)
        return best

    def joined(self, a: int, b: int) -> bool:
        """Whether the grid itself joins two nodes within a cell of each other."""
        if a < 0 or b < 0:
            return False
        if a == b:
            return True
        (i0, j0), (i1, j1) = self.ij[a], self.ij[b]
        if abs(i1 - i0) > 1 or abs(j1 - j0) > 1:
            return False
        i, j = min(i0, i1), min(j0, j1)
        if j0 == j1:
            return bool(self.along_x[i, j0])
        if i0 == i1:
            return bool(self.along_y[i0, j])
        return bool((self.along_x[i, j0] and self.along_y[i1, j])
                    or (self.along_x[i, j1] and self.along_y[i0, j]))

    def volts(self, voltages: dict) -> np.ndarray:
        """The node voltages on the grid, NaN where unsolved or no copper."""
        out = np.full(self.ids.shape, np.nan)
        vals = np.array([voltages.get(k, np.nan) for k in self.keys], float)
        out[self.ij[:, 0], self.ij[:, 1]] = vals
        return out

    def volt_at(self, grid: np.ndarray, x: float, y: float) -> float | None:
        """Bilinear voltage at a point, from a :meth:`volts` grid. A cell
        corner with no copper is filled from the plane of the others."""
        fi = min(max((x - self.gx[0]) / self.hx, 0.0), len(self.gx) - 1.0)
        fj = min(max((y - self.gy[0]) / self.hy, 0.0), len(self.gy) - 1.0)
        i, j = min(int(fi), len(self.gx) - 2), min(int(fj), len(self.gy) - 2)
        u, v = fi - i, fj - j
        c = grid[i:i + 2, j:j + 2].copy()
        bad = np.isnan(c)
        if bad.all():
            return None
        if bad.sum() == 1:
            a, b = np.argwhere(bad)[0]
            c[a, b] = c[1 - a, b] + c[a, 1 - b] - c[1 - a, 1 - b]
        elif bad.any():
            for a, b in np.argwhere(bad):
                near = [z for z in (c[1 - a, b], c[a, 1 - b]) if not np.isnan(z)]
                c[a, b] = near[0] if near else float(np.nanmean(c))
        return float((1 - u) * ((1 - v) * c[0, 0] + v * c[0, 1])
                     + u * ((1 - v) * c[1, 0] + v * c[1, 1]))


def _axis(lo: float, hi: float, step: float) -> np.ndarray:
    """A closed grid axis: the ends are on the copper's bounding box and the
    spacing is ``step`` rounded to fit a whole number of cells."""
    return np.linspace(lo, hi, max(1, round((hi - lo) / step)) + 1)


def _strip_width(runs: _Runs, line, at, half: float, has_lower, has_upper):
    """The width of copper one grid edge stands for: half a step to each side
    along the scan line through the edge's middle, or, where no parallel edge
    covers the rest, all the way to the copper's edge (at most one step)."""
    k = runs.locate(line, at)
    ok = k >= 0
    lo, hi = runs.lo[np.maximum(k, 0)], runs.hi[np.maximum(k, 0)]
    down = np.minimum(at - lo, np.where(has_lower, half, 2 * half))
    up = np.minimum(hi - at, np.where(has_upper, half, 2 * half))
    return np.where(ok, np.maximum(down, 0.0) + np.maximum(up, 0.0), 0.0)


def _mesh_island(
    graph: nx.Graph, poly: np.ndarray, layer: str, step: float, r_sheet: float,
    *, basis: str = "filled", voids=(), strips=(),
) -> PourMesh | None:
    """Mesh one copper polygon into ``graph``; ``None`` when no grid node lands
    on it.

    Two neighbouring nodes are joined only when the straight line between them
    is copper all the way, so a slot or an anti-pad row narrower than the step
    is never bridged (#238). ``voids`` are ``(box, test)`` pairs: areas left out
    of the grid because something else models them (a thermal relief's hole and
    spokes, #271); ``test(xy)`` says which points are in one. ``strips`` are
    polygons of other copper lying on this one, the tracks over the pour: where
    a track is wider than the fill under it, its overhang conducts too (#347).
    """
    copper = [poly, *strips]
    every = np.concatenate(copper)
    (xmin, ymin), (xmax, ymax) = every.min(axis=0), every.max(axis=0)
    if xmax - xmin <= 0 or ymax - ymin <= 0:
        return None
    gx, gy = _axis(xmin, xmax, step), _axis(ymin, ymax, step)
    hx, hy = gx[1] - gx[0], gy[1] - gy[0]
    # The last line lies on the polygon's edge; read it from just inside.
    sx, sy = gx.copy(), gy.copy()
    sx[-1] -= 1e-6
    sy[-1] -= 1e-6
    ii, jj = np.meshgrid(np.arange(len(gx)), np.arange(len(gy)), indexing="ij")
    rows = _Runs(copper, sy, 0)
    cols = _Runs(copper, sx, 1)
    row = rows.locate(jj.ravel(), gx[ii.ravel()]).reshape(ii.shape)
    col = cols.locate(ii.ravel(), gy[jj.ravel()]).reshape(ii.shape)
    on = (row >= 0) | (col >= 0)
    along_x, along_y = np.zeros_like(on), np.zeros_like(on)
    along_x[:-1] = (row[:-1] >= 0) & (row[:-1] == row[1:])
    along_y[:, :-1] = (col[:, :-1] >= 0) & (col[:, :-1] == col[:, 1:])
    _cut_voids(gx, gy, on, along_x, along_y, voids)
    if not on.any():
        return None

    lower, upper = np.zeros_like(on), np.zeros_like(on)
    lower[:, 1:], upper[:, :-1] = along_x[:, :-1], along_x[:, 1:]
    i, j = np.nonzero(along_x)
    mids = _Runs(copper, 0.5 * (gx[:-1] + gx[1:]), 1)
    wx = _strip_width(mids, i, gy[j], hy / 2, lower[i, j], upper[i, j])
    left, right = np.zeros_like(on), np.zeros_like(on)
    left[1:], right[:-1] = along_y[:-1], along_y[1:]
    p, q = np.nonzero(along_y)
    mids = _Runs(copper, 0.5 * (gy[:-1] + gy[1:]), 0)
    wy = _strip_width(mids, q, gx[p], hx / 2, left[p, q], right[p, q])

    ids = np.full(on.shape, -1)
    ids[on] = np.arange(int(on.sum()))
    ij = np.argwhere(on)
    kx = np.rint(gx[ij[:, 0]] / _POS_QUANTUM_MM).astype(int).tolist()
    ky = np.rint(gy[ij[:, 1]] / _POS_QUANTUM_MM).astype(int).tolist()
    keys = [(a, b, layer) for a, b in zip(kx, ky, strict=True)]
    heads = np.concatenate([ids[i, j], ids[p, q]])
    tails = np.concatenate([ids[i + 1, j], ids[p, q + 1]])
    # Resistance = R_sheet · length / width; a sliver keeps 1 % of a step.
    res = r_sheet * np.concatenate([hx / np.maximum(wx, 0.01 * hy),
                                    hy / np.maximum(wy, 0.01 * hx)])
    graph.add_nodes_from(keys)
    graph.add_edges_from(
        (keys[a], keys[b], {"resistance": r, "kind": "plane", "layer": layer})
        for a, b, r in zip(heads.tolist(), tails.tolist(), res.tolist(), strict=True))
    adj = sp.coo_matrix((np.ones(len(heads)), (heads, tails)), shape=(len(keys),) * 2)
    _n, frag = connected_components(adj, directed=False)
    return PourMesh(poly=poly, layer=layer, basis=basis, gx=gx, gy=gy, ids=ids, ij=ij,
                    keys=keys, along_x=along_x, along_y=along_y, frag=frag, voids=tuple(voids),
                    strips=tuple(strips))


def _cut_voids(gx, gy, on, along_x, along_y, voids) -> None:
    """Take the nodes and edges inside each void out of the grid, in place."""
    for (x0, y0, x1, y1), test in voids:
        i0, j0 = np.searchsorted(gx, x0) - 1, np.searchsorted(gy, y0) - 1
        i1, j1 = np.searchsorted(gx, x1) + 1, np.searchsorted(gy, y1) + 1
        ii, jj = np.meshgrid(np.arange(max(i0, 0), min(i1, len(gx))),
                             np.arange(max(j0, 0), min(j1, len(gy))), indexing="ij")
        i, j = ii.ravel(), jj.ravel()
        if not len(i):
            continue
        dead = test(np.column_stack([gx[i], gy[j]]))
        on[i[dead], j[dead]] = False
        for along, dx, dy in ((along_x, gx[1] - gx[0], 0.0), (along_y, 0.0, gy[1] - gy[0])):
            hit = np.zeros(len(i), dtype=bool)
            for f in np.linspace(0.0, 1.0, 9):
                hit |= test(np.column_stack([gx[i] + f * dx, gy[j] + f * dy]))
            along[i[hit], j[hit]] = False


# --- contacts ----------------------------------------------------------------


def _grid_cluster_radius(ij: np.ndarray, h: float) -> float:
    """The radius of the one disc that spreads current like these grid nodes
    tied together, from the 5-point grid's own potential kernel."""
    off = np.sort(np.abs(ij[:, None, :] - ij[None, :, :]), axis=2)
    d = np.hypot(off[..., 0], off[..., 1])
    log_d = np.log(np.where(d > 0, d, _NODE_RADIUS))
    for (a, b), k in _GRID_KERNEL.items():
        log_d[(off[..., 0] == a) & (off[..., 1] == b)] = k + math.log(_NODE_RADIUS)
    return h * _capacity(log_d)


def _disc_cluster_radius(xy: np.ndarray, radii: np.ndarray) -> float:
    """The radius of the one disc that spreads current like these discs tied
    together (the cluster's logarithmic capacity)."""
    d = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1])
    # Overlapping discs: keep the kernel matrix definite.
    d = np.maximum(d, np.maximum(radii[:, None], radii[None, :]))
    np.fill_diagonal(d, radii)
    return float(max(_capacity(np.log(d)), radii.max()))


def _capacity(log_d: np.ndarray) -> float:
    """``e^-V`` for the charges, one in all, that hold every point at one
    potential ``V``."""
    n = len(log_d)
    m = np.ones((n + 1, n + 1))
    m[:n, :n] = log_d
    m[n, n] = 0.0
    rhs = np.zeros(n + 1)
    rhs[n] = 1.0
    sol = np.linalg.lstsq(m, rhs, rcond=None)[0]
    return math.exp(-sol[n])


def add_contact(mesh: PourMesh, node, x: float, y: float, radius: float,
                members: list[int] | None = None) -> bool:
    """Note that graph node ``node`` meets ``mesh``'s copper as a disc of
    ``radius`` at ``(x, y)``: over ``members`` when it covers grid nodes, else
    at the nearest node of each fragment beside it. ``False`` when the grid has
    no node there. :func:`tie_contacts` turns the notes into edges."""
    if members:
        mesh.contacts.append((node, x, y, radius, [int(m) for m in members]))
        return True
    near = mesh.reachable_nodes(x, y)
    mesh.contacts.extend((node, x, y, radius, [n]) for n in near)
    return bool(near)


def tie_contacts(graph: nx.Graph, mesh: PourMesh) -> None:
    """Join every noted contact to the grid, and give it its own size.

    Contacts that share a grid node are one cluster. The edges leaving a
    cluster's nodes are scaled by ``1 + N/2π · ln(r_grid / r_contact)``, ``N``
    the edges the nodes have on a full grid, which moves the radius at which
    the grid spreads the current from the nodes' own to the contacts'. A
    cluster at the copper's edge has fewer edges, each scaled the same, so it
    spreads over the sector it has."""
    group: dict[int, int] = {}
    clusters: dict[int, list] = {}
    for c in mesh.contacts:
        seen = {group[m] for m in c[4] if m in group}
        gid = min(seen) if seen else len(group) + len(clusters)
        merged = [c]
        for s in seen:
            merged += clusters.pop(s)
        while gid in clusters:
            gid += 1
        clusters[gid] = merged
        for cc in merged:
            for m in cc[4]:
                group[m] = gid
    h = mesh.step
    square = 0.5 < mesh.hx / mesh.hy < 2.0
    for cluster in clusters.values():
        nodes = sorted({m for c in cluster for m in c[4]})
        for node, _x, _y, _r, members in cluster:
            for m in members:
                if mesh.keys[m] != node:
                    graph.add_edge(node, mesh.keys[m], resistance=_PLANE_STITCH_OHM,
                                   kind="stitch")
        if square and len(nodes) <= 400:
            _resize_contact(graph, mesh, nodes, cluster, h)
    mesh.contacts = []


def _resize_contact(graph, mesh: PourMesh, nodes: list[int], cluster: list, h: float) -> None:
    ij = mesh.ij[nodes]
    have = {(int(a), int(b)) for a, b in ij}
    full = sum((a + da, b + db) not in have for a, b in have
               for da, db in ((1, 0), (-1, 0), (0, 1), (0, -1)))
    grid_r = _grid_cluster_radius(ij, h)
    spots = {(round(c[1], 4), round(c[2], 4)): c[3] for c in sorted(cluster, key=lambda c: c[3])}
    real_r = _disc_cluster_radius(np.array(list(spots), float), np.array(list(spots.values())))
    lo, hi = _SCALE_RANGE
    scale = min(max(1.0 + full / (2 * math.pi) * math.log(grid_r / real_r), lo), hi)
    own = {mesh.keys[n] for n in nodes}
    for k in own:
        for nb, data in graph.adj[k].items():
            if data.get("kind") == "plane" and nb not in own:
                data["resistance"] *= scale
