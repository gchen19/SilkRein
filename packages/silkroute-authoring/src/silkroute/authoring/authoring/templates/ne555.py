"""555-timer design templates — circuit *synthesis* from a named topology.

Each builder takes a small parameter dict, solves the standard 555 timing
equations, snaps component values to E-series preferred values, and emits a
buildable ``{"parts": [...], "nets": [...]}`` circuit_spec (the same dict shape
``build_project`` / ``describe_circuit`` consume). This is distinct from the
sch_gd *layout* motifs and the datasheet *layout* recipes: templates produce
the circuit (parts + nets); layout happens afterwards in ``build_project``.

Standard 555 pin map (``Timer:NE555P``, extends ``NE555D``)::

    1 GND   2 TRIG   3 OUT   4 ~RST   5 CONT/CV   6 THRES   7 DISCH   8 VCC

Footprint note: these are jellybean through-hole topologies, so by default
(``mount="tht"``) each part's ``footprint`` is the real TH land pattern
(DIP-8 / axial R / disc C / DO-35 / 3386P pot / 2.54 mm header — KiCad
library footprints, placeable by ``build_project`` since SR-314/SR-315 closed).
``mount="smd"`` keeps the historical compact SMD chip placeholders instead.
Either way the TH land is mirrored in the part's ``Fab_Footprint`` property.
"""
from __future__ import annotations

import math
from functools import partial
from typing import Optional

from silkroute.authoring.authoring.templates.errors import TemplateError

# Reuse the existing E-series snapper + engineering-value formatter.
from silkroute.authoring.authoring.filter_synthesis import snap_e_series, format_value

# --- compact SMD placeholder footprints (mount="smd") ------------------------
_FP_IC = "SOIC-8"          # DIP-8 555 stand-in
_FP_PASSIVE = "0603"       # R / C
_FP_DIODE = "0805"         # 2-pad diode stand-in
_FP_POT = "SOT-23-6"       # 3-lead potentiometer stand-in
_FP_HEADER = "SOIC-8"      # 4-pin header stand-in

# Through-hole land patterns (mount="tht", the default).
_FAB_IC = "Package_DIP:DIP-8_W7.62mm"
_FAB_R = "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal"
_FAB_C = "Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P5.00mm"
_FAB_DIODE = "Diode_THT:D_DO-35_SOD27_P7.62mm_Horizontal"
_FAB_POT = "Potentiometer_THT:Potentiometer_Bourns_3386P_Vertical"
_FAB_HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"

# --- solver bounds -----------------------------------------------------------
# Preferred timing capacitors (film / ceramic decades) and resistor bounds.
_TIMING_CAPS = [
    1e-9, 2.2e-9, 4.7e-9, 10e-9, 22e-9, 47e-9, 100e-9,
    220e-9, 470e-9, 1e-6, 2.2e-6, 4.7e-6, 10e-6,
]
_R_MIN = 1e3
_R_MAX = 2.2e6
_R_TARGET = 1e5  # bias the C choice toward ~100k resistors

_CV_CAP = 10e-9    # pin-5 control-voltage decoupling (10nF)
_DECAP = 100e-9    # VCC bypass (100nF)
_TRIG_PULLUP = 10e3  # monostable TRIG idle pull-up to VCC (10k)


# --- parameter helpers -------------------------------------------------------
def _num(params: dict, key: str, default: Optional[float], *,
         lo: float = 0.0, hi: float = math.inf) -> Optional[float]:
    """Fetch a numeric param with range validation and clear errors."""
    if key not in params or params[key] is None:
        return default
    v = params[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise TemplateError(f"parameter {key!r} must be a number, got {v!r}")
    v = float(v)
    if not math.isfinite(v):
        raise TemplateError(f"parameter {key!r} must be finite, got {v!r}")
    if v <= lo:
        raise TemplateError(f"parameter {key!r} must be > {lo}, got {v}")
    if v > hi:
        raise TemplateError(f"parameter {key!r} must be <= {hi}, got {v}")
    return v


def _unknown_params(params: dict, allowed: set) -> None:
    extra = set(params) - allowed
    if extra:
        raise TemplateError(
            f"unknown parameter(s) {sorted(extra)}; "
            f"allowed: {sorted(allowed)}")


def _mount(params: dict) -> str:
    """Validate the shared ``mount`` param: ``"tht"`` (default) | ``"smd"``."""
    m = params.get("mount", "tht")
    if m not in ("tht", "smd"):
        raise TemplateError(f"mount must be 'tht' or 'smd', got {m!r}")
    return m


def _mount_note(mount: str) -> str:
    if mount == "tht":
        return ("Through-hole footprints emitted (DIP-8 / axial R / disc C / "
                "DO-35 / 3386P pot / 2.54mm header). Pass mount='smd' for "
                "compact SMD chip placeholders instead.")
    return ("SMD placeholder footprints emitted (mount='smd'); the "
            "through-hole equivalents are in each part's Fab_Footprint "
            "property.")


# TH courtyards (DIP-8 ~10x9mm, axial R ~10x4mm, 3386P pot ~10x10mm) are
# several times the chip-part lands the template coordinates were laid out
# for; scale placements about the U1 anchor so TH bodies don't collide
# (DRC courtyard/short clean — see test_pwm_tht_board_drc_clean).
_THT_SPREAD = 3.0
_THT_CENTER = (100.0, 50.0)


def _part(mount, ref, value, symbol, smd_fp, tht_fp, at, role=None):
    x, y = float(at[0]), float(at[1])
    if mount == "tht":
        cx, cy = _THT_CENTER
        x = cx + (x - cx) * _THT_SPREAD
        y = cy + (y - cy) * _THT_SPREAD
    p = {
        "ref": ref,
        "value": value,
        "symbol": symbol,
        "footprint": tht_fp if mount == "tht" else smd_fp,
        "at_mm": [x, y],
        "properties": {"Fab_Footprint": tht_fp},
    }
    if role:
        p["role"] = role
    return p


# --- ne555_astable -----------------------------------------------------------
def ne555_astable(params: dict) -> dict:
    """Synthesize a 555 astable oscillator.

    Params (all optional): ``vcc`` (default 5.0 V), and EITHER a target
    ``freq`` (Hz, default 1000) + ``duty`` (high fraction 0.5-1.0, default 0.6),
    OR explicit ``ra`` / ``rb`` / ``c`` (ohms / ohms / farads). Explicit values
    win over freq/duty.

    ``f = 1.44 / ((Ra + 2*Rb) * C)``, ``D = (Ra + Rb) / (Ra + 2*Rb)``.
    """
    _unknown_params(params, {"vcc", "freq", "duty", "ra", "rb", "c", "mount"})
    mount = _mount(params)
    part = partial(_part, mount)
    vcc = _num(params, "vcc", 5.0, lo=1.0, hi=18.0)

    ra = _num(params, "ra", None, lo=0.0, hi=1e9)
    rb = _num(params, "rb", None, lo=0.0, hi=1e9)
    c = _num(params, "c", None, lo=0.0, hi=1.0)
    explicit = [x is not None for x in (ra, rb, c)]

    if any(explicit):
        if not all(explicit):
            raise TemplateError(
                "when giving explicit values, supply all of ra, rb, c")
        ra_s, rb_s, c_s = ra, rb, c
        notes = ["using explicit Ra/Rb/C (no snapping)"]
    else:
        freq = _num(params, "freq", 1000.0, lo=0.0, hi=1e6)
        duty = _num(params, "duty", 0.6, lo=0.0, hi=1.0)
        if not (0.5 < duty < 0.95):
            raise TemplateError(
                f"astable duty must be in (0.5, 0.95); got {duty}. A standard "
                "555 astable cannot reach <=50% (Ra would be 0); use "
                "'ne555_pwm' for full-range duty control.")
        ra_s, rb_s, c_s, notes = _solve_astable(freq, duty)

    f_ach = 1.44 / ((ra_s + 2 * rb_s) * c_s)
    d_ach = (ra_s + rb_s) / (ra_s + 2 * rb_s)
    t_high = 0.693 * (ra_s + rb_s) * c_s
    t_low = 0.693 * rb_s * c_s

    parts = [
        part("U1", "NE555", "Timer:NE555P", _FP_IC, _FAB_IC, (100, 50)),
        part("R1", format_value(ra_s), "Device:R", _FP_PASSIVE, _FAB_R,
              (95, 40), role="passive"),
        part("R2", format_value(rb_s), "Device:R", _FP_PASSIVE, _FAB_R,
              (105, 45), role="passive"),
        part("C1", format_value(c_s, "F"), "Device:C", _FP_PASSIVE, _FAB_C,
              (110, 55), role="passive"),
        part("C2", format_value(_CV_CAP, "F"), "Device:C", _FP_PASSIVE,
              _FAB_C, (100, 60), role="decoupling"),
        part("C3", format_value(_DECAP, "F"), "Device:C", _FP_PASSIVE,
              _FAB_C, (90, 50), role="decoupling"),
    ]
    nets = [
        {"name": "VCC", "nodes": [["U1", "8"], ["U1", "4"], ["R1", "1"],
                                  ["C3", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"], ["C2", "2"],
                                  ["C3", "2"]]},
        {"name": "DISCH", "nodes": [["U1", "7"], ["R1", "2"], ["R2", "1"]]},
        {"name": "TIMING", "nodes": [["U1", "6"], ["U1", "2"], ["R2", "2"],
                                     ["C1", "1"]]},
        {"name": "CV", "nodes": [["U1", "5"], ["C2", "1"]]},
        {"name": "OUT", "nodes": [["U1", "3"]], "direction": "out"},
    ]
    achieved = {
        "vcc": vcc,
        "freq_hz": round(f_ach, 4),
        "duty_high": round(d_ach, 4),
        "t_high_s": t_high,
        "t_low_s": t_low,
        "ra_ohm": ra_s, "rb_ohm": rb_s, "c_farad": c_s,
    }
    notes.append("RESET (pin 4) tied to VCC; CV (pin 5) 10nF to GND; "
                 "100nF VCC decoupling; OUT (pin 3) exposed.")
    notes.append(_mount_note(mount))
    return _result("ne555_astable", parts, nets, achieved, notes)


def _solve_astable(freq: float, duty: float):
    best = None
    for c in _TIMING_CAPS:
        total = 1.44 / (freq * c)          # Ra + 2*Rb
        ra = total * (2 * duty - 1)
        rb = total * (1 - duty)
        if not (_R_MIN <= ra <= _R_MAX and _R_MIN <= rb <= _R_MAX):
            continue
        score = abs(math.log(total / _R_TARGET))
        if best is None or score < best[0]:
            best = (score, c, ra, rb)
    if best is None:
        f_lo, f_hi = _astable_freq_range(duty)
        raise TemplateError(
            f"freq {freq} Hz with duty {duty} not achievable with standard "
            f"caps and resistors in [{_R_MIN:g}, {_R_MAX:g}] ohm; achievable "
            f"range ~[{f_lo:.3g}, {f_hi:.3g}] Hz. Pass explicit ra/rb/c to "
            "override.")
    _, c, ra, rb = best
    ra_s = snap_e_series(ra, "E24")
    rb_s = snap_e_series(rb, "E24")
    c_s = snap_e_series(c, "E12")
    notes = [f"solved from freq/duty; snapped Ra→{format_value(ra_s)} "
             f"Rb→{format_value(rb_s)} C→{format_value(c_s, 'F')} (E24/E12)"]
    return ra_s, rb_s, c_s, notes


def _astable_freq_range(duty: float):
    """Freq extremes for the cap list with resistors pinned to their bounds."""
    # total = Ra+2Rb; with Ra=total(2D-1), Rb=total(1-D); the binding resistor
    # sets total. Smallest total (highest freq) uses smallest cap + min R.
    fs = []
    for c in _TIMING_CAPS:
        for total in (_R_MIN / (1 - duty), _R_MAX / (1 - duty)):
            fs.append(1.44 / (total * c))
    return min(fs), max(fs)


# --- ne555_monostable --------------------------------------------------------
def ne555_monostable(params: dict) -> dict:
    """Synthesize a 555 monostable (one-shot) timer.

    Params (all optional): ``vcc`` (default 5.0 V), and EITHER ``pulse_width``
    (seconds, default 1e-3) OR explicit ``r`` / ``c``. ``t = 1.1 * R * C``.
    The TRIG input (pin 2) is exposed as an interface net.
    """
    _unknown_params(params, {"vcc", "pulse_width", "r", "c", "mount"})
    mount = _mount(params)
    part = partial(_part, mount)
    vcc = _num(params, "vcc", 5.0, lo=1.0, hi=18.0)
    r = _num(params, "r", None, lo=0.0, hi=1e9)
    c = _num(params, "c", None, lo=0.0, hi=1.0)
    explicit = [r is not None, c is not None]

    if any(explicit):
        if not all(explicit):
            raise TemplateError("when giving explicit values, supply both r and c")
        r_s, c_s = r, c
        notes = ["using explicit R/C (no snapping)"]
    else:
        pw = _num(params, "pulse_width", 1e-3, lo=0.0, hi=1e3)
        r_s, c_s, notes = _solve_monostable(pw)

    t_ach = 1.1 * r_s * c_s
    parts = [
        part("U1", "NE555", "Timer:NE555P", _FP_IC, _FAB_IC, (100, 50)),
        part("R1", format_value(r_s), "Device:R", _FP_PASSIVE, _FAB_R,
              (95, 40), role="passive"),
        part("R2", format_value(_TRIG_PULLUP), "Device:R", _FP_PASSIVE,
              _FAB_R, (100, 35), role="passive"),
        part("C1", format_value(c_s, "F"), "Device:C", _FP_PASSIVE, _FAB_C,
              (110, 55), role="passive"),
        part("C2", format_value(_CV_CAP, "F"), "Device:C", _FP_PASSIVE,
              _FAB_C, (100, 60), role="decoupling"),
        part("C3", format_value(_DECAP, "F"), "Device:C", _FP_PASSIVE,
              _FAB_C, (90, 50), role="decoupling"),
    ]
    nets = [
        {"name": "VCC", "nodes": [["U1", "8"], ["U1", "4"], ["R1", "1"],
                                  ["R2", "1"], ["C3", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"], ["C2", "2"],
                                  ["C3", "2"]]},
        {"name": "TIMING", "nodes": [["U1", "6"], ["U1", "7"], ["R1", "2"],
                                     ["C1", "1"]]},
        # TRIG idles high through R2 pull-up; exposed for an external
        # falling-edge trigger. The pull-up also gives ERC a driver on the net.
        {"name": "TRIG", "nodes": [["U1", "2"], ["R2", "2"]], "direction": "in"},
        {"name": "CV", "nodes": [["U1", "5"], ["C2", "1"]]},
        {"name": "OUT", "nodes": [["U1", "3"]], "direction": "out"},
    ]
    achieved = {
        "vcc": vcc,
        "pulse_width_s": round(t_ach, 9),
        "r_ohm": r_s, "c_farad": c_s,
        "trig_pullup_ohm": _TRIG_PULLUP,
    }
    notes.append("RESET (pin 4) tied to VCC; CV (pin 5) 10nF to GND; "
                 "100nF VCC decoupling; TRIG (pin 2, R2 pull-up) + OUT "
                 "(pin 3) exposed.")
    notes.append("TRIG idles high via R2 pull-up (>= 1/3 VCC); pull it below "
                 "1/3 VCC to fire the one-shot.")
    notes.append(_mount_note(mount))
    return _result("ne555_monostable", parts, nets, achieved, notes)


def _solve_monostable(pw: float):
    for c in _TIMING_CAPS:
        r = pw / (1.1 * c)
        if _R_MIN <= r <= _R_MAX:
            r_s = snap_e_series(r, "E24")
            c_s = snap_e_series(c, "E12")
            notes = [f"solved from pulse_width; snapped R→{format_value(r_s)} "
                     f"C→{format_value(c_s, 'F')} (E24/E12)"]
            return r_s, c_s, notes
    t_lo = 1.1 * _R_MIN * _TIMING_CAPS[0]
    t_hi = 1.1 * _R_MAX * _TIMING_CAPS[-1]
    raise TemplateError(
        f"pulse_width {pw} s not achievable with standard caps and resistors "
        f"in [{_R_MIN:g}, {_R_MAX:g}] ohm; achievable range "
        f"~[{t_lo:.3g}, {t_hi:.3g}] s. Pass explicit r/c to override.")


# --- ne555_pwm ---------------------------------------------------------------
def ne555_pwm(params: dict) -> dict:
    """Synthesize a constant-frequency diode-steered 555 PWM generator.

    The topology built by hand in the SR-314/SR-315 session: NE555 + R1 + pot +
    2x 1N4148 steering diodes + timing cap + CV cap + VCC decap + a 4-pin
    breakout header (VCC / GND / OUT / CTRL). The pot wiper sets the duty cycle
    while the diodes hold the total (charge + discharge) resistance ~constant,
    so frequency stays roughly fixed as duty sweeps ~0-100%.

    Params (all optional): ``vcc`` (default 5.0 V), ``freq`` (Hz, default 1000),
    ``r_pot`` (pot resistance, default 100e3), ``r1`` (discharge-limit resistor,
    default 1e3), and optional explicit ``c_timing`` (farads).
    """
    _unknown_params(params, {"vcc", "freq", "r_pot", "r1", "c_timing", "mount"})
    mount = _mount(params)
    part = partial(_part, mount)
    vcc = _num(params, "vcc", 5.0, lo=1.0, hi=18.0)
    freq = _num(params, "freq", 1000.0, lo=0.0, hi=1e6)
    r_pot = _num(params, "r_pot", 100e3, lo=1e3, hi=1e7)
    r1 = _num(params, "r1", 1e3, lo=100.0, hi=1e6)
    c_timing = _num(params, "c_timing", None, lo=0.0, hi=1.0)

    r_total = r1 + r_pot
    if c_timing is not None:
        c_s = c_timing
        notes = ["using explicit c_timing (no snapping)"]
    else:
        # Constant-frequency approximation: T ~= 0.693 * C * (R1 + Rpot).
        c = 1.0 / (0.693 * freq * r_total)
        c_s = snap_e_series(c, "E12")
        notes = [f"solved timing cap from freq; snapped C→"
                 f"{format_value(c_s, 'F')} (E12)"]

    f_ach = 1.0 / (0.693 * c_s * r_total)
    r_pot_s = snap_e_series(r_pot, "E24")
    r1_s = snap_e_series(r1, "E24")

    parts = [
        part("U1", "NE555", "Timer:NE555P", _FP_IC, _FAB_IC, (100, 50)),
        part("R1", format_value(r1_s), "Device:R", _FP_PASSIVE, _FAB_R,
              (95, 40), role="passive"),
        part("RV1", format_value(r_pot_s), "Device:R_Potentiometer", _FP_POT,
              _FAB_POT, (110, 45), role="passive"),
        part("D1", "1N4148", "Diode:1N4148", _FP_DIODE, _FAB_DIODE,
              (105, 38)),
        part("D2", "1N4148", "Diode:1N4148", _FP_DIODE, _FAB_DIODE,
              (105, 42)),
        part("C1", format_value(c_s, "F"), "Device:C", _FP_PASSIVE, _FAB_C,
              (115, 55), role="passive"),
        part("C2", format_value(_CV_CAP, "F"), "Device:C", _FP_PASSIVE,
              _FAB_C, (100, 60), role="decoupling"),
        part("C3", format_value(_DECAP, "F"), "Device:C", _FP_PASSIVE,
              _FAB_C, (90, 50), role="decoupling"),
        part("J1", "Conn_01x04", "Connector_Generic:Conn_01x04", _FP_HEADER,
              _FAB_HEADER, (125, 50), role="connector"),
    ]
    # Diode pad convention: pad 1 = K (cathode), pad 2 = A (anode).
    # Charge:  DISCH(7) -A|D1|K-> pot end1 -> wiper -> timing cap.
    # Discharge: timing -> wiper -> pot end3 -A|D2|K-> DISCH(7).
    nets = [
        {"name": "VCC", "nodes": [["U1", "8"], ["U1", "4"], ["R1", "1"],
                                  ["C3", "1"], ["J1", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"], ["C2", "2"],
                                  ["C3", "2"], ["J1", "2"]]},
        {"name": "DISCH", "nodes": [["U1", "7"], ["R1", "2"], ["D1", "2"],
                                    ["D2", "1"]]},
        {"name": "CHG_A", "nodes": [["D1", "1"], ["RV1", "1"]]},
        {"name": "DIS_B", "nodes": [["D2", "2"], ["RV1", "3"]]},
        {"name": "TIMING", "nodes": [["U1", "6"], ["U1", "2"], ["RV1", "2"],
                                     ["C1", "1"]]},
        {"name": "CV", "nodes": [["U1", "5"], ["C2", "1"], ["J1", "4"]]},
        {"name": "OUT", "nodes": [["U1", "3"], ["J1", "3"]], "direction": "out"},
    ]
    achieved = {
        "vcc": vcc,
        "freq_hz": round(f_ach, 4),
        "duty_range": [0.0, 1.0],
        "r1_ohm": r1_s, "r_pot_ohm": r_pot_s, "c_timing_farad": c_s,
    }
    notes.append("RESET (pin 4) tied to VCC; CV (pin 5) 10nF to GND + CTRL "
                 "breakout; 100nF VCC decoupling. Header J1 = VCC/GND/OUT/CTRL.")
    notes.append("Duty set by pot wiper; diodes keep charge+discharge R "
                 "~constant so frequency stays roughly fixed across the sweep.")
    notes.append(_mount_note(mount))
    return _result("ne555_pwm", parts, nets, achieved, notes)


# --- shared ------------------------------------------------------------------
def _result(name, parts, nets, achieved, notes):
    return {
        "template": name,
        "spec": {"parts": parts, "nets": nets},
        "achieved": achieved,
        "notes": notes,
    }
