"""Prototype math: Butterworth / Chebyshev g-values, Bessel poles, low-pass poles, required order;
the supported family / kind / topology enums.

Split out of :mod:`filter_synthesis` (SR-1681); re-exported there.
"""
from __future__ import annotations

import math

import numpy as np

# --- prototype math -----------------------------------------------------------


def butterworth_g(n: int) -> list:
    """Butterworth lowpass prototype g-values g_1..g_n (g_0 = g_{n+1} = 1)."""
    if n < 1:
        raise ValueError("order must be >= 1")
    return [2.0 * math.sin((2 * k - 1) * math.pi / (2 * n)) for k in range(1, n + 1)]


def chebyshev_g(n: int, ripple_db: float) -> tuple:
    """Chebyshev prototype: ``(g_values, g_load)``.

    Matthaei/Young/Jones closed form. ``g_load`` is 1 for odd n and
    coth²(β/4) for even n (unequal termination).
    """
    if n < 1:
        raise ValueError("order must be >= 1")
    if ripple_db <= 0:
        raise ValueError("chebyshev needs ripple_db > 0")
    beta = math.log(1.0 / math.tanh(ripple_db / 17.37))
    gamma = math.sinh(beta / (2 * n))
    a = [math.sin((2 * k - 1) * math.pi / (2 * n)) for k in range(1, n + 1)]
    b = [gamma ** 2 + math.sin(k * math.pi / n) ** 2 for k in range(1, n + 1)]
    g = [2 * a[0] / gamma]
    for k in range(2, n + 1):
        g.append(4 * a[k - 2] * a[k - 1] / (b[k - 2] * g[k - 2]))
    g_load = 1.0 if n % 2 == 1 else 1.0 / math.tanh(beta / 4.0) ** 2
    return g, g_load


def _bessel_poles(n: int) -> list:
    """Poles of the nth-order Bessel lowpass, normalized to −3 dB at ω=1.

    Roots of the reverse Bessel polynomial θ_n(s) (coefficients exact from
    the factorial formula), scaled so |H(jω)| = 1/√2 at ω = 1 (bisection —
    deterministic, no tables).
    """
    # θ_n(s) = Σ c_k s^k, c_k = (2n−k)! / (2^{n−k} k! (n−k)!)
    coeffs = [
        math.factorial(2 * n - k)
        / (2 ** (n - k) * math.factorial(k) * math.factorial(n - k))
        for k in range(n + 1)
    ]
    poly = np.array(coeffs[::-1], dtype=float)  # highest power first
    poles = np.roots(poly)
    c0 = coeffs[0]

    def mag2(w: float) -> float:
        return (c0 / abs(np.polyval(poly, 1j * w))) ** 2

    lo, hi = 1e-3, 1e3
    for _ in range(200):
        mid = math.sqrt(lo * hi)
        if mag2(mid) > 0.5:
            lo = mid
        else:
            hi = mid
    w3 = math.sqrt(lo * hi)
    return list(poles / w3)


def lowpass_poles(family: str, n: int, ripple_db: float = 0.5) -> list:
    """Normalized lowpass poles for the active (cascade) path.

    Butterworth/Bessel: −3 dB at ω=1. Chebyshev: ripple-band edge at ω=1.
    Returns one pole per conjugate pair (ascending Q) plus the real pole
    (last) for odd n.
    """
    if family == "butterworth":
        poles = [
            complex(-math.sin((2 * k - 1) * math.pi / (2 * n)),
                    math.cos((2 * k - 1) * math.pi / (2 * n)))
            for k in range(1, n + 1)
        ]
    elif family == "chebyshev":
        eps = math.sqrt(10 ** (ripple_db / 10.0) - 1.0)
        a = math.asinh(1.0 / eps) / n
        poles = []
        for k in range(1, n + 1):
            theta = (2 * k - 1) * math.pi / (2 * n)
            poles.append(complex(-math.sinh(a) * math.sin(theta),
                                 math.cosh(a) * math.cos(theta)))
    elif family == "bessel":
        poles = _bessel_poles(n)
    else:
        raise ValueError(f"unknown family {family!r}")
    pairs = [p for p in poles if p.imag > 1e-9]
    real = [p for p in poles if abs(p.imag) <= 1e-9]
    pairs.sort(key=lambda p: abs(p) / (2 * abs(p.real)))  # ascending Q
    return pairs + [complex(p.real, 0.0) for p in real]


def required_order(
    family: str,
    passband_hz: float,
    stopband_hz: float,
    stopband_atten_db: float,
    ripple_db: float = 0.5,
) -> int:
    """Minimum order to reach ``stopband_atten_db`` at ``stopband_hz``.

    ``passband_hz`` is the cutoff (−3 dB for butterworth/bessel, ripple edge
    for chebyshev). For bessel the butterworth estimate is used (its
    stopband is shallower — the verifier reports the honest number).
    """
    if stopband_hz <= passband_hz:
        raise ValueError("stopband_hz must be above the passband edge")
    ws = stopband_hz / passband_hz
    if family == "chebyshev":
        eps = math.sqrt(10 ** (ripple_db / 10.0) - 1.0)
        num = math.acosh(math.sqrt(10 ** (stopband_atten_db / 10.0) - 1.0) / eps)
        return max(1, math.ceil(num / math.acosh(ws)))
    num = math.log10(10 ** (stopband_atten_db / 10.0) - 1.0)
    return max(1, math.ceil(num / (2 * math.log10(ws))))
_FAMILIES = ("butterworth", "chebyshev", "bessel")


# --- top-level ------------------------------------------------------------------

_KINDS = ("lowpass", "highpass", "bandpass", "bandstop")
_TOPOLOGIES = ("passive_lc", "sallen_key", "mfb", "rc")
