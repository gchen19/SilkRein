"""Verification of a synthesized response, and the Bode-mask check shared with the orchestrator
(SR-98).

Split out of :mod:`filter_synthesis` (SR-1681); re-exported there.
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
from silkroute.authoring.authoring.filter_synth_prototype import (
    _KINDS,
)

# --- verification -------------------------------------------------------------


def _interp_crossing(freq, mag_db, level_db, i: int, j: int) -> float:
    f1, f2 = freq[i], freq[j]
    m1, m2 = mag_db[i], mag_db[j]
    frac = (level_db - m1) / (m2 - m1)
    return float(10 ** (math.log10(f1) + frac * (math.log10(f2) - math.log10(f1))))


def _edge_up(freq, mag_db, level_db) -> Optional[float]:
    """First frequency where the response rises to ``level_db`` for good."""
    idx = np.nonzero(mag_db >= level_db)[0]
    if len(idx) == 0 or idx[0] == 0:
        return None if len(idx) == 0 else float(freq[0])
    i = int(idx[0])
    return _interp_crossing(freq, mag_db, level_db, i - 1, i)


def _edge_down(freq, mag_db, level_db) -> Optional[float]:
    """Last frequency where the response is still at ``level_db``.

    Scanning from the high end makes this robust to equiripple valleys that
    graze the level inside the passband.
    """
    idx = np.nonzero(mag_db >= level_db)[0]
    if len(idx) == 0 or idx[-1] == len(freq) - 1:
        return None if len(idx) == 0 else float(freq[-1])
    i = int(idx[-1])
    return _interp_crossing(freq, mag_db, level_db, i, i + 1)


def _verify(kind: str, family: str, mag_getter, req: dict) -> dict:
    """Measure the realized response against the request. Pure numpy."""
    edge_db = -3.0
    if family == "chebyshev":
        edge_db = -float(req["ripple_db"])
    if kind in ("lowpass", "highpass"):
        fc = req["cutoff_hz"]
        freq = np.logspace(math.log10(fc) - 3, math.log10(fc) + 3, 2401)
    else:
        f0 = req["center_hz"]
        freq = np.logspace(math.log10(f0) - 2.5, math.log10(f0) + 2.5, 2401)
    mag = mag_getter(freq)
    mag_db = 20 * np.log10(np.maximum(mag, 1e-30))
    mag_db = mag_db - float(mag_db.max())  # passband peak → 0 dB

    out: dict = {}
    checks = []
    tol = float(req.get("corner_tol", 0.10))

    if kind in ("lowpass", "highpass"):
        fc = req["cutoff_hz"]
        f_edge = (_edge_up if kind == "highpass" else _edge_down)(freq, mag_db, edge_db)
        out["corner_hz"] = f_edge
        ok = f_edge is not None and abs(f_edge / fc - 1.0) <= tol
        checks.append({"check": "corner", "target_hz": fc, "measured_hz": f_edge,
                       "tolerance": tol, "ok": bool(ok)})
        if kind == "lowpass":
            band = (freq <= fc * 0.9) & (freq >= fc * 1e-2)
        else:
            band = (freq >= fc * 1.1) & (freq <= fc * 1e2)
        ripple = float(mag_db[band].max() - mag_db[band].min()) if band.any() else 0.0
        out["passband_ripple_db"] = ripple
        if family == "chebyshev":
            allowed = float(req["ripple_db"]) + 0.5
            checks.append({"check": "ripple", "allowed_db": allowed,
                           "measured_db": ripple, "ok": bool(ripple <= allowed)})
        if req.get("stopband_hz") and req.get("stopband_atten_db"):
            fs_ = float(req["stopband_hz"])
            atten = -float(np.interp(math.log10(fs_), np.log10(freq), mag_db))
            out["stopband_atten_db"] = atten
            need = float(req["stopband_atten_db"])
            checks.append({"check": "stopband", "at_hz": fs_, "required_db": need,
                           "measured_db": atten, "ok": bool(atten >= need - 1.0)})
    elif kind == "bandpass":
        f0, bw = req["center_hz"], req["bandwidth_hz"]
        f_lo = _edge_up(freq, mag_db, edge_db)
        f_hi = _edge_down(freq, mag_db, edge_db)
        if f_lo and f_hi and f_hi > f_lo:
            out["center_hz"] = math.sqrt(f_lo * f_hi)
            out["bandwidth_hz"] = f_hi - f_lo
            c_ok = abs(out["center_hz"] / f0 - 1.0) <= tol
            b_ok = abs(out["bandwidth_hz"] / bw - 1.0) <= max(tol, 0.20)
        else:
            out["center_hz"] = out["bandwidth_hz"] = None
            c_ok = b_ok = False
        checks.append({"check": "center", "target_hz": f0,
                       "measured_hz": out["center_hz"], "ok": bool(c_ok)})
        checks.append({"check": "bandwidth", "target_hz": bw,
                       "measured_hz": out["bandwidth_hz"], "ok": bool(b_ok)})
    else:  # bandstop: notch depth at center
        f0 = req["center_hz"]
        depth = -float(np.interp(math.log10(f0), np.log10(freq), mag_db))
        out["notch_depth_db"] = depth
        checks.append({"check": "notch_depth", "at_hz": f0,
                       "measured_db": depth, "ok": bool(depth >= 20.0)})
    out["checks"] = checks
    out["meets_spec"] = all(c["ok"] for c in checks)
    return out


# --- Bode-mask check (issue SR-98 session 4: shared with the orchestrator) --------

# The -3 dB passband-edge convention when the mask carries no explicit ripple
# allowance (butterworth/bessel-style masks).
_EDGE_3DB = 3.0103


def check_bode_mask(freq_hz, magnitude_db, mask, *,
                    passband_tol_db: float = 0.5,
                    stopband_tol_db: float = 1.0) -> dict:
    """Evaluate a measured AC sweep against a Bode mask — per-band pass/fail
    plus margin in dB.

    The closed-loop half of the requirements→design path (issue SR-98):
    :func:`synthesize_filter` verifies its own *analytic* curves; this checks
    ANY measured response — typically an ngspice AC sweep of the **built**
    schematic — against the same mask vocabulary, so the requirement that
    entered ``decide_architecture`` is the object the realized design is
    graded against.

    ``mask`` uses the shared intake / ``synthesize_filter`` request keys:
    ``kind`` (lowpass|highpass|bandpass|bandstop), ``cutoff_hz`` or
    ``center_hz`` + ``bandwidth_hz``, optional ``stopband_hz`` +
    ``stopband_atten_db`` (lowpass/highpass), optional ``ripple_db``.

    Bands (per kind):

    * ``passband`` — attenuation from the passband reference must stay
      within ``ripple_db`` (equiripple-style masks) or 3.01 dB (the −3 dB
      passband-edge convention) everywhere in the band;
      ``margin_db = limit − worst``.
    * ``transition`` — informational only (no requirement).
    * ``stopband`` — attenuation must reach ``stopband_atten_db``
      everywhere past the stopband edge; ``margin_db = worst − required``.
    * ``notch`` (bandstop) — depth at the center must reach 20 dB (the
      same convention as the analytic verifier).

    The response is normalized to its **passband maximum** (shape vs the
    mask; absolute in-band gain is the caller's separate check), so
    ``magnitude_db`` may be raw dBV straight out of an AC sim. ``ok`` per
    band is judged with the tolerance slack (mirroring the analytic
    verifier: ripple +0.5 dB, stopband −1.0 dB); ``margin_db`` is always
    reported against the NOMINAL limit so a barely-passing band shows a
    small/negative margin honestly. Raises ``ValueError`` when the sweep
    does not cover a requirement-carrying band edge.
    """
    freq = np.asarray(freq_hz, dtype=float)
    mag = np.asarray(magnitude_db, dtype=float)
    if freq.ndim != 1 or mag.shape != freq.shape or freq.size < 2:
        raise ValueError(
            "freq_hz and magnitude_db must be equal-length 1-D sweeps with "
            "at least 2 points")
    if (not np.all(np.isfinite(freq)) or np.any(freq <= 0)
            or np.any(np.diff(freq) <= 0)):
        raise ValueError("freq_hz must be finite, positive and strictly "
                         "increasing")
    if not isinstance(mask, dict):
        raise ValueError("mask must be a dict (the bode_mask / "
                         "synthesize_filter request vocabulary)")
    kind = mask.get("kind")
    if kind not in _KINDS:
        raise ValueError(f"mask.kind must be one of {_KINDS}, got {kind!r}")

    logf = np.log10(freq)

    def _mag_at(f: float) -> float:
        return float(np.interp(math.log10(f), logf, mag))

    def _band_points(lo: float, hi: float):
        """Grid points inside [lo, hi] plus the interpolated band edges."""
        sel = (freq >= lo) & (freq <= hi)
        fs = np.concatenate(([lo], freq[sel], [hi]))
        ms = np.concatenate(([_mag_at(lo)], mag[sel], [_mag_at(hi)]))
        return fs, ms

    f_lo, f_hi = float(freq[0]), float(freq[-1])
    stop_range = trans_range = None
    need = None
    if kind in ("lowpass", "highpass"):
        fc = float(mask["cutoff_hz"])
        if not (f_lo <= fc <= f_hi):
            raise ValueError(
                f"sweep [{f_lo:g}, {f_hi:g}] Hz does not cover the passband "
                f"edge {fc:g} Hz")
        pass_ranges = ([("passband", f_lo, fc)] if kind == "lowpass"
                       else [("passband", fc, f_hi)])
        if mask.get("stopband_hz") is not None:
            fs_ = float(mask["stopband_hz"])
            need = float(mask["stopband_atten_db"])
            if kind == "lowpass":
                if fs_ > f_hi:
                    raise ValueError(
                        f"sweep top {f_hi:g} Hz does not reach the stopband "
                        f"edge {fs_:g} Hz")
                stop_range, trans_range = (fs_, f_hi), (fc, fs_)
            else:
                if fs_ < f_lo:
                    raise ValueError(
                        f"sweep bottom {f_lo:g} Hz does not reach the "
                        f"stopband edge {fs_:g} Hz")
                stop_range, trans_range = (f_lo, fs_), (fs_, fc)
    else:
        f0 = float(mask["center_hz"])
        bw = float(mask["bandwidth_hz"])
        p_lo, p_hi = f0 - bw / 2.0, f0 + bw / 2.0
        if kind == "bandpass":
            if p_lo < f_lo or p_hi > f_hi:
                raise ValueError(
                    f"sweep [{f_lo:g}, {f_hi:g}] Hz does not cover the "
                    f"passband [{p_lo:g}, {p_hi:g}] Hz")
            pass_ranges = [("passband", p_lo, p_hi)]
        else:  # bandstop: the passband is everything outside the notch band
            if p_lo <= f_lo or p_hi >= f_hi:
                raise ValueError(
                    f"sweep [{f_lo:g}, {f_hi:g}] Hz does not extend past "
                    f"both notch edges [{p_lo:g}, {p_hi:g}] Hz")
            pass_ranges = [("passband_low", f_lo, p_lo),
                           ("passband_high", p_hi, f_hi)]

    # Normalization: passband peak → 0 dB (shape vs the mask).
    ref_db = max(float(_band_points(lo, hi)[1].max())
                 for _, lo, hi in pass_ranges)

    ripple = mask.get("ripple_db")
    limit = float(ripple) if ripple is not None and float(ripple) > 0 \
        else _EDGE_3DB

    bands: list = []
    for name, lo, hi in pass_ranges:
        pf, pm = _band_points(lo, hi)
        atten = ref_db - pm
        i = int(np.argmax(atten))
        worst = float(atten[i])
        bands.append({
            "band": name, "f_lo_hz": lo, "f_hi_hz": hi,
            "requirement": (f"attenuation <= {limit:g} dB from the passband "
                            "reference"),
            "limit_db": limit,
            "worst_db": round(worst, 3), "worst_at_hz": float(pf[i]),
            "margin_db": round(limit - worst, 3), "tol_db": passband_tol_db,
            "ok": bool(worst <= limit + passband_tol_db),
        })
    if trans_range is not None:
        pf, pm = _band_points(*trans_range)
        atten = ref_db - pm
        bands.append({
            "band": "transition",
            "f_lo_hz": trans_range[0], "f_hi_hz": trans_range[1],
            "requirement": None,
            "atten_range_db": [round(float(atten.min()), 3),
                               round(float(atten.max()), 3)],
            "ok": None,
        })
    if stop_range is not None:
        pf, pm = _band_points(*stop_range)
        atten = ref_db - pm
        i = int(np.argmin(atten))
        worst = float(atten[i])
        bands.append({
            "band": "stopband", "f_lo_hz": stop_range[0],
            "f_hi_hz": stop_range[1],
            "requirement": f"attenuation >= {need:g} dB",
            "required_db": need,
            "worst_db": round(worst, 3), "worst_at_hz": float(pf[i]),
            "margin_db": round(worst - need, 3), "tol_db": stopband_tol_db,
            "ok": bool(worst >= need - stopband_tol_db),
        })
    if kind == "bandstop":
        depth = ref_db - _mag_at(float(mask["center_hz"]))
        bands.append({
            "band": "notch",
            "f_lo_hz": float(mask["center_hz"]),
            "f_hi_hz": float(mask["center_hz"]),
            "requirement": ("notch depth >= 20 dB at the center (the "
                            "analytic verifier's convention)"),
            "required_db": 20.0, "worst_db": round(float(depth), 3),
            "worst_at_hz": float(mask["center_hz"]),
            "margin_db": round(float(depth) - 20.0, 3),
            "tol_db": stopband_tol_db,
            "ok": bool(depth >= 20.0 - stopband_tol_db),
        })

    # Measured landmarks (informational — mirrors the analytic verifier).
    rel = mag - ref_db
    measured: dict = {}
    if kind == "lowpass":
        measured["corner_hz"] = _edge_down(freq, rel, -limit)
    elif kind == "highpass":
        measured["corner_hz"] = _edge_up(freq, rel, -limit)
    elif kind == "bandpass":
        e_lo = _edge_up(freq, rel, -limit)
        e_hi = _edge_down(freq, rel, -limit)
        if e_lo and e_hi and e_hi > e_lo:
            measured["center_hz"] = math.sqrt(e_lo * e_hi)
            measured["bandwidth_hz"] = e_hi - e_lo
        else:
            measured["center_hz"] = measured["bandwidth_hz"] = None
    else:
        measured["notch_depth_db"] = round(
            ref_db - _mag_at(float(mask["center_hz"])), 3)

    return {
        "ok": all(b["ok"] for b in bands if b.get("requirement")),
        "kind": kind,
        "reference_db": round(ref_db, 4),
        "normalization": "passband peak -> 0 dB",
        "passband_limit_db": limit,
        "bands": bands,
        "measured": measured,
    }
