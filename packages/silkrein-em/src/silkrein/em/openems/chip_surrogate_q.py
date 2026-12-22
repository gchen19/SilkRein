"""Issue SR-2270 — the chip-antenna surrogate's Q knobs, and the dip-width
observable they are ranked on.

Behind the vendor tee the SR-2223/SR-2251 surrogate (rig ``2251-v1``, εr_block
33.846 on the 2450AT18 EVB) reached −0.22 dB in band and the ideal L-section
tuned exactly for Z_port(2450) −1.32 dB with 0 MHz of −10 dB bandwidth: the
raw dip only TOUCHES −6.0 dB (0.04 MHz wide) and is 29.8 MHz wide at −3 dB,
where the real chip holds ≥ 9.5 dB over 100 MHz. That is the surrogate's Q —
two coupled meander layers of one-cell (0.30 mm) strip in a LOSSLESS block,
launched through a slot on the chip body's edge — not the vendor's values
(``design/openems_584_chip_matching_2026-10-26.md`` §3).

Three knobs, every one a recorded parameter whose default IS the SR-2223 rig,
read out of a solve's ``params`` by :func:`surrogate_knobs`:

* ``tan_d_block`` — the ceramic's loss tangent; the block becomes a
  constant-κ material pinned at f0, the substrate's own model (SR-593):
  :func:`block_kappa`, :func:`block_material`, :func:`block_loss_model`.
* ``strip_width_mm`` — the meander conductor width (limb, connector, riser,
  inter-layer square); the gap between limbs stays one cell, so the pitch is
  ``strip + cell`` and a wider strip holds fewer limbs.
* ``gcpw_gap_mm`` — the feed slot in the top plane; ``None`` keeps the
  package rule (slot edges on the chip body): :func:`resolve_gcpw_gap`.

:func:`s11_dip_width` reads the raw port's dip width at a level off the
retained sweep — ``raw_dip_6db`` / ``raw_dip_3db`` on every solve result —
which is the number the Q ladder in
``design/openems_2270_chip_surrogate_q_2026-10-29.md`` ranks on;
:func:`series_q` is the SR-2223 Bode–Fano estimate from the reactance slope
(moved here from :mod:`.chip_antenna`, unchanged).
"""
from __future__ import annotations

import math

import numpy as np

from .ifa_tune import VERDICT_MESH_RES_FINE_MM

__all__ = [
    "BLOCK_TAN_D",
    "DIP_LEVEL_DB",
    "SURROGATE_KNOBS",
    "block_kappa",
    "block_loss_model",
    "block_material",
    "resolve_gcpw_gap",
    "s11_dip_width",
    "series_q",
    "surrogate_knobs",
]

#: The knobs and their defaults — the SR-2223 rig exactly: a lossless block, a
#: one-cell meander strip, the slot on the chip body's edge (``None`` = the
#: package rule). A solve carries the three in ``params`` so a record says
#: what it was fitted on.
SURROGATE_KNOBS = ("tan_d_block", "strip_width_mm", "gcpw_gap_mm",
                   "layers", "top_plate_mm",                                   # SR-2325 topology
                   "feed_width_mm", "ground_side_gap_mm", "ground_under_block")  # SR-2363 coupling
BLOCK_TAN_D = 0.0
#: One mesh cell: the narrowest strip and the gap between limbs.
CELL_MM = VERDICT_MESH_RES_FINE_MM
#: The raw dip's width is read at this level: −6 dB is where a 25 MHz-wide
#: dip and a 100 MHz-wide one are both measurable on a port that never
#: reaches −10 dB un-tuned.
DIP_LEVEL_DB = -6.0
#: The fallback slot when the trace is wider than the package.
_GCPW_GAP_FALLBACK_MM = 0.3


def surrogate_knobs(params: dict, width_max: float) -> tuple:
    """``(strip_width_mm, gcpw_gap_mm or None, tan_d_block)`` out of ``params``,
    validated: the strip is one cell to the package width, the gap ``None``
    (the package rule) or positive, tan δ ≥ 0."""
    sw = float(params.get("strip_width_mm") or CELL_MM)
    if not (CELL_MM - 1e-9 <= sw <= width_max + 1e-9):
        msg = (f"strip_width_mm must be in [{CELL_MM}, {width_max}] (one mesh "
               f"cell to the package width), got {sw}")
        raise ValueError(msg)
    gap = params.get("gcpw_gap_mm")
    if gap is not None:
        gap = float(gap)
        if not gap > 0:
            msg = f"gcpw_gap_mm must be positive (or absent for the package rule), got {gap}"
            raise ValueError(msg)
    tan_d = float(params.get("tan_d_block") or BLOCK_TAN_D)
    if tan_d < 0:
        msg = f"tan_d_block must be >= 0, got {tan_d}"
        raise ValueError(msg)
    return sw, gap, tan_d


def resolve_gcpw_gap(knob: float | None, package_width_mm: float, trace_width_mm: float) -> float:
    """The feed slot: the knob when given, else the package rule — slot edges
    ON the chip body's edges (``(package width − trace width) / 2``, the
    sliver reason in :mod:`.chip_antenna`), falling back to 0.3 mm when the
    trace is wider than the package."""
    if knob is not None:
        return float(knob)
    if package_width_mm > trace_width_mm + 0.1:
        return (package_width_mm - trace_width_mm) / 2.0
    return _GCPW_GAP_FALLBACK_MM


def block_kappa(eps_r: float, tan_d: float, f_eval_hz: float) -> float:
    """The lossy block's conductivity, the constant-κ model the substrate
    uses (SR-593): ``κ = 2π f_eval ε0 εr tan δ`` — exact at ``f_eval_hz``, tan δ
    rolling as 1/f away from it. 0 for a lossless block."""
    from .debye import _EPS0
    if not (tan_d and tan_d > 0):
        return 0.0
    return 2.0 * math.pi * float(f_eval_hz) * _EPS0 * float(eps_r) * float(tan_d)


def block_material(csx, lay: dict, f_eval_hz: float):
    """The block as a CSXCAD material: lossless, or constant-κ at ``f_eval_hz``
    when the layout carries ``tan_d_block > 0``."""
    eps_r = float(lay["eps_r_block"])
    kappa = block_kappa(eps_r, lay.get("tan_d_block") or 0.0, f_eval_hz)
    if kappa > 0:
        return csx.AddMaterial("chip_block", epsilon=eps_r, kappa=kappa)
    return csx.AddMaterial("chip_block", epsilon=eps_r)


def block_loss_model(lay: dict, f0: float) -> dict:
    """The block's entry in ``loss_model``: lossless, or the constant-κ tan δ
    it carries and the κ that realises it at f0."""
    tan_d = float(lay.get("tan_d_block") or 0.0)
    out = {"eps_r": lay["eps_r_block"], "tan_delta": tan_d, "lossless": tan_d <= 0}
    if tan_d > 0:
        out.update({"dielectric_model": "constant_kappa", "f_eval_hz": f0,
                    "kappa_s_per_m": block_kappa(lay["eps_r_block"], tan_d, f0),
                    "caveat": ("constant_kappa holds κ fixed, so the block's tan δ rolls "
                               "as 1/f away from f0 — the same model as the substrate")})
    return out


def series_q(sweep: tuple, resonance: dict) -> dict:
    """The series resonance's Q from the reactance slope, and the −10 dB
    bandwidth the element COULD have once matched (single-tuned Bode–Fano
    estimate, ``f/Q × (S−1)/√S`` at VSWR 1.925).

    Why: the un-tuned surrogate's measured ``bw_10db_hz`` is zero by
    construction (R ≈ 2.6 Ω at resonance on the EVB), so a bandwidth DELTA
    between two boards has to come from a match-independent number. This is
    the one antenna engineers compare; it is still comparative here.
    """
    f, re_z, im_z = sweep
    f_res = float(resonance.get("f_res_hz") or 0.0)
    if f_res <= 0 or not str(resonance.get("f_res_from", "")).startswith("im_z"):
        return {"q_series": None, "bw_potential_10db_hz": None}
    k = int(np.argmin(np.abs(f - f_res)))
    k0, k1 = max(0, k - 2), min(f.size - 1, k + 2)
    slope = (im_z[k1] - im_z[k0]) / (f[k1] - f[k0])
    r = max(float(re_z[k]), 1e-3)
    if slope <= 0:
        return {"q_series": None, "bw_potential_10db_hz": None}
    q = f_res * slope / (2.0 * r)
    return {"q_series": round(float(q), 2),
            "bw_potential_10db_hz": round(float(f_res / q * 0.6675), 1)}


def _runs(below: np.ndarray) -> list:
    runs, k = [], 0
    while k < below.size:
        if below[k]:
            j = k
            while j + 1 < below.size and below[j + 1]:
                j += 1
            runs.append((k, j))
            k = j + 1
        else:
            k += 1
    return runs


def s11_dip_width(f_hz, re_z_ohm, im_z_ohm, *, level_db: float = DIP_LEVEL_DB,
                  near_hz: float | None = None, z0_ohm: float = 50.0) -> dict:
    """The width of the |S11| dip at ``level_db`` on a swept port impedance:
    the contiguous run of samples at or below the level that holds the
    sample nearest ``near_hz`` (else the deepest sample), its crossings
    interpolated linearly. ``width_hz`` is 0 when nothing reaches the level.
    Returns ``{level_db, width_hz, lo_hz, hi_hz, min_db, f_min_hz, z_at_lo_ohm,
    z_at_hi_ohm}`` with the impedances read at the run's end samples."""
    f = np.asarray(f_hz, dtype=float)
    z = np.asarray(re_z_ohm, dtype=float) + 1j * np.asarray(im_z_ohm, dtype=float)
    g = np.abs((z - z0_ohm) / (z + z0_ohm))
    s = 20.0 * np.log10(np.maximum(g, 1e-12))
    below = s <= level_db
    k_near = int(np.argmin(np.abs(f - near_hz))) if near_hz else int(np.argmin(s))
    out = {"level_db": float(level_db), "width_hz": 0.0, "lo_hz": None, "hi_hz": None,
           "min_db": None, "f_min_hz": None, "z_at_lo_ohm": None, "z_at_hi_ohm": None}
    if not below.any():
        k = int(np.argmin(s))
        out.update({"min_db": round(float(s[k]), 2), "f_min_hz": float(f[k])})
        return out
    runs = _runs(below)
    hold = [r for r in runs if r[0] <= k_near <= r[1]]
    a, b = (hold[0] if hold
            else min(runs, key=lambda r: abs(0.5 * (f[r[0]] + f[r[1]]) - f[k_near])))

    def cross(i_out: int, i_in: int) -> float:
        if i_out < 0 or i_out >= f.size:
            return float(f[i_in])
        d = s[i_in] - s[i_out]
        t = (level_db - s[i_out]) / d if abs(d) > 1e-12 else 0.0
        return float(f[i_out] + t * (f[i_in] - f[i_out]))

    lo, hi = cross(a - 1, a), cross(b + 1, b)
    kmin = a + int(np.argmin(s[a:b + 1]))
    out.update({
        "width_hz": round(hi - lo, 1), "lo_hz": round(lo, 1), "hi_hz": round(hi, 1),
        "min_db": round(float(s[kmin]), 2), "f_min_hz": float(f[kmin]),
        "z_at_lo_ohm": [round(float(z[a].real), 2), round(float(z[a].imag), 2)],
        "z_at_hi_ohm": [round(float(z[b].real), 2), round(float(z[b].imag), 2)],
    })
    return out
