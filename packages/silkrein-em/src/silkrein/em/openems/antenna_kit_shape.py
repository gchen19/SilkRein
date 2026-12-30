"""Whether drawn copper can be etched: no slot and no copper too narrow, judged as the board
will carry it (#1085).

Pieces of one conductor may overlap, meet and turn as they like, so a rule for pairs of edges
or legs is always wrong somewhere: it refuses a finely stepped arc or passes a fold. Here the
pieces are laid over one another on a fine grid and the metal that results is looked at, but
only where two edges come close or meet, which keeps a drawing cheap to check in a tune.

Metal closed by half a gap fills what is too narrow a slot, and metal opened by half a width
loses what is too thin. What an inside or outside corner fills or loses is short and joins
nothing; a slot is long, or lies between two pieces.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

__all__ = ["bridged", "too_narrow"]

#: The grid, and its offset, which no drawn edge falls on.
_H, _SHIFT = 0.0125, 0.00371
#: Half the window looked at round a place, and what lies round that so that its rim is right.
_HALF, _RIM = 0.8, 0.15
#: A fill longer than this many gaps, or a loss longer than this many widths, is no corner's:
#: at 20 degrees it is 2.9 of them.
_LONG = 3.5
#: How far two parts of a neck may lie apart, mm.
_NECK = 0.9
#: Cells added all round for a neck: what runs out of the window goes on beyond it.
_BEYOND = 12
#: Under the figure by this much is still taken for it: the grid tells no finer.
_EASE = 0.005
#: Edges meeting sharper than this make a needle or a notch of their own.
_SHARP = math.radians(20)
#: A patch of fewer cells than this is the grid's own, at the tip of a sharp corner.
_SPECK = 12
_EVERYWHERE = np.ones((3, 3), bool)


def _inside(poly: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Which points of the grid ``x`` by ``y`` lie in ``poly``, as ``[row, column]``."""
    hit = np.zeros((len(y), len(x)), bool)
    q = np.roll(poly, -1, axis=0)
    for (x0, y0), (x1, y1) in zip(poly, q, strict=True):
        if y0 == y1:
            continue
        rows = (y0 > y) != (y1 > y)
        at = (x1 - x0) * (y[rows] - y0) / (y1 - y0) + x0
        hit[rows] ^= x[None, :] < at[:, None]
    return hit


def _metal(polys: list[np.ndarray], at: tuple, half: float) -> tuple:
    x, y = (np.arange(math.floor((c - half) / _H), math.ceil((c + half) / _H)) * _H + _SHIFT
            for c in at)
    out = np.zeros((len(y), len(x)), bool)
    for p in polys:
        if (p.min(axis=0) < (x[-1], y[-1])).all() and (p.max(axis=0) > (x[0], y[0])).all():
            out |= _inside(p, x, y)
    return out, x, y


def _grown(m: np.ndarray, by: float) -> np.ndarray:
    return ndimage.distance_transform_edt(~m) * _H <= by if m.any() else m


def _places(polys: list[np.ndarray], gap: float, width: float) -> list[tuple[float, float]]:
    """The middle between every two edges under ``gap`` apart, one a window."""
    a = np.concatenate(polys)
    b = np.concatenate([np.roll(p, -1, axis=0) for p in polys])
    after = np.concatenate([np.roll(np.arange(len(p)), -1) + n for p, n in zip(
        polys, np.cumsum([0, *map(len, polys)])[:-1], strict=True)])
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    i, j = np.nonzero(np.triu(((lo[:, None] - gap < hi[None]) & (lo[None] - gap < hi[:, None]))
                              .all(axis=2), 1))
    apart = (after[i] != j) & (after[j] != i)
    i, j = i[apart], j[apart]
    best, mid = np.full(len(i), np.inf), np.zeros((len(i), 2))

    def nearer(d: np.ndarray, where: np.ndarray) -> None:
        less = d < best
        best[less], mid[less] = d[less], where[less]

    def cross(u: np.ndarray, v: np.ndarray) -> np.ndarray:
        return u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    for p, e in ((a[i], j), (b[i], j), (a[j], i), (b[j], i)):
        way = b[e] - a[e]
        size = np.maximum((way ** 2).sum(axis=1), 1e-18)
        t = np.clip(((p - a[e]) * way).sum(axis=1) / size, 0, 1)
        foot = a[e] + t[:, None] * way
        nearer(np.hypot(*(p - foot).T), (p + foot) / 2)
    u, v = b[i] - a[i], b[j] - a[j]
    d = cross(u, v)
    with np.errstate(divide="ignore", invalid="ignore"):
        t, s = cross(a[j] - a[i], v) / d, cross(a[j] - a[i], u) / d
    met = (np.abs(d) > 1e-12) & (t >= 0) & (t <= 1) & (s >= 0) & (s <= 1)
    nearer(np.where(met, -1.0, np.inf), a[i] + np.where(met, t, 0)[:, None] * u)
    out = [tuple(p) for p in mid[best < gap].tolist()]
    back, on = a - b, b[after] - a[after]                # both ways out of each corner
    long = np.minimum(np.hypot(*back.T), np.hypot(*on.T))
    angle = np.abs(np.arctan2(cross(back, on), (back * on).sum(axis=1)))
    for k in np.nonzero((angle < _SHARP) & (long > 0))[0]:
        middle = back[k] / np.hypot(*back[k]) + on[k] / np.hypot(*on[k])
        for wide in (0.7 * gap, 0.7 * width):
            reach = min(float(long[k]), wide / 2 / math.tan(max(float(angle[k]) / 2, 1e-3)))
            out.append(tuple((b[k] + reach * middle / np.hypot(*middle)).tolist()))
    return list({(round(x / 0.4), round(y / 0.4)): (x, y) for x, y in out}.values())


def _long_or_between(what: np.ndarray, pieces: np.ndarray, inner: np.ndarray,
                     long: float) -> tuple | None:
    """The middle of the first patch of ``what`` over ``long`` mm or joining two ``pieces``."""
    names, n = ndimage.label(what, _EVERYWHERE)
    for k, box in enumerate(ndimage.find_objects(names, n), 1):
        patch = names[box] == k
        if not (patch & inner[box]).any():
            continue
        wide = tuple(slice(max(0, s.start - 1), s.stop + 1) for s in box)
        near = ndimage.binary_dilation(names[wide] == k, _EVERYWHERE)
        if (math.hypot(*(s.stop - s.start for s in box)) * _H > long
                or len(np.unique(pieces[wide][near & (pieces[wide] > 0)])) > 1):
            at = np.argwhere(patch & inner[box])
            mid = at[len(at) // 2]
            return box[0].start + mid[0], box[1].start + mid[1]
    return None


def too_narrow(polys: list, gap: float, width: float) -> tuple[str, tuple[float, float]] | None:
    """The first place where the metal of ``polys``, outlines of one conductor on one layer, has
    a ``slot`` under ``gap`` or ``copper`` under ``width``, with where that is."""
    shapes = [np.asarray(p, float) for p in polys]
    if not shapes:
        return None
    for at in _places(shapes, gap, width):
        m, x, y = _metal(shapes, at, _HALF + _RIM)
        if not m.any():
            continue
        inner = np.abs(y[:, None] - at[1]) < _HALF
        inner = inner & (np.abs(x[None, :] - at[0]) < _HALF)
        # beyond the window all counts as metal to the closing's way back, as none to the way out
        closed = ~_grown(~_grown(m, gap / 2 - _EASE), gap / 2 - _EASE) | m
        found = _long_or_between(closed & ~m, ndimage.label(m, _EVERYWHERE)[0], inner,
                                 _LONG * gap)
        if found:
            return "slot", (float(x[found[1]]), float(y[found[0]]))
        core = ~_grown(~m, width / 2 - _EASE)
        left = m & ~_grown(core, width / 2 - _EASE + _H)
        found = (_long_or_between(left, np.zeros(m.shape, int), inner, _LONG * width)
                 or _neck(m, width / 2 - _EASE, inner))
        if found:
            return "copper", (float(x[found[1]]), float(y[found[0]]))
    return None


def _neck(m: np.ndarray, rim: float, inner: np.ndarray) -> tuple | None:
    """Where one piece of metal falls into two once ``rim`` mm is taken off all round. A turn
    that the window's edge cuts to a sliver joins its legs all the same."""
    m, inner = np.pad(m, _BEYOND, mode="edge"), np.pad(inner, _BEYOND)
    core = ~_grown(~m, rim)
    pieces, n = ndimage.label(m, _EVERYWHERE)
    cores, k = ndimage.label(core, _EVERYWHERE)
    if k <= n or k < 2:
        return None
    for piece in range(1, n + 1):
        cells = np.bincount(cores[(pieces == piece) & core])
        own = [c for c, size in enumerate(cells) if size >= _SPECK]
        if len(own) < 2:
            continue
        for c in own:                    # where the two come nearest
            away = ndimage.distance_transform_edt(cores != c)
            others = np.where((cores > 0) & (cores != c) & (pieces == piece), away, np.inf)
            at = np.unravel_index(int(np.argmin(others)), others.shape)
            if others[at] * _H < _NECK and inner[at]:
                return at[0] - _BEYOND, at[1] - _BEYOND
    return None


def bridged(polys: list, at: tuple[float, float], reach: float) -> bool:
    """Whether a disc of ``reach`` round ``at``, which lies on the metal of ``polys``, holds
    metal that is not joined to that within it: a via's ring there would bridge a gap."""
    m, x, y = _metal([np.asarray(p, float) for p in polys], at, reach + _H)
    m &= (x[None, :] - at[0]) ** 2 + (y[:, None] - at[1]) ** 2 <= (reach - _H) ** 2
    return ndimage.label(m, _EVERYWHERE)[1] > 1
