"""Active biquad stage design: RC, Sallen-Key, MFB, Geffe band-pass pairs, ideal biquad response.

Split out of :mod:`filter_synthesis` (SR-1681); re-exported there.
"""
from __future__ import annotations

import math

import numpy as np
from silkroute.analysis.authoring.filter_synth_values import (
    snap_e_series,
)

# --- active biquad stage design -----------------------------------------------


def _rc_stage(kind: str, w0: float, e_r: str, e_c: str,
              r_target: float = 1.0e4) -> dict:
    c = snap_e_series(1.0 / (w0 * r_target), e_c)
    r = snap_e_series(1.0 / (w0 * c), e_r)
    return {"type": f"rc_{kind}", "components": {"R1": r, "C1": c},
            "f0_hz": 1.0 / (r * c) / (2 * math.pi), "q": None}


def _snap_cap_at_least(target: float, floor: float, e_c: str) -> float:
    """Snap ``target`` to ``e_c``, bumping up until it stays >= ``floor``."""
    c = snap_e_series(target, e_c)
    while c < floor:
        c = snap_e_series(c * 1.35, e_c)
    return c


def _sallen_key_lp(w0: float, q: float, e_r: str, e_c: str,
                   r_target: float = 1.0e4) -> dict:
    c2 = snap_e_series(1.0 / (w0 * r_target * 2 * q), e_c)
    c1 = _snap_cap_at_least(4 * q * q * c2 * 1.12, 4 * q * q * c2, e_c)
    ssum = 1.0 / (q * w0 * c2)              # R1 + R2
    prod = 1.0 / (w0 ** 2 * c1 * c2)        # R1 · R2
    root = math.sqrt(max(ssum ** 2 - 4 * prod, 0.0))
    r1 = snap_e_series((ssum - root) / 2, e_r)
    r2 = snap_e_series((ssum + root) / 2, e_r)
    achieved_w0 = 1.0 / math.sqrt(r1 * r2 * c1 * c2)
    achieved_q = math.sqrt(r1 * r2 * c1 * c2) / (c2 * (r1 + r2))
    return {"type": "sallen_key_lp",
            "components": {"R1": r1, "R2": r2, "C1": c1, "C2": c2},
            "f0_hz": achieved_w0 / (2 * math.pi), "q": achieved_q}


def _sallen_key_hp(w0: float, q: float, e_r: str, e_c: str,
                   r_target: float = 1.0e4) -> dict:
    c = snap_e_series(1.0 / (w0 * r_target), e_c)
    r1 = snap_e_series(1.0 / (2 * q * w0 * c), e_r)
    r2 = snap_e_series(2 * q / (w0 * c), e_r)
    achieved_w0 = 1.0 / (c * math.sqrt(r1 * r2))
    achieved_q = math.sqrt(r2 / r1) / 2.0
    return {"type": "sallen_key_hp",
            "components": {"C1": c, "C2": c, "R1": r1, "R2": r2},
            "f0_hz": achieved_w0 / (2 * math.pi), "q": achieved_q}


def _mfb_lp(w0: float, q: float, gain: float, e_r: str, e_c: str,
            r_target: float = 1.0e4) -> dict:
    h0 = abs(gain) if gain else 1.0
    c2 = snap_e_series(1.0 / (w0 * r_target * 2 * q * (1 + h0)), e_c)
    floor = 4 * q * q * (1 + h0) * c2
    c1 = _snap_cap_at_least(floor * 1.12, floor, e_c)
    a_sum = 1.0 / (q * w0 * c2)             # R2 + (1+H0)·R3
    prod = 1.0 / (w0 ** 2 * c1 * c2)        # R2 · R3
    root = math.sqrt(max(a_sum ** 2 - 4 * (1 + h0) * prod, 0.0))
    r3 = (a_sum - root) / (2 * (1 + h0))
    r2 = prod / r3
    r1 = snap_e_series(r2 / h0, e_r)
    r2 = snap_e_series(r2, e_r)
    r3 = snap_e_series(r3, e_r)
    achieved_w0 = 1.0 / math.sqrt(r2 * r3 * c1 * c2)
    achieved_q = 1.0 / (achieved_w0 * c2 * (r2 + r3 + r2 * r3 / r1))
    return {"type": "mfb_lp",
            "components": {"R1": r1, "R2": r2, "R3": r3, "C1": c1, "C2": c2},
            "f0_hz": achieved_w0 / (2 * math.pi), "q": achieved_q,
            "gain": r2 / r1}


def _mfb_bp(w0: float, q: float, gain: float, e_r: str, e_c: str,
            r_target: float = 1.0e4) -> dict:
    h0 = abs(gain) if gain else 1.0
    if h0 >= 2 * q * q:
        h0 = q * q  # keep R3 realizable (needs H0 < 2Q²)
    c = snap_e_series(q / (w0 * r_target), e_c)
    r2 = snap_e_series(2 * q / (w0 * c), e_r)
    r1 = snap_e_series(r2 / (2 * h0), e_r)
    r3 = snap_e_series(1.0 / (c * w0 * (2 * q - h0 / q)), e_r)
    achieved_w0 = math.sqrt((r1 + r3) / (r1 * r2 * r3)) / c
    achieved_q = achieved_w0 * r2 * c / 2.0
    return {"type": "mfb_bp",
            "components": {"R1": r1, "R2": r2, "R3": r3, "C1": c, "C2": c},
            "f0_hz": achieved_w0 / (2 * math.pi), "q": achieved_q,
            "gain": r2 / (2 * r1)}


def _geffe_bp_pairs(p: complex, w0: float, dw: float) -> list:
    """Geffe transformation: one LP prototype pole → two BP (ω0_i, Q_i) pairs.

    The bandpass poles are the roots of s² − p·dw·s + ω0² = 0 (the image of
    the LP pole under s_lp → (s² + ω0²)/(dw·s)).
    """
    a = p * dw
    sq = np.sqrt(complex(a * a / 4.0 - w0 * w0))
    pairs = []
    for r in (a / 2.0 + sq, a / 2.0 - sq):
        pairs.append((abs(r), abs(r) / (2.0 * abs(r.real))))
    return pairs


def _biquad_response(stages: list, freq_hz: np.ndarray) -> np.ndarray:
    """|H| of a cascade from the achieved (f0, q) of each stage.

    Bandpass stages are taken at unity center gain — the verifier
    normalizes to the passband peak, so only the shape matters.
    """
    s = 1j * 2 * np.pi * freq_hz
    h = np.ones_like(s)
    for st in stages:
        w0 = 2 * math.pi * st["f0_hz"]
        t = st["type"]
        if st["q"] is None:  # first-order RC
            if t.endswith("highpass"):
                h = h * (s / w0) / (1 + s / w0)
            else:
                h = h * 1.0 / (1 + s / w0)
            continue
        q = st["q"]
        den = (s / w0) ** 2 + s / (q * w0) + 1
        if t.endswith("_lp"):
            num = 1.0
        elif t.endswith("_hp"):
            num = (s / w0) ** 2
        else:  # mfb_bp
            num = s / (q * w0)
        h = h * num / den
    return np.abs(h)
