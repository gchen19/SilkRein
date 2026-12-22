"""A lossy PCB transmission line as an ngspice RLGC ladder — SR-2633.

ngspice has no frequency-dependent W element, and its ``LTRA`` / ``TXL``
lines take one constant R and G, so neither carries skin effect (R ∝ √f)
nor dielectric loss (G ∝ f). This module builds the line as ``N`` lumped
sections, each

    series:  R_dc  +  Σ_k (R_k ∥ L_k)  +  L
    shunt:   C     +  Σ_k (R_k — C_k)

where the parallel R-L cells are fitted so that the series resistance
follows ``R_dc + R_s·√f`` and the series R-C branches so that the shunt
conductance follows ``2πf·C·tanδ``, both over ``[f_lo, f_hi]`` on a
log grid. The per-unit-length values come from the line's ``Z0`` /
``εeff`` (``L = Z0·√εeff/c``, ``C = √εeff/(Z0·c)``), the copper's
resistivity and the trace width / thickness, and the laminate's tanδ.

What the fit is held to is :func:`alpha_closed_form` — the low-loss
attenuation ``α = R(f)/(2·Z0) + G(f)·Z0/2`` — through an ngspice AC run of
the very ladder the transient uses (:func:`ac_attenuation`).

Not modelled: the return conductor's resistance (the reference plane is
lossless), surface roughness, and the dispersion of εr (the Kramers-Kronig
partner of tanδ) beyond what the fitted branches imply.
"""
from __future__ import annotations

import math

MU0 = 4e-7 * math.pi
C0_M_PER_S = 299_792_458.0
RHO_CU = 1.72e-8          # Ω·m at 20 °C

#: Fit band and density. 3 cells per decade keeps the ripple of the fitted
#: R(f), G(f) under ~2 % between the grid points.
F_LO_HZ = 1e6
F_HI_HZ = 50e9
CELLS_PER_DECADE = 3


def per_metre(*, z0_ohm: float, eps_eff: float, width_mm: float,
              thickness_mm: float, tan_d: float,
              rho: float = RHO_CU) -> dict:
    """Per-metre L, C, R_dc, the skin coefficient ``R_s`` (Ω/m/√Hz) and
    tanδ."""
    v = C0_M_PER_S / math.sqrt(eps_eff)
    w, t = width_mm * 1e-3, thickness_mm * 1e-3
    return {
        "l": z0_ohm / v, "c": 1.0 / (z0_ohm * v),
        "r_dc": rho / (w * t),
        # surface resistance √(π f μ0 ρ) over the strip width
        "k_skin": math.sqrt(math.pi * MU0 * rho) / w,
        "tan_d": tan_d, "z0": z0_ohm, "eps_eff": eps_eff, "v": v,
    }


def r_of_f(p: dict, f: float) -> float:
    """Series resistance per metre: DC below the skin onset, √f above."""
    return math.hypot(p["r_dc"], p["k_skin"] * math.sqrt(f))


def g_of_f(p: dict, f: float) -> float:
    return 2.0 * math.pi * f * p["c"] * p["tan_d"]


def alpha_closed_form(p: dict, f: float) -> dict:
    """Low-loss attenuation (Np/m and dB/m), conductor and dielectric."""
    a_c = r_of_f(p, f) / (2.0 * p["z0"])
    a_d = g_of_f(p, f) * p["z0"] / 2.0
    return {"np_per_m": a_c + a_d, "db_per_m": 8.685889638 * (a_c + a_d),
            "conductor_db_per_m": 8.685889638 * a_c,
            "dielectric_db_per_m": 8.685889638 * a_d}


def _corners() -> list[float]:
    n = round(math.log10(F_HI_HZ / F_LO_HZ) * CELLS_PER_DECADE) + 1
    return [F_LO_HZ * (F_HI_HZ / F_LO_HZ) ** (i / (n - 1)) for i in range(n)]


def _nnls(a: list[list[float]], b: list[float]) -> list[float]:
    """Non-negative least squares (projected Gauss-Seidel; the systems here
    are small and well scaled)."""
    n = len(a[0])
    x = [0.0] * n
    ata = [[sum(r[i] * r[j] for r in a) for j in range(n)] for i in range(n)]
    atb = [sum(r[i] * bi for r, bi in zip(a, b, strict=True))
           for i in range(n)]
    for _ in range(4000):
        moved = 0.0
        for i in range(n):
            if ata[i][i] <= 0:
                continue
            s = atb[i] - sum(ata[i][j] * x[j] for j in range(n) if j != i)
            new = max(0.0, s / ata[i][i])
            moved = max(moved, abs(new - x[i]))
            x[i] = new
        if moved < 1e-14 * (1 + max(x)):
            break
    return x


def fit_cells(p: dict) -> dict:
    """Fitted skin cells ``[(R_k, L_k)]`` and dielectric branches
    ``[(R_k, C_k)]`` per metre, plus the fit's worst relative error."""
    fk = _corners()
    fs = [F_LO_HZ * (F_HI_HZ / F_LO_HZ) ** (i / 200) for i in range(201)]

    def shape(f: float, f0: float) -> float:
        x = (f / f0) ** 2
        return x / (1.0 + x)

    a = [[shape(f, f0) for f0 in fk] for f in fs]
    # weight rows by 1/target so the fit is relative, not absolute
    skin_t = [r_of_f(p, f) - p["r_dc"] for f in fs]
    die_t = [g_of_f(p, f) for f in fs]

    def weighted(target):
        rows, rhs = [], []
        for row, tv in zip(a, target, strict=True):
            w = 1.0 / max(tv, 1e-30)
            rows.append([w * c for c in row])
            rhs.append(1.0)
        return rows, rhs

    r_k = _nnls(*weighted(skin_t))
    g_k = _nnls(*weighted(die_t)) if p["tan_d"] > 0 else [0.0] * len(fk)

    def worst(coef, target):
        err = 0.0
        for row, tv in zip(a, target, strict=True):
            got = sum(c * x for c, x in zip(row, coef, strict=True))
            if tv > 0:
                err = max(err, abs(got - tv) / tv)
        return err

    skin = [(r, r / (2 * math.pi * f0)) for r, f0 in zip(r_k, fk, strict=True)
            if r > 0]
    # branch k: Re Y = g_k·shape(f, f_k) with τ_k = 1/(2π f_k): C_k = g_k τ_k
    die = [(1.0 / g, g / (2 * math.pi * f0))
           for g, f0 in zip(g_k, fk, strict=True) if g > 0]
    # f-band-midpoint (geometric) skin fit: report where it is checked
    fit_band = [f for f in fs if 10e6 <= f <= 20e9]
    idx = [fs.index(f) for f in fit_band]
    return {
        "skin": skin, "dielectric": die,
        "skin_fit_worst_rel": worst(r_k, skin_t) if skin_t else 0.0,
        "dielectric_fit_worst_rel": (
            max(abs(sum(a[i][j] * g_k[j] for j in range(len(fk)))
                    - die_t[i]) / die_t[i] for i in idx)
            if p["tan_d"] > 0 else 0.0),
        "band_hz": [F_LO_HZ, F_HI_HZ],
    }


def sections_for(delay_s: float, rise_s: float) -> int:
    """Enough sections that each is ≤ 1/10 of the fastest edge in delay."""
    n = math.ceil(delay_s / max(rise_s / 10.0, 1e-15))
    return max(20, min(n, 600))


def c_main_for(p: dict, fit: dict, f_ref: float) -> float:
    """The frequency-flat shunt C that, with the dielectric branches'
    own capacitance (``C_k`` below their corner), totals ``C`` at
    ``f_ref`` — so Z0 and the delay are the stated ones there."""
    extra = sum(c / (1.0 + (f_ref * 2 * math.pi * r * c) ** 2)
                for r, c in fit["dielectric"])
    return p["c"] - extra


def ladder_lines(prefix: str, n_in: str, n_out: str, *, p: dict,
                 length_m: float, sections: int, lossless: bool = False,
                 f_ref: float = 1e9) -> list[str]:
    """ngspice elements for the line from ``n_in`` to ``n_out``."""
    fit = None if lossless else fit_cells(p)
    dx = length_m / sections
    out: list[str] = []
    c_main = c_main_for(p, fit, f_ref) if fit else p["c"]
    node = n_in
    for s in range(sections):
        tag = f"{prefix}{s}"
        nxt = n_out if s == sections - 1 else f"{prefix}n{s}"
        cur = node
        if not lossless:
            out.append(f"R{tag}dc {cur} {tag}a {p['r_dc'] * dx:.9g}")
            cur = f"{tag}a"
            for k, (r, ind) in enumerate(fit["skin"]):
                out.append(f"R{tag}s{k} {cur} {tag}s{k} {r * dx:.9g}")
                out.append(f"L{tag}s{k} {cur} {tag}s{k} {ind * dx:.9g}")
                cur = f"{tag}s{k}"
        out.append(f"L{tag} {cur} {nxt} {p['l'] * dx:.9g}")
        out.append(f"C{tag} {nxt} 0 {c_main * dx:.9g}" if not lossless
                   else f"C{tag} {nxt} 0 {p['c'] * dx:.9g}")
        if not lossless:
            for k, (r, c) in enumerate(fit["dielectric"]):
                out.append(f"R{tag}d{k} {nxt} {tag}d{k} {r / dx:.9g}")
                out.append(f"C{tag}d{k} {tag}d{k} 0 {c * dx:.9g}")
        node = nxt
    return out
