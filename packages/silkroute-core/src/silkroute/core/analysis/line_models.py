"""SR-3037 — the line-impedance models every solver and every reader shares.

One model per cross-section, so a board never carries two figures for one
trace:

* **outer layer, single-ended** — Hammerstad-Jensen microstrip (MTT-S 1980)
  with its finite-thickness width correction, Z0 and the effective
  permittivity from one formula (the latter since SR-3164). Closed form.
* **inner layer, single-ended and edge-coupled** — a 2-D boundary-element
  (method-of-moments) solve of the trace's rectangle between two ground
  planes, at the trace's real offset. The kernel is the exact Green's function
  of a line charge between parallel planes, so there are no box walls and no
  volume mesh: only the conductor surface is discretised (about 40 panels).
  It replaces the IPC-2141A centred stripline (which read 25-170 % high on the
  offset cavities of the catalog 4- and 6-layer stackups) and Wheeler halves
  in parallel (+7..+15 % beyond a 2:1 cavity).
* **outer layer, edge-coupled** — the Hammerstad-Jensen single-ended figure
  times the odd / even to single ratio of the same boundary-element solve over
  a grounded dielectric slab (Silvester's image series, 1968). The pair tends
  to exactly twice the single-ended model as the gap opens. Each mode's
  effective permittivity is the single line's times the mode / single ratio of
  ``C / C_air`` in that same solve (:func:`microstrip_pair_modes`, SR-3156).
* **an edge-coupled section from its mode impedances** (SR-3119, moved here by
  SR-3156) — the pair models inverted in two unknowns: the width and gap that
  give a required ``(Z0e, Z0o)``, or a structured refusal
  (:func:`solve_microstrip_pair`, :func:`solve_stripline_pair`).

Quasi-static, bare rectangular copper, solid reference planes. A cavity with
two dielectric constants is solved in air and each dielectric is weighted by
the share of that solve's field energy in it (SR-3149; first order in the
contrast, and :data:`LIMITS` bounds it). The dielectrics meet at the plane of
the trace's top face, so the share above is the top face's charge plus the
energy flux through that plane beside the trace.

* **solder mask on an outer layer** (SR-3120) — the bare-copper figure times the
  masked / bare ratio of a second boundary-element solve that carries the
  conformal coat (:func:`microstrip_mask_ratio`,
  :func:`microstrip_pair_mask_ratio`). Used only when a stackup DECLARES the
  mask's thickness and dielectric constant; :data:`MASK_LIMITS` bounds it.
  The same solve gives the effective permittivity under the coat, which sets
  the masked line's delay (SR-3147: :func:`microstrip_mask_eps_eff`).
* **a grounded coplanar trace under that mask** (SR-3304) is in the sibling
  :mod:`.coplanar_mask`, on the panels and kernel of this module — and so
  is the bare coplanar trace (SR-3331).

``tests/test_impedance_models_3037.py`` holds all of this to an independent
2-D finite-difference solver over :data:`LIMITS`. BOTH modes of a pair are
covered: SR-3037 compared the odd mode (what a differential pair reads), and
``tests/test_pair_sweep_surface_3156.py`` and ``tests/test_pair_modes_3156.py``
sweep the even and the odd mode over :data:`LIMITS` on every distinct catalog
cross-section and on corner boards (534 points; the figures are beside
:data:`ACCURACY_PCT`).

Cost: a stripline figure is about 1 ms (3 ms in a two-dielectric cavity), a
coupled-microstrip figure about 20 ms, a mask ratio about 3 ms (single) or
15 ms (pair), all cached; nothing here is random or iterative beyond a dense
``numpy.linalg.solve``, held to one BLAS thread (SR-3148).
"""
from __future__ import annotations

import itertools
import math
from collections.abc import Callable
from functools import lru_cache

import numpy as np

_ETA0 = 376.730313668
_C0_M_PER_S = 299792458.0
_EPS0_F_PER_M = 8.8541878128e-12

MICROSTRIP_MODEL = "hammerstad_jensen_microstrip"
STRIPLINE_MODEL = "offset_stripline_bem"
DIFF_MICROSTRIP_MODEL = "hammerstad_jensen_microstrip_x_bem_coupling"
DIFF_STRIPLINE_MODEL = "offset_stripline_pair_bem"

MASK_MODEL = "conformal_mask_bem_ratio"

NOT_MODELLED = (
    ("solder mask, unless the stackup declares its thickness and dielectric "
     "constant (it lowers an outer-layer line 1-12 %)"),
    ("a solder-mask opening over a trace, in every solve (a declared mask is "
     "taken to cover the trace; the board readers split it)"),
    "etch trapezoid (the trace is rectangular)",
    ("coplanar copper beside the trace, in every solve (the board readers "
     "take a net declared coplanar, under a declared mask too)"),
    "gaps in the reference plane (each reference layer is assumed solid)",
    "dispersion and roughness (quasi-static)",
)

#: ``ratio: (low, high)`` per model — the span the 2-D comparison covered.
#: Outside it a figure is refused, not reported. ``s/h`` and ``s/w`` apply to
#: an edge-coupled pair only (``h`` is the nearer plane's dielectric height).
LIMITS: dict[str, dict[str, tuple[float, float]]] = {
    MICROSTRIP_MODEL: {"w/h": (0.03, 40.0), "t/h": (0.0, 1.0), "t/w": (0.0, 1.5),
                       "eps_r": (1.0, 10.2),
                       "s/h": (0.05, 20.0), "s/w": (0.1, 10.0)},
    STRIPLINE_MODEL: {"w/b": (0.01, 5.0), "t/b": (0.002, 0.25),
                      "h_max/h_min": (1.0, 20.0), "eps_r": (1.0, 10.2),
                      "eps_max/eps_min": (1.0, 1.2),
                      "s/h": (0.05, 20.0), "s/w": (0.1, 10.0)},
}
#: Worst deviation from the 2-D solver over :data:`LIMITS` (percent of Z0).
#: A pair model's figure covers BOTH modes, Z_odd and Z_even (SR-3156). Measured
#: over :data:`LIMITS`, the oracle at its default mesh: surface pair even
#: 1.33 %, odd 2.33 % (even 1.33 %, odd 1.88 % on the catalog outer layers);
#: inner pair even 0.97 %, odd 1.34 %. No point of the sweep is outside the
#: stated figure, so :data:`LIMITS` did not have to narrow for the even mode.
ACCURACY_PCT = {MICROSTRIP_MODEL: 1.5, STRIPLINE_MODEL: 1.5,
                DIFF_MICROSTRIP_MODEL: 2.5, DIFF_STRIPLINE_MODEL: 1.5}
#: Worst deviation of a pair mode's EFFECTIVE PERMITTIVITY from the 2-D solver
#: over :data:`LIMITS` (percent of eps_eff; a delay or an electrical length
#: carries half of it). The surface figure is set by eps_r 10.2 boards — even
#: 2.95 % on a trace as thick as the laminate at ``t/w = 1.5``, odd 3.16 % at
#: ``s/h = 0.05`` — and is 0.84 % (even) / 1.64 % (odd) on the catalog outer
#: layers. Inner pair: 0.33 % / 0.23 %.
PAIR_EPS_EFF_ACCURACY_PCT = {DIFF_MICROSTRIP_MODEL: 3.5, DIFF_STRIPLINE_MODEL: 0.5}

#: The span of solder masks the masked / bare ratio was compared with the 2-D
#: solver on (SR-3120): the coat over the copper against the copper thickness,
#: its dielectric constant, and the coat over the laminate against the height
#: of the coated trace (at 1 the laminate coat is level with the top of the
#: coat on the copper: a planar fill, not a conformal coat).
MASK_LIMITS: dict[str, tuple[float, float]] = {
    "mask/t": (0.1, 1.5), "eps_mask": (1.0, 5.0), "mask_base/(t+mask)": (0.05, 0.9)}
#: Worst deviation of the RATIO from the 2-D solver over :data:`MASK_LIMITS`
#: (percent); the masked figure carries this on top of the bare model's own.
MASK_RATIO_ACCURACY_PCT = 1.0


def mask_out_of_range(thickness_mm: float, mask_mm: float, mask_eps_r: float,
                      mask_base_mm: float | None = None) -> list[str]:
    """What puts a solder mask outside :data:`MASK_LIMITS`; ``[]`` = inside."""
    base = mask_mm if mask_base_mm is None else mask_base_mm
    if min(thickness_mm, mask_mm, mask_eps_r, base) <= 0.0:
        return ["a mask dimension or dielectric constant is not positive"]
    ratios = {"mask/t": mask_mm / thickness_mm, "eps_mask": mask_eps_r,
              "mask_base/(t+mask)": base / (thickness_mm + mask_mm)}
    return [f"{name} = {value:.3g} is outside {lo:g}..{hi:g}"
            for name, value in ratios.items()
            for lo, hi in [MASK_LIMITS[name]] if not lo - 1e-9 <= value <= hi + 1e-9]


class OutsideModelRange(ValueError):
    """The cross-section is outside what its model was validated on.

    A reader turns this into a structured refusal (``z0_ohm: None`` with a
    ``status`` and the ``reasons``); it is never swallowed into a number.
    """

    status = "outside_model_range"

    def __init__(self, model: str, reasons: list[str]) -> None:
        self.model = model
        self.reasons = list(reasons)
        super().__init__(f"outside the validated range of {model}: "
                         + "; ".join(reasons))


def model_ratios(kind: str, width_mm: float | None, h1_mm: float,
                 thickness_mm: float, eps_r1: float, h2_mm: float | None = None,
                 eps_r2: float | None = None,
                 gap_mm: float | None = None) -> dict[str, float]:
    """The :data:`LIMITS` ratios of a cross-section (the width's and the gap's
    are left out when they are ``None``)."""
    if kind == "microstrip":
        out = {"t/h": thickness_mm / h1_mm, "eps_r": eps_r1}
        if width_mm is not None:
            out["w/h"] = width_mm / h1_mm
            out["t/w"] = thickness_mm / width_mm     # a fin, not a strip, beyond 1.5
        near = h1_mm
    else:
        b = h1_mm + thickness_mm + h2_mm
        hi, lo = max(h1_mm, h2_mm), min(h1_mm, h2_mm)
        e_hi, e_lo = max(eps_r1, eps_r2), min(eps_r1, eps_r2)
        out = {"t/b": thickness_mm / b, "h_max/h_min": hi / lo, "eps_r": e_hi,
               "eps_max/eps_min": e_hi / e_lo}
        if width_mm is not None:
            out["w/b"] = width_mm / b
        near = lo
    if gap_mm is not None:
        out["s/h"] = gap_mm / near
        if width_mm is not None:
            out["s/w"] = gap_mm / width_mm
    return out


def out_of_range(kind: str, width_mm: float | None, h1_mm: float,
                 thickness_mm: float, eps_r1: float, h2_mm: float | None = None,
                 eps_r2: float | None = None,
                 gap_mm: float | None = None) -> list[str]:
    """What puts a cross-section outside its model, in words; ``[]`` = inside."""
    if (min(h1_mm, thickness_mm, eps_r1) <= 0.0
            or (kind != "microstrip" and min(h2_mm or 0.0, eps_r2 or 0.0) <= 0.0)
            or (width_mm is not None and width_mm <= 0.0)
            or (gap_mm is not None and gap_mm <= 0.0)):
        return ["a dimension or dielectric constant is not positive"]
    limits = LIMITS[MICROSTRIP_MODEL if kind == "microstrip" else STRIPLINE_MODEL]
    bad = []
    ratios = model_ratios(kind, width_mm, h1_mm, thickness_mm, eps_r1, h2_mm,
                          eps_r2, gap_mm)
    for name, value in ratios.items():
        lo, hi = limits[name]
        if not lo - 1e-9 <= value <= hi + 1e-9:
            bad.append(f"{name} = {value:.3g} is outside {lo:g}..{hi:g}")
    return bad


# --- outer layer, closed form ------------------------------------------------

def _hj_widths(u: float, tn: float, eps_r: float) -> tuple[float, float]:
    """Hammerstad-Jensen's thickness-corrected widths ``(u_1, u_r)`` (over h):
    ``u_1`` for the line in air, ``u_r`` for the line on its dielectric."""
    if tn <= 0.0:
        return u, u
    coth = 1.0 / math.tanh(math.sqrt(6.517 * u))
    du = tn / math.pi * math.log(1.0 + 4.0 * math.e / (tn * coth * coth))
    return u + du, u + du * (1.0 + 1.0 / math.cosh(math.sqrt(max(eps_r - 1.0, 0.0)))) / 2.0


def _hj_air_z0(u: float) -> float:
    """Hammerstad-Jensen Z0 (ohm) of a zero-thickness strip ``u = w / h`` in air."""
    f = 6.0 + (2.0 * math.pi - 6.0) * math.exp(-((30.666 / u) ** 0.7528))
    return _ETA0 / (2.0 * math.pi) * math.log(f / u + math.sqrt(1.0 + (2.0 / u) ** 2))


def _hj_eps_eff0(u: float, eps_r: float) -> float:
    """Hammerstad-Jensen effective permittivity of a zero-thickness strip."""
    a = (1.0 + math.log((u**4 + (u / 52.0) ** 2) / (u**4 + 0.432)) / 49.0
         + math.log(1.0 + (u / 18.1) ** 3) / 18.7)
    b = 0.564 * ((eps_r - 0.9) / (eps_r + 3.0)) ** 0.053
    return ((eps_r + 1.0) / 2.0
            + (eps_r - 1.0) / 2.0 * (1.0 + 10.0 / u) ** (-a * b))


def microstrip_z0_hj(width_mm: float, height_mm: float, thickness_mm: float,
                     eps_r: float) -> float:
    """Surface microstrip Z0 (ohm), Hammerstad-Jensen."""
    _, ur = _hj_widths(width_mm / height_mm, thickness_mm / height_mm, eps_r)
    return _hj_air_z0(ur) / math.sqrt(_hj_eps_eff0(ur, eps_r))


def microstrip_eps_eff_hj(width_mm: float, height_mm: float, thickness_mm: float,
                          eps_r: float) -> float:
    """Effective permittivity of a bare surface microstrip, Hammerstad-Jensen
    with its finite-thickness correction (SR-3164):
    ``eps_eff0(u_r) * (Z_air(u_1) / Z_air(u_r))^2``.

    It is the figure :func:`microstrip_z0_hj` implies — that Z0 is
    ``Z_air(u_r) / sqrt(eps_eff0(u_r))``, which is exactly
    ``Z_air(u_1) / sqrt(this)`` — so Z0 and the delay are one model. The side
    walls of a thick trace put more of its field in air, so it reads below the
    thin-strip form: within 1.4 % of the 2-D solver over :data:`LIMITS` (0.9 %
    on the catalog outer layers, where the thin form reads 1-8 % high)."""
    u1, ur = _hj_widths(width_mm / height_mm, thickness_mm / height_mm, eps_r)
    return _hj_eps_eff0(ur, eps_r) * (_hj_air_z0(u1) / _hj_air_z0(ur)) ** 2


# --- the boundary-element solve ----------------------------------------------
#
# Unknown: a constant charge density on each straight panel of the conductor
# surface. Equation: the potential at every panel's midpoint equals the
# conductor's. The kernel is split as ``-ln r^2 + smooth``: the logarithm is
# integrated over a panel in closed form (exact however close the two faces of
# a thin trace are), the smooth image part by 6-point Gauss-Legendre.

_GL_X, _GL_W = np.polynomial.legendre.leggauss(6)
_BOTTOM, _TOP, _SIDE = 0, 1, 2
_Smooth = Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray]


def _panel_count(width_mm: float, near_mm: float) -> int:
    """Panels across the width: enough that none is longer than the distance
    to its own image in the nearer plane."""
    return int(min(96, max(16, math.ceil(2.0 * width_mm / near_mm))))


def _panels(width_mm: float, y0: float, thickness_mm: float, n_w: int,
            x_centre: float = 0.0, n_t: int = 4):
    """Cosine-graded panels round the trace rectangle (fine at the corners,
    where the charge is singular): ``(start, end, face)`` arrays."""
    def nodes(n: int) -> np.ndarray:
        return 0.5 * (1.0 - np.cos(np.pi * np.arange(n + 1) / n))

    x0, x1, y1 = x_centre - width_mm / 2.0, x_centre + width_mm / 2.0, y0 + thickness_mm
    sx, sy = x0 + width_mm * nodes(n_w), y0 + thickness_mm * nodes(n_t)
    start = ([(a, y0) for a in sx[:-1]] + [(a, y1) for a in sx[:-1]]
             + [(x0, a) for a in sy[:-1]] + [(x1, a) for a in sy[:-1]])
    end = ([(a, y0) for a in sx[1:]] + [(a, y1) for a in sx[1:]]
           + [(x0, a) for a in sy[1:]] + [(x1, a) for a in sy[1:]])
    face = [_BOTTOM] * n_w + [_TOP] * n_w + [_SIDE] * (2 * n_t)
    return np.array(start), np.array(end), np.array(face)


def _log_r2_over_panels(mid: np.ndarray, start: np.ndarray, end: np.ndarray) -> np.ndarray:
    """``A[i, j]`` = the integral of ``ln r^2`` over panel ``j`` seen from the
    midpoint of panel ``i``, exact (panels are axis-aligned)."""
    d = end - start
    length = np.hypot(d[:, 0], d[:, 1])
    axis = d / length[:, None]                                   # unit tangent
    rel = mid[:, None, :] - 0.5 * (start + end)[None, :, :]
    u = rel[..., 0] * axis[None, :, 0] + rel[..., 1] * axis[None, :, 1]
    v = np.abs(rel[..., 0] * axis[None, :, 1] - rel[..., 1] * axis[None, :, 0])

    def prim(a: np.ndarray) -> np.ndarray:
        return (a * np.log(a * a + v * v + 1e-300) - 2.0 * a
                + 2.0 * v * np.arctan2(a, v))

    half = 0.5 * length[None, :]
    return prim(u + half) - prim(u - half)


_blas: list = []


def _solve_on_one_thread(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """``numpy.linalg.solve`` with the BLAS pool held to one thread when
    ``threadpoolctl`` is installed (a declared dependency since SR-3148). A
    system of 100-400 unknowns is past the size at which OpenBLAS fans out, and
    on a busy machine its threads then spin for seconds over a solve that takes
    0.2-2 ms on one. Every dense solve of this module goes through here.

    It also takes the thread count out of the figure: past about 100 unknowns
    the threaded factorisation is split by thread count, and the last digits
    of the result (a few 1e-16 of it) followed it. On one machine a figure is
    now the same whatever pool the caller runs with. Across machines it is
    not bit-identical and never was: another BLAS build or CPU rounds
    differently, by the same few 1e-16."""
    if not _blas:
        try:
            import threadpoolctl
            _blas.append(threadpoolctl.ThreadpoolController())
        except Exception:      # optional: without it the solve is only slower
            _blas.append(None)
    if _blas[0] is None:
        return np.linalg.solve(a, b)
    with _blas[0].limit(limits=1, user_api="blas"):
        return np.linalg.solve(a, b)


def _panel_charges(start: np.ndarray, end: np.ndarray, volts: np.ndarray,
                   smooth: _Smooth) -> np.ndarray:
    """Charge on each panel divided by the permittivity, for the conductor
    potentials ``volts``. The kernel is ``(-ln r^2 + smooth) / 4 pi``."""
    mid = 0.5 * (start + end)
    d = end - start
    length = np.hypot(d[:, 0], d[:, 1])
    q = mid[:, None, :] + 0.5 * _GL_X[None, :, None] * d[:, None, :]
    wq = 0.5 * length[:, None] * _GL_W[None, :]
    dx = mid[:, None, None, 0] - q[None, :, :, 0]
    y = np.broadcast_to(mid[:, None, None, 1], dx.shape)
    yq = np.broadcast_to(q[None, :, :, 1], dx.shape)
    a = (smooth(dx, y, yq) * wq[None]).sum(axis=2) - _log_r2_over_panels(mid, start, end)
    return _solve_on_one_thread(a / (4.0 * math.pi), volts) * length


def _between_planes(b_mm: float) -> _Smooth:
    """Image part of the Green's function between grounded planes at y = 0, b:
    ``ln[(cosh k dx - cos k(y+y')) / (cosh k dx - cos k(y-y'))]``, k = pi / b."""
    k = math.pi / b_mm

    def smooth(dx: np.ndarray, y: np.ndarray, yq: np.ndarray) -> np.ndarray:
        ch = np.cosh(k * dx)
        r2 = dx * dx + (y - yq) ** 2
        return np.log(ch - np.cos(k * (y + yq))) - np.log((ch - np.cos(k * (y - yq))) / r2)

    return smooth


def _over_slab(h_mm: float, eps_r: float, tol: float = 1e-7) -> _Smooth:
    """Image part of the Green's function in the air above a grounded
    dielectric slab (ground at y = 0, interface at y = h), divided through so
    the charge comes out over eps0. K = (1 - er) / (1 + er); images of a charge
    at y' sit at 2h - y' (weight K) and at -y' - 2mh (weight -(1 - K^2) K^m)."""
    k = (1.0 - eps_r) / (1.0 + eps_r)
    terms = 1 if k == 0.0 else max(1, math.ceil(math.log(tol) / math.log(abs(k))))

    def smooth(dx: np.ndarray, y: np.ndarray, yq: np.ndarray) -> np.ndarray:
        dx2 = dx * dx
        out = -k * np.log(dx2 + (y + yq - 2.0 * h_mm) ** 2 + 1e-300)
        for m in range(terms):
            out = out + (1.0 - k * k) * k**m * np.log(dx2 + (y + yq + 2.0 * m * h_mm) ** 2)
        return out

    return smooth


def _energy_through(start: np.ndarray, end: np.ndarray, charge: np.ndarray, b_mm: float,
                    y_mm: float, runs: list[tuple[float, float, float]],
                    thickness_mm: float) -> float:
    """The integral of ``phi * E_y`` along the line ``y = y_mm`` between the
    planes, over ``runs`` — each ``(corner x, direction +1 / -1, length)``,
    starting at a corner of the trace, where the field is singular — for the
    panel charges ``charge`` (over the permittivity). With the conductor at
    1 V this is twice the field energy that crosses the line there, in the
    units of the charge. The logarithm of the kernel and its gradient are
    integrated over each panel in closed form; the image part by Gauss."""
    xs, ws = [], []
    for corner, sign, span in runs:
        steps, step = [], 1e-4 * thickness_mm
        while sum(steps) < span:
            steps.append(step)
            step *= 2.0
        cuts = np.r_[0.0, np.cumsum(steps)] * (span / sum(steps))
        half = 0.5 * np.diff(cuts)
        xs.append(corner + sign * ((cuts[:-1] + half)[:, None] + half[:, None] * _GL_X).ravel())
        ws.append((half[:, None] * _GL_W).ravel())
    pts = np.column_stack([np.concatenate(xs), np.full(sum(map(len, xs)), y_mm)])
    d = end - start
    length = np.hypot(d[:, 0], d[:, 1])
    f, _, f_y = _log_r2_and_gradient(pts, start, end)
    q = 0.5 * (start + end)[:, None, :] + 0.5 * _GL_X[None, :, None] * d[:, None, :]
    wq = 0.5 * length[:, None] * _GL_W[None, :]
    k = math.pi / b_mm
    dx = pts[:, None, None, 0] - q[None, :, :, 0]
    plus = k * (y_mm + q[None, :, :, 1])
    minus = k * (y_mm - q[None, :, :, 1])
    # cosh a - cos c = 2 sinh^2(a/2) + 2 sin^2(c/2): no cancellation near r = 0
    sh = 2.0 * np.sinh(0.5 * k * dx) ** 2
    num, den = sh + 2.0 * np.sin(0.5 * plus) ** 2, sh + 2.0 * np.sin(0.5 * minus) ** 2
    r2 = dx * dx + (minus / k) ** 2
    smooth = np.log(num) - np.log(den / r2)
    smooth_y = k * np.sin(plus) / num - (k * np.sin(minus) / den - 2.0 * (minus / k) / r2)
    density = charge / length
    # (plain sums, not ``@``: a matrix-vector product of this size is one more
    # call OpenBLAS would fan out over every core, SR-3148)
    phi = (((smooth * wq[None]).sum(axis=2) - f) * density).sum(axis=1) / (4.0 * math.pi)
    e_y = -(((smooth_y * wq[None]).sum(axis=2) - f_y) * density).sum(axis=1) / (4.0 * math.pi)
    return float((phi * e_y * np.concatenate(ws)).sum())


def _z_from_charge(q_over_eps0_air: float, eps_eff: float) -> float:
    return 1.0 / (_C0_M_PER_S * _EPS0_F_PER_M * q_over_eps0_air * math.sqrt(eps_eff))


def _stripline_modes(width_mm: float, gap_mm: float | None, h1_mm: float, h2_mm: float,
                     thickness_mm: float, eps_r1: float, eps_r2: float
                     ) -> list[tuple[float, float]]:
    """``[(Z, eps_eff)]``: one entry for a single trace, (odd, even) for a pair."""
    if min(width_mm, h1_mm, h2_mm, thickness_mm, eps_r1, eps_r2) <= 0.0:
        msg = "stripline dimensions and dielectric constants must be positive"
        raise ValueError(msg)
    kernel = _between_planes(h1_mm + thickness_mm + h2_mm)
    n_w = _panel_count(width_mm, min(h1_mm, h2_mm))
    if gap_mm is None:
        start, end, face = _panels(width_mm, h1_mm, thickness_mm, n_w)
        drives = [np.ones(len(face))]
    else:
        xc = 0.5 * (gap_mm + width_mm)
        sa, ea, face = _panels(width_mm, h1_mm, thickness_mm, n_w, xc)
        sb, eb, _ = _panels(width_mm, h1_mm, thickness_mm, n_w, -xc)
        start, end = np.vstack([sa, sb]), np.vstack([ea, eb])
        one = np.ones(len(face))
        drives = [np.r_[one, -one], np.r_[one, one]]
    out = []
    y_top, b = h1_mm + thickness_mm, h1_mm + thickness_mm + h2_mm
    for volts in drives:
        every = _panel_charges(start, end, volts, kernel)
        q = every[:len(face)]
        total = float(q.sum())
        top = float(q[face == _TOP].sum())
        if math.isclose(eps_r1, eps_r2, rel_tol=1e-9):
            # (one dielectric — to rounding: plies combined in series come out
            # an ulp apart — so the weighting changes nothing; the expression
            # is kept, and on a given machine such a cavity reads bit for bit
            # what it read before SR-3149. It is a weighted sum that rounds to
            # the dielectric constant, as it always was, not the constant
            # passed through.)
            eps_eff = (eps_r1 * float(q[face != _TOP].sum()) + eps_r2 * top) / total
        else:
            # The trace sits in the h1 dielectric, which ends at the plane of
            # its top face. First order in the contrast, eps_eff is each
            # dielectric weighted by the share of the AIR solve's field energy
            # in it (SR-3149). The share above that plane is the top face's
            # charge plus the energy flux through the plane beside the trace.
            if gap_mm is None:
                beside = 2.0 * _energy_through(start, end, every, b, y_top,
                                               [(0.5 * width_mm, 1.0, 3.0 * b)], thickness_mm)
            else:
                beside = _energy_through(
                    start, end, every, b, y_top,
                    [(0.5 * gap_mm + width_mm, 1.0, 3.0 * b),
                     (0.5 * gap_mm, -1.0, 0.5 * gap_mm)], thickness_mm)
            eps_eff = eps_r1 + (eps_r2 - eps_r1) * (top + beside) / total
        out.append((_z_from_charge(total, eps_eff), eps_eff))
    return out


@lru_cache(maxsize=4096)
def offset_stripline(width_mm: float, h1_mm: float, h2_mm: float, thickness_mm: float,
                     eps_r1: float, eps_r2: float) -> tuple[float, float]:
    """``(Z0 ohm, eps_eff)`` of a trace with ``h1`` / ``h2`` of dielectric
    between it and the plane on either side (``h1 == h2`` is the centred line)."""
    return _stripline_modes(width_mm, None, h1_mm, h2_mm, thickness_mm, eps_r1, eps_r2)[0]


@lru_cache(maxsize=4096)
def _offset_stripline_pair_solve(width_mm: float, gap_mm: float, h1_mm: float,
                                 h2_mm: float, thickness_mm: float, eps_r1: float,
                                 eps_r2: float) -> tuple[tuple[float, float], ...]:
    """``((Z_odd, eps_odd), (Z_even, eps_even))`` of an edge-coupled pair."""
    return tuple(_stripline_modes(width_mm, gap_mm, h1_mm, h2_mm, thickness_mm,
                                  eps_r1, eps_r2))


def offset_stripline_pair(width_mm: float, gap_mm: float, h1_mm: float, h2_mm: float,
                          thickness_mm: float, eps_r1: float, eps_r2: float
                          ) -> tuple[float, float]:
    """``(Z_odd, Z_even)`` ohm of an edge-coupled pair; Zdiff = 2 Z_odd."""
    odd, even = _offset_stripline_pair_solve(width_mm, gap_mm, h1_mm, h2_mm,
                                             thickness_mm, eps_r1, eps_r2)
    return odd[0], even[0]


# (the solve behind it is the cached one: clearing or reading "its" cache is
# clearing or reading that; the same for ``microstrip_pair_ratio`` below)
offset_stripline_pair.cache_clear = _offset_stripline_pair_solve.cache_clear
offset_stripline_pair.cache_info = _offset_stripline_pair_solve.cache_info


def offset_stripline_pair_modes(width_mm: float, gap_mm: float, h1_mm: float,
                                h2_mm: float, thickness_mm: float, eps_r1: float,
                                eps_r2: float) -> dict:
    """``z0e_ohm``, ``z0o_ohm``, ``eps_eff_even``, ``eps_eff_odd`` of an
    edge-coupled inner-layer pair, from the one solve :func:`offset_stripline_pair`
    reads (SR-3156). Not range-checked."""
    odd, even = _offset_stripline_pair_solve(width_mm, gap_mm, h1_mm, h2_mm,
                                             thickness_mm, eps_r1, eps_r2)
    return {"z0e_ohm": even[0], "z0o_ohm": odd[0],
            "eps_eff_even": even[1], "eps_eff_odd": odd[1]}


@lru_cache(maxsize=4096)
def _microstrip_pair_solve(width_mm: float, gap_mm: float, height_mm: float,
                           thickness_mm: float, eps_r: float
                           ) -> tuple[float, float, float, float]:
    """``(Z_odd / Z0, Z_even / Z0, eps_odd / eps_single, eps_even / eps_single)``
    of an edge-coupled surface pair: each mode against the single trace, all
    from one boundary-element solve (on the laminate and in air), so the
    discretisation error cancels in every ratio."""
    if min(width_mm, gap_mm, height_mm, thickness_mm) <= 0.0 or eps_r < 1.0:
        msg = "microstrip pair dimensions must be positive and eps_r >= 1"
        raise ValueError(msg)
    n_w = _panel_count(width_mm, height_mm)
    xc = 0.5 * (gap_mm + width_mm)
    s1, e1, face = _panels(width_mm, height_mm, thickness_mm, n_w)
    sa, ea, _ = _panels(width_mm, height_mm, thickness_mm, n_w, xc)
    sb, eb, _ = _panels(width_mm, height_mm, thickness_mm, n_w, -xc)
    s2, e2 = np.vstack([sa, sb]), np.vstack([ea, eb])
    one = np.ones(len(face))
    cap: dict[str, list[float]] = {"single": [], "odd": [], "even": []}
    for er in (eps_r, 1.0):                          # on the laminate, in air
        kernel = _over_slab(height_mm, er)
        cap["single"].append(float(_panel_charges(s1, e1, one, kernel).sum()))
        for mode, sign in (("odd", -1.0), ("even", 1.0)):
            q = _panel_charges(s2, e2, np.r_[one, sign * one], kernel)
            cap[mode].append(float(q[:len(face)].sum()))
    # Z ~ 1 / sqrt(C * C_air); eps_eff = C / C_air
    product = {mode: c * c_air for mode, (c, c_air) in cap.items()}
    eps = {mode: c / c_air for mode, (c, c_air) in cap.items()}
    return (math.sqrt(product["single"] / product["odd"]),
            math.sqrt(product["single"] / product["even"]),
            eps["odd"] / eps["single"], eps["even"] / eps["single"])


def microstrip_pair_ratio(width_mm: float, gap_mm: float, height_mm: float,
                          thickness_mm: float, eps_r: float) -> tuple[float, float]:
    """``(Z_odd / Z0, Z_even / Z0)`` of an edge-coupled surface pair, each from
    the same boundary-element solve, so the discretisation error cancels."""
    return _microstrip_pair_solve(width_mm, gap_mm, height_mm, thickness_mm, eps_r)[:2]


microstrip_pair_ratio.cache_clear = _microstrip_pair_solve.cache_clear
microstrip_pair_ratio.cache_info = _microstrip_pair_solve.cache_info


def microstrip_pair(width_mm: float, gap_mm: float, height_mm: float,
                    thickness_mm: float, eps_r: float) -> tuple[float, float]:
    """``(Z_odd, Z_even)`` ohm of an edge-coupled surface pair."""
    z0 = microstrip_z0_hj(width_mm, height_mm, thickness_mm, eps_r)
    odd, even = microstrip_pair_ratio(width_mm, gap_mm, height_mm, thickness_mm, eps_r)
    return z0 * odd, z0 * even


def microstrip_pair_modes(width_mm: float, gap_mm: float, height_mm: float,
                          thickness_mm: float, eps_r: float) -> dict:
    """``z0e_ohm``, ``z0o_ohm``, ``eps_eff_even``, ``eps_eff_odd`` of an
    edge-coupled surface pair on bare copper (SR-3119). Not range-checked.

    The impedances are :func:`microstrip_pair`'s. A mode's effective
    permittivity is the single line's (:func:`microstrip_eps_eff_hj`) times the
    mode / single ratio of ``C / C_air`` in the boundary-element solve — the
    solve that gives the impedance ratios, so it costs nothing more (SR-3156).
    It is ``(Z_air / Z)^2`` of the model with the laminate replaced by air."""
    args = (width_mm, gap_mm, height_mm, thickness_mm, eps_r)
    z0 = microstrip_z0_hj(width_mm, height_mm, thickness_mm, eps_r)
    eps = microstrip_eps_eff_hj(width_mm, height_mm, thickness_mm, eps_r)
    odd, even, eps_odd, eps_even = _microstrip_pair_solve(*args)
    return {"z0e_ohm": z0 * even, "z0o_ohm": z0 * odd,
            "eps_eff_even": eps * eps_even, "eps_eff_odd": eps * eps_odd}


# --- solder mask over an outer layer (SR-3120) ----------------------------------
#
# A conformal coat with square corners: ``mask`` thick on the top and the side
# walls of the trace, ``base`` thick over the laminate beside it (and between
# the two traces of a pair). The coat is not a planar layer, so the slab kernel
# above cannot carry it. This solve uses the kernel of a line charge over a
# bare ground plane and puts the TOTAL (free + bound) charge on panels along
# every boundary: the conductor, the laminate surface and the outside of the
# coat. A dielectric boundary's equation is the continuity of normal D. Every
# panel integral — the logarithm and its gradient — is closed form.
#
# The laminate surface is cut off ``_MASK_REACH`` heights from the trace. That
# and the discretisation are the same with and without the coat, so the solve
# is used only as the RATIO masked / bare, applied to the bare-copper models
# above: the masked figure tends to the bare one as the coat thins.

_MASK_REACH = 12.0


def _log_r2_and_gradient(pts: np.ndarray, start: np.ndarray, end: np.ndarray
                         ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``F[i, j]`` = the integral of ``ln r^2`` over panel ``j`` seen from
    ``pts[i]``, with ``dF/dx`` and ``dF/dy`` of the field point. On the panel's
    own line the normal derivative is its principal value, zero."""
    d = end - start
    length = np.hypot(d[:, 0], d[:, 1])
    tx, ty = d[:, 0] / length, d[:, 1] / length
    rel = pts[:, None, :] - 0.5 * (start + end)[None, :, :]
    u = rel[..., 0] * tx + rel[..., 1] * ty
    v = rel[..., 1] * tx - rel[..., 0] * ty
    a1, a2 = u + 0.5 * length, u - 0.5 * length
    l1 = np.log(a1 * a1 + v * v + 1e-300)
    l2 = np.log(a2 * a2 + v * v + 1e-300)
    turn = np.arctan2(a1, np.abs(v)) - np.arctan2(a2, np.abs(v))
    f = a1 * l1 - a2 * l2 - 2.0 * length + 2.0 * np.abs(v) * turn
    fu, fv = l1 - l2, 2.0 * np.sign(v) * turn
    return f, fu * tx - fv * ty, fu * ty + fv * tx


def _over_ground(pts: np.ndarray, start: np.ndarray, end: np.ndarray, parity: int
                 ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``4 pi`` times the potential at ``pts`` of unit charge density on each
    panel, and its gradient: the panel, its image in the ground plane y = 0
    and (``parity`` = +1 / -1) their even / odd mirrors in x = 0."""
    copies = [((1.0, 1.0), -1.0), ((1.0, -1.0), 1.0)]
    if parity:
        copies += [((-1.0, 1.0), -float(parity)), ((-1.0, -1.0), float(parity))]
    total = [0.0, 0.0, 0.0]
    for flip, sign in copies:
        m = np.array(flip)
        for k, part in enumerate(_log_r2_and_gradient(pts, start * m, end * m)):
            total[k] = total[k] + sign * part
    return total[0], total[1], total[2]


def _run(a: float, b: float, first: float, *, both: bool, growth: float = 1.5
         ) -> np.ndarray:
    """Nodes from ``a`` to ``b``: panels ``first`` long at ``a`` (and at ``b``
    when ``both``), growing geometrically away from it."""
    span = (b - a) / 2.0 if both else b - a
    steps, step = [], first
    while sum(steps) < span:
        steps.append(step)
        step *= growth
    cuts = np.cumsum(steps) * span / sum(steps)
    if both:
        return np.r_[a, a + cuts[:-1], a + span, b - cuts[:-1][::-1], b]
    return np.r_[a, a + cuts]


class _Boundary:
    """Panels in the order they are added. A conductor panel carries the
    dielectric its face looks into (``eps``); a dielectric one its normal and
    ``(eps_a + eps_b) / 2 (eps_b - eps_a)``, ``a`` being the side the normal
    leaves."""

    def __init__(self) -> None:
        self.start: list = []
        self.end: list = []
        self.normal: list = []
        self.eps: list = []
        self.jump: list = []

    def add(self, nodes: np.ndarray, at: float, *, vertical: bool = False,
            eps: float = 0.0, between: tuple[float, float] | None = None) -> None:
        if between is not None and between[0] == between[1]:
            return                                  # no boundary: same dielectric
        for p, q in itertools.pairwise(nodes):
            self.start.append((at, p) if vertical else (p, at))
            self.end.append((at, q) if vertical else (q, at))
            self.normal.append((1.0, 0.0) if vertical else (0.0, 1.0))
            self.eps.append(eps)
            self.jump.append(0.0 if between is None else
                             (between[0] + between[1]) / (2.0 * (between[1] - between[0])))

    def capacitance(self, parity: int) -> float:
        """C / eps0 of the conductor at 1 V."""
        start, end = np.array(self.start), np.array(self.end)
        normal, eps, jump = np.array(self.normal), np.array(self.eps), np.array(self.jump)
        g, gx, gy = _over_ground(0.5 * (start + end), start, end, parity)
        metal = eps > 0.0
        flux = (4.0 * math.pi * np.diag(jump)
                - normal[:, :1] * gx - normal[:, 1:] * gy)
        system = np.where(metal[:, None], g, flux)
        s = _solve_on_one_thread(system, np.where(metal, 4.0 * math.pi, 0.0))
        length = np.hypot(*(end - start).T)
        return float((eps * s * length)[metal].sum())


def _coated(xa: float, xb: float, h: float, t: float, eps_r: float, mask: float,
            eps_mask: float, base: float, n_w: int) -> _Boundary:
    """The boundary of a trace over ``xa..xb`` on a laminate ``h`` thick, coated.
    ``xa == 0`` is half of a single trace astride the symmetry plane; otherwise
    the trace is the right-hand one of a pair. ``eps_mask == 1`` is bare copper
    on the same panels."""
    fine = min(t, mask, base) / 3.0
    far = xb + _MASK_REACH * h + 3.0 * (xb - xa)
    top, ledge = h + t + mask, h + base
    if xa == 0.0:
        across = xb * np.sin(0.5 * np.pi * np.arange(n_w // 2 + 1) / (n_w // 2))
    else:
        across = xa + (xb - xa) * 0.5 * (1.0 - np.cos(np.pi * np.arange(n_w + 1) / n_w))
    up = h + t * 0.5 * (1.0 - np.cos(np.pi * np.arange(5) / 4))
    out = _Boundary()
    out.add(across, h, eps=eps_r)
    out.add(across, h + t, eps=eps_mask)
    out.add(up, xb, vertical=True, eps=eps_mask)
    lam, air = (eps_r, eps_mask), (eps_mask, 1.0)
    out.add(_run(xb, far, fine / 2.0, both=False), h, between=lam)
    out.add(_run(xb + mask, far, fine, both=False), ledge, between=air)
    out.add(_run(ledge, top, fine, both=True), xb + mask, vertical=True, between=air)
    cap = np.r_[across, _run(xb, xb + mask, fine, both=True)[1:]]
    if xa > 0.0:
        out.add(up, xa, vertical=True, eps=eps_mask)
        out.add(_run(0.0, xa, fine / 2.0, both=False)[::-1] * -1.0 + xa, h, between=lam)
        if xa > mask:
            inner = xa - mask
            out.add(_run(0.0, inner, fine, both=False)[::-1] * -1.0 + inner, ledge,
                    between=air)
            out.add(_run(ledge, top, fine, both=True), inner, vertical=True,
                    between=(1.0, eps_mask))
            cap = np.r_[_run(inner, xa, fine, both=True)[:-1], cap]
        else:
            cap = np.r_[_run(0.0, xa, fine, both=False)[::-1] * -1.0 + xa, cap[1:]]
    out.add(cap, top, between=air)
    return out


@lru_cache(maxsize=8192)
def _coat_capacitance(xa: float, xb: float, h: float, t: float, eps_r: float, mask: float,
                      eps_mask: float, base: float, parity: int) -> float:
    """C / eps0 of one mode of :func:`_coated`. The panels depend on the
    geometry only, never on a dielectric constant, so the coated line
    (``eps_mask``), the bare one (``eps_mask = 1``) and the line in air
    (``eps_r = eps_mask = 1``) are solved on one discretisation."""
    n_w = int(min(96, max(_panel_count(xb - xa, h),
                          math.ceil(0.25 * math.pi * (xb - xa) / mask))))
    n_w += n_w % 2
    return _coated(xa, xb, h, t, eps_r, mask, eps_mask, base, n_w).capacitance(parity)


def _mask_ratio(xa: float, xb: float, h: float, t: float, eps_r: float, mask: float,
                eps_mask: float, base: float, parity: int) -> float:
    """Z masked / Z bare of one mode: the capacitance in air is the same, so
    the ratio is ``sqrt(C bare / C masked)``."""
    coated = _coat_capacitance(xa, xb, h, t, eps_r, mask, eps_mask, base, parity)
    bare = _coat_capacitance(xa, xb, h, t, eps_r, mask, 1.0, base, parity)
    return math.sqrt(bare / coated)


def _mask_eps_eff(xa: float, xb: float, h: float, t: float, eps_r: float, mask: float,
                  eps_mask: float, base: float, parity: int) -> float:
    """Effective permittivity of one mode under the coat (SR-3147): ``C masked /
    C in air``, the masked capacitance being the one :func:`_mask_ratio` uses."""
    coated = _coat_capacitance(xa, xb, h, t, eps_r, mask, eps_mask, base, parity)
    return coated / _coat_capacitance(xa, xb, h, t, 1.0, mask, 1.0, base, parity)


def _checked_coat(width_mm: float, height_mm: float, thickness_mm: float, eps_r: float,
                  mask_mm: float, mask_eps_r: float, mask_base_mm: float | None,
                  gap_mm: float = 1.0) -> float:
    """The coat over the laminate (mm), after refusing a geometry the panels
    cannot be laid on: a non-positive dimension, or a laminate coat that stands
    as high as the coat on the copper (a planar fill, not a conformal coat)."""
    base = mask_mm if mask_base_mm is None else mask_base_mm
    if (min(width_mm, gap_mm, height_mm, thickness_mm, mask_mm, base) <= 0.0
            or eps_r < 1.0 or mask_eps_r < 1.0):
        msg = "mask and microstrip dimensions must be positive and eps_r >= 1"
        raise ValueError(msg)
    if base >= thickness_mm + mask_mm:
        msg = ("the mask over the laminate must be lower than the mask over the "
               "copper (mask_base < thickness + mask)")
        raise ValueError(msg)
    return base


@lru_cache(maxsize=4096)
def microstrip_mask_ratio(width_mm: float, height_mm: float, thickness_mm: float,
                          eps_r: float, mask_mm: float, mask_eps_r: float,
                          mask_base_mm: float | None = None) -> float:
    """Z0 under a conformal solder mask divided by the bare-copper Z0 (< 1).

    ``mask_mm`` is the coat over the copper (top and side walls),
    ``mask_base_mm`` the coat over the laminate beside the trace (``None``: the
    same thickness)."""
    base = _checked_coat(width_mm, height_mm, thickness_mm, eps_r, mask_mm, mask_eps_r,
                         mask_base_mm)
    return _mask_ratio(0.0, 0.5 * width_mm, height_mm, thickness_mm, eps_r,
                       mask_mm, mask_eps_r, base, 1)


@lru_cache(maxsize=4096)
def microstrip_pair_mask_ratio(width_mm: float, gap_mm: float, height_mm: float,
                               thickness_mm: float, eps_r: float, mask_mm: float,
                               mask_eps_r: float, mask_base_mm: float | None = None
                               ) -> tuple[float, float]:
    """``(odd, even)``: each mode's impedance under the mask over its bare one.
    The coat between the two traces is ``mask_base_mm`` thick; a gap narrower
    than twice ``mask_mm`` is filled to the top of the coat."""
    base = _checked_coat(width_mm, height_mm, thickness_mm, eps_r, mask_mm, mask_eps_r,
                         mask_base_mm, gap_mm)
    xa = 0.5 * gap_mm
    odd, even = (_mask_ratio(xa, xa + width_mm, height_mm, thickness_mm, eps_r,
                             mask_mm, mask_eps_r, base, parity) for parity in (-1, 1))
    return odd, even


@lru_cache(maxsize=4096)
def microstrip_mask_eps_eff(width_mm: float, height_mm: float, thickness_mm: float,
                            eps_r: float, mask_mm: float, mask_eps_r: float,
                            mask_base_mm: float | None = None) -> float:
    """Effective permittivity of a surface trace under a conformal solder mask
    (SR-3147), from the solve that gives :func:`microstrip_mask_ratio`: the
    capacitance under the coat over the capacitance of the same conductor in
    air. It sets the delay of a masked outer-layer line, ``sqrt(eps_eff) / c``.

    Unlike the ratio this is not applied to a closed form: it carries the
    copper thickness (side-wall flux in air and in the coat), as the bare
    figure :func:`microstrip_eps_eff_hj` does since SR-3164."""
    base = _checked_coat(width_mm, height_mm, thickness_mm, eps_r, mask_mm, mask_eps_r,
                         mask_base_mm)
    return _mask_eps_eff(0.0, 0.5 * width_mm, height_mm, thickness_mm, eps_r,
                         mask_mm, mask_eps_r, base, 1)


@lru_cache(maxsize=4096)
def microstrip_pair_mask_eps_eff(width_mm: float, gap_mm: float, height_mm: float,
                                 thickness_mm: float, eps_r: float, mask_mm: float,
                                 mask_eps_r: float, mask_base_mm: float | None = None
                                 ) -> tuple[float, float]:
    """``(odd, even)``: each mode's effective permittivity under the mask, as
    :func:`microstrip_mask_eps_eff` (the differential signal travels at the odd
    mode's)."""
    base = _checked_coat(width_mm, height_mm, thickness_mm, eps_r, mask_mm, mask_eps_r,
                         mask_base_mm, gap_mm)
    xa = 0.5 * gap_mm
    odd, even = (_mask_eps_eff(xa, xa + width_mm, height_mm, thickness_mm, eps_r,
                               mask_mm, mask_eps_r, base, parity) for parity in (-1, 1))
    return odd, even


# --- the inverse ---------------------------------------------------------------

def solve_monotone(f: Callable[[float], float], target: float, lo: float, hi: float,
                   *, tol: float = 1e-7, max_iter: int = 100) -> float:
    """The ``x`` in ``[lo, hi]`` where the monotone ``f`` equals ``target``
    (Illinois regula falsi: a handful of evaluations, which matters when ``f``
    is a field solve), run on ``ln x`` because an impedance is close to linear
    in the logarithm of a width or a height. ``lo`` must be positive. When no
    ``x`` in the bracket gives ``target``, the end of the bracket nearer to it
    is returned, as the bisection this replaces did."""
    g = f
    lo, hi = math.log(lo), math.log(hi)

    def f(u: float) -> float:
        return g(math.exp(u))

    return math.exp(_illinois(f, target, lo, hi, tol, max_iter))


def _illinois(f: Callable[[float], float], target: float, lo: float, hi: float,
              tol: float, max_iter: int) -> float:
    flo, fhi = f(lo) - target, f(hi) - target
    if flo == 0.0:
        return lo
    if fhi == 0.0:
        return hi
    if (flo > 0.0) == (fhi > 0.0):
        return lo if abs(flo) < abs(fhi) else hi
    side = 0
    x = lo
    for _ in range(max_iter):
        last, x = x, (lo * fhi - hi * flo) / (fhi - flo)
        fx = f(x) - target
        if fx == 0.0 or abs(x - last) < tol:
            break
        if (fx > 0.0) == (flo > 0.0):
            lo, flo = x, fx
            if side == -1:
                fhi *= 0.5
            side = -1
        else:
            hi, fhi = x, fx
            if side == 1:
                flo *= 0.5
            side = 1
    return x


# --- an edge-coupled section from its two mode impedances (SR-3119, SR-3156) -------
#
# The forward models above, inverted in two unknowns: the width and the gap
# that give a required (Z0e, Z0o). A coupled-line filter is specified that way
# (a differential pair fixes the gap and solves the width for Zdiff alone:
# ``silkroute.core.authoring.diff_pair_held``). Bare copper, or — a surface
# pair with ``mask`` — the two mode impedances under a declared solder mask
# (SR-3497): the same Newton, floors and refusals on the masked figures.
# :func:`microstrip_pair_masked_modes` reads a bare-solved section under one.

#: Emitted dimensions are rounded to 1 um, as the other width solves are.
_PAIR_ROUND = 3
_PAIR_MAX_ITER = 40
#: A solve is accepted when both impedances are within this of the target
#: (relative). The model is smooth to far below it; the stop is the rounding.
_PAIR_TOL = 1e-6
_PAIR_GOOD_ENOUGH = 1e-4


class _PairLine:
    """One kind of edge-coupled line over one board, as the inverse sees it:
    ``board`` is ``(height, thickness, eps_r)`` of a surface pair or
    ``(h1, h2, thickness, eps_r1, eps_r2)`` of an inner-layer one. ``mask`` is
    the conformal coat a surface pair is solved under (SR-3497): ``(thickness,
    eps_r, over the laminate or None)``; ``None`` is bare copper."""

    def __init__(self, kind: str, board: tuple[float, ...],
                 mask: tuple[float, float, float | None] | None = None) -> None:
        self.kind, self.board, self.mask = kind, board, mask
        if kind == "microstrip":
            h, _, er = board
            self.near, self.model, self.limits = h, DIFF_MICROSTRIP_MODEL, MICROSTRIP_MODEL
            self.name, self.on = "coupled microstrip", f"{h:g} mm of eps_r {er:g}"
        else:
            h1, h2, _, e1, e2 = board
            self.near, self.model, self.limits = min(h1, h2), DIFF_STRIPLINE_MODEL, STRIPLINE_MODEL
            self.name = "coupled stripline"
            self.on = f"{h1:g} / {h2:g} mm of eps_r {e1:g} / {e2:g}"

    def z(self, width: float, gap: float) -> tuple[float, float]:
        """``(Z_odd, Z_even)``."""
        if self.kind != "microstrip":
            return offset_stripline_pair(width, gap, *self.board)
        odd, even = microstrip_pair(width, gap, *self.board)
        if self.mask is None:
            return odd, even
        r_odd, r_even = microstrip_pair_mask_ratio(width, gap, *self.board, *self.mask)
        return odd * r_odd, even * r_even

    def single(self, width: float) -> float:
        if self.kind == "microstrip":
            return microstrip_z0_hj(width, *self.board)
        return offset_stripline(width, *self.board)[0]

    def modes(self, width: float, gap: float) -> dict:
        if self.kind != "microstrip":
            return offset_stripline_pair_modes(width, gap, *self.board)
        if self.mask is None:
            return microstrip_pair_modes(width, gap, *self.board)
        odd, even = self.z(width, gap)
        eps_odd, eps_even = microstrip_pair_mask_eps_eff(width, gap, *self.board,
                                                         *self.mask)
        return {"z0e_ohm": even, "z0o_ohm": odd,
                "eps_eff_even": eps_even, "eps_eff_odd": eps_odd}

    def bad(self, width: float | None, gap: float | None = None) -> list[str]:
        if self.kind == "microstrip":
            h, t, er = self.board
            coat = mask_out_of_range(t, *self.mask) if self.mask else []
            return out_of_range("microstrip", width, h, t, er, gap_mm=gap) + coat
        h1, h2, t, e1, e2 = self.board
        return out_of_range("stripline", width, h1, t, e1, h2, e2, gap_mm=gap)

    def block(self) -> dict:
        out = {"name": self.model, "basis": "bare_copper",
               "accuracy_pct": ACCURACY_PCT[self.model],
               "valid_for": {k: list(v) for k, v in LIMITS[self.limits].items()}}
        if self.mask is not None:
            out.update(basis="masked", mask_model=MASK_MODEL,
                       mask_ratio_accuracy_pct=MASK_RATIO_ACCURACY_PCT)
        return out


def microstrip_pair_model_block(mask: dict | None = None) -> dict:
    """The model record a solved surface section carries: its name, basis,
    stated accuracy and the :data:`LIMITS` it is valid in. With ``mask`` it is
    the record of a section solved under that coat (SR-3497)."""
    return _PairLine("microstrip", (1.0, 1.0, 1.0), _coat(mask)).block()


def _coat(mask: dict | None) -> tuple[float, float, float | None] | None:
    """``{thickness_mm, epsilon_r[, over_laminate_mm]}`` as a :class:`_PairLine`
    takes it; ``None`` (bare copper) stays ``None``."""
    if not mask:
        return None
    base = mask.get("over_laminate_mm")
    return (float(mask["thickness_mm"]), float(mask["epsilon_r"]),
            None if base is None else float(base))


def microstrip_pair_masked_modes(width_mm: float, gap_mm: float, height_mm: float,
                                 thickness_mm: float, eps_r: float, mask: dict) -> dict:
    """A surface section's two impedances under a declared solder mask.

    ``mask`` is ``{thickness_mm, epsilon_r[, over_laminate_mm]}``. Returns
    ``z0e_masked_ohm`` / ``z0o_masked_ohm``, or both ``None`` with
    ``mask_status`` and ``mask_reason`` when the mask is outside what the mask
    model was validated on."""
    tm, em = float(mask["thickness_mm"]), float(mask["epsilon_r"])
    base = mask.get("over_laminate_mm")
    bad = mask_out_of_range(thickness_mm, tm, em, base)
    if not bad:
        try:
            odd, even = microstrip_pair_mask_ratio(
                width_mm, gap_mm, height_mm, thickness_mm, eps_r, tm, em, base)
        except ValueError as exc:
            bad = [str(exc)]
    if bad:
        return {"z0e_masked_ohm": None, "z0o_masked_ohm": None,
                "mask_status": "outside_model_range", "mask_reason": "; ".join(bad)}
    z0o, z0e = microstrip_pair(width_mm, gap_mm, height_mm, thickness_mm, eps_r)
    return {"z0e_masked_ohm": round(z0e * even, 3), "z0o_masked_ohm": round(z0o * odd, 3)}


def _pair_newton(line: _PairLine, z0e: float, z0o: float) -> tuple[float, float, float]:
    """``(width, gap, residual)``: Newton on ``ln Z0e``, ``ln Z0o`` against
    ``ln width``, ``ln gap`` (an impedance is close to linear in the logarithm
    of a dimension), with a finite-difference Jacobian. The residual is the
    larger relative miss of the two impedances at the returned point."""
    def miss(u: float, v: float) -> tuple[float, float]:
        odd, even = line.z(math.exp(u), math.exp(v))
        return math.log(even / z0e), math.log(odd / z0o)

    h = line.near
    lo_w, hi_w = math.log(h * 1e-3), math.log(h * 200.0)
    lo_s, hi_s = math.log(h * 1e-4), math.log(h * 100.0)
    u = math.log(solve_monotone(line.single, math.sqrt(z0e * z0o), h * 1e-3, h * 200.0))
    v = math.log(0.5 * h)
    step = 1e-4
    r = miss(u, v)
    for _ in range(_PAIR_MAX_ITER):
        if max(abs(r[0]), abs(r[1])) < _PAIR_TOL:
            break
        ru, rv = miss(u + step, v), miss(u, v + step)
        a, b = (ru[0] - r[0]) / step, (rv[0] - r[0]) / step
        c, d = (ru[1] - r[1]) / step, (rv[1] - r[1]) / step
        det = a * d - b * c
        if det == 0.0:
            break
        du = max(-1.0, min(1.0, -(d * r[0] - b * r[1]) / det))
        dv = max(-1.0, min(1.0, -(a * r[1] - c * r[0]) / det))
        u = max(lo_w, min(hi_w, u + du))
        v = max(lo_s, min(hi_s, v + dv))
        r = miss(u, v)
    return math.exp(u), math.exp(v), max(abs(r[0]), abs(r[1]))


def _pair_at_gap_floor(line: _PairLine, z0e: float, z0o: float, gap: float) -> dict | None:
    """The tightest section the board can carry: the gap at its floor, the
    width that keeps ``sqrt(Z0e Z0o)``. ``None`` outside the model's range."""
    single = math.sqrt(z0e * z0o)

    def level(w: float) -> float:
        odd, even = line.z(w, gap)
        return math.sqrt(odd * even)

    # Bracketed round the single line of that level: the pair's width is
    # within a few percent of it, and a 40 h bracket end costs seconds.
    near = solve_monotone(line.single, single, line.near * 1e-3, line.near * 200.0)
    width = round(solve_monotone(level, single, near / 3.0, near * 3.0), _PAIR_ROUND)
    if width <= 0.0 or line.bad(width, gap):
        return None
    odd, even = line.z(width, gap)
    return {"width_mm": width, "gap_mm": gap, "z0e_ohm": round(even, 2),
            "z0o_ohm": round(odd, 2),
            "coupling_k": round((even - odd) / (even + odd), 4)}


def _pair_refused(record: dict, status: str, reason: str, **extra) -> dict:
    return {**record, "feasible": False, "status": status, "reason": reason,
            "width_mm": None, "gap_mm": None, **extra}


def _pair_judged(line: _PairLine, record: dict, target: tuple[float, float],
                 drawn: tuple[float, float], floors: tuple[float, float]) -> dict:
    """The verdict on a solved ``(width, gap)`` for ``target`` = (Z0e, Z0o):
    the floors first (with the range as a caveat on the estimate), then the
    model's range, else solved."""
    (z0e_ohm, z0o_ohm), (width, gap) = target, drawn
    min_width_mm, min_gap_mm = floors
    need = {"required_width_mm": width, "required_gap_mm": gap}
    bad = (line.bad(width, gap) if min(width, gap) > 0.0
           else ["a required dimension is under 1 um"])
    estimate = f" ({'; '.join(bad)}, so the needed dimensions are an estimate)" if bad else ""
    want = f"Z0e {z0e_ohm:.2f} / Z0o {z0o_ohm:.2f} ohm"
    if gap < min_gap_mm - 1e-9:
        floor = _pair_at_gap_floor(line, z0e_ohm, z0o_ohm, min_gap_mm)
        reason = (f"{want} needs a {gap:g} mm gap (at {width:g} mm wide), below "
                  f"the {min_gap_mm:g} mm clearance floor")
        if floor is not None:
            reason += (f"; at the floor the pair reaches Z0e {floor['z0e_ohm']:g} / "
                       f"Z0o {floor['z0o_ohm']:g} ohm (k = {floor['coupling_k']:g})")
        return _pair_refused(record, "below_clearance_floor", reason + estimate, **need,
                             at_gap_floor=floor)
    if width < min_width_mm - 1e-9:
        return _pair_refused(record, "below_width_floor", (
            f"{want} needs {width:g} mm traces (at a {gap:g} mm gap), below the "
            f"{min_width_mm:g} mm track floor") + estimate, **need)
    if bad:
        return _pair_refused(record, "outside_model_range", (
            f"{want} would be about {width:g} mm wide at a {gap:g} mm gap, but "
            f"{'; '.join(bad)} for {line.model}"), reasons=bad, **need)
    got = line.modes(width, gap)
    return {**record, "feasible": True, "status": "solved",
            "width_mm": width, "gap_mm": gap,
            "achieved_z0e_ohm": round(got["z0e_ohm"], 3),
            "achieved_z0o_ohm": round(got["z0o_ohm"], 3),
            "z0e_error_pct": round(100.0 * (got["z0e_ohm"] / z0e_ohm - 1.0), 3),
            "z0o_error_pct": round(100.0 * (got["z0o_ohm"] / z0o_ohm - 1.0), 3),
            "eps_eff_even": round(got["eps_eff_even"], 4),
            "eps_eff_odd": round(got["eps_eff_odd"], 4)}


def _solve_pair(line: _PairLine, z0e_ohm: float, z0o_ohm: float,
                min_width_mm: float, min_gap_mm: float) -> dict:
    record = {"z0e_ohm": round(z0e_ohm, 3), "z0o_ohm": round(z0o_ohm, 3),
              "width_floor_mm": min_width_mm, "gap_floor_mm": min_gap_mm,
              "model": line.block()}
    if not z0e_ohm > z0o_ohm > 0.0:
        return _pair_refused(record, "unreachable",
                             "an edge-coupled pair has Z0e > Z0o > 0")
    bad = line.bad(None)
    if bad:
        return _pair_refused(record, "outside_model_range",
                             f"the {line.name} cannot be solved here: {'; '.join(bad)}",
                             reasons=bad)
    exact_w, exact_s, miss = _pair_newton(line, z0e_ohm, z0o_ohm)
    if miss > _PAIR_GOOD_ENOUGH:
        return _pair_refused(record, "unreachable", (
            f"no width and gap give Z0e {z0e_ohm:.2f} / Z0o {z0o_ohm:.2f} ohm on "
            f"{line.on}"))
    return _pair_judged(line, record, (z0e_ohm, z0o_ohm),
                        (round(exact_w, _PAIR_ROUND), round(exact_s, _PAIR_ROUND)),
                        (min_width_mm, min_gap_mm))


def solve_microstrip_pair(z0e_ohm: float, z0o_ohm: float, height_mm: float,
                          thickness_mm: float, eps_r: float, *, min_width_mm: float,
                          min_gap_mm: float, mask: dict | None = None) -> dict:
    """The edge-coupled microstrip section with the required mode impedances.

    With ``mask`` (``{thickness_mm, epsilon_r[, over_laminate_mm]}``, SR-3497)
    the section is solved UNDER that conformal coat: the targets are met by
    the masked mode impedances (:func:`microstrip_pair_mask_ratio` on the bare
    figures), ``achieved_*`` and both ``eps_eff_*`` are the masked ones
    (:func:`microstrip_pair_mask_eps_eff`), ``model.basis`` is ``"masked"``,
    and a mask outside :data:`MASK_LIMITS` is ``outside_model_range``. The
    floors and every other refusal are the bare solve's. Several times the
    bare solve's cost: 0.9 s against 0.12 s for a section on 1.53 mm (the
    coat's boundary-element solves at every evaluation).

    Solved: ``status: "solved"``, ``feasible: True``, ``width_mm`` / ``gap_mm``
    (1 um), and what the model reads for exactly those dimensions —
    ``achieved_z0e_ohm``, ``achieved_z0o_ohm``, ``eps_eff_even``,
    ``eps_eff_odd`` and the two ``*_error_pct``.

    Refused: ``feasible: False``, ``width_mm`` and ``gap_mm`` ``None``, a
    ``reason``, and ``status`` one of ``below_clearance_floor`` (with
    ``required_gap_mm``, ``required_width_mm`` and ``at_gap_floor``: the
    tightest section the board can carry), ``below_width_floor``,
    ``outside_model_range`` (``reasons``) or ``unreachable``. The required
    dimensions of a refusal are the model's own reading and may lie outside
    its validated range; the reason says so when they do.

    About 20 model evaluations (Newton with a finite-difference Jacobian).
    """
    return _solve_pair(_PairLine("microstrip", (height_mm, thickness_mm, eps_r),
                                 _coat(mask)),
                       z0e_ohm, z0o_ohm, min_width_mm, min_gap_mm)


def solve_stripline_pair(z0e_ohm: float, z0o_ohm: float, h1_mm: float, h2_mm: float,
                         thickness_mm: float, eps_r1: float, eps_r2: float, *,
                         min_width_mm: float, min_gap_mm: float) -> dict:
    """The edge-coupled inner-layer section with the required mode impedances
    (SR-3156): :func:`solve_microstrip_pair` on :func:`offset_stripline_pair`,
    with the same record and the same refusals. ``h1`` / ``h2`` and
    ``eps_r1`` / ``eps_r2`` are the dielectric on either side of the trace, as
    :func:`offset_stripline` takes them."""
    return _solve_pair(_PairLine("stripline", (h1_mm, h2_mm, thickness_mm, eps_r1, eps_r2)),
                       z0e_ohm, z0o_ohm, min_width_mm, min_gap_mm)
