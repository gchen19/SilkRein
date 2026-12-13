"""Digital-filter path sizing: fs / resolution / anti-alias co-design (issue SR-99).

Given a signal bandwidth and a dynamic-range target, size the mixed-signal
chain around a digital filter:

* **Sample rate** — Nyquist floor plus an explicit candidate table (the
  order↔fs↔latency curve) over oversampling ratios; a recommendation is
  made with recorded rationale, never a silent pick.
* **Resolution** — bits = ceil((SNR − 1.76)/6.02) + an explicit headroom
  policy (default 0 guard bits; the ceil already grants up to 6 dB), and
  the achievable SNR of the chosen bits is reported back.
* **Anti-alias / reconstruction filters** — emitted in the exact request
  shape of ``filter_synthesis.synthesize_filter`` (issue SR-96), so the
  analog filters are co-designed by construction: the result's
  ``anti_alias_filter_spec`` / ``reconstruction_filter_spec`` dicts feed
  ``synthesize_filter`` unchanged.

FIR order uses the harris approximation ``N ≈ A / (22 · Δf/fs)`` (f. harris,
*Multirate Signal Processing for Communication Systems*, the fs/Δf · A/22
rule of thumb; Bellanger's ``N ≈ (2/3)·log10(1/(10·δp·δs))·fs/Δf`` agrees to
within ~20% and is noted here as the alternative). With the transition width
fixed in Hz, the linear-phase group delay ``((N−1)/2)/fs ≈ A/(44·Δf)`` is
nearly fs-invariant — the trades the candidate table makes visible are
**taps/MACs** (digital cost, grows with fs) against **analog anti-alias
order** (shrinks with fs): higher oversampling → gentler analog filter.

Anti-alias requirement: the first alias band folds down from ``fs − f_max``,
so the analog LPF keeps its passband edge at ``f_max`` and must reach the
full dynamic-range attenuation only by ``fs − f_max`` — spectrum between
``f_max`` and ``fs/2`` that the analog filter passes gets removed by the
digital filter after conversion. The DAC side mirrors this (first spectral
image at ``fs − f_max``); the zero-order-hold sinc droop
``20·log10|sinc(f/fs)|`` already attenuates that image and is credited
against the analog reconstruction budget by default (``dac_zoh_credit``).
"""

from __future__ import annotations

import math
from typing import Optional

from silkroute.authoring.authoring.filter_synthesis import required_order

__all__ = [
    "size_digital_filter_path",
    "bits_for_snr",
    "snr_for_bits",
    "fir_taps_estimate",
    "zoh_droop_db",
]

# Default oversampling ratios (× Nyquist = 2·f_max) for the candidate table.
_DEFAULT_OSR = (1.1, 1.25, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0)

_RESOLUTION_POLICY = (
    "bits = ceil((snr_db - 1.76)/6.02) + headroom_bits; headroom_bits "
    "default 0 (the ceil already grants up to 6 dB of margin) - set 1-2 "
    "to budget for real-part ENOB shortfall"
)

_RECOMMEND_POLICY = (
    "lowest valid fs whose anti-alias order <= max_aa_order and (when "
    "max_latency_s is given) FIR latency <= max_latency_s - the cheapest "
    "converter and fewest MACs that keep the analog filter buildable"
)


def bits_for_snr(snr_db: float, headroom_bits: int = 0) -> int:
    """Minimum converter resolution for a target SNR / dynamic range.

    Ideal-quantizer formula SNR = 6.02·N + 1.76 dB, inverted and ceiled.
    ``headroom_bits`` adds guard bits on top (policy: default 0 — see
    ``_RESOLUTION_POLICY``).
    """
    if snr_db <= 0 or not math.isfinite(snr_db):
        raise ValueError(f"snr_db must be a positive finite number, got {snr_db!r}")
    if headroom_bits < 0:
        raise ValueError("headroom_bits must be >= 0")
    return max(1, math.ceil((snr_db - 1.76) / 6.02)) + int(headroom_bits)


def snr_for_bits(bits: int) -> float:
    """Achievable ideal-quantizer SNR (dB) of an N-bit converter."""
    return 6.02 * bits + 1.76


def fir_taps_estimate(stopband_atten_db: float, transition_hz: float,
                      fs_hz: float) -> int:
    """Estimated linear-phase FIR length for a given spec (harris formula).

    ``N ≈ A / (22 · Δf/fs)`` — f. harris, *Multirate Signal Processing for
    Communication Systems* (the "A/22 dB per transition bin" rule).
    Rounded up, then bumped to the next odd count (Type-I linear phase),
    floor 3 taps.
    """
    if stopband_atten_db <= 0:
        raise ValueError("stopband_atten_db must be > 0")
    if transition_hz <= 0:
        raise ValueError("transition_hz must be > 0")
    if fs_hz <= 0:
        raise ValueError("fs_hz must be > 0")
    taps = math.ceil(stopband_atten_db * fs_hz / (22.0 * transition_hz))
    if taps % 2 == 0:
        taps += 1
    return max(taps, 3)


def zoh_droop_db(f_hz: float, fs_hz: float) -> float:
    """Zero-order-hold attenuation (positive dB) at ``f_hz``.

    ``-20·log10|sinc(f/fs)|`` with sinc(x) = sin(πx)/(πx). The DAC's
    inherent hold response — free image attenuation the reconstruction
    filter doesn't have to provide.
    """
    if fs_hz <= 0:
        raise ValueError("fs_hz must be > 0")
    x = math.pi * f_hz / fs_hz
    if abs(x) < 1e-12:
        return 0.0
    s = abs(math.sin(x) / x)
    if s <= 0:  # exactly on a sinc null — infinite attenuation
        return math.inf
    return -20.0 * math.log10(s)


def _analog_lpf_spec(f_max: float, fs: float, atten_db: float,
                     family: str, ripple_db: float) -> dict:
    """Analog LPF requirement in ``synthesize_filter``'s request shape.

    Passband edge = f_max, stopband edge = fs − f_max (first alias/image
    band), stopband attenuation = the dynamic-range budget.
    ``synthesize_filter`` derives the order from these same keys via the
    shared ``required_order`` — co-designed by construction.
    """
    spec = {
        "kind": "lowpass",
        "family": family,
        "cutoff_hz": f_max,
        "stopband_hz": fs - f_max,
        "stopband_atten_db": atten_db,
    }
    if family == "chebyshev":
        spec["ripple_db"] = ripple_db
    return spec


def _part_requirement(part_class: str, bits: int, fs_hz: float,
                      snr_db: float, interface, channels: int) -> dict:
    """Converter part requirement in the SR-89 triage interchange shape."""
    constraints = [
        {"field": "resolution_bits", "op": ">=", "value": bits, "unit": "bit"},
        {"field": "sample_rate_hz", "op": ">=", "value": fs_hz, "unit": "Hz"},
        {"field": "snr_db", "op": ">=", "value": snr_db, "unit": "dB"},
        {"field": "channels", "op": ">=", "value": channels, "unit": None},
    ]
    if interface is not None:
        if isinstance(interface, (list, tuple)):
            constraints.append({"field": "interface", "op": "enum",
                                "value": list(interface), "unit": None})
        else:
            constraints.append({"field": "interface", "op": "==",
                                "value": str(interface), "unit": None})
    return {
        "part_class": part_class,
        "constraints": constraints,
        "package_ceiling": None,
        "availability": None,
        "priorities": ["resolution_bits", "sample_rate_hz", "snr_db"],
    }


_PROCESSOR_CLASSES = ("dsp", "mcu", "fpga")


def _processor_requirement(part_class: str, macs_per_s: float, fs_hz: float,
                           word_width_bits: int) -> dict:
    """Processor (DSP/MCU/FPGA) part requirement in the SR-89 interchange shape.

    The board-level provision the 5th SR-99 checkbox calls for: the FIR compute
    load is already known — ``macs_per_s`` of the recommended candidate — so
    the throughput floor is derived, not guessed. Coefficient implementation
    is out of scope; this only surfaces that a programmable processor with
    enough MAC/s, sample-rate headroom, and data-path width is required.
    """
    constraints = [
        {"field": "compute_macs_per_s", "op": ">=", "value": macs_per_s,
         "unit": "MAC/s"},
        {"field": "sample_rate_hz", "op": ">=", "value": fs_hz, "unit": "Hz"},
        {"field": "word_width_bits", "op": ">=", "value": word_width_bits,
         "unit": "bit"},
    ]
    return {
        "part_class": part_class,
        "constraints": constraints,
        "package_ceiling": None,
        "availability": None,
        "priorities": ["throughput", "price", "stock"],
    }


def size_digital_filter_path(requirements: dict) -> dict:
    """Size the mixed-signal chain around a digital filter (issue SR-99).

    Required keys:
      signal_bandwidth_hz   highest signal frequency f_max (Hz)
      snr_db                dynamic-range / SNR target (dB)

    Optional keys (defaults recorded in the result's ``request`` echo):
      transition_bandwidth_hz   digital filter transition width in Hz
                                (default 0.2·f_max)
      digital_stopband_atten_db digital filter stopband attenuation
                                (default snr_db)
      headroom_bits             guard bits over the SNR-derived minimum
                                (default 0 — see resolution policy)
      fs_candidates_hz          explicit candidate sample rates; default is
                                Nyquist × (1.1, 1.25, 1.5, 2, 3, 4, 6, 8)
      max_latency_s             FIR group-delay budget (optional)
      max_aa_order              buildability ceiling on the analog
                                anti-alias order (default 8)
      aa_family                 butterworth (default) | chebyshev | bessel
      aa_ripple_db              chebyshev passband ripple (default 0.5)
      aa_stopband_atten_db      anti-alias attenuation budget
                                (default snr_db)
      recon_image_rejection_db  reconstruction budget (default = AA budget)
      dac_zoh_credit            credit the DAC zero-order-hold sinc droop
                                against the reconstruction budget
                                (default True)
      interface                 converter interface (str or list → enum)
      channels                  converter channel count (default 1)
      processor_class           programmable-processor class carrying the
                                FIR: dsp (default) | mcu | fpga

    Returns the resolution block, the full fs candidate table (the
    order↔fs↔latency curve: FIR taps, group delay, MACs/s, and the analog
    anti-alias order per candidate — the fs↔AA-order trade is explicit),
    a recommended point with rationale, anti-alias + reconstruction filter
    specs consumable by ``synthesize_filter`` verbatim, ADC/DAC part
    requirements in the triage interchange shape, and a processor
    requirement (DSP/MCU/FPGA) whose throughput floor is the recommended
    candidate's MAC/s.
    """
    req = dict(requirements)
    for key in ("signal_bandwidth_hz", "snr_db"):
        if key not in req:
            raise ValueError(f"requirements needs {key!r}")
    f_max = float(req["signal_bandwidth_hz"])
    snr_db = float(req["snr_db"])
    if f_max <= 0:
        raise ValueError("signal_bandwidth_hz must be > 0")
    if snr_db <= 0:
        raise ValueError("snr_db must be > 0")

    defaults_applied: list = []

    if "transition_bandwidth_hz" in req:
        transition_hz = float(req["transition_bandwidth_hz"])
    else:
        transition_hz = 0.2 * f_max
        defaults_applied.append(
            "transition_bandwidth_hz = 0.2*signal_bandwidth_hz "
            f"= {transition_hz:g} Hz")
    if transition_hz <= 0:
        raise ValueError("transition_bandwidth_hz must be > 0")

    if "digital_stopband_atten_db" in req:
        dig_atten = float(req["digital_stopband_atten_db"])
    else:
        dig_atten = snr_db
        defaults_applied.append(
            f"digital_stopband_atten_db = snr_db = {dig_atten:g} dB")

    headroom_bits = int(req.get("headroom_bits", 0))
    aa_family = str(req.get("aa_family", "butterworth"))
    aa_ripple = float(req.get("aa_ripple_db", 0.5))
    if "aa_stopband_atten_db" in req:
        aa_atten = float(req["aa_stopband_atten_db"])
    else:
        aa_atten = snr_db
        defaults_applied.append(
            f"aa_stopband_atten_db = snr_db = {aa_atten:g} dB "
            "(aliases must fold below the dynamic-range floor)")
    recon_budget = float(req.get("recon_image_rejection_db", aa_atten))
    zoh_credit = bool(req.get("dac_zoh_credit", True))
    max_aa_order = int(req.get("max_aa_order", 8))
    max_latency = req.get("max_latency_s")
    if max_latency is not None:
        max_latency = float(max_latency)
    channels = int(req.get("channels", 1))
    interface = req.get("interface")
    processor_class = str(req.get("processor_class", "dsp")).lower()
    if processor_class not in _PROCESSOR_CLASSES:
        raise ValueError(
            f"processor_class must be one of {_PROCESSOR_CLASSES}, "
            f"got {processor_class!r}")

    nyquist_hz = 2.0 * f_max
    if req.get("fs_candidates_hz"):
        fs_candidates = sorted(float(f) for f in req["fs_candidates_hz"])
    else:
        fs_candidates = [nyquist_hz * osr for osr in _DEFAULT_OSR]
        defaults_applied.append(
            "fs_candidates_hz = nyquist * "
            f"{_DEFAULT_OSR} = {[round(f, 3) for f in fs_candidates]}")

    # --- candidate table: the order↔fs↔latency / fs↔AA-order curves --------
    candidates: list = []
    for fs in fs_candidates:
        if fs <= nyquist_hz:
            candidates.append({
                "fs_hz": fs, "valid": False,
                "note": (f"fs = {fs:g} Hz is at/below the Nyquist floor "
                         f"2*f_max = {nyquist_hz:g} Hz - the alias band "
                         "fs - f_max would overlap the signal; no "
                         "anti-alias filter can fix this"),
            })
            continue
        taps = fir_taps_estimate(dig_atten, transition_hz, fs)
        group_delay_samples = (taps - 1) // 2
        latency_s = group_delay_samples / fs
        aa_order = required_order(aa_family, f_max, fs - f_max,
                                  aa_atten, aa_ripple)
        meets_latency = (latency_s <= max_latency
                         if max_latency is not None else None)
        candidates.append({
            "fs_hz": fs,
            "valid": True,
            "oversampling_ratio": fs / nyquist_hz,
            "fir_taps": taps,
            "group_delay_samples": group_delay_samples,
            "latency_s": latency_s,
            "macs_per_s": taps * fs,
            "aa_stopband_hz": fs - f_max,
            "aa_order": aa_order,
            "meets_latency": meets_latency,
            "feasible": bool(aa_order <= max_aa_order
                             and meets_latency is not False),
        })

    valid = [c for c in candidates if c["valid"]]
    if not valid:
        raise ValueError(
            f"no candidate fs is above the Nyquist floor {nyquist_hz:g} Hz")

    # --- recommendation (recorded rationale, never silent) -----------------
    warnings: list = []
    feasible = [c for c in valid if c["feasible"]]
    rationale = [f"policy: {_RECOMMEND_POLICY}"]
    if feasible:
        pick = feasible[0]  # candidates are fs-sorted → lowest feasible fs
        rationale.append(
            f"picked fs = {pick['fs_hz']:g} Hz (OSR "
            f"{pick['oversampling_ratio']:.3g}): anti-alias order "
            f"{pick['aa_order']} <= max_aa_order {max_aa_order}"
            + (f", latency {pick['latency_s']:.4g} s <= {max_latency:g} s"
               if max_latency is not None else ""))
    else:
        pick = min(valid, key=lambda c: (c["aa_order"], c["fs_hz"]))
        warnings.append(
            "no candidate fs meets the feasibility bar "
            f"(aa order <= {max_aa_order}"
            + (f", latency <= {max_latency:g} s" if max_latency is not None
               else "")
            + ") - returning the least-bad point; widen "
            "transition_bandwidth_hz, relax max_latency_s/max_aa_order, or "
            "add higher fs candidates")
        rationale.append(
            f"NO feasible candidate - fell back to fs = {pick['fs_hz']:g} Hz "
            f"(lowest anti-alias order {pick['aa_order']})")
    for c in valid:
        if c is pick:
            continue
        if not c["feasible"]:
            why = []
            if c["aa_order"] > max_aa_order:
                why.append(f"aa order {c['aa_order']} > {max_aa_order}")
            if c["meets_latency"] is False:
                why.append(f"latency {c['latency_s']:.4g} s > {max_latency:g} s")
            rationale.append(
                f"rejected fs = {c['fs_hz']:g} Hz: {'; '.join(why)}")
    fs_rec = pick["fs_hz"]

    # --- resolution ---------------------------------------------------------
    bits_exact = (snr_db - 1.76) / 6.02
    bits = bits_for_snr(snr_db, headroom_bits)
    resolution = {
        "bits": bits,
        "bits_exact": bits_exact,
        "headroom_bits": headroom_bits,
        "achievable_snr_db": snr_for_bits(bits),
        "policy": _RESOLUTION_POLICY,
    }

    # --- anti-alias / reconstruction specs at the recommended fs ------------
    aa_spec = _analog_lpf_spec(f_max, fs_rec, aa_atten, aa_family, aa_ripple)

    recon_notes = []
    zoh_db = zoh_droop_db(fs_rec - f_max, fs_rec)
    if zoh_credit:
        recon_atten = recon_budget - zoh_db
        recon_notes.append(
            f"zero-order-hold sinc droop provides {zoh_db:.2f} dB at the "
            f"first image edge {fs_rec - f_max:g} Hz - credited against the "
            f"{recon_budget:g} dB image-rejection budget")
        if recon_atten < 1.0:
            recon_atten = 1.0
            recon_notes.append(
                "ZOH droop covers (nearly) the whole budget - analog "
                "requirement clamped to 1 dB (a first-order smoothing "
                "RC still recommended)")
    else:
        recon_atten = recon_budget
    recon_spec = _analog_lpf_spec(f_max, fs_rec, recon_atten,
                                  aa_family, aa_ripple)
    recon_order = required_order(aa_family, f_max, fs_rec - f_max,
                                 recon_atten, aa_ripple)

    result: dict = {
        "ok": True,
        "request": {
            "signal_bandwidth_hz": f_max,
            "snr_db": snr_db,
            "transition_bandwidth_hz": transition_hz,
            "digital_stopband_atten_db": dig_atten,
            "headroom_bits": headroom_bits,
            "aa_family": aa_family,
            "aa_ripple_db": aa_ripple,
            "aa_stopband_atten_db": aa_atten,
            "recon_image_rejection_db": recon_budget,
            "dac_zoh_credit": zoh_credit,
            "max_aa_order": max_aa_order,
            "max_latency_s": max_latency,
            "interface": interface,
            "channels": channels,
            "processor_class": processor_class,
            "defaults_applied": defaults_applied,
        },
        "nyquist_hz": nyquist_hz,
        "resolution": resolution,
        "fs_candidates": candidates,
        "recommended": {
            "fs_hz": fs_rec,
            "oversampling_ratio": pick["oversampling_ratio"],
            "fir_taps": pick["fir_taps"],
            "latency_s": pick["latency_s"],
            "aa_order": pick["aa_order"],
            "feasible": bool(feasible),
            "rationale": rationale,
        },
        "digital_filter": {
            "taps": pick["fir_taps"],
            "group_delay_samples": pick["group_delay_samples"],
            "latency_s": pick["latency_s"],
            "macs_per_s": pick["macs_per_s"],
            "transition_bandwidth_hz": transition_hz,
            "stopband_atten_db": dig_atten,
            "formula": ("harris: N = A/(22*(transition/fs)), rounded up to "
                        "odd (Type-I linear phase)"),
        },
        "anti_alias_filter_spec": aa_spec,
        "anti_alias_order_estimate": pick["aa_order"],
        "reconstruction_filter_spec": recon_spec,
        "reconstruction_order_estimate": recon_order,
        "zoh_droop_db": zoh_db,
        "adc_requirement": _part_requirement(
            "adc", bits, fs_rec, snr_db, interface, channels),
        "dac_requirement": _part_requirement(
            "dac", bits, fs_rec, snr_db, interface, channels),
        "processor_requirement": _processor_requirement(
            processor_class, pick["macs_per_s"], fs_rec, bits),
    }
    if recon_notes:
        result["reconstruction_notes"] = recon_notes
    if warnings:
        result["warnings"] = warnings
    return result
