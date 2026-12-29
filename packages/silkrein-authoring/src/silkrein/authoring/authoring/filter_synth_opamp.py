"""Finite-GBW op-amp model: stage and cascade response, GBW / noise / swing requirements, the
op-amp check.

Split out of :mod:`filter_synthesis` (SR-1681); re-exported there.
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
from silkrein.authoring.authoring.filter_synth_gain import (
    check_passband_gain,
)
from silkrein.authoring.authoring.filter_synth_verify import (
    _verify,
)

# --- real op-amp model (finite GBW / slew / rails / CM / noise) -----------------
#
# The active-stage design above is exact for an IDEAL op-amp. Everything in
# this section re-derives the realized behavior with a real part's
# parameters so a design can't claim "meets_spec" while only working
# virtually: the stage transfer functions are re-solved with a finite
# single-pole open-loop gain A(s) = Aol/(1 + s·Aol/ωt) (ωt = 2π·GBW) —
# SK stages through the finite-gain K(s) = A/(1+A) follower, MFB stages
# through the nodal equations with V− = −Vout/A. Each expression reduces
# to the ideal formula as A→∞ (pinned by tests).

_4KT = 4 * 1.380649e-23 * 300.0  # 4kT at 300 K

_NO_CURRENT_NOISE = ("the op-amp's input current noise is not given and left out: with a "
                     "bipolar part the real SNR can be about 1 dB lower")


def _opamp_open_loop(freq: np.ndarray, gbw_hz: float, aol: float) -> np.ndarray:
    return aol / (1.0 + 1j * freq * aol / gbw_hz)


def _stage_response_finite(st: dict, freq: np.ndarray,
                           gbw_hz: Optional[float],
                           aol: float = 1e5) -> np.ndarray:
    """Complex stage response from the SNAPPED components + a real op-amp.

    ``gbw_hz=None`` evaluates the same component-level nodal equations with
    an ideal op-amp (A→∞) — the reference the deviation is measured against.
    """
    s = 1j * 2 * np.pi * freq
    c = st["components"]
    t = st["type"]
    if t.startswith("rc_"):
        rc = c["R1"] * c["C1"]
        return (s * rc / (1 + s * rc)) if t == "rc_highpass" else 1 / (1 + s * rc)
    if gbw_hz is None:
        a = np.full_like(s, 1e12)
    else:
        a = _opamp_open_loop(freq, gbw_hz, aol)
    if t == "sallen_key_lp":
        r1, r2, c1, c2 = c["R1"], c["R2"], c["C1"], c["C2"]
        k = a / (1 + a)
        return k / (s * s * r1 * r2 * c1 * c2
                    + s * (c2 * (r1 + r2) + r1 * c1 * (1 - k)) + 1)
    if t == "sallen_key_hp":
        r1, r2, c1, c2 = c["R1"], c["R2"], c["C1"], c["C2"]
        k = a / (1 + a)
        m = 1 + 1 / (s * r2 * c2)
        return (k * s * c1) / (m * (s * c1 + s * c2 + 1 / r1)
                               - k / r1 - s * c2)
    if t == "mfb_lp":
        r1, r2, r3, c1, c2 = c["R1"], c["R2"], c["R3"], c["C1"], c["C2"]
        sig = 1 / r1 + 1 / r2 + 1 / r3 + s * c1
        return -(1 / r1) / (((1 + s * c2 * r3) / a + s * c2 * r3) * sig
                            + 1 / r2 - 1 / (a * r3))
    if t == "mfb_bp":
        r1, r2, r3, c1, c2 = c["R1"], c["R2"], c["R3"], c["C1"], c["C2"]
        sig = 1 / r1 + 1 / r3 + s * (c1 + c2)
        return -(1 / r1) / (((1 + 1 / (s * c1 * r2)) / a
                             + 1 / (s * c1 * r2)) * sig
                            - s * c1 / a + s * c2)
    raise ValueError(f"unknown stage type {t!r}")


def _cascade_finite(stages: list, freq: np.ndarray, gbw_hz: Optional[float],
                    aol: float = 1e5) -> tuple:
    """(total complex H, per-stage cumulative |H|) through the cascade."""
    h = np.ones_like(freq, dtype=complex)
    cumulative = []
    for st in stages:
        h = h * _stage_response_finite(st, freq, gbw_hz, aol)
        cumulative.append(np.abs(h))
    return h, cumulative


def _analysis_grid(kind: str, req: dict) -> np.ndarray:
    if kind in ("lowpass", "highpass"):
        fc = req["cutoff_hz"]
        return np.logspace(math.log10(fc) - 3, math.log10(fc) + 3, 2401)
    f0 = req["center_hz"]
    return np.logspace(math.log10(f0) - 2.5, math.log10(f0) + 2.5, 2401)


def _passband_mask(kind: str, req: dict, freq: np.ndarray) -> np.ndarray:
    if kind == "lowpass":
        return freq <= req["cutoff_hz"]
    if kind == "highpass":
        fc = req["cutoff_hz"]
        return (freq >= fc) & (freq <= fc * 100)
    f0, bw = req["center_hz"], req["bandwidth_hz"]
    return (freq >= f0 - bw / 2) & (freq <= f0 + bw / 2)


def _passband_deviation_db(stages: list, kind: str, req: dict,
                           gbw_hz: float, aol: float) -> float:
    """Worst passband gain error (dB) of the real-op-amp curve vs ideal."""
    freq = _analysis_grid(kind, req)
    ideal, _ = _cascade_finite(stages, freq, None)
    real, _ = _cascade_finite(stages, freq, gbw_hz, aol)
    band = _passband_mask(kind, req, freq)
    err = 20 * np.log10(np.maximum(np.abs(real[band]), 1e-30)) \
        - 20 * np.log10(np.maximum(np.abs(ideal[band]), 1e-30))
    return float(np.max(np.abs(err)))


def _required_gbw(stages: list, kind: str, req: dict, *,
                  max_deviation_db: float = 0.5, safety: float = 5.0,
                  aol: float = 1e5) -> Optional[float]:
    """Min GBW keeping the realized passband within ``max_deviation_db`` of
    ideal, found by bisection on the actual component-level curves, then
    multiplied by ``safety``. Honest by construction — no ×100 folklore."""
    f_ref = req.get("cutoff_hz") or req.get("center_hz")
    lo, hi = f_ref * 1.0, f_ref * 1e7
    if _passband_deviation_db(stages, kind, req, hi, aol) > max_deviation_db:
        return None  # not achievable with a single-pole part in range
    for _ in range(60):
        mid = math.sqrt(lo * hi)
        if _passband_deviation_db(stages, kind, req, mid, aol) > max_deviation_db:
            lo = mid
        else:
            hi = mid
    return hi * safety


def _stage_noise_gain(st: dict) -> float:
    c = st["components"]
    if st["type"].startswith("sallen_key"):
        return 1.0  # unity follower
    if st["type"].startswith("rc_"):
        return 0.0  # passive
    r_par = 1.0 / (1.0 / c["R1"] + 1.0 / c["R3"])
    return 1.0 + c["R2"] / r_par  # inverting stage noise gain


#: Each active stage as branches ``component: (node, node)``: ``a`` is the inner
#: node, ``b`` the op-amp input that is not at a fixed potential, ``o`` the output
#: and ``g`` ground, which the noiseless input is.
_BRANCHES = {
    "sallen_key_lp": {"R1": "ga", "R2": "ab", "C1": "ao", "C2": "bg"},
    "sallen_key_hp": {"C1": "ga", "C2": "ab", "R1": "ao", "R2": "bg"},
    "mfb_lp": {"R1": "ga", "R2": "ao", "R3": "ab", "C1": "ag", "C2": "bo"},
    "mfb_bp": {"R1": "ga", "R3": "ag", "C1": "ab", "C2": "ao", "R2": "bo"},
}


def _stage_noise(st: dict, freq: np.ndarray, gbw_hz: float | None,
                 aol: float = 1e5) -> dict:
    """The stage's own noise at its output, per frequency: ``resistor_v2``
    (V^2/Hz) and what multiplies the op-amp's squared voltage (``en_gain2``) and
    current (``in_ohm2``) densities. Nodal, so the peaking of a high-Q stage's
    noise gain near its corner is in it (#584)."""
    c, w = st["components"], 2 * np.pi * freq
    if st["type"].startswith("rc_"):
        r = c["R1"]
        return {"resistor_v2": _4KT * r / (1 + (w * r * c["C1"]) ** 2),
                "en_gain2": np.zeros_like(w), "in_ohm2": np.zeros_like(w)}
    at = {"a": 0, "b": 1, "o": 2}
    m = np.zeros((len(freq), 3, 3), dtype=complex)     # KCL at a and b, then the op-amp
    drive = np.zeros((3, 2), dtype=complex)
    drive[2, 0] = drive[1, 1] = 1.0                    # en at the input, in into b
    names = ["en_gain2", "in_ohm2"]
    for name, ends in _BRANCHES[st["type"]].items():
        y = 1 / c[name] if name[0] == "R" else 1j * w * c[name]
        inject = np.zeros((3, 1), dtype=complex)
        for here, there in (ends, ends[::-1]):
            if here not in "ab":
                continue
            m[:, at[here], at[here]] += y
            if there != "g":
                m[:, at[here], at[there]] -= y
            inject[at[here]] = 1.0 if here == ends[0] else -1.0
        if name[0] == "R":
            names.append(name)
            drive = np.hstack([drive, inject])
    # out / A = (+IN) - (-IN) + en: b is +IN of a follower, or -IN at a fixed +IN
    follower = st["type"].startswith("sallen_key")
    m[:, 2, 1] = -1.0 if follower else 1.0
    m[:, 2, 2] = (0.0 if gbw_hz is None else 1 / _opamp_open_loop(freq, gbw_hz, aol)) + follower
    out = np.abs(np.linalg.solve(m, np.broadcast_to(drive, (len(freq), *drive.shape)))[:, 2]) ** 2
    gains = dict(zip(names, out.T, strict=True))
    return {"en_gain2": gains.pop("en_gain2"), "in_ohm2": gains.pop("in_ohm2"),
            "resistor_v2": sum(_4KT / c[r] * g for r, g in gains.items())}


def _output_noise(stages: list, kind: str, req: dict, gbw_hz: float | None = None,
                  aol: float = 1e5) -> dict:
    """Noise at the filter OUTPUT: each stage's own (:func:`_stage_noise`) through
    the stages after it, integrated up to ``to_hz``.

    That is ten times the corner (or centre), past the peaks of the stages; a
    high-pass has no upper corner, so there it is the whole analysis grid.
    ``gain`` is the peak passband gain, ``enbw_hz`` the filter's noise bandwidth.
    ``resistor_v2`` (V^2) is the resistors' own part; ``en_gain2`` (Hz) and
    ``in_ohm2`` (ohm^2 Hz) multiply the op-amp's squared voltage and current
    densities.
    """
    trapz = getattr(np, "trapezoid", None) or np.trapz  # numpy<2 compat
    freq = _analysis_grid(kind, req)
    own = [np.abs(_stage_response_finite(st, freq, gbw_hz, aol)) for st in stages]
    mag = np.prod(own, axis=0)
    gain = float(mag.max()) or 1.0
    band = np.full(freq.shape, True) if kind == "highpass" else (
        freq <= 10 * (req.get("cutoff_hz") or req.get("center_hz")))
    out = {"gain": gain, "enbw_hz": float(trapz(mag ** 2, freq)) / gain ** 2,
           "to_hz": float(freq[band].max()),
           "resistor_v2": 0.0, "en_gain2": 0.0, "in_ohm2": 0.0}
    after2 = np.ones_like(freq)
    for st, stage_mag in zip(reversed(stages), reversed(own), strict=True):
        for k, density in _stage_noise(st, freq, gbw_hz, aol).items():
            out[k] += float(trapz((density * after2)[band], freq[band]))
        after2 = after2 * stage_mag ** 2
    return out


def _signal_spec(req: dict, kind: str, supply: Optional[dict]) -> dict:
    sig = dict(req.get("signal") or {})
    v_peak = float(sig.get("v_peak", 1.0))
    if "bias_v" in sig:
        bias = float(sig["bias_v"])
    elif supply:
        bias = (supply["vcc"] + supply.get("vee", 0.0)) / 2.0
    else:
        bias = 0.0
    if "f_max_hz" in sig:
        f_max = float(sig["f_max_hz"])
    elif kind == "lowpass":
        f_max = req["cutoff_hz"]
    elif kind == "highpass":
        f_max = req["cutoff_hz"] * 10
    else:
        f_max = req["center_hz"] + req["bandwidth_hz"]
    return {"v_peak": v_peak, "bias_v": bias, "f_max_hz": f_max}


def _opamp_requirements(stages: list, kind: str, req: dict) -> dict:
    """Derived minimum real-part parameters — the SR-89 triage handoff."""
    freq = _analysis_grid(kind, req)
    sig = _signal_spec(req, kind, None)
    _, cum = _cascade_finite(stages, freq, None)
    in_band = freq <= sig["f_max_hz"]
    slew_needed = 0.0
    peak_gain = 1.0
    for mag in cum:
        if in_band.any():
            slew_needed = max(slew_needed, float(
                (2 * np.pi * freq[in_band] * mag[in_band]).max())
                * sig["v_peak"])
        peak_gain = max(peak_gain, float(mag.max()))
    gbw = _required_gbw(stages, kind, req)
    return {
        "assumes_signal": sig,
        "min_gbw_hz": gbw,
        "min_gbw_note": (
            "bisected minimum GBW keeping the realized passband within "
            "0.5 dB of ideal (x5 safety), from the component-level "
            "single-pole-op-amp curves"),
        "min_slew_v_per_us": round(slew_needed * 2 / 1e6, 4),
        "min_slew_note": "2pi*f*Vpeak at the worst in-band stage output, x2 safety",
        "output_swing_v_peak": round(sig["v_peak"] * peak_gain, 4),
        "input_cm_note": (
            "sallen_key: +input rides the full signal -> CM range must "
            "cover bias +/- the stage output swing; mfb: inputs sit at the "
            "bias node (virtual ground) -> CM range only needs the bias"),
        "noise_note": (
            "supply en_nv_rthz/in_pa_rthz in request['opamp'] for the "
            "SNR estimate; vendor-model .noise is not modelled yet"),
    }


#: Every key ``request["opamp"]`` is read for; any other is named in a warning.
_OPAMP_KEYS = frozenset({
    "gbw_hz", "aol", "slew_v_per_us", "supply", "supply_min_v", "supply_max_v",
    "rail_to_rail_input", "rail_to_rail_output", "cm_headroom_low_v",
    "cm_headroom_high_v", "output_headroom_v", "en_nv_rthz", "in_pa_rthz"})
_SUPPLY_KEYS = frozenset({"vcc", "vee"})


def _unknown_opamp_keys(opamp: dict) -> list[str]:
    """Keys nothing reads: a misspelt limit would otherwise pass unseen (#584)."""
    return sorted([str(k) for k in opamp if k not in _OPAMP_KEYS]
                  + [f"supply.{k}" for k in (opamp.get("supply") or {})
                     if k not in _SUPPLY_KEYS])


def _check_supply_span(opamp: dict, supply: dict | None) -> dict:
    """Does the part run at VCC - VEE? (``supply_min_v`` / ``supply_max_v``)"""
    lo, hi = opamp.get("supply_min_v"), opamp.get("supply_max_v")
    if supply is None:
        return {"ok": None, "note": "supply not given — check skipped"}
    if lo is None and hi is None:
        return {"ok": None, "note": "supply_min_v / supply_max_v not given — "
                                    "check skipped"}
    span = supply["vcc"] - supply["vee"]
    return {"span_v": round(span, 4),
            "part_min_v": None if lo is None else float(lo),
            "part_max_v": None if hi is None else float(hi),
            "ok": bool((lo is None or span >= float(lo) - 1e-9)
                       and (hi is None or span <= float(hi) + 1e-9))}


def _check_opamp(stages: list, kind: str, family: str, req: dict,
                 opamp: dict) -> dict:
    """Verify the design against a real part's parameters (see module doc)."""
    if "gbw_hz" not in opamp:
        raise ValueError("request['opamp'] needs gbw_hz")
    gbw = float(opamp["gbw_hz"])
    aol = float(opamp.get("aol", 1e5))
    supply = None
    if opamp.get("supply"):
        supply = {"vcc": float(opamp["supply"]["vcc"]),
                  "vee": float(opamp["supply"].get("vee", 0.0))}
    rri = bool(opamp.get("rail_to_rail_input", False))
    rro = bool(opamp.get("rail_to_rail_output", False))
    cm_lo_hr = float(opamp.get("cm_headroom_low_v", 0.0 if rri else 1.5))
    cm_hi_hr = float(opamp.get("cm_headroom_high_v", 0.0 if rri else 1.5))
    out_hr = float(opamp.get("output_headroom_v", 0.05 if rro else 1.0))
    sig = _signal_spec(req, kind, supply)

    freq = _analysis_grid(kind, req)
    _, cum_real = _cascade_finite(stages, freq, gbw, aol)

    checks: dict = {"model": {
        "kind": "single_pole", "gbw_hz": gbw, "aol": aol,
        "supply": supply, "signal": sig,
    }}
    unknown = _unknown_opamp_keys(opamp)
    if unknown:
        checks["unknown_keys"] = unknown
    checks["supply_span"] = _check_supply_span(opamp, supply)

    # 1. realized frequency response (finite GBW; also captures the
    #    GBW-limits-the-curve interaction the slew number alone misses)
    def realized(f: np.ndarray) -> np.ndarray:
        return np.abs(_cascade_finite(stages, f, gbw, aol)[0])

    ver = check_passband_gain(
        _verify(kind, family, realized, req), realized, kind, req,
        judge=kind != "bandpass" or req.get("gain") is not None)
    dev = _passband_deviation_db(stages, kind, req, gbw, aol)
    checks["response"] = {
        "meets_spec": ver["meets_spec"],
        "max_passband_deviation_db": round(dev, 3),
        "verification": ver,
        "ok": bool(ver["meets_spec"] and dev <= 1.0),
    }

    # 2. slew rate — worst 2pi*f*Vout over the in-band grid per stage
    #    output (Q peaking makes intermediate outputs exceed the input).
    #    The large-signal bandwidth (SR at the full swing, or GBW/noise-gain)
    #    is reported, not judged: past the corner the filter attenuates, so the
    #    output never has that swing at f_max_hz (#584).
    in_band = freq <= sig["f_max_hz"]
    slew_needed = 0.0
    for mag in cum_real:
        if in_band.any():
            slew_needed = max(slew_needed, float(
                (2 * np.pi * freq[in_band] * mag[in_band]).max())
                * sig["v_peak"])
    ng_max = max((_stage_noise_gain(st) for st in stages), default=1.0) or 1.0
    slew_block: dict = {"needed_v_per_us": round(slew_needed / 1e6, 4)}
    if opamp.get("slew_v_per_us") is not None:
        sr = float(opamp["slew_v_per_us"]) * 1e6
        peak_out = max(sig["v_peak"] * float(m.max()) for m in cum_real)
        lsb = min(sr / (2 * np.pi * peak_out), gbw / ng_max)
        slew_block.update({
            "available_v_per_us": float(opamp["slew_v_per_us"]),
            "margin": round(sr / slew_needed, 2) if slew_needed else None,
            "large_signal_bandwidth_hz": round(lsb, 1),
            "ok": bool(sr >= slew_needed),
        })
    else:
        slew_block["ok"] = None
        slew_block["note"] = "slew_v_per_us not given — check skipped"
    checks["slew"] = slew_block

    # 3. output swing vs rails (per-stage peaks, bias included)
    if supply:
        peak = max(sig["v_peak"] * float(m.max()) for m in cum_real)
        lo_ok = sig["bias_v"] - peak >= supply["vee"] + out_hr
        hi_ok = sig["bias_v"] + peak <= supply["vcc"] - out_hr
        checks["output_swing"] = {
            "stage_peak_v": round(peak, 4),
            "range_needed_v": [round(sig["bias_v"] - peak, 3),
                               round(sig["bias_v"] + peak, 3)],
            "range_available_v": [round(supply["vee"] + out_hr, 3),
                                  round(supply["vcc"] - out_hr, 3)],
            "ok": bool(lo_ok and hi_ok),
        }
        # 4. input common-mode: SK +input follows the stage output; MFB
        #    inputs sit at the bias node (a genuine SK-vs-MFB selection
        #    criterion at low supply).
        cm_lo = supply["vee"] + cm_lo_hr
        cm_hi = supply["vcc"] - cm_hi_hr
        sk = any(st["type"].startswith("sallen_key") for st in stages)
        if sk:
            need_lo, need_hi = sig["bias_v"] - peak, sig["bias_v"] + peak
            cm_note = "sallen_key +input rides the signal"
        else:
            need_lo = need_hi = sig["bias_v"]
            cm_note = "mfb inputs sit at the bias node (virtual ground)"
        checks["input_common_mode"] = {
            "range_needed_v": [round(need_lo, 3), round(need_hi, 3)],
            "range_available_v": [round(cm_lo, 3), round(cm_hi, 3)],
            "note": cm_note,
            "ok": bool(need_lo >= cm_lo and need_hi <= cm_hi),
        }
    else:
        checks["output_swing"] = {"ok": None,
                                  "note": "supply not given — check skipped"}
        checks["input_common_mode"] = {"ok": None,
                                       "note": "supply not given — check skipped"}

    # 5. noise/SNR estimate from the ACTUAL components + en/in, integrated
    #    to a decade past the corner.
    #    (Precise vendor-model .noise belongs to SR-97.)
    if opamp.get("en_nv_rthz") is not None:
        en = float(opamp["en_nv_rthz"]) * 1e-9
        i_n = float(opamp.get("in_pa_rthz", 0.0)) * 1e-12
        out = _output_noise(stages, kind, req, gbw, aol)
        vn_rms = math.sqrt(out["resistor_v2"] + en ** 2 * out["en_gain2"]
                           + i_n ** 2 * out["in_ohm2"])
        signal_rms = sig["v_peak"] * out["gain"] / math.sqrt(2)
        snr_db = 20 * math.log10(signal_rms / vn_rms) \
            if vn_rms > 0 and signal_rms > 0 else None
        checks["noise"] = {
            "method": "nodal, at the output: en, in and the resistors' 4kTR of "
                      "each stage through its own and the later stages' response, "
                      "integrated up to noise_to_hz (no SPICE .noise run)",
            "enbw_hz": round(out["enbw_hz"], 2),
            "noise_to_hz": round(out["to_hz"], 2),
            "output_noise_vrms": vn_rms,
            "snr_db": round(snr_db, 1) if snr_db is not None else None,
            "ok": None,  # informational — the pass bar is application-specific
            **({} if "in_pa_rthz" in opamp else {"note": _NO_CURRENT_NOISE}),
        }
    else:
        checks["noise"] = {"ok": None,
                           "note": "en_nv_rthz not given — estimate skipped"}

    ran = [b["ok"] for b in (checks["response"], checks["slew"],
                             checks["output_swing"],
                             checks["input_common_mode"],
                             checks["supply_span"])
           if b.get("ok") is not None]
    checks["ok"] = bool(ran and all(ran))
    checks["skipped"] = [name for name in ("slew", "output_swing",
                                           "input_common_mode",
                                           "supply_span", "noise")
                         if checks[name].get("ok") is None]
    return checks
