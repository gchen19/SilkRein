"""The independent oracle for the impedance models: a 2-D finite-difference
Laplace solve (capacitance with and without the dielectric) in a grounded box.

It shares nothing with :mod:`kicad_mcp.analysis.line_models` — that is a
boundary-element solve over the conductor surface with an analytic Green's
function, this is a volume mesh with scipy's sparse direct solver — and is
itself held to the exact Cohn stripline
(``test_impedance_width_solve_2555.py``). First written for SR-2555; generalised
to an offset strip and to the odd mode of a pair for SR-3037, and to a conformal
solder mask and a choice of which dielectric an inner trace is embedded in for
SR-3120; :func:`fd_line` returns the effective permittivity beside Z0 (SR-3147);
``coplanar`` puts grounded copper beside a surface trace, under the same coat
(SR-3304). With no mask, no coplanar ground and the default embedding the mesh,
and so every figure, is the SR-3037 one; the mask's own thicknesses add mesh
lines but never set the cell size, so mask-off and mask-on are compared on one
grid.
"""
from __future__ import annotations

import itertools
import math

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve


def _graded(points, hmin, growth=1.2):
    out = [points[0]]
    for a, b in itertools.pairwise(points):
        steps, h = [], hmin
        while sum(steps) < (b - a) / 2:
            steps.append(h)
            h *= growth
        half = np.array(steps) * (b - a) / 2 / sum(steps)
        out += list(a + np.cumsum(np.concatenate([half, half[::-1]])))
    return np.array(out)


def _capacitance(x, y, eps, strip, odd=False, ground=None):
    """F/m of the conductor ``strip`` = (x0, x1, y0, y1) and its mirror image in
    x = 0, in a grounded box. x = 0 is a symmetry plane (one strip astride it,
    or the even mode of a pair), or a ground wall when ``odd``. ``ground``
    (SR-3304) is one more grounded rectangle, the same four numbers."""
    dx, dy = np.diff(x), np.diff(y)
    nx, ny = len(x), len(y)
    gh, gv = np.zeros((nx - 1, ny)), np.zeros((nx, ny - 1))
    gh[:, :-1] += eps * dy / 2
    gh[:, 1:] += eps * dy / 2
    gh /= dx[:, None]
    gv[:-1] += (eps * dx[:, None]) / 2
    gv[1:] += (eps * dx[:, None]) / 2
    gv /= dy
    i, j = np.arange(nx), np.arange(ny)
    a = np.r_[(i[:-1, None] * ny + j).ravel(), (i[:, None] * ny + j[:-1]).ravel()]
    b = np.r_[(i[:-1, None] * ny + j).ravel() + ny, (i[:, None] * ny + j[:-1]).ravel() + 1]
    g = np.r_[gh.ravel(), gv.ravel()]
    m = coo_matrix((np.r_[g, g, -g, -g], (np.r_[a, b, a, b], np.r_[a, b, b, a]))).tocsr()
    xx, yy = (q.ravel() for q in np.meshgrid(x, y, indexing="ij"))
    tol = 1e-9
    on = ((xx >= strip[0] - tol) & (xx <= strip[1] + tol)
          & (yy >= strip[2] - tol) & (yy <= strip[3] + tol))
    gnd = (yy < tol) | (yy > y[-1] - tol) | (xx > x[-1] - tol)
    if odd:
        gnd |= xx < tol
    if ground is not None:
        gnd |= ((xx >= ground[0] - tol) & (xx <= ground[1] + tol)
                & (yy >= ground[2] - tol) & (yy <= ground[3] + tol))
    v, free = on.astype(float), ~(on | gnd)
    v[free] = spsolve(m[free][:, free].tocsc(), -m[free][:, ~free] @ v[~free])
    return 2 * 8.8541878128e-12 * (v @ (m @ v))


def fd_z0(kind: str, w: float, h1: float, t: float, e1: float,
          h2: float | None = None, e2: float | None = None, **kwargs) -> float:
    """Z0 (ohm) of :func:`fd_line` (same arguments)."""
    return fd_line(kind, w, h1, t, e1, h2, e2, **kwargs)[0]


def fd_line(kind: str, w: float, h1: float, t: float, e1: float,
            h2: float | None = None, e2: float | None = None, *,
            gap: float | None = None, n: int = 6,
            mask: tuple[float, float] | None = None,
            mask_base: float | None = None, mask_between: float | None = None,
            embedded: str = "h1", mode: str = "odd",
            coplanar: float | None = None) -> tuple[float, float]:
    """``(Z0 ohm, eps_eff)`` of one trace, or of the ODD mode of an
    edge-coupled pair when ``gap`` is given (Zdiff is twice that Z0).
    ``eps_eff`` is ``C / C_air`` on the one mesh (SR-3147): what sets the delay.
    ``mode="even"`` (SR-3119) gives the pair's EVEN mode instead: the same mesh
    with x = 0 left as the symmetry plane it is for a single trace.

    ``microstrip``: ``h1`` of ``e1`` under the trace, air above. ``stripline``:
    ``h1`` of ``e1`` below, ``h2`` of ``e2`` above; the trace's own layer (the
    resin beside the copper) is ``e1`` when ``embedded == "h1"`` and ``e2``
    when ``"h2"`` (SR-3120: copper is etched on a core and the prepreg flows
    round it, so the caller says which side the prepreg is on).

    ``mask`` (SR-3120, microstrip only) is ``(thickness over the copper, eps_r)``
    of a conformal solder mask with square corners: that thickness on the top
    and on the side walls of the trace, ``mask_base`` over the laminate beside
    it (default: the same thickness) and ``mask_between`` over the laminate
    between the two traces of a pair (default: ``mask_base``). With
    ``mask=None`` the mesh and the result are those of the SR-3037 oracle.

    ``coplanar`` (SR-3304, one microstrip trace only) is the slot between the
    trace and grounded copper of the same thickness on the same layer, which
    runs from there to the side wall on both sides: a grounded coplanar
    waveguide. A ``mask`` coats that copper as it coats the trace (its
    thickness on the top and on the wall facing the slot, ``mask_base`` on the
    laminate in the slot; a slot narrower than twice the coat is filled to the
    top of it). The slot takes mesh lines and, like half the width, bounds the
    cell size. ``coplanar=None`` leaves the mesh and the result untouched.
    """
    _check_options(kind, gap, mask, mode, coplanar)
    near = [gap / 2] if gap else []
    if coplanar is not None:
        near = [coplanar / 2]
    if mask is not None:
        tm = mask[0]
        base = tm if mask_base is None else mask_base
        between = base if mask_between is None else mask_between
    if kind == "microstrip":
        top, side = 31 * h1 + 2 * w, 40 * h1 + 6 * w
        fine = min(h1, t, w / 2, *near) / n
    else:
        top = h1 + t + h2
        side, fine = 6 * max(h1, h2), min(h1, h2, t, w / 2, *near) / n
    if gap is None:
        strip = (0.0, w / 2, h1, h1 + t)
        xs = [0.0, w / 2, w / 2 + side]
    else:
        strip = (gap / 2, gap / 2 + w, h1, h1 + t)
        xs = [0.0, gap / 2, gap / 2 + w, gap / 2 + w + side]
    ys = [0.0, h1, h1 + t, top]
    ground = None
    if coplanar is not None:
        ground = (w / 2 + coplanar, xs[-1], h1, h1 + t)
        xs = _with(xs, [ground[0]])
    if mask is not None:
        xs = _with(xs, [strip[0] - tm, strip[1] + tm])
        if ground is not None:
            xs = _with(xs, [ground[0] - tm])
        ys = _with(ys, [h1 + base, h1 + between, h1 + t + tm])
    x, y = _graded(xs, fine), _graded(ys, fine)
    mid = (y[1:] + y[:-1]) / 2
    if kind == "microstrip":
        eps = np.where(mid < h1, e1, 1.0)
    else:
        eps = np.where(mid < (h1 + t if embedded == "h1" else h1), e1, e2)
    grid = np.broadcast_to(eps, (len(x) - 1, len(mid)))
    if mask is not None:
        grid = _coated(grid, x, mid, strip, ground, mask, (base, between))
    odd = gap is not None and mode == "odd"
    c = _capacitance(x, y, grid, strip, odd=odd, ground=ground)
    c0 = _capacitance(x, y, np.ones_like(grid), strip, odd=odd, ground=ground)
    if gap is not None:
        c, c0 = c / 2, c0 / 2          # the box holds both strips' energy
    return 1.0 / (299792458.0 * math.sqrt(c * c0)), c / c0


def _check_options(kind, gap, mask, mode, coplanar):
    if coplanar is not None and (kind != "microstrip" or gap is not None):
        msg = "coplanar ground is beside one surface trace"
        raise ValueError(msg)
    if mask is not None and kind != "microstrip":
        msg = "a solder mask is on an outer layer"
        raise ValueError(msg)
    if mode not in ("odd", "even"):
        msg = "mode is 'odd' or 'even'"
        raise ValueError(msg)


def _coated(grid, x, mid, strip, ground, mask, over_laminate):
    """``grid`` with the cells of the conformal coat ``mask`` = (thickness,
    eps_r) set to its eps_r: that thickness over and beside the copper (the
    trace, and ``ground`` when there is one), and ``over_laminate`` = (beside
    the trace, inside a pair) over the laminate."""
    (tm, em), (base, between) = mask, over_laminate
    h1, top = strip[2], strip[3] + tm
    xm = ((x[1:] + x[:-1]) / 2)[:, None]
    ym = mid[None, :]
    inner = xm < strip[0]                       # between the pair's traces
    cap = (xm > strip[0] - tm) & (xm < strip[1] + tm) & (ym < top)
    if ground is not None:
        cap = cap | ((xm > ground[0] - tm) & (ym < top))
    coat = ym < h1 + np.where(inner, between, base)
    return np.where((ym > h1) & (cap | coat), em, grid)


def _with(points, extra, tol=1e-9):
    """``points`` plus the ``extra`` breakpoints that fall strictly inside."""
    out = list(points)
    for p in extra:
        if points[0] + tol < p < points[-1] - tol and all(abs(p - q) > tol for q in out):
            out.append(p)
    return sorted(out)
