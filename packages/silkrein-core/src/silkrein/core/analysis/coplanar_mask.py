"""A grounded coplanar trace: the bare line (SR-3331) and the line under a
declared solder mask (SR-3304).

Both are a 2-D boundary-element solve of the cross-section, on the machinery
of :mod:`.line_models` (the conformal coat of SR-3120): the trace, the grounded
copper either side of it and the laminate surface in the slot are panelled —
with a coat, the outside of the coat too; the plane under the laminate is in
the kernel. Each is read from its own solve, impedance and effective
permittivity both; neither is a ratio on the other.

* :func:`coplanar_bare` is the bare-copper figure every reader and every width
  solve takes (``tline.coplanar_z0`` / ``coplanar_eps_eff``). It replaced a
  conformal-mapping closed form with a thickness correction that read
  -16..+30 % (Z0) and -70..+11 % (eps_eff) from the 2-D finite-difference
  oracle on the catalog outer layers (``tests/_fd_line_oracle.py`` with
  ``coplanar=``); the solve is within 1.3 % / 1.1 % there
  (:data:`BARE_ACCURACY_PCT`).
* :func:`coplanar_masked` is the coated line, within 1.2 % / 0.5 % there
  (:data:`ACCURACY_PCT`).

The two are one model on two sets of panels (the coat sizes the coated
line's), so a masked row and the bare row beside it are comparable to the
solve's own scatter. MEASURED on 4,908 coated sections (the catalog grid under
each fab's mask and 10-40 um x dk 3.3-4.2; the corner boards under four
coats): the masked impedance is below the bare one on every one of them (by
0.6-20 % on the catalog) and the masked permittivity above, and masked / bare
is within 0.7 % (Z0) and 1.2 % (eps_eff) of the oracle's own mask effect on
the catalog, 1.2 % and 2.3 % on the corner boards. That order is measured,
not built in: a coat that changes the line by less than that scatter (a
dielectric constant near 1) can read either side of the bare figure. A
coated / bare ratio on one set of panels, carried by :func:`coplanar_bare`,
was measured too and is worse on every count (masked eps_eff 1.7 % from the
oracle on the catalog instead of 0.5 %).

Cost: 5-15 ms per bare cross-section, about 15 ms per coated one (dense
solves of 100-400 unknowns, held to one BLAS thread), cached.
"""
from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from . import line_models as _lm

COPLANAR_MODEL = "grounded_coplanar_bem"
COPLANAR_MASK_MODEL = "coplanar_conformal_mask_bem"

#: The span the masked figure was compared with the 2-D solver on. ``w`` the
#: trace, ``s`` the slot either side, ``h`` the laminate, ``t`` the copper,
#: ``mask`` the coat over the copper. Below ``s/mask`` = 2 the slot is filled
#: to the top of the coat (covered down to 0.7). The coat itself is held to
#: :data:`.line_models.MASK_LIMITS` as well. Outside: no masked figure
#: (:func:`out_of_range`), never an unvalidated one.
LIMITS: dict[str, tuple[float, float]] = {
    "w/h": (0.02, 50.0), "s/h": (0.02, 100.0), "s/w": (0.025, 80.0),
    "t/h": (0.005, 1.2), "t/s": (0.0025, 1.0), "t/w": (0.0025, 1.0),
    "eps_r": (1.0, 10.2), "s/mask": (0.7, math.inf)}
#: Worst deviation of the masked figure from the 2-D solver over
#: :data:`LIMITS`, percent: of Z0, and of the effective permittivity (a delay
#: carries half of the latter). Set AFTER the measurement, from its result:
#:
#: * 3,840 cross-sections on the 9 distinct catalog outer layers (widths
#:   0.09-1.2 mm, to 3 mm on the 2-layer boards; slots from each fab's
#:   clearance floor to 4 h; each fab's own mask and 10 / 20 / 40 um x dk
#:   3.3 / 3.8 / 4.2): Z0 +0.14..+1.13 %, eps_eff -0.29..+0.46 % at the
#:   oracle's default mesh; +0.14..+0.64 % and -0.24..+0.42 % with its cells
#:   halved (the oracle moves toward this solve as it refines);
#: * 2,880 corner boards (h 0.06-3.2 mm, w 0.075-3 mm, s 0.075-6 mm, 0.5-2 oz,
#:   eps_r 2.2-10.2, coats across :data:`.line_models.MASK_LIMITS`): Z0
#:   -0.25..+1.97 %, eps_eff -1.91..+1.39 % (-0.37..+1.43 %, -1.72..+1.49 %
#:   with the cells halved). The worst are 2 oz traces as tall as they are
#:   wide on an eps_r 10.2 laminate.
#:
#: No point of either sweep is outside the stated figure, so no part of the
#: swept grid had to be refused. The sweeps were run once, from scratch
#: scripts; ``tests/test_coplanar_mask*_3304.py`` hold a subset that includes
#: the worst points of each.
ACCURACY_PCT = {"z0": 2.5, "eps_eff": 2.5}

#: The span the BARE figure was compared with the 2-D solver on (SR-3331):
#: :data:`LIMITS` without the coat. Outside it a reader refuses
#: (``OutsideModelRange``) — a slot 100 h wide is a microstrip, and copper of
#: no thickness has no wall for the slot's field to end on.
BARE_LIMITS: dict[str, tuple[float, float]] = {
    name: span for name, span in LIMITS.items() if name != "s/mask"}
#: Worst deviation of the bare figure from the 2-D solver over
#: :data:`BARE_LIMITS`, percent, as :data:`ACCURACY_PCT`. The figure was fixed
#: BEFORE the measurement (the masked solve's own); measured against the
#: oracle at its default mesh:
#:
#: * 414 bare cross-sections on the 9 distinct catalog outer layers (widths
#:   0.09-1.2 mm, to 3 mm on the 2-layer boards; slots from each fab's
#:   clearance floor to 4 h): Z0 +0.04..+1.27 %, eps_eff -1.02..+0.92 %
#:   (-0.11..+0.95 % and -0.99..+1.00 % with the oracle's cells halved);
#: * 199 corner boards (h 0.06-3.2 mm, w 0.075-3 mm, s 0.075-6 mm, 0.5-2 oz,
#:   eps_r 2.2 and 10.2, and the ends of each ratio): Z0 -0.27..+2.24 %,
#:   eps_eff -2.19..+1.53 % (-0.42..+1.46 %, -1.87..+1.65 % with the cells
#:   halved). The worst are 2 oz traces as tall as they are wide on an
#:   eps_r 10.2 laminate, where the oracle's default mesh is itself 1.7 % from
#:   its own limit and moves toward this solve as it refines.
#:
#: The sweeps were run once, from scratch scripts;
#: ``tests/test_coplanar_bare_3331.py`` holds a subset with the worst points.
BARE_ACCURACY_PCT = {"z0": 2.5, "eps_eff": 2.5}

#: Copper beside the trace is panelled this far past the slot, in units of
#: ``h + w + 2 s``.
_REACH = 6.0
#: The bare line's finest panel is ``min(t, s / 4)`` over this. No coat sizes
#: its panels, so the figure is set by convergence of the solve itself: from
#: 12 to 48 the worst corner board moves 0.6 % (toward the refined oracle),
#: from 48 to 96 under 0.1 %.
_BARE_FINE = 48.0


_NOT_POSITIVE = "a dimension or dielectric constant is not positive"


def _outside(ratios: dict[str, float]) -> list[str]:
    return [f"{name} = {value:.3g} is outside {lo:g}..{hi:g}"
            for name, value in ratios.items()
            for lo, hi in [LIMITS[name]] if not lo - 1e-9 <= value <= hi + 1e-9]


def _bare_ratios(width_mm: float, gap_mm: float, height_mm: float, thickness_mm: float,
                 eps_r: float) -> dict[str, float]:
    return {"w/h": width_mm / height_mm, "s/h": gap_mm / height_mm,
            "s/w": gap_mm / width_mm, "t/h": thickness_mm / height_mm,
            "t/s": thickness_mm / gap_mm, "t/w": thickness_mm / width_mm, "eps_r": eps_r}


def bare_out_of_range(width_mm: float, gap_mm: float, height_mm: float,
                      thickness_mm: float, eps_r: float) -> list[str]:
    """What puts a BARE coplanar cross-section outside :data:`BARE_LIMITS`, in
    words; ``[]`` = inside."""
    if min(width_mm, gap_mm, height_mm, thickness_mm, eps_r) <= 0.0:
        return [_NOT_POSITIVE]
    return _outside(_bare_ratios(width_mm, gap_mm, height_mm, thickness_mm, eps_r))


def out_of_range(width_mm: float, gap_mm: float, height_mm: float, thickness_mm: float,
                 eps_r: float, mask_mm: float, mask_eps_r: float,
                 mask_base_mm: float | None = None) -> list[str]:
    """What puts a coated coplanar cross-section outside what the solve was
    compared on, in words; ``[]`` = inside. The coat's own limits
    (:func:`.line_models.mask_out_of_range`) are included."""
    if min(width_mm, gap_mm, height_mm, thickness_mm, eps_r, mask_mm, mask_eps_r) <= 0.0:
        return [_NOT_POSITIVE]
    ratios = _bare_ratios(width_mm, gap_mm, height_mm, thickness_mm, eps_r)
    return (_outside({**ratios, "s/mask": gap_mm / mask_mm})
            + _lm.mask_out_of_range(thickness_mm, mask_mm, mask_eps_r, mask_base_mm))


class _Section(_lm._Boundary):
    """:class:`.line_models._Boundary` with a potential per conductor panel:
    the trace at 1 V, the copper beside it at 0 V."""

    def __init__(self) -> None:
        super().__init__()
        self.volts: list[float] = []

    def metal(self, nodes: np.ndarray, at: float, eps: float, volts: float, *,
              vertical: bool = False) -> None:
        self.add(nodes, at, vertical=vertical, eps=eps)
        self.volts += [volts] * (len(self.start) - len(self.volts))

    def interface(self, nodes: np.ndarray, at: float, between: tuple[float, float], *,
                  vertical: bool = False) -> None:
        self.add(nodes, at, vertical=vertical, between=between)
        self.volts += [0.0] * (len(self.start) - len(self.volts))

    def trace_capacitance(self) -> float:
        """C / eps0 of the half trace at 1 V (the charge on its own panels)."""
        start, end = np.array(self.start), np.array(self.end)
        normal, eps, jump = np.array(self.normal), np.array(self.eps), np.array(self.jump)
        volts = np.array(self.volts)
        g, gx, gy = _lm._over_ground(0.5 * (start + end), start, end, 1)
        metal = eps > 0.0
        flux = 4.0 * math.pi * np.diag(jump) - normal[:, :1] * gx - normal[:, 1:] * gy
        system = np.where(metal[:, None], g, flux)
        s = _lm._solve_on_one_thread(system, np.where(metal, 4.0 * math.pi * volts, 0.0))
        length = np.hypot(*(end - start).T)
        return float((eps * s * length)[volts > 0.0].sum())


def _section(a: float, s: float, h: float, t: float, eps_r: float, mask: float | None,
             eps_mask: float, base: float, n_w: int) -> _Section:
    """Half of the cross-section (x >= 0; x = 0 is its symmetry plane): the
    trace over ``0..a``, a slot ``s`` wide, grounded copper from there on, all
    under the coat. ``eps_mask == 1`` is bare copper on the same conductor
    panels; a slot no wider than twice the coat is filled to the top of it.
    ``mask=None`` is the bare line on panels of its own, which no coat sizes:
    the copper and the laminate surface in the slot."""
    run = _lm._run
    bare = mask is None
    fine = min(t, 0.25 * s) / _BARE_FINE if bare else min(t, mask, base, 0.25 * s) / 3.0
    eps_mask = 1.0 if bare else eps_mask
    g0 = a + s
    far = g0 + _REACH * (h + 2.0 * (a + s))
    across = a * np.sin(0.5 * np.pi * np.arange(n_w + 1) / n_w)
    # (a wall that is tall against the trace or the slot takes more panels:
    # four of them left a trace as tall as it is wide 4 % out in eps_eff)
    n_t = int(min(16, max(4, math.ceil(8.0 * t / min(a, s)))))
    up = h + t * 0.5 * (1.0 - np.cos(np.pi * np.arange(n_t + 1) / n_t))
    beside = run(g0, far, fine / 2.0, both=False)
    out = _Section()
    out.metal(across, h, eps_r, 1.0)
    out.metal(across, h + t, eps_mask, 1.0)
    out.metal(up, a, eps_mask, 1.0, vertical=True)
    out.metal(beside, h, eps_r, 0.0)
    out.metal(beside, h + t, eps_mask, 0.0)
    out.metal(up, g0, eps_mask, 0.0, vertical=True)
    out.metal(up, far, 1.0, 0.0, vertical=True)
    out.interface(run(a, g0, fine / 2.0, both=True), h, (eps_r, eps_mask))
    if bare:
        return out
    air = (eps_mask, 1.0)
    top, ledge = h + t + mask, h + base
    if s > 2.0 * mask:
        out.interface(run(a + mask, g0 - mask, fine, both=True), ledge, air)
        wall = run(ledge, top, fine, both=True)
        out.interface(wall, a + mask, air, vertical=True)
        out.interface(wall, g0 - mask, (1.0, eps_mask), vertical=True)
        out.interface(np.r_[across, run(a, a + mask, fine, both=True)[1:]], top, air)
        out.interface(np.r_[run(g0 - mask, g0, fine, both=True)[:-1], beside], top, air)
    else:
        out.interface(np.r_[across, run(a, g0, fine, both=True)[1:-1], beside], top, air)
    return out


@lru_cache(maxsize=8192)
def _capacitance(a: float, s: float, h: float, t: float, eps_r: float,
                 mask: float | None, eps_mask: float, base: float) -> float:
    """C / eps0 of the whole trace. The conductor panels depend on the geometry
    only, so the coated line, the bare one (``eps_mask = 1``) and the line in
    air (``eps_r = eps_mask = 1``) are solved on one discretisation.
    ``mask=None``: the bare line on its own panels (:func:`coplanar_bare`)."""
    n_w = int(min(48, max(8, math.ceil(2.0 * a / min(h, s)),
                          0 if mask is None else math.ceil(0.25 * math.pi * a / mask))))
    return 2.0 * _section(a, s, h, t, eps_r, mask, eps_mask, base, n_w).trace_capacitance()


def _checked(width_mm: float, gap_mm: float, height_mm: float, thickness_mm: float,
             eps_r: float, mask_mm: float, mask_eps_r: float,
             mask_base_mm: float | None) -> tuple[float, ...]:
    base = _lm._checked_coat(width_mm, height_mm, thickness_mm, eps_r, mask_mm,
                             mask_eps_r, mask_base_mm, gap_mm)
    return (0.5 * width_mm, gap_mm, height_mm, thickness_mm, eps_r, mask_mm,
            mask_eps_r, base)


def coplanar_bare(width_mm: float, gap_mm: float, height_mm: float,
                  thickness_mm: float, eps_r: float) -> tuple[float, float]:
    """``(Z0 ohm, eps_eff)`` of a bare grounded coplanar trace: ``gap_mm`` is
    the slot each side, ``height_mm`` the laminate down to the plane. Not
    range-checked (:func:`bare_out_of_range`); raises ``ValueError`` for a
    dimension that is not positive, copper of no thickness included."""
    if min(width_mm, gap_mm, height_mm, thickness_mm) <= 0.0 or eps_r < 1.0:
        msg = "coplanar dimensions must be positive and eps_r >= 1"
        raise ValueError(msg)
    section = (0.5 * width_mm, gap_mm, height_mm, thickness_mm)
    with_laminate = _capacitance(*section, eps_r, None, 1.0, 0.0)
    in_air = _capacitance(*section, 1.0, None, 1.0, 0.0)
    return _lm._z_from_charge(in_air, with_laminate / in_air), with_laminate / in_air


def coplanar_masked(width_mm: float, gap_mm: float, height_mm: float,
                    thickness_mm: float, eps_r: float, mask_mm: float,
                    mask_eps_r: float, mask_base_mm: float | None = None
                    ) -> tuple[float, float]:
    """``(Z0 ohm, eps_eff)`` of a grounded coplanar trace under a conformal
    solder mask: ``gap_mm`` is the slot each side, ``mask_mm`` the coat over
    the copper (tops and the walls facing the slot), ``mask_base_mm`` the coat
    over the laminate in the slot (``None``: the same thickness). Not
    range-checked (:func:`out_of_range`); raises ``ValueError`` for a coat the
    panels cannot be laid on, as the microstrip mask solve does."""
    a, s, h, t, er, mask, em, base = _checked(width_mm, gap_mm, height_mm, thickness_mm,
                                              eps_r, mask_mm, mask_eps_r, mask_base_mm)
    coated = _capacitance(a, s, h, t, er, mask, em, base)
    in_air = _capacitance(a, s, h, t, 1.0, mask, 1.0, base)
    return _lm._z_from_charge(in_air, coated / in_air), coated / in_air


def coplanar_bare_solve(width_mm: float, gap_mm: float, height_mm: float,
                        thickness_mm: float, eps_r: float, mask_mm: float,
                        mask_base_mm: float | None = None) -> tuple[float, float]:
    """``(Z0 ohm, eps_eff)`` of the COATED solve with the coat replaced by
    air: the bare-copper line on the panels of :func:`coplanar_masked`, which
    is what the masked figure tends to as the coat thins. The bare figure a
    reader reports is :func:`coplanar_bare`, on panels no coat sizes; the two
    differ by the solve's scatter (under 1 % at the catalog points the tests
    hold)."""
    return coplanar_masked(width_mm, gap_mm, height_mm, thickness_mm, eps_r, mask_mm,
                           1.0, mask_base_mm)


def _width_bracket(gap_mm: float, height_mm: float, thickness_mm: float
                   ) -> tuple[float, float]:
    """The widths :data:`LIMITS` allows beside a slot (``lo >= hi``: none)."""
    lo = max(LIMITS["w/h"][0] * height_mm, gap_mm / LIMITS["s/w"][1],
             thickness_mm / LIMITS["t/w"][1])
    hi = min(LIMITS["w/h"][1] * height_mm, gap_mm / LIMITS["s/w"][0],
             thickness_mm / LIMITS["t/w"][0])
    return lo * (1.0 + 1e-9), hi * (1.0 - 1e-9)


def _gap_bracket(width_mm: float, height_mm: float, thickness_mm: float
                 ) -> tuple[float, float]:
    """The slots :data:`LIMITS` allows beside a trace (``lo >= hi``: none)."""
    lo = max(LIMITS["s/h"][0] * height_mm, LIMITS["s/w"][0] * width_mm,
             thickness_mm / LIMITS["t/s"][1])
    hi = min(LIMITS["s/h"][1] * height_mm, LIMITS["s/w"][1] * width_mm,
             thickness_mm / LIMITS["t/s"][0])
    return lo * (1.0 + 1e-9), hi * (1.0 - 1e-9)


def _solved(z0, target_ohm: float, lo: float, hi: float) -> float | None:
    """The ``x`` in ``lo..hi`` where ``z0(x)`` (monotone) is ``target_ohm``, or
    ``None`` when the bracket ends short of it. ``z0`` is a field solve whose
    panel counts step with ``x``, so the hit is held to 0.1 %, not to the
    last digit."""
    x = _lm.solve_monotone(z0, target_ohm, lo, hi, tol=1e-6)
    return x if abs(z0(x) / target_ohm - 1.0) < 1e-3 else None


def solve_bare_width(target_ohm: float, gap_mm: float, height_mm: float,
                     thickness_mm: float, eps_r: float) -> float | None:
    """The trace width (mm) whose BARE impedance is ``target_ohm`` at a fixed
    slot, or ``None`` when no width inside :data:`BARE_LIMITS` gives it. Z0
    falls with the width."""
    rest = (gap_mm, height_mm, thickness_mm, eps_r)
    if min(target_ohm, *rest) <= 0.0:
        return None
    lo, hi = _width_bracket(gap_mm, height_mm, thickness_mm)
    if lo >= hi or bare_out_of_range(lo, *rest) or bare_out_of_range(hi, *rest):
        return None
    return _solved(lambda w: coplanar_bare(w, *rest)[0], target_ohm, lo, hi)


def solve_bare_gap(target_ohm: float, width_mm: float, height_mm: float,
                   thickness_mm: float, eps_r: float) -> float | None:
    """The slot (mm, each side) at which a trace of ``width_mm`` reads
    ``target_ohm`` bare, or ``None`` when no slot inside :data:`BARE_LIMITS`
    gives it. Z0 rises with the slot."""
    rest = (height_mm, thickness_mm, eps_r)
    if min(target_ohm, width_mm, *rest) <= 0.0:
        return None
    lo, hi = _gap_bracket(width_mm, height_mm, thickness_mm)
    if (lo >= hi or bare_out_of_range(width_mm, lo, *rest)
            or bare_out_of_range(width_mm, hi, *rest)):
        return None
    return _solved(lambda s: coplanar_bare(width_mm, s, *rest)[0], target_ohm, lo, hi)


def bare_model_block() -> dict:
    """What a report says about the bare coplanar figure: the model's name,
    its stated accuracy and the :data:`BARE_LIMITS` it is valid in."""
    return {"model": COPLANAR_MODEL, "accuracy_pct": dict(BARE_ACCURACY_PCT),
            "valid_for": {k: list(v) for k, v in BARE_LIMITS.items()}}


def solve_masked_width(target_ohm: float, gap_mm: float, height_mm: float,
                       thickness_mm: float, eps_r: float, mask_mm: float,
                       mask_eps_r: float, mask_base_mm: float | None = None
                       ) -> float | None:
    """The trace width (mm) whose MASKED impedance is ``target_ohm`` at a fixed
    slot, or ``None`` when no width inside :data:`LIMITS` gives it (the slot or
    the coat is itself outside, or the target is beyond the widths the limits
    allow). Z0 falls with the width."""
    rest = (gap_mm, height_mm, thickness_mm, eps_r, mask_mm, mask_eps_r, mask_base_mm)
    if min(target_ohm, *rest[:6]) <= 0.0:
        return None
    lo, hi = _width_bracket(gap_mm, height_mm, thickness_mm)
    if lo >= hi or out_of_range(lo, *rest) or out_of_range(hi, *rest):
        return None
    return _solved(lambda w: coplanar_masked(w, *rest)[0], target_ohm, lo, hi)
