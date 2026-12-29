"""Top-level ``synthesize_filter``.

Split out of :mod:`filter_synthesis` (SR-1681); re-exported there.
"""
from __future__ import annotations

import math

import numpy as np
from silkrein.analysis.authoring.filter_synth_values import (
    format_value,
    snap_e_series,
)
from silkrein.authoring.authoring.filter_synth_biquad import (
    _biquad_response,
    _geffe_bp_pairs,
    _mfb_bp,
    _mfb_lp,
    _rc_stage,
    _sallen_key_hp,
    _sallen_key_lp,
)
from silkrein.authoring.authoring.filter_synth_emit import (
    _active_circuit_spec,
    _passive_circuit_spec,
    _spice_deck,
)
from silkrein.authoring.authoring.filter_synth_gain import (
    asked_gain,
    bandpass_stage_gains,
    check_passband_gain,
    check_request_keys,
    lowpass_stage_gain,
    nearest_gain,
)
from silkrein.authoring.authoring.filter_synth_ladder import (
    _ladder_denormalize,
    _ladder_response,
)
from silkrein.authoring.authoring.filter_synth_opamp import (
    _cascade_finite,
    _check_opamp,
    _opamp_requirements,
)
from silkrein.authoring.authoring.filter_synth_prototype import (
    _FAMILIES,
    _KINDS,
    _TOPOLOGIES,
    butterworth_g,
    chebyshev_g,
    lowpass_poles,
    required_order,
)
from silkrein.authoring.authoring.filter_synth_verify import (
    _verify,
)


def synthesize_filter(request: dict) -> dict:
    """Synthesize component values for a filter response spec.

    Request keys:
      kind: lowpass | highpass | bandpass | bandstop
      family: butterworth (default) | chebyshev | bessel
      topology: passive_lc (default) | sallen_key | mfb | rc
      cutoff_hz (LP/HP) or center_hz + bandwidth_hz (BP/BS)
      order: explicit, or derived from stopband_hz + stopband_atten_db
      ripple_db: chebyshev passband ripple (default 0.5)
      impedance_ohm: passive termination (default 50)
      gain: passband gain magnitude of the whole filter (default 1), shared by
        the mfb stages; any other topology is unity gain and refuses another
        value. A band-pass that names no gain keeps every stage at unity, and
        a warning states what the cascade then has at its centre; a wide one can
        carry little gain, and falls short of more in ``verification``. For passive_lc
        it is the insertion gain: 1 is the matched divider's level
      e_series: str for all, or {"r": "E96", "c": "E24", "l": "E24"} (the default)
      include_terminations: put RS/RL into the emitted circuit_spec (default False)
      corner_tol: verification corner tolerance (default 0.10)
      signal: {"v_peak": 1.0, "bias_v": <mid-rail>, "f_max_hz": <kind default>}
        — the signal the active checks are evaluated against
      opamp: real part parameters for active topologies —
        {"gbw_hz" (required), "aol", "slew_v_per_us",
         "supply": {"vcc", "vee"}, "supply_min_v", "supply_max_v" (the
         VCC-VEE span the part runs on), "rail_to_rail_input",
         "rail_to_rail_output", "cm_headroom_low_v", "cm_headroom_high_v",
         "output_headroom_v", "en_nv_rthz", "in_pa_rthz"}; any other key
         is named in ``warnings``
      supply, design: rails and targets for ``opamp_profile``

    A key that is none of these is refused, with the closest one named.

    Returns component values per stage/branch (exact and E-series snapped),
    an analytic verification measured from the snapped values, a buildable
    ``circuit_spec`` for ``build_project``, and a ``spice_deck`` for the
    ngspice round-trip.

    Active topologies never pass silently on an ideal op-amp:
    ``opamp_requirements`` (derived min GBW by bisection on the realized
    curves, min slew from the signal, swing/CM needs) is always emitted as
    the part-selection handoff; with ``opamp`` given, ``opamp_check`` runs
    the realized-response / slew / supply-span / output-swing / input-CM / noise checks
    from the actual component values and **gates ``meets_spec``**; without
    it, ``opamp_model: "ideal"`` plus a warning is attached.
    """
    req = dict(request)
    check_request_keys(req)
    kind = req.get("kind", "lowpass")
    family = req.get("family", "butterworth")
    topology = req.get("topology", "passive_lc")
    if kind not in _KINDS:
        raise ValueError(f"kind must be one of {_KINDS}")
    if family not in _FAMILIES:
        raise ValueError(f"family must be one of {_FAMILIES}")
    if topology not in _TOPOLOGIES:
        raise ValueError(f"topology must be one of {_TOPOLOGIES}")

    ripple = float(req.get("ripple_db", 0.5))
    r0 = float(req.get("impedance_ohm", 50.0))
    es = req.get("e_series") or {}
    if isinstance(es, str):
        es = {"r": es, "c": es, "l": es}
    e_r = es.get("r", "E96")
    e_c = es.get("c", "E24")
    e_l = es.get("l", "E24")

    if kind in ("lowpass", "highpass"):
        if "cutoff_hz" not in req:
            raise ValueError("lowpass/highpass needs cutoff_hz")
        req["cutoff_hz"] = float(req["cutoff_hz"])
    else:
        if "center_hz" not in req or "bandwidth_hz" not in req:
            raise ValueError("bandpass/bandstop needs center_hz + bandwidth_hz")
        req["center_hz"] = float(req["center_hz"])
        req["bandwidth_hz"] = float(req["bandwidth_hz"])

    order = req.get("order")
    if order is None:
        if req.get("stopband_hz") and req.get("stopband_atten_db"):
            if kind not in ("lowpass", "highpass"):
                raise ValueError("order derivation supports lowpass/highpass only")
            fc = req["cutoff_hz"]
            fs_ = float(req["stopband_hz"])
            atten = float(req["stopband_atten_db"])
            if kind == "highpass":
                if fs_ >= fc:
                    raise ValueError("highpass stopband_hz must be below cutoff_hz")
                order = required_order(family, 1.0, fc / fs_, atten, ripple)
            else:
                order = required_order(family, fc, fs_, atten, ripple)
        else:
            raise ValueError("give order, or stopband_hz + stopband_atten_db")
    order = int(order)
    if order < 1:
        raise ValueError("order must be >= 1")
    req.update(order=order, ripple_db=ripple, impedance_ohm=r0,
               topology=topology, family=family, kind=kind)
    gain = req["gain"] = asked_gain(req, kind, topology, order)

    result: dict = {"ok": True, "request": {
        k: req[k] for k in ("kind", "family", "topology", "order", "ripple_db",
                            "impedance_ohm", "cutoff_hz", "center_hz",
                            "bandwidth_hz", "stopband_hz", "stopband_atten_db")
        if req.get(k) is not None
    }}

    if topology == "passive_lc":
        if family == "bessel":
            raise ValueError(
                "bessel passive ladders are not supported (no closed-form "
                "g-values); use sallen_key/mfb, or a butterworth/chebyshev ladder"
            )
        if family == "chebyshev":
            g, g_load = chebyshev_g(order, ripple)
        else:
            g, g_load = butterworth_g(order), 1.0
        # Shunt-first ladder: for even n the last element is a series L, so
        # g_{n+1} is a *conductance* — the load resistance is r0/g_load
        # (odd n: g_load = 1 either way). Verified equiripple by the ABCD
        # response check.
        rl = r0 / g_load
        if kind in ("lowpass", "highpass"):
            branches = _ladder_denormalize(g, kind, r0, 2 * math.pi * req["cutoff_hz"])
        else:
            branches = _ladder_denormalize(
                g, kind, r0, 0.0,
                2 * math.pi * req["center_hz"], 2 * math.pi * req["bandwidth_hz"])
        snapped = [
            {**br, "elements": [
                {"type": el["type"], "exact": el["value"],
                 "value": snap_e_series(
                     el["value"], e_l if el["type"] == "L" else e_c)}
                for el in br["elements"]]}
            for br in branches
        ]
        result["load_ohm"] = rl
        result["ladder"] = [
            {"position": br["position"], "connection": br["connection"],
             "elements": [
                 {"type": el["type"],
                  "value": format_value(el["value"],
                                        "H" if el["type"] == "L" else "F"),
                  "value_si": el["value"], "exact_si": el["exact"]}
                 for el in br["elements"]]}
            for br in snapped
        ]
        exact_branches = [
            {**br, "elements": [{"type": el["type"], "value": el["exact"]}
                                for el in br["elements"]]}
            for br in snapped
        ]
        verification = {
            "method": "analytic_abcd",
            "exact": _verify(kind, family,
                             lambda f: _ladder_response(exact_branches, f, r0, rl),
                             req),
            "snapped": _verify(kind, family,
                               lambda f: _ladder_response(snapped, f, r0, rl),
                               req),
        }
        check_passband_gain(
            verification["snapped"], lambda f: _ladder_response(snapped, f, r0, rl),
            kind, req, judge=gain is not None)
        result["circuit_spec"] = _passive_circuit_spec(
            snapped, r0, rl, bool(req.get("include_terminations", False)))
    else:
        if kind == "bandstop":
            raise ValueError("active bandstop is not supported; use passive_lc")
        judged = gain is not None or kind != "bandpass"

        def design(total: float | None) -> tuple[list, dict]:
            stages = _active_stages(req, total, e_r, e_c)
            ver = _verify(kind, family, lambda f: _biquad_response(stages, f), req)
            return stages, check_passband_gain(
                ver, lambda f: np.abs(_cascade_finite(stages, f, None)[0]),
                kind, req, judge=judged)

        stages, snapped_check = nearest_gain(design, gain, can_trim=topology == "mfb")
        result["stages"] = [
            {**st,
             "components": {k: format_value(v, "F" if k[0] == "C" else "")
                            for k, v in st["components"].items()},
             "components_si": dict(st["components"])}
            for st in stages
        ]
        verification = {"method": "analytic_biquad", "snapped": snapped_check}
        if not judged:
            result.setdefault("warnings", []).append(
                "no gain was asked: every stage is at unity and the band-pass has "
                f"{snapped_check['passband_gain_db']:+.2f} dB at its centre; "
                "give request['gain'] to set it")
        result["circuit_spec"] = _active_circuit_spec(stages)
        uses_opamp = any(not st["type"].startswith("rc_") for st in stages)
        if uses_opamp:
            result["opamp_requirements"] = _opamp_requirements(
                stages, kind, req)
            result["opamp_profile"] = _profile(stages, kind, req, result)
            if req.get("opamp"):
                result["opamp_check"] = _check_opamp(
                    stages, kind, family, req, dict(req["opamp"]))
                result["opamp_model"] = "single_pole"
                unknown = result["opamp_check"].get("unknown_keys")
                if unknown:
                    result.setdefault("warnings", []).append(
                        "request['opamp'] key(s) not read, so not checked: "
                        + ", ".join(unknown))
            else:
                result["opamp_model"] = "ideal"
                result.setdefault("warnings", []).append(
                    "designed and verified with an IDEAL op-amp model - "
                    "pass request['opamp'] (gbw_hz, slew_v_per_us, supply, "
                    "en_nv_rthz, ...) to check a real part, or source one "
                    "meeting result['opamp_requirements']")

    result["verification"] = verification
    meets = verification["snapped"]["meets_spec"]
    if result.get("opamp_check") is not None:
        # no "works virtually": with a real part given, the realized
        # behavior gates the verdict.
        meets = bool(meets and result["opamp_check"]["ok"])
    result["meets_spec"] = meets
    result["spice_deck"] = _spice_deck(result)
    return result


def _active_stages(req: dict, gain: float | None, e_r: str, e_c: str) -> list:
    """The cascade for ``req`` with snapped values; the MFB stages share ``gain``."""
    kind, topology, order = req["kind"], req["topology"], req["order"]
    if topology == "rc":
        if order != 1 or kind not in ("lowpass", "highpass"):
            raise ValueError("rc topology is first-order lowpass/highpass only")
        return [_rc_stage(kind, 2 * math.pi * req["cutoff_hz"], e_r, e_c)]
    poles = lowpass_poles(req["family"], order, req["ripple_db"])
    if kind == "bandpass":
        if topology != "mfb":
            raise ValueError("active bandpass uses topology='mfb'")
        w0 = 2 * math.pi * req["center_hz"]
        dw = 2 * math.pi * req["bandwidth_hz"]
        pairs = []
        for p in poles:
            if abs(p.imag) <= 1e-9:
                pairs.append((w0, w0 / (dw * abs(p.real))))
            else:
                pairs.extend(_geffe_bp_pairs(p, w0, dw))
        return [_mfb_bp(wi, qi, h0, e_r, e_c) for (wi, qi), h0 in zip(
            pairs, bandpass_stage_gains(gain, pairs, w0), strict=True)]
    wc = 2 * math.pi * req["cutoff_hz"]
    h0 = lowpass_stage_gain(gain, order)
    stages = []
    for p in poles:
        if abs(p.imag) <= 1e-9:
            w_st = wc * abs(p.real) if kind == "lowpass" else wc / abs(p.real)
            stages.append(_rc_stage(kind, w_st, e_r, e_c))
            continue
        w0n = abs(p)
        qn = w0n / (2 * abs(p.real))
        w_st = wc * w0n if kind == "lowpass" else wc / w0n
        if topology == "sallen_key":
            stages.append(_sallen_key_lp(w_st, qn, e_r, e_c)
                          if kind == "lowpass"
                          else _sallen_key_hp(w_st, qn, e_r, e_c))
        else:  # mfb
            if kind != "lowpass":
                raise ValueError("mfb supports lowpass and bandpass")
            stages.append(_mfb_lp(w_st, qn, h0, e_r, e_c))
    return stages


def _profile(stages: list, kind: str, req: dict, result: dict) -> dict:
    """The ideal op-amp for this design (:mod:`filter_synth_opamp_select`)."""
    from silkrein.authoring.authoring.filter_synth_opamp_select import (
        opamp_ideal_profile,
    )
    supply = (req.get("opamp") or {}).get("supply") or req.get("supply")
    return opamp_ideal_profile(
        stages, kind, req, supply=supply, design=req.get("design"),
        min_gbw_hz=result["opamp_requirements"]["min_gbw_hz"])
