"""The ideal op-amp for a synthesized active filter, and the parts that come closest.

``synthesize_filter`` designs its stages around an ideal op-amp and reports the
GBW / slew / swing a real one needs (``opamp_requirements``). The hand-authored
references and the bias buffer simply name an LM358. Neither says what the
*problem* asks of the part: which supply span it must run on, whether its
inputs must reach the rails, how much bias current the stage's resistors can
tolerate, how noisy it may be, what CMRR the topology needs, how much current
the output must source into its own feedback network, and how much quiescent
current the power budget allows.

:func:`opamp_ideal_profile` derives all of that from the snapped components of
the realized stages and the design targets, each figure with the formula that
produced it. Its ``requirement`` is a part-triage interchange dict
(``triage_parts`` / ``synthesize_design(part_selection="triage")`` take it
verbatim); the figures DigiKey does not publish as a parametric field (CMRR,
rail-to-rail input, unity-gain stability) are carried as ``advisory`` checks.
:func:`rank_opamp_candidates` runs the triage and then those advisory checks,
over distributor listings or the small offline :data:`REFERENCE_OPAMPS` table.
:func:`select_opamp` walks that ranking and picks the first part whose own
numbers pass the filter's ``opamp_check`` (``synthesize_design`` uses it, #584).

Stage conventions are :mod:`filter_synth_emit`'s: SK stages are unity
followers (``-IN`` tied to ``OUT``, signal on ``+IN``); MFB stages are inverting
(``+IN`` at the bias node).
"""
from __future__ import annotations

import math
from collections.abc import Callable
from types import SimpleNamespace

import numpy as np
from silkrein.authoring.authoring.filter_synth_opamp import (
    _4KT,
    _NO_CURRENT_NOISE,
    _analysis_grid,
    _cascade_finite,
    _output_noise,
    _required_gbw,
    _signal_spec,
)

__all__ = ["REFERENCE_OPAMPS", "opamp_ideal_profile", "opamp_model",
           "opamp_rails", "output_room", "rank_opamp_candidates", "select_opamp",
           "triage_across_currencies"]

#: Headroom a non-rail-to-rail part typically needs (V), used only to decide
#: whether rail-to-rail input / output is REQUIRED.
_CM_HEADROOM_V = 1.5
_OUT_HEADROOM_V = 1.0
#: Below this headroom the part must be rail-to-rail (V).
_RR_THRESHOLD_V = 0.3
#: Below this headroom, whether a classic output gets there depends on the part:
#: an LM358 stops 1.5 V under V+ (V).
_OUT_DOUBT_V = 2.0
_PASSIVE = "no op-amp stage: the filter is passive"
#: Advisory checks that rule a part out; the others are goals.
_HARD_ADVISORY = frozenset({"rail_to_rail_input", "cmrr_db", "unity_gain_stable"})


def opamp_rails(supplies: list) -> tuple[float, float, float]:
    """``(vcc, vee, bias)`` for the available rails: the highest positive one,
    the lowest negative one (else ground), and where the stages sit — ground
    between split rails, mid-supply on a single one."""
    vcc = max([v for v in supplies if v > 0], default=0.0)
    vee = min([v for v in supplies if v < 0], default=0.0)
    return vcc, vee, 0.0 if vcc and vee else (vcc + vee) / 2.0


def output_room(bias: float, peak: float, vcc: float, vee: float) -> tuple[float, bool]:
    """How close ``bias`` +/- ``peak`` comes to a rail (V, negative past it), and
    whether that needs a rail-to-rail output. The one place this is decided."""
    room = min(vcc - (bias + peak), (bias - peak) - vee)
    return room, room < _OUT_HEADROOM_V


def _dc_input_resistance(st: dict) -> dict:
    """DC resistance each input sees (caps open; source, OUT and GND are 0 Ω),
    and the stage's DC noise gain. Drives the offset and bias-current budget."""
    c, t = st["components"], st["type"]
    if t == "sallen_key_lp":
        return {"r_plus": c["R1"] + c["R2"], "r_minus": 0.0, "ng_dc": 1.0,
                "why": "+IN reaches the source through R1+R2; -IN is tied to OUT"}
    if t == "sallen_key_hp":
        return {"r_plus": c["R2"], "r_minus": 0.0, "ng_dc": 1.0,
                "why": "+IN returns to ground through R2; -IN is tied to OUT"}
    if t == "mfb_lp":
        r12 = c["R1"] * c["R2"] / (c["R1"] + c["R2"])
        return {"r_plus": 0.0, "r_minus": c["R3"] + r12,
                "ng_dc": 1.0 + c["R2"] / c["R1"],
                "why": "-IN sees R3 + R1||R2; DC noise gain 1+R2/R1"}
    if t == "mfb_bp":
        return {"r_plus": 0.0, "r_minus": c["R2"], "ng_dc": 1.0,
                "why": "-IN sees R2 to OUT; C1 blocks the input path at DC"}
    raise KeyError(t)                     # an unknown stage type


def _output_load_admittance(st: dict, f: float) -> float:
    """|Y| of the stage's own network hanging on OUT, its far ends taken at AC
    ground: an upper bound on the current the output sources into it."""
    c, t = st["components"], st["type"]
    w = 2 * math.pi * f
    if t == "sallen_key_lp":
        return w * c["C1"]
    if t == "sallen_key_hp":
        return 1.0 / c["R1"]
    if t == "mfb_lp":
        return 1.0 / c["R2"] + w * c["C2"]
    if t == "mfb_bp":
        return 1.0 / c["R2"] + w * c["C2"]
    return 0.0


def _input_admittance(st: dict, f: float) -> float:
    """|Y| of a stage's input element at AC ground (what it loads the previous
    stage with), upper bound."""
    c, t = st["components"], st["type"]
    w = 2 * math.pi * f
    if t in ("sallen_key_lp", "mfb_lp", "mfb_bp", "rc_lowpass"):
        return 1.0 / c["R1"]
    if t in ("sallen_key_hp", "rc_highpass"):
        return w * c["C1"]
    return 0.0


def _clause(out: list, field: str, op: str, value, unit, why: str) -> None:
    out.append({"field": field, "op": op, "value": value, "unit": unit, "why": why})


def opamp_ideal_profile(stages: list, kind: str, req: dict, *,
                        supply: dict | None = None,
                        design: dict | None = None,
                        min_gbw_hz: float | None = None) -> dict:
    """Every op-amp parameter the realized filter constrains, derived.

    ``stages`` are the raw (SI-valued) stages ``synthesize_filter`` designs.
    ``supply`` is ``{"vcc", "vee"}`` (V). ``design`` holds the optional targets:

    * ``snr_db`` — output SNR, noise counted up to ten times the corner;
    * ``offset_budget_v`` — DC error allowed at each stage output. Not given,
      1 % of the signal peak is assumed and the offset and bias-current limits
      from it are ``advisory``: a limit nobody stated rejects no part;
    * ``gain_error`` — fractional AC error allowed from finite CMRR (default
      1e-3, i.e. 60 dB below the signal);
    * ``supply_ripple_vpp`` — ripple on the rails, for a PSRR floor;
    * ``power_budget_w`` — total quiescent power for all op-amps;
    * ``load_ohm`` — what the last stage drives (default 10 kΩ).

    Returns ``{"requirement", "advisory", "derivation", "ideal", "stages",
    "notes", "unmet"}``. ``unmet`` names each target no op-amp can reach in this
    filter; the requirement has no clause for it, so a pick against the
    requirement alone does not meet it.
    """
    design = dict(design or {})
    active = [st for st in stages if not st["type"].startswith("rc_")]
    if not active:
        raise ValueError(_PASSIVE)
    sig = _signal_spec(req, kind, supply)
    freq = _analysis_grid(kind, req)
    _, cum = _cascade_finite(stages, freq, None)
    in_band = freq <= sig["f_max_hz"]
    x = SimpleNamespace(
        stages=stages, active=active, kind=kind, req=req, supply=supply,
        design=design, sig=sig, v_peak=sig["v_peak"], bias=sig["bias_v"],
        freq=freq, cum=cum, in_band=in_band,
        f_hi=float(freq[in_band].max()) if in_band.any() else sig["f_max_hz"],
        stage_peaks=[float(m.max()) * sig["v_peak"] for m in cum],
        sk=any(st["type"].startswith("sallen_key") for st in active),
        gain_err=float(design.get("gain_error", 1e-3)),
        cons=[], adv=[], notes=[], unmet=[], per_stage=[], ideal={})
    x.out_peak = max(x.stage_peaks)
    _dynamics(x, min_gbw_hz)
    span = _rails(x)
    ib_max = _dc_precision(x)
    _cmrr_psrr(x)
    matched = _noise(x)
    _drive_and_power(x, span)
    x.ideal.update(channels=len(active),
                   package_hint={1: "single", 2: "dual"}.get(len(active), "quad"),
                   input_stage_hint=_input_stage_hint(ib_max, matched))
    requirement = {
        "part_class": "opamp",
        "constraints": [{k: v for k, v in c.items() if k != "why"} for c in x.cons],
        "package_ceiling": None, "availability": None,
        # Among parts that meet every floor, prefer the quieter, then the
        # frugal one: extra GBW past the floor buys this filter nothing.
        "priorities": [f for f in ("input_noise_density_nv_sqrthz",
                                   "quiescent_current")
                       if any(c["field"] == f for c in x.cons)] + ["price"],
        **_operating_point(x, span),
    }
    return {"requirement": requirement, "advisory": x.adv,
            "derivation": x.cons + x.adv, "ideal": x.ideal, "stages": x.per_stage,
            "assumes": {"signal": sig, "supply": supply, "design": design},
            "notes": x.notes + x.unmet, "unmet": x.unmet}


def _operating_point(x, span: float | None) -> dict:
    """The supply and input range the figures must hold at (#590), from V-."""
    if not span:
        return {}
    vee = float(x.supply.get("vee", 0.0))
    lo, hi = (round(v - vee, 3) for v in x.ideal["input_cm_range_v"])
    return {"operating_point": {
        "supply": {"value": round(span, 3), "unit": "V"},
        "input_common_mode": {"min": lo, "max": hi, "unit": "V"}}}


def _dynamics(x, min_gbw_hz) -> None:
    """GBW (the existing bisection) and slew (2*pi*f*V at each stage output)."""
    gbw = min_gbw_hz if min_gbw_hz is not None else _required_gbw(x.stages, x.kind, x.req)
    if gbw is not None:
        _clause(x.cons, "gain_bandwidth_hz", ">=", round(gbw, 1), "Hz",
                "bisected GBW keeping the realized passband within 0.5 dB of "
                "ideal, x5 safety (single-pole op-amp on the snapped parts)")
    else:
        x.notes.append("no single-pole GBW up to 1e7 x the corner holds the "
                       "passband within 0.5 dB — re-split the stages")
    slew = 0.0
    if x.in_band.any():
        f = x.freq[x.in_band]
        slew = max(float((2 * np.pi * f * m[x.in_band]).max()) for m in x.cum) * x.v_peak
    _clause(x.cons, "slew_rate_v_per_us", ">=", round(2 * slew / 1e6, 4), "V/us",
            "2*pi*f*Vpeak at the worst in-band stage output, x2 safety")


def _rails(x) -> float | None:
    """Supply span, output swing and input common mode against the rails."""
    bias, out_peak = x.bias, x.out_peak
    cm_lo = bias - (out_peak if x.sk else 0.0)
    cm_hi = bias + (out_peak if x.sk else 0.0)
    x.ideal.update(output_swing_v=[round(bias - out_peak, 3), round(bias + out_peak, 3)],
                   input_cm_range_v=[round(cm_lo, 3), round(cm_hi, 3)])
    if not x.supply:
        x.notes.append("supply not given — supply span, rail-to-rail and power "
                       "requirements skipped")
        return None
    vcc, vee = float(x.supply["vcc"]), float(x.supply.get("vee", 0.0))
    span = vcc - vee
    _clause(x.cons, "supply_voltage_v", "range", [round(span, 3), round(span, 3)],
            "V", f"the part's supply span must include VCC-VEE = {span:g} V")
    out_room, needs_rro = output_room(bias, out_peak, vcc, vee)
    room_hi, room_lo = vcc - cm_hi, cm_lo - vee
    x.ideal.update(output_headroom_v=round(out_room, 3),
                   input_cm_headroom_v=[round(room_lo, 3), round(room_hi, 3)])
    if out_room < 0:
        x.unmet.append(f"the signal ({bias - out_peak:g}..{bias + out_peak:g} V) "
                       f"exceeds the rails ({vee:g}..{vcc:g} V): no op-amp fixes "
                       "this — lower v_peak or the stage gain")
    if needs_rro:
        _clause(x.cons, "rail_to_rail_output", "==", True, None,
                f"output comes within {out_room:.3g} V of a rail "
                f"(< {_OUT_HEADROOM_V:g} V a classic output stage needs)")
    # A classic input needs ~1.5 V below V+; a ground-sensing one (LM358)
    # reaches V- but not V+. Rail-to-rail input is needed when the common
    # mode comes closer to V+ than that, or to within 0.3 V of V-.
    needs_rri = room_hi < _CM_HEADROOM_V or room_lo < _RR_THRESHOLD_V
    x.adv.append({"field": "rail_to_rail_input", "op": "==", "value": bool(needs_rri),
                  "why": (f"input common mode {cm_lo:g}..{cm_hi:g} V sits "
                          f"{room_lo:.3g} V above V- and {room_hi:.3g} V below V+; "
                          + ("SK +IN rides the signal" if x.sk else
                             "MFB inputs sit at the bias node"))})
    return span


def _dc_precision(x) -> float:
    """Offset and bias-current ceilings from the stage resistors; returns the
    bias-current ceiling (inf when no input sees resistance)."""
    stated = x.design.get("offset_budget_v") is not None
    budget = float(x.design["offset_budget_v"]) if stated else 0.01 * x.v_peak
    out, goal = (x.cons, "") if stated else (
        x.adv, " (an assumed 1 % budget: a goal, not a pass bar)")
    vos_max, ib_max = math.inf, math.inf
    for i, st in enumerate(x.active):
        dc = _dc_input_resistance(st)
        r_in = max(dc["r_plus"], dc["r_minus"])
        vos_max = min(vos_max, budget / 2.0 / dc["ng_dc"])
        if r_in > 0:
            ib_max = min(ib_max, budget / 2.0 / (dc["ng_dc"] * r_in))
        x.per_stage.append({"stage": i + 1, "type": st["type"],
                            "dc_source_resistance_ohm": round(r_in, 1),
                            "dc_noise_gain": round(dc["ng_dc"], 4), "dc_note": dc["why"],
                            "peak_out_v": round(x.stage_peaks[x.stages.index(st)], 4)})
    _clause(out, "input_offset_voltage", "<=", float(f"{vos_max:.3g}"), "V",
            f"half the {budget:g} V per-stage output DC budget, / DC noise gain{goal}")
    if math.isfinite(ib_max):
        _clause(out, "input_bias_current", "<=", float(f"{ib_max:.3g}"), "A",
                f"half the DC budget / (noise gain * DC resistance at the input){goal}")
    return ib_max


def _cmrr_psrr(x) -> None:
    """CMRR: only a follower's inputs move with the signal. PSRR from ripple."""
    if x.sk:
        cmrr = 20 * math.log10(x.out_peak / (x.gain_err * x.v_peak))
        x.adv.append({"field": "cmrr_db", "op": ">=", "value": round(cmrr, 1),
                      "why": f"SK +IN swings {x.out_peak:g} V peak; CM error must "
                             f"stay {x.gain_err:g} x the signal — read CMRR at "
                             f"{x.f_hi:g} Hz, not the DC figure"})
    else:
        x.adv.append({"field": "cmrr_db", "op": ">=", "value": 0.0,
                      "why": "MFB inputs sit at a fixed bias: CMRR does not limit it"})
    if x.design.get("supply_ripple_vpp") is not None:
        target = x.gain_err * x.v_peak
        psrr = 20 * math.log10(float(x.design["supply_ripple_vpp"]) / 2 / target)
        x.adv.append({"field": "psrr_db", "op": ">=", "value": round(psrr, 1),
                      "why": f"rail ripple must land below {target:g} V at the output"})


def _noise(x) -> float:
    """An SNR-derived noise ceiling (when ``snr_db`` is given) and the
    resistor-matched goal; returns the matched density (nV/rtHz)."""
    matched = min(math.sqrt(_4KT * min(v for k, v in st["components"].items()
                                       if k.startswith("R"))) * 1e9
                  for st in x.active)
    snr = x.design.get("snr_db")
    if snr is not None:
        out = _output_noise(x.stages, x.kind, x.req)
        signal2 = (x.v_peak * out["gain"]) ** 2 / 2
        room = signal2 / 10 ** (float(snr) / 10) - out["resistor_v2"]
        if room <= 0:
            best = 10 * math.log10(signal2 / out["resistor_v2"]) if signal2 else -math.inf
            x.unmet.append(f"the resistors alone hold the output SNR at {best:.1f} dB, "
                           f"under the {snr:g} dB asked: no op-amp fixes this — lower "
                           "the impedances, raise v_peak or relax snr_db")
        else:
            en = math.sqrt(room / out["en_gain2"]) * 1e9
            _clause(x.cons, "input_noise_density_nv_sqrthz", "<=", round(en, 3),
                    "nV/sqrtHz", f"meets {snr:g} dB output SNR, noise counted up "
                    f"to {out['to_hz']:.4g} Hz, after the resistors' 4kTR")
    x.adv.append({"field": "input_noise_density_nv_sqrthz", "op": "<=",
                  "value": round(matched, 2),
                  "why": "noise-matched: no noisier than the smallest stage resistor's "
                         "own sqrt(4kTR) (a goal, not a pass bar)"})
    return matched


def _drive_and_power(x, span: float | None) -> None:
    """Output current into the stage's own network, quiescent current from the
    power budget, and unity-gain stability."""
    load = float(x.design.get("load_ohm", 10e3))
    i_out = 0.0
    for st in x.active:
        idx = x.stages.index(st)
        nxt = x.stages[idx + 1] if idx + 1 < len(x.stages) else None
        y = _output_load_admittance(st, x.f_hi) + (
            _input_admittance(nxt, x.f_hi) if nxt else 1.0 / load)
        i_out = max(i_out, x.stage_peaks[idx] * y)
    _clause(x.cons, "output_current", ">=", float(f"{1.5 * i_out:.3g}"), "A",
            "peak output x |Y| of the feedback network + next stage/load at the "
            "top in-band frequency, far ends at AC ground (an upper bound), x1.5")
    budget = x.design.get("power_budget_w")
    if budget is not None and span:
        iq = float(budget) / (len(x.active) * span)
        # the whole part's: every stage gets a package of its own, and the unused half
        # of a dual draws its current too
        _clause(x.cons, "quiescent_current", "<=", float(f"{iq:.3g}"), "A",
                f"{budget} W over {len(x.active)} package(s), one per stage, at {span:g} V")
    x.adv.append({"field": "unity_gain_stable", "op": "==", "value": True,
                  "why": "SK stages are unity followers" if x.sk else
                         "MFB noise gain falls toward 1 above the corner"})


def _input_stage_hint(ib_max: float, matched_nv: float) -> str:
    if ib_max < 1e-9:
        return (f"FET/CMOS input: the stage resistors allow only {ib_max:.2g} A "
                "of bias current")
    if matched_nv < 5:
        return ("bipolar low-noise input: the stage resistors are quiet "
                f"({matched_nv:.2g} nV/rtHz) and tolerate nA bias currents")
    return "either input type; choose on noise, supply and price"


# --- offline reference table -------------------------------------------------
#
# Typical datasheet figures for a few widely stocked op-amps, in DigiKey's
# parametric field names so ``triage_parts`` reads them unchanged. They exist
# so the profile can be ranked offline and in tests: they are TYPICAL values
# (not guaranteed limits) — confirm against the current datasheet before a
# design depends on one. Live listings come from ``triage_parts`` itself.

def _ref(mpn, mfr, gbw, sr, en, smin, smax, out_type, iq, ch, vos, ib, iout,
         *, cmrr, rri, ugs=True):
    return {"mpn": mpn, "manufacturer": mfr,
            "description": f"{mpn} op-amp (reference: typical datasheet values)",
            "parameters": {
                "Gain Bandwidth Product": gbw, "Slew Rate": sr,
                "Noise Density": en,
                "Voltage - Supply Span (Min)": smin,
                "Voltage - Supply Span (Max)": smax,
                "Output Type": out_type, "Current - Supply": iq,
                "Number of Circuits": ch, "Voltage - Input Offset": vos,
                "Current - Input Bias": ib, "Current - Output / Channel": iout},
            "advisory": {"cmrr_db": cmrr, "rail_to_rail_input": rri,
                         "unity_gain_stable": ugs},
            "reference_values": "typical"}


REFERENCE_OPAMPS: tuple = (
    _ref("LM358", "Texas Instruments", "700 kHz", "0.3V/µs", "40 nV/√Hz",
         "3 V", "32 V", "-", "350µA (x2 Channels)", "2", "3 mV", "20 nA", "30 mA",
         cmrr=80, rri=False),
    _ref("NE5532", "Texas Instruments", "10 MHz", "9V/µs", "5 nV/√Hz",
         "10 V", "30 V", "-", "4mA (x2 Channels)", "2", "500 µV", "200 nA", "38 mA",
         cmrr=100, rri=False),
    _ref("OPA197", "Texas Instruments", "10 MHz", "20V/µs", "5.5 nV/√Hz",
         "4.5 V", "36 V", "Rail-to-Rail", "1mA", "1", "25 µV", "5 pA", "65 mA",
         cmrr=120, rri=True),
    _ref("OPA1612", "Texas Instruments", "40 MHz", "27V/µs", "1.1 nV/√Hz",
         "4.5 V", "36 V", "-", "3.6mA (x2 Channels)", "2", "100 µV", "60 nA", "40 mA",
         cmrr=120, rri=False),
    _ref("MCP6002", "Microchip", "1 MHz", "0.6V/µs", "28 nV/√Hz",
         "1.8 V", "6 V", "Rail-to-Rail", "100µA (x2 Channels)", "2", "4.5 mV", "1 pA", "23 mA",
         cmrr=76, rri=True),
    _ref("AD8628", "Analog Devices", "2.5 MHz", "1V/µs", "22 nV/√Hz",
         "2.7 V", "5.5 V", "Rail-to-Rail", "850µA", "1", "1 µV", "30 pA", "30 mA",
         cmrr=140, rri=True),
)


def _advisory_check(adv: dict, cand: dict, fields: dict) -> dict | None:
    have = (cand.get("advisory") or {}).get(adv["field"])
    if have is None and adv.get("unit") in ("V", "A"):   # published by distributors
        have = getattr(fields.get(adv["field"]), "value", None)
    if have is None:
        return None
    if adv["op"] == "==":
        ok = bool(have) == bool(adv["value"]) or (not adv["value"])
    elif adv["op"] == ">=":
        ok = float(have) >= float(adv["value"])
    else:
        ok = float(have) <= float(adv["value"])
    return {"field": adv["field"], "required": adv["value"], "actual": have,
            "ok": bool(ok)}


def rank_opamp_candidates(profile: dict, candidates: list | None = None, *,
                          pull: bool = False, **triage_kwargs) -> dict:
    """Triage ``candidates`` (default :data:`REFERENCE_OPAMPS`) against the
    profile's requirement, then apply its advisory checks where a candidate
    carries the figure. A survivor failing an advisory check that is a hard
    requirement (rail-to-rail input needed, CMRR floor, unity-gain stability)
    is demoted below every survivor that passes. Returns the triage result plus
    ``ranked_with_advisory``, ``ideal`` and ``best_with_advisory``: the first MPN
    that passes, or ``None`` when none does or, with ``ranking="pareto"``, when
    several that pass share the front (#577). ``pull=True`` leaves a missing
    ``candidates`` to ``triage_parts``' own distributor search."""
    from silkrein.parts.footprints.triage import extract_fields, triage_parts

    cands = candidates
    if cands is not None or not pull:
        cands = list(REFERENCE_OPAMPS if cands is None else cands)
    res = triage_parts(profile["requirement"], cands, **triage_kwargs)
    if not res.get("ok"):
        return res
    rows, passing = [], []
    for row in res["ranked"]:
        fields = extract_fields("opamp", row["candidate"])
        checks = [c for c in (_advisory_check(a, row["candidate"], fields)
                              for a in profile["advisory"]) if c]
        failed = [c["field"] for c in checks
                  if not c["ok"] and c["field"] in _HARD_ADVISORY]
        rows.append({"mpn": row["candidate"].get("mpn"),
                     "triage_status": row["evaluation"]["status"],
                     "advisory": checks, "advisory_failed": failed,
                     "triage_rank": row["rank"]})
        if not failed:
            passing.append(row["candidate"])
    rows.sort(key=lambda r: (bool(r["advisory_failed"]), r["triage_rank"]))
    res["ranked_with_advisory"] = rows
    best = passing[0] if passing else None
    if triage_kwargs.get("ranking") == "pareto":
        # a part that only a failing one dominated is on the front without it
        best = triage_parts(profile["requirement"], passing, **triage_kwargs)["best"]
    res["best_with_advisory"] = best.get("mpn") if best else None
    res["ideal"] = profile["ideal"]
    return res


def triage_across_currencies(requirement: dict, triage: Callable[[dict], dict]) -> dict:
    """``triage(requirement)`` for a requirement derived here, whose caller cannot
    add exchange rates: candidates priced in several currencies are ranked
    without price, with triage's warning, instead of refused (#579)."""
    res = triage(requirement)
    if res.get("reason") != "currencies_not_comparable":
        return res
    res = triage({**requirement, "priorities": [
        p for p in requirement.get("priorities") or [] if p != "price"]})
    if res.get("ok"):
        res["warnings"].append("a derived requirement takes no exchange rates: give every "
                               "candidate's price in one currency to rank on it")
    return res


def _supply_limits(candidate: dict) -> dict:
    """``supply_min_v`` / ``supply_max_v``, each only when the listing gives it.

    ``extract_fields`` drops a span with one half missing, and a published 2.7 V
    minimum must hold on a 1.8 V rail without its maximum (#584). Where a merged
    candidate's vendors differ, the narrower limit counts (#581).
    """
    from silkrein.parts.footprints.triage import (
        CLASS_ATTRIBUTE_MAPS,
        stated_quantities,
    )

    names = next(s.attributes for s in CLASS_ATTRIBUTE_MAPS["opamp"]["fields"]
                 if s.field == "supply_voltage_v")
    out = {}
    for key, name, worst in zip(("supply_min_v", "supply_max_v"), names, (max, min),
                                strict=True):
        volts = [q.value for q in stated_quantities(candidate, name) if q.unit == "V"]
        if volts:
            out[key] = worst(volts)
    return out


def opamp_model(candidate: dict, supply: dict) -> dict:
    """The ``request["opamp"]`` parameters a candidate's listing publishes.

    A missing figure is left out. ``gbw_hz`` absent means ``opamp_check`` cannot
    run at all; a listing that says nothing about the input range is left to
    the check's non-rail-to-rail default, which :func:`select_opamp` reports.
    """
    from silkrein.parts.footprints.triage import extract_fields, field_readings

    fields = extract_fields("opamp", candidate)
    swing = field_readings("opamp", candidate).get("rail_to_rail_output") or []
    model: dict = {"supply": dict(supply),    # rail-to-rail only if no vendor says otherwise
                   "rail_to_rail_output": bool(swing) and all(x.value is True for x in swing)}
    for key, field, scale in (
            ("gbw_hz", "gain_bandwidth_hz", 1.0),
            ("slew_v_per_us", "slew_rate_v_per_us", 1.0),
            ("en_nv_rthz", "input_noise_density_nv_sqrthz", 1e9)):
        value = getattr(fields.get(field), "value", None)
        if value is not None:
            model[key] = value * scale
    model.update(_supply_limits(candidate))
    rri = (candidate.get("advisory") or {}).get("rail_to_rail_input")
    if rri is not None:
        model["rail_to_rail_input"] = bool(rri)
    return model


def _check_failures(check: dict) -> list[str]:
    """What a failed ``opamp_check`` failed on, with the numbers."""
    out = []
    for name in ("response", "slew", "output_swing", "input_common_mode", "supply_span"):
        block = check[name]
        if block.get("ok") is not False:
            continue
        if "range_needed_v" in block:
            (lo, hi), (alo, ahi) = block["range_needed_v"], block["range_available_v"]
            out.append(f"{name} needs {lo:g} to {hi:g} V, the part gives {alo:g} to {ahi:g} V")
        elif name == "supply_span":
            lo, hi = ("?" if block[k] is None else f"{block[k]:g}"
                      for k in ("part_min_v", "part_max_v"))
            out.append(f"supply_span {block['span_v']:g} V is outside the part's "
                       f"{lo} to {hi} V")
        elif name == "slew":
            out.append(f"slew needs {block['needed_v_per_us']:g} V/us, the part "
                       f"gives {block['available_v_per_us']:g} V/us")
        else:
            out.append(f"response is {block['max_passband_deviation_db']:g} dB off "
                       "the ideal curve in the passband")
    return out


def _elsewhere(ranked: dict, supply: dict) -> list[str]:
    """The figures that pass, and are not given for the project's supply (#590)."""
    fields = [c["field"] for c in ranked["evaluation"]["marginal_reasons"]
              if not ranked["field_sources"].get(c["field"], {})
              .get("operating_point", {}).get("shown", True)]
    return [(f"{', '.join(fields)}: not given for the {supply['vcc'] - supply['vee']:g} V "
             "supply")] if fields else []


def _unpublished(evaluation: dict, model: dict, supply: dict) -> list[str]:
    """The requirements the listing gives no figure for, so nothing judged them."""
    out = [f"{c['field']}: must be {c['required']} and the listing gives no figure"
           for c in evaluation["marginal_reasons"]
           if c["actual"] is None and c["field"] != "supply_voltage_v"]
    absent = [word for word, key in (("minimum", "supply_min_v"),
                                     ("maximum", "supply_max_v")) if key not in model]
    if absent:
        out.append(f"supply span: the part must run at {supply['vcc'] - supply['vee']:g} V "
                   f"and the listing gives no {' or '.join(absent)}")
    return out


def _unbuyable(candidate: dict) -> str | None:
    """Why nobody can buy the part, when its listing says so."""
    from silkrein.parts.footprints.triage import AvailabilityFloor, _check_availability

    floor = AvailabilityFloor(min_stock=1, lifecycle="active_or_nrnd")
    return "; ".join(c.note for c in _check_availability(floor, candidate)
                     if c.status == "fails") or None


def _judge(row: dict, ranked: dict, request: dict) -> dict:
    """``opamp_check`` on one ranked candidate: ``{"why", "check", "unverified"}``;
    ``why`` is None when the part may be used."""
    from silkrein.authoring.authoring.filter_synthesis import synthesize_filter

    gone = _unbuyable(ranked["candidate"])
    if gone:
        return {"why": gone}
    if row["advisory_failed"]:
        return {"why": "fails " + ", ".join(row["advisory_failed"])}
    model = opamp_model(ranked["candidate"], request["supply"])
    if "gbw_hz" not in model:
        return {"why": "the listing has no gain-bandwidth figure to check"}
    check = synthesize_filter({**request, "opamp": model})["opamp_check"]
    unverified = _unpublished(ranked["evaluation"], model, request["supply"])
    cm = check["input_common_mode"]
    if cm["ok"] is False and "rail_to_rail_input" not in model:
        # The listing does not say how close to the rails the inputs work, so
        # the failure is the check's assumed headroom, not the part's figure.
        lo, hi = cm["range_needed_v"]
        unverified.append(f"input common-mode range: the inputs must work from "
                          f"{lo:g} to {hi:g} V and the listing gives no range")
        cm = {**cm, "ok": None, "note": f"{cm['note']}; the listing gives no input range"}
        check = {**check, "input_common_mode": cm,
                 "skipped": [*check["skipped"], "input_common_mode"]}
        check["ok"] = all(check[k]["ok"] is not False for k in
                          ("response", "slew", "output_swing", "supply_span"))
    (lo, hi), supply = check["output_swing"]["range_needed_v"], request["supply"]
    room = min(supply["vcc"] - hi, lo - supply["vee"])
    if not model["rail_to_rail_output"] and _OUT_HEADROOM_V <= room < _OUT_DOUBT_V:
        unverified.append(f"output swing: the output must come within {room:.3g} V of a "
                          f"rail; {_OUT_HEADROOM_V:g} V is assumed to be enough and the "
                          "listing gives no figure")
    if (request.get("design") or {}).get("snr_db") is not None \
            and check["noise"].get("note") == _NO_CURRENT_NOISE:
        unverified.append(f"SNR: {_NO_CURRENT_NOISE}")
    unverified += _elsewhere(ranked, request["supply"])
    why = None if check["ok"] else "; ".join(_check_failures(check))
    return {"why": why, "check": check, "unverified": unverified}


def select_opamp(request: dict, candidates: list | None = None,
                 **triage_kwargs) -> dict:
    """The best-ranked part whose own numbers pass the filter's ``opamp_check``.

    ``request`` is a ``synthesize_filter`` request with ``supply`` and
    ``signal``; its ``opamp_profile`` is the requirement. No ``candidates``
    means a distributor pull; prices in several currencies are left out of the
    ranking (:func:`triage_across_currencies`). Returns ``{"profile", "triage", "pick",
    "refused"}``: ``pick`` is ``{"candidate", "row", "check", "unverified"}``
    or None, and ``refused`` names each better-ranked part and what it failed.
    Nothing is picked while the profile has a target no op-amp can meet
    (``profile["unmet"]``). ``triage``'s ``price_basis``, and its warning that
    another part is best at quantity, compare only parts that pass here. Its warning of a
    first part that is out of stock or going away is left out: that part is refused here.
    """
    from silkrein.authoring.authoring.filter_synthesis import synthesize_filter
    from silkrein.parts.footprints.triage_search import coverage_warnings
    from silkrein.parts.footprints.triage_warnings import NO_FLOOR

    profile = synthesize_filter(dict(request))["opamp_profile"]

    def rank(parts: list | None) -> dict:
        return triage_across_currencies(
            profile["requirement"], lambda req: rank_opamp_candidates(
                {**profile, "requirement": req}, parts, pull=True, **triage_kwargs))

    res = rank(candidates)
    out: dict = {"profile": profile, "triage": res, "pick": None, "refused": []}
    at_quantity = (res.get("price_basis") or {}).get("best_at_quantity")
    usable: list[dict] = []
    for row in [] if profile["unmet"] else res.get("ranked_with_advisory") or []:
        ranked = res["ranked"][row["triage_rank"] - 1]
        verdict = _judge(row, ranked, request)
        if verdict["why"] is None:
            usable.append(ranked["candidate"])
            out["pick"] = out["pick"] or {
                "candidate": ranked["candidate"], "row": row,
                "check": verdict["check"], "unverified": verdict["unverified"]}
            if not at_quantity:
                break
        elif out["pick"] is None:
            out["refused"].append({"mpn": row["mpn"], "why": verdict["why"]})
    if at_quantity:
        # triage compared every part at quantity; compare those that may be used
        again = rank(usable)
        for key in ("warnings", "price_basis"):
            res.pop(key, None)
            if again.get(key):
                res[key] = again[key]
        # the second ranking was given its parts, so it knows nothing of the search
        if missed := coverage_warnings(res.get("source") or {}):
            res["warnings"] = [*missed, *res.get("warnings", [])]
    kept = [w for w in res.pop("warnings", []) if NO_FLOOR not in w]
    if kept:
        res["warnings"] = kept
    return out
