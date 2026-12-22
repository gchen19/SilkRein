"""SR-3393 — frequency-dependent effective permittivity of microstrip, for the
distributed-element VERIFICATION cascade only.

The line models that size copper here are quasi-static (``line_models``:
``NOT_MODELLED`` lists dispersion). A quasi-static ``eps_eff`` is the f → 0
limit; on a laminate that is thick for the frequency it is 1-2 % low, so a
response computed from it sits higher in frequency than the board does. This
module is the frequency law that takes a static ``eps_eff`` to the one at
``f``. It does not compute a static value and it does not size anything: the
user's decision on SR-3393 is option 2, *the cascade reports with it, the copper
is unchanged*.

Models (closed form, fitted by their authors to a spectral-domain solver):

* single line — Kirschning & Jansen, "Accurate model for effective dielectric
  constant of microstrip with validity up to millimetre-wave frequencies",
  Electronics Letters 18 (6), 1982, pp. 272-273;
* edge-coupled pair, even and odd mode — Kirschning & Jansen, "Accurate
  wide-range design equations for the frequency-dependent characteristic of
  parallel coupled microstrip lines", IEEE Trans. MTT-32 (1), 1984, pp. 83-90
  (corrections: MTT-33 (3), 1985, p. 288).

Each is ``eps_eff(f) = eps_r − (eps_r − eps_eff(0)) / (1 + F(f))`` with
``F(0) = 0`` and ``F → ∞`` with ``f``, so it starts at the static value and
tends to ``eps_r``. The frequency enters as ``fn = f[GHz] · h[mm]`` (the papers
use GHz·cm; the constants here are the GHz·mm ones, as in the Qucs technical
papers and scikit-rf). With the gap wide the pair's two laws both become the
single line's.

**Validity** (:data:`LIMITS`, the ranges the authors state for these fits):
``0.1 ≤ w/h ≤ 10``, ``0.1 ≤ s/h ≤ 10``, ``1 ≤ eps_r ≤ 18`` and
``f·h ≤ 25 GHz·mm`` for the pair; ``0.1 ≤ w/h ≤ 100``, ``1 ≤ eps_r ≤ 20`` and
``f·h ≤ 39 GHz·mm`` (``h/λ0 ≤ 0.13``) for the single line. Outside them the
functions raise :class:`DispersionRangeError`; :func:`pair_out_of_range` and
:func:`single_out_of_range` say why, in words, without raising. Nothing here
extrapolates.

**Not modelled:** the dispersion of the characteristic impedances (the same
papers give it; the cascade keeps the static ``Z0e`` / ``Z0o``), strip
thickness in the frequency law (the fits are for a zero-thickness strip; the
static value handed in carries whatever its own model carries), loss and
roughness, and a solder mask.
"""
from __future__ import annotations

import math

import numpy as np

__all__ = ["LIMITS", "PAIR_MODEL", "SINGLE_MODEL", "DispersionRangeError",
           "basis_warning", "cascade_report", "model_block", "pair_eps_eff",
           "pair_out_of_range", "single_eps_eff", "single_out_of_range"]

SINGLE_MODEL = "Kirschning-Jansen 1982 microstrip dispersion"
PAIR_MODEL = "Kirschning-Jansen 1984 coupled-microstrip dispersion"

#: ``ratio: (low, high)`` per model — the ranges the authors state. ``u`` is
#: w/h, ``g`` is s/h, ``fn_ghz_mm`` is f·h.
LIMITS: dict[str, dict[str, tuple[float, float]]] = {
    SINGLE_MODEL: {"u": (0.1, 100.0), "eps_r": (1.0, 20.0),
                   "fn_ghz_mm": (0.0, 39.0)},
    PAIR_MODEL: {"u": (0.1, 10.0), "g": (0.1, 10.0), "eps_r": (1.0, 18.0),
                 "fn_ghz_mm": (0.0, 25.0)},
}

_LABEL = {"u": "w/h", "g": "s/h", "eps_r": "eps_r", "fn_ghz_mm": "f·h (GHz·mm)"}


class DispersionRangeError(ValueError):
    """The cross-section or frequency is outside the dispersion fit's range.
    ``reasons`` is what :func:`pair_out_of_range` would have said."""

    def __init__(self, reasons: list[str], model: str):
        super().__init__(f"{'; '.join(reasons)} for {model}")
        self.reasons, self.model = list(reasons), model


def _fn(f_hz, height_mm: float):
    return np.asarray(f_hz, dtype=float) / 1e9 * height_mm


def _range_misses(model: str, values: dict[str, float]) -> list[str]:
    if any(not math.isfinite(v) for v in values.values()):
        return ["a dimension, dielectric constant or frequency is not finite"]
    bad = []
    for name, value in values.items():
        lo, hi = LIMITS[model][name]
        if not lo - 1e-9 <= value <= hi + 1e-9:
            bad.append(f"{_LABEL[name]} = {value:.3g} is outside {lo:g}..{hi:g}")
    return bad


def _static_misses(eps_static: float, eps_r: float) -> list[str]:
    if not 1.0 - 1e-9 <= eps_static <= eps_r + 1e-9:
        return [(f"static eps_eff = {eps_static:.4g} is not within 1..eps_r "
                 f"({eps_r:g})")]
    return []


def single_out_of_range(width_mm: float, height_mm: float, eps_r: float,
                        f_max_hz: float) -> list[str]:
    """What puts a single line outside :data:`SINGLE_MODEL`, in words; ``[]``
    means inside. ``f_max_hz`` is the highest frequency it will be asked for."""
    if min(width_mm, height_mm) <= 0.0 or f_max_hz < 0.0:
        return ["a dimension is not positive or the frequency is negative"]
    return _range_misses(SINGLE_MODEL, {
        "u": width_mm / height_mm, "eps_r": eps_r,
        "fn_ghz_mm": float(np.max(_fn(f_max_hz, height_mm)))})


def pair_out_of_range(width_mm: float, gap_mm: float, height_mm: float,
                      eps_r: float, f_max_hz: float) -> list[str]:
    """What puts an edge-coupled pair outside :data:`PAIR_MODEL`, in words;
    ``[]`` means inside. ``f_max_hz`` is the highest frequency it will be asked
    for."""
    if min(width_mm, gap_mm, height_mm) <= 0.0 or f_max_hz < 0.0:
        return ["a dimension is not positive or the frequency is negative"]
    return _range_misses(PAIR_MODEL, {
        "u": width_mm / height_mm, "g": gap_mm / height_mm, "eps_r": eps_r,
        "fn_ghz_mm": float(np.max(_fn(f_max_hz, height_mm)))})


def _p1_p4(fn, u: float, eps_r: float):
    """The four terms the single line and both pair modes share."""
    p1 = (0.27488 + (0.6315 + 0.525 / (1.0 + 0.0157 * fn) ** 20) * u
          - 0.065683 * math.exp(-8.7513 * u))
    p2 = 0.33622 * (1.0 - math.exp(-0.03442 * eps_r))
    p3 = 0.0363 * math.exp(-4.6 * u) * (1.0 - np.exp(-((fn / 38.7) ** 4.97)))
    p4 = 1.0 + 2.751 * (1.0 - math.exp(-((eps_r / 15.916) ** 8)))
    return p1, p2, p3, p4


def _apply(eps_static: float, eps_r: float, big_f):
    return eps_r - (eps_r - eps_static) / (1.0 + big_f)


def single_eps_eff(eps_static: float, f_hz, width_mm: float, height_mm: float,
                   eps_r: float):
    """``eps_eff`` of a single microstrip at ``f_hz`` (scalar or array) from
    its static value (:data:`SINGLE_MODEL`). Raises
    :class:`DispersionRangeError` outside :data:`LIMITS`."""
    f_top = float(np.max(np.asarray(f_hz, dtype=float)))
    bad = (single_out_of_range(width_mm, height_mm, eps_r, f_top)
           or _static_misses(eps_static, eps_r))
    if bad:
        raise DispersionRangeError(bad, SINGLE_MODEL)
    fn = _fn(f_hz, height_mm)
    p1, p2, p3, p4 = _p1_p4(fn, width_mm / height_mm, eps_r)
    return _apply(eps_static, eps_r,
                  p1 * p2 * ((0.1844 + p3 * p4) * fn) ** 1.5763)


def _even_f(fn, u: float, g: float, eps_r: float):
    p1, p2, p3, p4 = _p1_p4(fn, u, eps_r)
    p5 = 0.334 * math.exp(-3.3 * (eps_r / 15.0) ** 3) + 0.746
    p6 = p5 * np.exp(-((fn / 18.0) ** 0.368))
    p7 = 1.0 + 4.069 * p6 * g ** 0.479 * math.exp(
        -1.347 * g ** 0.595 - 0.17 * g ** 2.5)
    return p1 * p2 * ((p3 * p4 + 0.1844 * p7) * fn) ** 1.5763


def _odd_f(fn, u: float, g: float, eps_r: float):
    p1, p2, p3, p4 = _p1_p4(fn, u, eps_r)
    p8 = 0.7168 * (1.0 + 1.076 / (1.0 + 0.0576 * (eps_r - 1.0)))
    p9 = (p8 - 0.7913 * (1.0 - np.exp(-((fn / 20.0) ** 1.424)))
          * math.atan(2.481 * (eps_r / 8.0) ** 0.946))
    p10 = 0.242 * (eps_r - 1.0) ** 0.55
    p11 = 0.6366 * (np.exp(-0.3401 * fn) - 1.0) * math.atan(
        1.263 * (u / 3.0) ** 1.629)
    p12 = p9 + (1.0 - p9) / (1.0 + 1.183 * u ** 1.376)
    p13 = 1.695 * p10 / (0.414 + 1.605 * p10)
    p14 = 0.8928 + 0.1072 * (1.0 - np.exp(-0.42 * (fn / 20.0) ** 3.215))
    p15 = np.abs(1.0 - 0.8928 * (1.0 + p11) * p12
                 * math.exp(-p13 * g ** 1.092) / p14)
    return p1 * p2 * ((p3 * p4 + 0.1844) * fn * p15) ** 1.5763


def pair_eps_eff(eps_static_even: float, eps_static_odd: float, f_hz,
                 width_mm: float, gap_mm: float, height_mm: float,
                 eps_r: float) -> tuple:
    """``(eps_eff_even, eps_eff_odd)`` of an edge-coupled microstrip pair at
    ``f_hz`` (scalar or array) from the two static values
    (:data:`PAIR_MODEL`). Raises :class:`DispersionRangeError` outside
    :data:`LIMITS`."""
    f_top = float(np.max(np.asarray(f_hz, dtype=float)))
    bad = (pair_out_of_range(width_mm, gap_mm, height_mm, eps_r, f_top)
           or _static_misses(eps_static_even, eps_r)
           or _static_misses(eps_static_odd, eps_r))
    if bad:
        raise DispersionRangeError(bad, PAIR_MODEL)
    fn = _fn(f_hz, height_mm)
    u, g = width_mm / height_mm, gap_mm / height_mm
    return (_apply(eps_static_even, eps_r, _even_f(fn, u, g, eps_r)),
            _apply(eps_static_odd, eps_r, _odd_f(fn, u, g, eps_r)))


def model_block() -> dict:
    """The pair model's name, its validated ranges and what it leaves out, for
    a result to carry."""
    return {
        "model": PAIR_MODEL,
        "validated_range": {_LABEL[k]: list(v)
                            for k, v in LIMITS[PAIR_MODEL].items()},
        "not_modelled": [
            "dispersion of Z0e and Z0o (the static impedances are kept)",
            "strip thickness in the frequency law (a zero-thickness fit)",
            "loss, roughness and a solder mask",
        ],
    }


def cascade_report(sections: list[dict], su: dict, f, f0: float,
                   cascade) -> dict:
    """The bandpass ``verification`` block (SR-3393, option 2).
    ``cascade(modes)`` is the caller's graded cascade of the emitted
    ``sections`` over ``f``: ``modes[i]`` is section i's ``(eps_eff_even,
    eps_eff_odd)`` over ``f``, ``None`` means each section's static pair. Only
    the report reads this model; nothing here sizes copper.

    The top-level figures are the dispersive ones and ``eps_eff_basis`` says
    so; ``quasi_static`` is the same cascade on the static values (what the
    block reported before SR-3393), and ``dispersion`` names the model, its
    range and each section's two permittivities at ``f0``. When a section or
    the top of the sweep is outside the model's range nothing is extrapolated:
    the top-level figures are the quasi-static ones, ``eps_eff_basis`` is
    ``"quasi_static"`` and ``dispersion`` carries ``applied: False``,
    ``status: "outside_model_range"`` and the ``reasons``."""
    static = cascade(None)
    h, er = su["height_mm"], su["eps_r"]
    f_top = float(f[-1])
    where: dict[str, list[str]] = {}
    for i, s in enumerate(sections, 1):
        for why in pair_out_of_range(s["width_mm"], s["gap_mm"], h, er, f_top):
            where.setdefault(why, []).append(str(i))
    reasons = [f"section{'s' if len(at) > 1 else ''} {', '.join(at)}: {why}"
               for why, at in where.items()]
    block = {**model_block(), "swept_to_hz": f_top}
    if reasons:
        return {**static, "eps_eff_basis": "quasi_static",
                "dispersion": {"applied": False,
                               "status": "outside_model_range",
                               "reasons": reasons, **block},
                "quasi_static": static}

    def modes(s: dict, at):
        return pair_eps_eff(s["eps_eff_even"], s["eps_eff_odd"], at,
                            s["width_mm"], s["gap_mm"], h, er)

    at_f0 = [modes(s, f0) for s in sections]
    return {**cascade([modes(s, f) for s in sections]),
            "eps_eff_basis": "dispersive",
            "dispersion": {"applied": True, **block, "sections": [
                {"eps_eff_even_at_f0": round(float(ee), 4),
                 "eps_eff_odd_at_f0": round(float(eo), 4)}
                for ee, eo in at_f0]},
            "quasi_static": static}


def basis_warning(verification: dict) -> str:
    """What a bandpass result says about the basis of its ``verification``."""
    disp = verification["dispersion"]
    if disp["applied"]:
        return ("verification is the cascade of the emitted sections with each "
                f"mode's eps_eff taken to frequency ({disp['model']}); "
                "the lengths are sized on the static eps_eff, so the reported "
                "centre sits below f0 by what dispersion costs — "
                "verification.quasi_static is the same cascade without it")
    return ("verification is QUASI-STATIC: the dispersion model "
            f"({disp['model']}) does not cover this filter "
            f"({'; '.join(disp['reasons'])}), and nothing is extrapolated — "
            "the built filter's centre sits lower than reported")
