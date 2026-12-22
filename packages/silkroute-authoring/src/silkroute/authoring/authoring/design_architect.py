"""Design architect (issue SR-98, session 1): requirement intake + the
architecture decision, as pure data.

The top-down entry point of the requirements→design path: take a user's
analog/mixed-signal filtering requirements (a Bode mask plus gain, SNR,
impedance and supply/power/size/cost constraints), validate them, derive
the boundary features (transition ratio, required order, Q, frequency
regime, power class), and choose the realization architecture —

    passive   LC/RC network, zero supply power
    active    op-amp (Sallen-Key / MFB) stages
    rf        distributed / transmission-line techniques (issue SR-95)
    digital   ADC → DSP → DAC chain (issue SR-99)

— via an ordered, data-expressed **decision table** (``DECISION_RULES``).
Each rule is a row: a name, an AND-list of clauses over derived features
(thresholds referenced by name from ``THRESHOLDS``), a verdict, and a
human-readable rationale template. ``decide_architecture`` evaluates every
row (first fired row wins) and returns the full audit trail: every rule
consulted with fired/passed status and the failing clauses, the winning
rationale, and the runner-up with why it lost. Contradictory masks are
rejected at intake with explicit messages; requirement sets no
architecture can realize return an explicit ``infeasible`` verdict with
the reason — never a forced pick.

The canonical mapping (issue SR-98):
    very sharp / high-Q / tunable / reconfigurable / very-low-frequency
        → digital (flags the ADC/DAC chain, SR-99)
    moderate analog with gain/buffering → active (op-amp)
    simple / high-power / highest-frequency-lumped → passive
    distributed RF → the SR-95 path

Downstream handoff (data only — this module never calls the executors):
the decision carries typed "next step" request stubs. Analog verdicts get
the Bode mask in ``synthesize_filter``'s request shape (SR-96, importable
here); digital verdicts get the plain-dict inputs of
``size_digital_filter_path`` (open PR SR-136 — shape mirrored, no import);
part needs are emitted as requirement dicts in the SR-89 triage interchange
shape (sibling PR SR-137 — plain dicts, no import). The op-amp requirement's
*contents* (GBW/slew/noise/supply math) are derived here (session 2,
``_opamp_requirement``) as an estimate that the synthesized filter's
``opamp_profile`` replaces; ADC/DAC/DSP contents remain placeholders (their
sizing is SR-136/SR-99); filter math itself belongs to SR-96/SR-99; rail
derivation to SR-100. Executor orchestration and the SPICE-AC verification
loop remain research-grade.

Boundary features are computed, not guessed: the order estimate reuses
``filter_synthesis.required_order`` (chebyshev estimate as the sharpness
measure — the cheapest analog realization; butterworth reported for
context).
"""

from __future__ import annotations

import math
import operator

from silkroute.authoring.authoring.filter_synth_opamp_select import (
    opamp_rails,
    output_room,
)
from silkroute.authoring.authoring.filter_synthesis import required_order

__all__ = [
    "ARCHITECTURES",
    "DECISION_RULES",
    "REGIME_BANDS",
    "THRESHOLDS",
    "decide_architecture",
    "derive_features",
    "validate_requirements",
]

ARCHITECTURES = ("passive", "active", "rf", "digital", "infeasible")

# --- thresholds (all decision-table numbers live here, by name) -----------------
#
# Every entry is cited by at least one rule clause or rationale; a threshold
# nobody references shouldn't exist any more than an untraceable rule row.

THRESHOLDS = {
    # regime band edges (Hz)
    "very_low_max_hz": 10.0,        # below: RC products reach seconds/pole
    "audio_max_hz": 20e3,           # audio band top
    "rf_lumped_min_hz": 50e6,       # above: op-amp economy is over
    "rf_distributed_min_hz": 500e6,  # above: board ~ fraction of wavelength
    # sharpness / order buildability
    "sharp_order_min": 7,           # chebyshev estimate at/above: brick-wall
    "analog_order_ceiling": 12,     # above: analog tolerance-infeasible
    "moderate_order_min": 3,        # at/above: audio LC inductors impractical
    "simple_order_max": 2,          # at/below: one or two passive elements
    "high_q_min": 20.0,             # analog BP sensitivity ~ Q^2
    # power classes (W)
    "high_power_min_w": 1.0,        # signal power actives/ADCs cannot pass
    "digital_power_floor_w": 10e-3,  # ~ADC + DSP + DAC quiescent floor
    "active_power_floor_w": 10e-6,  # micropower op-amp floor
    # frequency ceilings for the active path (Hz)
    "active_corner_max_hz": 10e6,   # above: GBW ≳ 100x corner is exotic
    "lc_practical_min_hz": 1e6,     # above: ladder L in nH-uH (small, high-Q)
}

# (name, lower bound Hz inclusive, upper bound Hz exclusive)
REGIME_BANDS = (
    ("very_low", 0.0, THRESHOLDS["very_low_max_hz"]),
    ("audio", THRESHOLDS["very_low_max_hz"], THRESHOLDS["audio_max_hz"]),
    ("high_speed", THRESHOLDS["audio_max_hz"], THRESHOLDS["rf_lumped_min_hz"]),
    ("rf_lumped", THRESHOLDS["rf_lumped_min_hz"],
     THRESHOLDS["rf_distributed_min_hz"]),
    ("rf_distributed", THRESHOLDS["rf_distributed_min_hz"], math.inf),
)


# --- intake schema + validation --------------------------------------------------

_KINDS = ("lowpass", "highpass", "bandpass", "bandstop")
_COST_LEVELS = ("low", "medium", "high")

_MASK_KEYS = {"kind", "cutoff_hz", "center_hz", "bandwidth_hz",
              "stopband_hz", "stopband_atten_db", "ripple_db", "order"}
_SIGNAL_KEYS = {"v_peak", "power_w", "f_max_hz"}
_CONSTRAINT_KEYS = {"supplies_v", "power_budget_w", "size_budget_mm2",
                    "cost_sensitivity", "tunable", "reconfigurable"}
_TOP_KEYS = {"bode_mask", "gain_db", "snr_db", "dynamic_range_db",
             "source_impedance_ohm", "load_impedance_ohm",
             "signal", "constraints"}


def _reject_unknown(given: dict, allowed: set, where: str) -> None:
    unknown = sorted(set(given) - allowed)
    if unknown:
        raise ValueError(
            f"unknown {where} key(s) {unknown}; allowed: {sorted(allowed)}")


def _positive(value, name: str) -> float:
    v = float(value)
    if not math.isfinite(v) or v <= 0:
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")
    return v


def validate_requirements(requirements: dict) -> dict:
    """Validate + normalize a requirement dict (the intake schema).

    Schema (all frequencies Hz, powers W, gains dB)::

        {
          "bode_mask": {
            "kind": "lowpass"|"highpass"|"bandpass"|"bandstop",
            "cutoff_hz": ...,            # lowpass/highpass
            "center_hz": ..., "bandwidth_hz": ...,   # bandpass/bandstop
            "stopband_hz": ..., "stopband_atten_db": ...,  # paired, LP/HP only
            "ripple_db": ...,            # passband ripple allowance (optional)
            "order": ...,                # explicit order (optional)
          },
          "gain_db": 0.0,                # in-band gain (negative = attenuator)
          "snr_db": ..., "dynamic_range_db": ...,        # optional
          "source_impedance_ohm": ..., "load_impedance_ohm": ...,  # optional
          "signal": {"v_peak": ..., "power_w": ..., "f_max_hz": ...},
          "constraints": {
            "supplies_v": [3.3, ...],    # rails already available
            "power_budget_w": ...,       # power available FOR the electronics
            "size_budget_mm2": ...,
            "cost_sensitivity": "low"|"medium"|"high",
            "tunable": False, "reconfigurable": False,
          },
        }

    Returns a normalized plain dict (floats coerced, defaults materialized)
    that re-validates to itself — the to/from-dict round trip. Raises
    ``ValueError`` with an explicit message on contradictions: a stopband
    edge inside the passband, attenuation not exceeding the ripple, a
    bandpass wider than twice its center, unknown keys, non-positive
    numbers.
    """
    if not isinstance(requirements, dict):
        raise ValueError("requirements must be a dict")
    _reject_unknown(requirements, _TOP_KEYS, "requirement")

    mask_raw = requirements.get("bode_mask")
    if not isinstance(mask_raw, dict):
        raise ValueError("requirements needs a 'bode_mask' dict")
    _reject_unknown(mask_raw, _MASK_KEYS, "bode_mask")

    kind = mask_raw.get("kind")
    if kind not in _KINDS:
        raise ValueError(f"bode_mask.kind must be one of {_KINDS}, got {kind!r}")

    mask: dict = {"kind": kind}
    if kind in ("lowpass", "highpass"):
        for bad in ("center_hz", "bandwidth_hz"):
            if mask_raw.get(bad) is not None:
                raise ValueError(
                    f"bode_mask.{bad} is bandpass/bandstop-only (kind={kind})")
        if mask_raw.get("cutoff_hz") is None:
            raise ValueError(f"kind={kind} needs bode_mask.cutoff_hz")
        mask["cutoff_hz"] = _positive(mask_raw["cutoff_hz"], "bode_mask.cutoff_hz")
    else:
        if mask_raw.get("cutoff_hz") is not None:
            raise ValueError(
                f"bode_mask.cutoff_hz is lowpass/highpass-only (kind={kind}); "
                "use center_hz + bandwidth_hz")
        for need in ("center_hz", "bandwidth_hz"):
            if mask_raw.get(need) is None:
                raise ValueError(f"kind={kind} needs bode_mask.{need}")
        mask["center_hz"] = _positive(mask_raw["center_hz"], "bode_mask.center_hz")
        mask["bandwidth_hz"] = _positive(
            mask_raw["bandwidth_hz"], "bode_mask.bandwidth_hz")
        if mask["bandwidth_hz"] >= 2 * mask["center_hz"]:
            raise ValueError(
                f"contradictory mask: bandwidth {mask['bandwidth_hz']:g} Hz >= "
                f"2x center {mask['center_hz']:g} Hz — the lower band edge "
                "would be at or below 0 Hz")

    # An explicit None reads as "not given" throughout the mask.
    has_fs = mask_raw.get("stopband_hz") is not None
    has_atten = mask_raw.get("stopband_atten_db") is not None
    if has_fs != has_atten:
        raise ValueError(
            "bode_mask.stopband_hz and bode_mask.stopband_atten_db must be "
            "given together (an edge without a depth, or vice versa, is not "
            "a stopband spec)")
    if has_fs:
        if kind in ("bandpass", "bandstop"):
            raise ValueError(
                "stopband-edge order derivation is lowpass/highpass-only "
                f"(kind={kind}); give an explicit bode_mask.order instead")
        mask["stopband_hz"] = _positive(mask_raw["stopband_hz"],
                                        "bode_mask.stopband_hz")
        mask["stopband_atten_db"] = _positive(
            mask_raw["stopband_atten_db"], "bode_mask.stopband_atten_db")
        fc = mask["cutoff_hz"]
        fs_ = mask["stopband_hz"]
        if kind == "lowpass" and fs_ <= fc:
            raise ValueError(
                f"contradictory mask: stopband edge {fs_:g} Hz is at or below "
                f"the passband edge {fc:g} Hz for a lowpass — the stopband "
                "sits inside the passband")
        if kind == "highpass" and fs_ >= fc:
            raise ValueError(
                f"contradictory mask: stopband edge {fs_:g} Hz is at or above "
                f"the passband edge {fc:g} Hz for a highpass — the stopband "
                "sits inside the passband")

    if mask_raw.get("ripple_db") is not None:
        ripple = float(mask_raw["ripple_db"])
        if ripple < 0:
            raise ValueError(f"bode_mask.ripple_db must be >= 0, got {ripple!r}")
        mask["ripple_db"] = ripple
        if has_fs and mask["stopband_atten_db"] <= ripple:
            raise ValueError(
                f"contradictory mask: stopband attenuation "
                f"{mask['stopband_atten_db']:g} dB does not exceed the "
                f"passband ripple {ripple:g} dB — the stopband would be "
                "inside the passband ripple channel")

    if mask_raw.get("order") is not None:
        order = mask_raw["order"]
        if not isinstance(order, int) or order < 1:
            raise ValueError(f"bode_mask.order must be an int >= 1, got {order!r}")
        mask["order"] = order

    out: dict = {"bode_mask": mask}

    out["gain_db"] = float(requirements.get("gain_db", 0.0))
    for key in ("snr_db", "dynamic_range_db"):
        if requirements.get(key) is not None:
            out[key] = _positive(requirements[key], key)
    for key in ("source_impedance_ohm", "load_impedance_ohm"):
        if requirements.get(key) is not None:
            out[key] = _positive(requirements[key], key)

    signal_raw = requirements.get("signal") or {}
    if not isinstance(signal_raw, dict):
        raise ValueError("requirements.signal must be a dict")
    _reject_unknown(signal_raw, _SIGNAL_KEYS, "signal")
    signal: dict = {}
    for key in ("v_peak", "power_w", "f_max_hz"):
        if signal_raw.get(key) is not None:
            signal[key] = _positive(signal_raw[key], f"signal.{key}")
    out["signal"] = signal

    cons_raw = requirements.get("constraints") or {}
    if not isinstance(cons_raw, dict):
        raise ValueError("requirements.constraints must be a dict")
    _reject_unknown(cons_raw, _CONSTRAINT_KEYS, "constraints")
    cons: dict = {}
    supplies = cons_raw.get("supplies_v")
    if supplies is not None:
        if not isinstance(supplies, (list, tuple)) or not supplies:
            raise ValueError(
                "constraints.supplies_v must be a non-empty list of rail "
                "voltages (negative rails allowed)")
        cons["supplies_v"] = [float(v) for v in supplies]
        if any(v == 0 for v in cons["supplies_v"]):
            raise ValueError("constraints.supplies_v entries must be non-zero")
    for key in ("power_budget_w", "size_budget_mm2"):
        if cons_raw.get(key) is not None:
            cons[key] = _positive(cons_raw[key], f"constraints.{key}")
    cost = cons_raw.get("cost_sensitivity", "medium")
    if cost not in _COST_LEVELS:
        raise ValueError(
            f"constraints.cost_sensitivity must be one of {_COST_LEVELS}, "
            f"got {cost!r}")
    cons["cost_sensitivity"] = cost
    for key in ("tunable", "reconfigurable"):
        cons[key] = bool(cons_raw.get(key, False))
    out["constraints"] = cons
    return out


# --- derived features -------------------------------------------------------------


def _regime(corner_hz: float) -> str:
    for name, lo, hi in REGIME_BANDS:
        if lo <= corner_hz < hi:
            return name
    return REGIME_BANDS[-1][0]


def derive_features(reqs: dict) -> tuple:
    """Boundary features from a *validated* requirement dict.

    Returns ``(features, notes)`` — the feature dict the decision table is
    evaluated over, and a per-feature derivation note (how each number was
    computed, so the audit trail bottoms out in formulas, not vibes).
    """
    mask = reqs["bode_mask"]
    kind = mask["kind"]
    cons = reqs["constraints"]
    notes: dict = {}

    corner_hz = mask.get("cutoff_hz") or mask["center_hz"]
    notes["corner_hz"] = ("bode_mask.cutoff_hz" if "cutoff_hz" in mask
                          else "bode_mask.center_hz")
    regime = _regime(corner_hz)
    notes["regime"] = (f"corner {corner_hz:g} Hz against REGIME_BANDS "
                       f"{[(n, lo, hi) for n, lo, hi in REGIME_BANDS]}")

    q = None
    if kind in ("bandpass", "bandstop"):
        q = mask["center_hz"] / mask["bandwidth_hz"]
        notes["q"] = "center_hz / bandwidth_hz (loaded Q of the band)"

    transition_ratio = None
    req_order = None
    req_order_bw = None
    ripple = mask.get("ripple_db", 0.5)
    if "stopband_hz" in mask:
        fc, fs_ = mask["cutoff_hz"], mask["stopband_hz"]
        atten = mask["stopband_atten_db"]
        transition_ratio = fs_ / fc if kind == "lowpass" else fc / fs_
        notes["transition_ratio"] = (
            "stopband_hz/cutoff_hz (lowpass) or cutoff_hz/stopband_hz "
            "(highpass) — always > 1")
        # Same normalization synthesize_filter uses for highpass masks.
        args = (fc, fs_) if kind == "lowpass" else (1.0, fc / fs_)
        req_order = required_order("chebyshev", args[0], args[1], atten, ripple)
        req_order_bw = required_order("butterworth", args[0], args[1], atten)
        notes["required_order"] = (
            f"filter_synthesis.required_order('chebyshev', ripple_db="
            f"{ripple:g}) — the cheapest classic analog realization, so it "
            "is the honest sharpness bound; butterworth reported for context")

    order_estimate = req_order or mask.get("order") or 1
    notes["order_estimate"] = (
        "required_order (mask-derived) if a stopband spec exists, else the "
        "explicit bode_mask.order, else 1")

    gain_db = reqs["gain_db"]
    needs_gain = gain_db > 0
    tunable = cons["tunable"]
    reconfigurable = cons["reconfigurable"]

    signal_power_w = reqs["signal"].get("power_w")
    high_power = (signal_power_w is not None
                  and signal_power_w >= THRESHOLDS["high_power_min_w"])
    notes["high_power"] = (
        f"signal.power_w >= high_power_min_w ({THRESHOLDS['high_power_min_w']:g} "
        "W); None (unstated) is treated as small-signal")

    power_budget_w = cons.get("power_budget_w")
    digital_power_ok = (power_budget_w is None
                        or power_budget_w >= THRESHOLDS["digital_power_floor_w"])
    active_power_ok = (power_budget_w is None
                       or power_budget_w >= THRESHOLDS["active_power_floor_w"])
    notes["digital_power_ok"] = (
        "power_budget_w is unstated or >= digital_power_floor_w "
        f"({_eng(THRESHOLDS['digital_power_floor_w'], 'W')} ~ ADC+DSP+DAC "
        "quiescent floor)")
    notes["active_power_ok"] = (
        "power_budget_w is unstated or >= active_power_floor_w "
        f"({_eng(THRESHOLDS['active_power_floor_w'], 'W')} ~ micropower "
        "op-amp floor)")

    blocked = []
    if high_power:
        blocked.append(
            f"the {_eng(signal_power_w, 'W')} signal power cannot pass "
            "through an ADC/DSP/DAC chain")
    if not digital_power_ok:
        blocked.append(
            f"the {_eng(power_budget_w, 'W')} power budget is below the "
            f"~{_eng(THRESHOLDS['digital_power_floor_w'], 'W')} ADC+DSP+DAC "
            "floor")
    if regime in ("rf_lumped", "rf_distributed"):
        blocked.append(
            f"a {_eng(corner_hz, 'Hz')} corner is beyond the ADC/DAC "
            "sampling path")
    digital_feasible = not blocked
    notes["digital_feasible"] = (
        "digital_power_ok AND not high_power AND regime below rf_lumped; "
        "when False, digital_blocked_because records every failed gate")

    features = {
        "kind": kind,
        "corner_hz": corner_hz,
        "regime": regime,
        "q": q,
        "transition_ratio": transition_ratio,
        "required_order": req_order,
        "required_order_butterworth": req_order_bw,
        "order_estimate": order_estimate,
        "ripple_db_assumed": ripple,
        "stopband_atten_db": mask.get("stopband_atten_db"),
        "gain_db": gain_db,
        "needs_gain": needs_gain,
        "tunable": tunable,
        "reconfigurable": reconfigurable,
        "needs_tuning": tunable or reconfigurable,
        "signal_power_w": signal_power_w,
        "high_power": high_power,
        "power_budget_w": power_budget_w,
        "digital_power_ok": digital_power_ok,
        "active_power_ok": active_power_ok,
        "digital_feasible": digital_feasible,
        "digital_blocked_because": ("; ".join(blocked) if blocked
                                    else "digital path is open"),
        "snr_db": reqs.get("snr_db") or reqs.get("dynamic_range_db"),
        "cost_sensitivity": cons["cost_sensitivity"],
    }
    return features, notes


# --- the decision table (ordered; first fired row wins) ---------------------------
#
# Row shape:
#   name       stable identifier (asserted by the golden fixtures)
#   verdict    one of ARCHITECTURES
#   when       AND-list of (feature, op, ref) clauses; a string ref naming a
#              THRESHOLDS entry resolves to its value, anything else is a
#              literal. Ordering comparisons against a None feature are
#              False (recorded as such in the audit trail).
#   rationale  str.format template over the features + pretty-print context;
#              formatted for every rule that fires.
#
# Every row must trace to an engineering reason — the reason IS the
# rationale template. Rows are ordered hard-physics-first: infeasibility
# guards, then regime/power constraints nothing can override, then the
# digital drivers, then the analog split.

DECISION_RULES = (
    {
        "name": "infeasible_order_explosion",
        "verdict": "infeasible",
        "when": (("required_order", ">", "analog_order_ceiling"),
                 ("digital_feasible", "==", False)),
        "rationale": (
            "The mask needs an estimated order-{required_order} chebyshev "
            "(order-{required_order_butterworth} butterworth) to reach "
            "{stopband_atten} at a transition ratio of "
            "{transition_ratio:.3g}. Analog cascades beyond order "
            "~{analog_order_ceiling} are not buildable to tolerance (pole-Q "
            "sensitivity compounds per stage), and the digital path is "
            "closed: {digital_blocked_because}. No architecture realizes "
            "this mask as constrained — relax the transition band, the "
            "attenuation, or the constraint that blocks digital."),
    },
    {
        "name": "infeasible_gain_unpowered",
        "verdict": "infeasible",
        "when": (("needs_gain", "==", True),
                 ("active_power_ok", "==", False)),
        "rationale": (
            "{gain_db:g} dB of gain requires powered stages — passive "
            "networks can only attenuate — but the {power_budget} power "
            "budget is below even the micropower-op-amp floor "
            "({active_power_floor}). Gain with no supply power is "
            "contradictory: raise the budget or drop the gain."),
    },
    {
        "name": "rf_distributed_with_gain",
        "verdict": "rf",
        "when": (("regime", "==", "rf_distributed"),
                 ("needs_gain", "==", True)),
        "rationale": (
            "Corner {corner} is in the distributed-RF regime "
            "(>= {rf_distributed_min}): board dimensions are a meaningful "
            "fraction of a wavelength and lumped L/C values shrink to "
            "parasitic scale, so the filter is transmission-line/SAW work. "
            "The requested {gain_db:g} dB of gain cannot come from "
            "the op-amp active path (GBW ~100x corner x gain is orders of "
            "magnitude past available parts) — gain belongs to an RF gain "
            "block (LNA/MMIC) in the RF chain."),
    },
    {
        "name": "rf_distributed",
        "verdict": "rf",
        "when": (("regime", "==", "rf_distributed"),),
        "rationale": (
            "Corner {corner} is in the distributed-RF regime "
            "(>= {rf_distributed_min}): board dimensions are a meaningful "
            "fraction of a wavelength, parasitics dominate lumped elements, "
            "and the realizable techniques are distributed/transmission-line "
            "(or SAW) — the RF path."),
    },
    {
        "name": "high_power_passive",
        "verdict": "passive",
        "when": (("high_power", "==", True),),
        "rationale": (
            "Signal power {signal_power} is at or above the "
            "{high_power_min} high-power threshold: op-amp outputs and ADC "
            "front-ends cannot carry the load current, so the filter must "
            "be a passive LC/EMC network with magnetics and capacitors "
            "rated for the power — the only architecture the signal can "
            "physically pass through."),
    },
    {
        "name": "very_low_frequency_digital",
        "verdict": "digital",
        "when": (("regime", "==", "very_low"),
                 ("digital_feasible", "==", True)),
        "rationale": (
            "Corner {corner} is below {very_low_max}: an analog realization "
            "needs time constants around {rc_product} per pole — "
            "electrolytic-scale capacitors whose leakage and drift are on "
            "the order of the signal itself — while a slow-sampled digital "
            "filter realizes the response exactly. Digital, pulling in the "
            "ADC/DAC chain."),
    },
    {
        "name": "brick_wall_digital",
        "verdict": "digital",
        "when": (("required_order", ">=", "sharp_order_min"),
                 ("digital_feasible", "==", True)),
        "rationale": (
            "A transition ratio of {transition_ratio:.3g} at "
            "{stopband_atten} needs an estimated order-{required_order} "
            "chebyshev (order-{required_order_butterworth} butterworth). "
            "Beyond order ~{sharp_order_min} an analog cascade becomes "
            "tolerance-fragile — pole-Q sensitivity compounds per stage — "
            "while an FIR/IIR meets the mask exactly and repeatably. "
            "Digital, with the ADC/DAC chain sized to match."),
    },
    {
        "name": "high_q_digital",
        "verdict": "digital",
        "when": (("q", ">=", "high_q_min"),
                 ("digital_feasible", "==", True)),
        "rationale": (
            "Loaded Q = {q:.3g} (center/bandwidth) is at or above "
            "{high_q_min:g}: analog bandpass element sensitivity grows "
            "roughly with Q^2, so the response would not survive real "
            "component tolerances, while a digital resonator holds the "
            "shape exactly. Digital."),
    },
    {
        "name": "tunable_digital",
        "verdict": "digital",
        "when": (("needs_tuning", "==", True),
                 ("digital_feasible", "==", True)),
        "rationale": (
            "The response must be {tuning_kind}: analog tuning means "
            "varactors or switched element banks with tracking error across "
            "sections, while a digital filter re-loads coefficients. "
            "Digital, with an ADC/DAC chain."),
    },
    {
        "name": "sharp_power_starved_passive",
        "verdict": "passive",
        "when": (("required_order", ">=", "sharp_order_min"),
                 ("required_order", "<=", "analog_order_ceiling"),
                 ("digital_feasible", "==", False),
                 ("needs_gain", "==", False)),
        "rationale": (
            "The mask is sharp (estimated chebyshev order {required_order}) "
            "and would normally go digital, but the digital path is closed: "
            "{digital_blocked_because}. An order-{required_order} passive "
            "ladder is still under the order-{analog_order_ceiling} "
            "buildability ceiling and draws zero supply power — accepted at "
            "the cost of bulk and tight element tolerances."),
    },
    {
        "name": "high_frequency_lumped_passive_with_gain",
        "verdict": "passive",
        "when": (("corner_hz", ">=", "active_corner_max_hz"),
                 ("needs_gain", "==", True)),
        "rationale": (
            "Corner {corner} is at or above {active_corner_max}: op-amp "
            "filter stages would need GBW well past 100x the corner "
            "(unavailable or exotic), while lumped LC values here are "
            "small, cheap and high-Q. The requested {gain_db:g} dB cannot "
            "come from op-amp filter stages at this corner — realize gain "
            "in a dedicated video/RF amplifier stage and keep the filter "
            "itself a passive LC ladder."),
    },
    {
        "name": "high_frequency_lumped_passive",
        "verdict": "passive",
        "when": (("corner_hz", ">=", "active_corner_max_hz"),),
        "rationale": (
            "Corner {corner} is at or above {active_corner_max}: the active "
            "path would need GBW well past 100x the corner (unavailable or "
            "exotic), while lumped LC values at this frequency are small, "
            "cheap and high-Q — and still far below the distributed regime. "
            "Passive LC ladder, the standard realization."),
    },
    {
        "name": "gain_needs_active",
        "verdict": "active",
        "when": (("needs_gain", "==", True),
                 ("corner_hz", "<", "active_corner_max_hz"),
                 ("active_power_ok", "==", True)),
        "rationale": (
            "{gain_db:g} dB of in-band gain requires amplification — "
            "passive networks only attenuate — and corner {corner} is "
            "within op-amp GBW economy (< {active_corner_max}). Active "
            "(op-amp) stages; the exact GBW/slew/noise minimums are derived "
            "in the part-requirement handoff."),
    },
    {
        "name": "lc_band_passive",
        "verdict": "passive",
        "when": (("corner_hz", ">=", "lc_practical_min_hz"),),
        "rationale": (
            "No gain is required and corner {corner} is at or above "
            "{lc_practical_min}, where ladder inductors land in the nH-uH "
            "range (small, cheap, high-Q): a passive LC ladder meets the "
            "mask with zero supply current."),
    },
    {
        "name": "moderate_order_active",
        "verdict": "active",
        "when": (("order_estimate", ">=", "moderate_order_min"),
                 ("corner_hz", "<", "lc_practical_min_hz"),
                 ("active_power_ok", "==", True)),
        "rationale": (
            "An estimated order-{order_estimate} response at {corner}: a "
            "passive ladder below {lc_practical_min} needs bulky, lossy "
            "(mH-scale) inductors, while an active RC cascade "
            "(Sallen-Key/MFB) realizes the same poles with resistors and "
            "capacitors only — and buffers the output for free. Active "
            "(op-amp) stages."),
    },
    {
        "name": "simple_passive",
        "verdict": "passive",
        "when": (("order_estimate", "<=", "simple_order_max"),
                 ("needs_gain", "==", False)),
        "rationale": (
            "An order-{order_estimate} mask with no gain and no tuning: one "
            "or two passive elements (RC or LC) meet it with cents of BOM "
            "and zero supply current — the minimum-part realization."),
    },
    {
        "name": "passive_fallback",
        "verdict": "passive",
        "when": (),
        "rationale": (
            "No driver toward digital (steepness/Q/tuning/very-low-"
            "frequency), active (gain, and the power budget rules out "
            "powered stages anyway), or RF (regime) remains: passive is the "
            "do-no-harm default — zero supply power, no rails to derive, "
            "minimum parts."),
    },
)


# --- rule evaluation ---------------------------------------------------------------

_OPS = {
    "==": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "in": lambda a, b: a in b,
    "not_in": lambda a, b: a not in b,
}

_ORDERING_OPS = ("<", "<=", ">", ">=")


def _eng(value, unit: str = "") -> str:
    """Engineering pretty-print for rationales (10 mW, 2.4 GHz, 318 ms)."""
    if value is None:
        return f"unspecified {unit}".strip()
    if value == 0:
        return f"0 {unit}".strip()
    for scale, prefix in ((1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k"),
                          (1.0, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"),
                          (1e-12, "p")):
        if abs(value) >= scale * 0.9999:
            return f"{value / scale:.3g} {prefix}{unit}".rstrip()
    return f"{value:.3g} {unit}".rstrip()


def _eval_clause(features: dict, clause: tuple) -> dict:
    feature, op_name, raw_ref = clause
    ref = THRESHOLDS[raw_ref] if isinstance(raw_ref, str) and raw_ref in THRESHOLDS \
        else raw_ref
    actual = features.get(feature)
    result = {"feature": feature, "op": op_name, "ref": raw_ref,
              "ref_value": ref, "actual": actual}
    if actual is None and op_name in _ORDERING_OPS:
        result["ok"] = False
        result["note"] = ("feature not derivable from the mask (no stopband "
                          "spec / not a bandpass) — ordering comparisons "
                          "against None are False")
        return result
    result["ok"] = bool(_OPS[op_name](actual, ref))
    return result


def _format_context(features: dict) -> dict:
    """Features + pretty-printed values/thresholds for rationale templates."""
    tuning = [k for k in ("tunable", "reconfigurable") if features[k]]
    stopband_atten = (f"{features['stopband_atten_db']:g} dB"
                      if features["stopband_atten_db"] is not None
                      else "the requested attenuation")
    return {
        **features,
        "corner": _eng(features["corner_hz"], "Hz"),
        "signal_power": _eng(features["signal_power_w"], "W"),
        "power_budget": _eng(features["power_budget_w"], "W"),
        "rc_product": _eng(1.0 / (2 * math.pi * features["corner_hz"]), "s"),
        "stopband_atten": stopband_atten,
        "tuning_kind": " and ".join(tuning) if tuning else "fixed",
        "very_low_max": _eng(THRESHOLDS["very_low_max_hz"], "Hz"),
        "rf_distributed_min": _eng(THRESHOLDS["rf_distributed_min_hz"], "Hz"),
        "active_corner_max": _eng(THRESHOLDS["active_corner_max_hz"], "Hz"),
        "lc_practical_min": _eng(THRESHOLDS["lc_practical_min_hz"], "Hz"),
        "high_power_min": _eng(THRESHOLDS["high_power_min_w"], "W"),
        "digital_power_floor": _eng(THRESHOLDS["digital_power_floor_w"], "W"),
        "active_power_floor": _eng(THRESHOLDS["active_power_floor_w"], "W"),
        "sharp_order_min": THRESHOLDS["sharp_order_min"],
        "analog_order_ceiling": THRESHOLDS["analog_order_ceiling"],
        "high_q_min": THRESHOLDS["high_q_min"],
    }


# --- downstream handoff stubs (data only — executors are never called here) --------


def _part_placeholder(part_class: str, priorities: list) -> dict:
    """SR-89 triage interchange shape (PR SR-137) — constraints land in session 2."""
    return {
        "part_class": part_class,
        "constraints": [],
        "package_ceiling": None,
        "availability": None,
        "priorities": list(priorities),
    }


def _opamp_requirement(reqs: dict, features: dict) -> tuple:
    """Derive the op-amp part requirement (SR-98 session 2, feeding SR-89).

    Fills the empty ``opamp`` placeholder with real constraints computed
    from the already-validated inputs, in the same SR-89 triage interchange
    shape as the other handoff requirements (``constraints`` are
    ``{field, op, value, unit}`` clauses with ``op`` in ``==|<=|>=|range``).
    Returns ``(requirement, notes)`` — the derivation notes bottom the audit
    trail out in formulas, not vibes.

    This is the estimate available before a filter exists. Once one is
    synthesized its ``opamp_profile`` is the requirement: ``synthesize_design``
    selects and reports against that, not this (#584).

    Constraints (all derived, none guessed):

    * ``gain_bandwidth_hz >= 100 * corner_hz * 10^(gain_db/20)`` — the
      op-amp economy rule (GBW ~100x the corner) scaled by the closed-loop
      gain magnitude the stage must hold flat.
    * ``slew_rate_v_per_us >= 2*pi*f_max*v_peak`` — the full-power
      large-signal-bandwidth minimum at the signal's peak swing.
    * ``input_noise_density_nv_sqrthz <= ...`` — when ``snr_db`` (or
      ``dynamic_range_db``) is given: the input-referred noise density that
      still meets the SNR over the signal bandwidth.
    * supply span + ``rail_to_rail_output`` — when
      ``constraints.supplies_v`` is given: the VCC-VEE span the part must run
      on, and ``rail_to_rail_output == True`` only when the swing around the
      bias point comes too close to a rail for a classic output stage. A part
      is never asked NOT to be rail-to-rail.
    """
    corner_hz = features["corner_hz"]
    gain_db = features["gain_db"]
    gain_linear = 10.0 ** (gain_db / 20.0)
    signal = reqs["signal"]
    supplies = reqs["constraints"].get("supplies_v")

    notes: list = []
    constraints: list = []

    gbw = 100.0 * corner_hz * gain_linear
    constraints.append({"field": "gain_bandwidth_hz", "op": ">=",
                        "value": round(gbw, 4), "unit": "Hz"})
    notes.append(
        f"min GBW = 100 * corner_hz ({_eng(corner_hz, 'Hz')}) * 10^("
        f"{gain_db:g}/20) = {_eng(gbw, 'Hz')} — 100x-corner op-amp economy "
        "times the closed-loop gain magnitude the stage holds flat")

    f_max = signal.get("f_max_hz") or corner_hz
    v_peak = signal.get("v_peak")
    if v_peak is None:
        if supplies is not None:
            v_peak = min(abs(v) for v in supplies)
            notes.append(
                f"signal.v_peak unstated — using the smallest supply-rail "
                f"magnitude ({v_peak:g} V) as the worst-case output swing")
        else:
            v_peak = 1.0
            notes.append(
                "signal.v_peak and constraints.supplies_v both unstated — "
                "slew derived at a 1 V reference swing; state signal.v_peak "
                "to size it honestly")
    slew_v_per_us = 2 * math.pi * f_max * v_peak / 1e6
    constraints.append({"field": "slew_rate_v_per_us", "op": ">=",
                        "value": round(slew_v_per_us, 6), "unit": "V/us"})
    notes.append(
        f"min slew = 2*pi*f_max ({_eng(f_max, 'Hz')})*v_peak ({v_peak:g} V) "
        f"= {slew_v_per_us:.4g} V/us (full-power large-signal bandwidth); "
        "f_max = signal.f_max_hz or the corner")

    snr_db = features["snr_db"]
    if snr_db is not None:
        v_signal_rms = v_peak / math.sqrt(2.0)
        v_noise_rms_max = v_signal_rms / (10.0 ** (snr_db / 20.0))
        en_max_nv = v_noise_rms_max / math.sqrt(f_max) * 1e9
        constraints.append({"field": "input_noise_density_nv_sqrthz",
                            "op": "<=", "value": round(en_max_nv, 6),
                            "unit": "nV/sqrtHz"})
        notes.append(
            f"max input-referred noise = (v_peak/sqrt2)/10^({snr_db:g}/20)/"
            f"sqrt(f_max) = {en_max_nv:.4g} nV/sqrtHz — the density that "
            f"still meets {snr_db:g} dB SNR over the {_eng(f_max, 'Hz')} "
            "signal bandwidth (brick-wall noise-bandwidth approximation)")

    if supplies is not None:
        vcc, vee, bias = opamp_rails(supplies)
        span = round(vcc - vee, 4)
        constraints.append({"field": "supply_voltage_v", "op": "range",
                            "value": [span, span], "unit": "V"})
        v_out_peak = v_peak * gain_linear
        room, needs_rro = output_room(bias, v_out_peak, vcc, vee)
        if needs_rro:
            constraints.append({"field": "rail_to_rail_output", "op": "==",
                                "value": True, "unit": None})
        notes.append(
            f"supplies_v {supplies} -> part must run on a {span:g} V span; "
            f"peak output {v_out_peak:g} V around a {bias:g} V bias comes "
            f"within {room:.3g} V of a rail -> rail-to-rail output "
            + ("required" if needs_rro else "not required"))

    requirement = {
        "part_class": "opamp",
        "constraints": constraints,
        "package_ceiling": None,
        "availability": None,
        # Priorities name the constraints' canonical fields so the emitted
        # requirement passes triage_parts' priority validation verbatim.
        "priorities": ["gain_bandwidth_hz", "slew_rate_v_per_us",
                       "input_noise_density_nv_sqrthz", "price"],
        **({"operating_point": {"supply": {"value": span, "unit": "V"}}}
           if supplies is not None else {}),
    }
    return requirement, notes


def _filter_request(reqs: dict, features: dict, topology: str) -> tuple:
    """The Bode mask in ``synthesize_filter``'s request shape + notes."""
    mask = reqs["bode_mask"]
    kind = mask["kind"]
    notes: list = []
    request: dict = {"kind": kind, "topology": topology}
    if kind in ("lowpass", "highpass"):
        request["cutoff_hz"] = mask["cutoff_hz"]
    else:
        request["center_hz"] = mask["center_hz"]
        request["bandwidth_hz"] = mask["bandwidth_hz"]
    if "stopband_hz" in mask:
        request["stopband_hz"] = mask["stopband_hz"]
        request["stopband_atten_db"] = mask["stopband_atten_db"]
    else:
        request["order"] = mask.get("order") or features["order_estimate"]
        if "order" not in mask:
            notes.append("mask has neither a stopband spec nor an explicit "
                         "order — order defaulted to the order_estimate "
                         f"({features['order_estimate']})")
    if "ripple_db" in mask:
        request["ripple_db"] = mask["ripple_db"]
    if topology == "passive_lc":
        request["impedance_ohm"] = reqs.get("source_impedance_ohm", 50.0)
        if "source_impedance_ohm" not in reqs:
            notes.append("impedance_ohm defaulted to 50 (no "
                         "source_impedance_ohm given)")
    if topology == "mfb":
        request["gain"] = round(10.0 ** (features["gain_db"] / 20.0), 6)
        notes.append(f"gain = 10^({features['gain_db']:g}/20) (dB -> linear "
                     "magnitude, synthesize_filter's 'gain' unit)")
    return request, notes


def _active_topology(features: dict) -> tuple:
    """Active topology hint + notes (family/values remain SR-96's call)."""
    kind = features["kind"]
    notes: list = []
    if kind == "bandstop":
        notes.append("synthesize_filter has no active bandstop — the ladder "
                     "topology is emitted; revisit at spec-emission time "
                     "(session 3)")
        return "passive_lc", notes
    if features["needs_gain"]:
        if kind == "highpass":
            notes.append("MFB is lowpass/bandpass-only here — unity-gain "
                         "Sallen-Key emitted; realize the gain in a separate "
                         "stage")
            return "sallen_key", notes
        return "mfb", notes
    if kind == "bandpass":
        return "mfb", notes  # active bandpass is MFB in SR-96
    return "sallen_key", notes


def _digital_requirements(reqs: dict, features: dict) -> tuple:
    """Inputs for ``size_digital_filter_path`` (open PR SR-136 — plain dict,
    shape mirrored from its docstring, no import)."""
    mask = reqs["bode_mask"]
    kind = mask["kind"]
    notes: list = []
    if kind == "lowpass":
        bw = mask["cutoff_hz"]
    elif kind == "highpass":
        bw = reqs["signal"].get("f_max_hz")
        if bw is None:
            bw = mask["cutoff_hz"] * 10
            notes.append("highpass signal top edge unstated — "
                         "signal_bandwidth_hz defaulted to 10x cutoff (same "
                         "convention as filter_synthesis's f_max)")
    else:
        bw = mask["center_hz"] + mask["bandwidth_hz"] / 2.0
        notes.append("signal_bandwidth_hz = upper band edge "
                     "(center + bandwidth/2)")
    out = {"signal_bandwidth_hz": bw}
    snr = features["snr_db"]
    if snr is None:
        snr = features["stopband_atten_db"]
        if snr is not None:
            notes.append("snr_db unstated — using the stopband attenuation "
                         "as the dynamic-range floor")
        else:
            snr = 60.0
            notes.append("snr_db unstated and no stopband spec — defaulted "
                         "to 60 dB (~10-bit); state snr_db to size the "
                         "converters honestly")
    out["snr_db"] = snr
    if "stopband_hz" in mask:
        transition = abs(mask["stopband_hz"] - mask["cutoff_hz"])
        out["transition_bandwidth_hz"] = transition
        out["digital_stopband_atten_db"] = mask["stopband_atten_db"]
    return out, notes


def _build_handoff(verdict: str, reqs: dict, features: dict, rule: str):
    if verdict == "infeasible":
        return None
    if verdict in ("passive", "active"):
        if verdict == "passive":
            topology, notes = "passive_lc", []
        else:
            topology, notes = _active_topology(features)
        request, req_notes = _filter_request(reqs, features, topology)
        if rule == "sharp_power_starved_passive":
            # The buildability argument is the chebyshev order estimate; a
            # butterworth realization of this mask would blow past the
            # ceiling the rationale promised to stay under.
            request["family"] = "chebyshev"
            req_notes.append(
                "family pinned to chebyshev: the order-"
                f"{features['required_order']} buildability argument is the "
                "chebyshev estimate (butterworth would need order "
                f"{features['required_order_butterworth']})")
        part_requirements: list = []
        opamp_notes: list = []
        if verdict == "active":
            opamp_req, opamp_notes = _opamp_requirement(reqs, features)
            part_requirements = [opamp_req]
        handoff = {
            "tool": "synthesize_filter",
            "request": request,
            "part_requirements": part_requirements,
            "notes": notes + req_notes,
        }
        if verdict == "active":
            handoff["notes"].append(
                "opamp part_requirements GBW/slew/noise/supply constraints "
                "derived here are the estimate before synthesis "
                "(synthesize_filter's opamp_profile replaces it); executor "
                "orchestration + SPICE-AC verification remain research-grade")
            handoff["notes"].extend(opamp_notes)
        return handoff
    if verdict == "digital":
        requirements, notes = _digital_requirements(reqs, features)
        return {
            "tool": "size_digital_filter_path",
            "requirements": requirements,
            "part_requirements": [
                _part_placeholder("adc", ["bits", "sample_rate_hz", "stock"]),
                _part_placeholder("dac", ["bits", "sample_rate_hz", "stock"]),
                _part_placeholder("dsp", ["mips", "price", "stock"]),
            ],
            "notes": notes + [
                "converter part_requirements constraints are placeholders — "
                "the sizing fills bits/fs; processor selection is not "
                "automated yet"],
        }
    # rf
    notes = ["lumped impedance matching (if needed) is available today via "
             "synthesize_matching_network; the distributed filter itself is "
             "not built yet"]
    if features["needs_gain"]:
        notes.append(f"the {features['gain_db']:g} dB gain belongs to an RF "
                     "gain block (LNA/MMIC), not op-amp stages")
    return {
        "path": "rf_distributed",
        "bode_mask": dict(reqs["bode_mask"]),
        "source_impedance_ohm": reqs.get("source_impedance_ohm"),
        "load_impedance_ohm": reqs.get("load_impedance_ohm"),
        "part_requirements": [],
        "notes": notes,
    }


# --- top-level ----------------------------------------------------------------------


def decide_architecture(requirements: dict) -> dict:
    """Choose the realization architecture for a requirement set.

    Validates the intake (``validate_requirements``), derives the boundary
    features (``derive_features``), then walks ``DECISION_RULES`` in order;
    the first row whose clauses all hold decides. Returns::

        {
          "ok": True,
          "requirements": <normalized echo>,
          "features": {...}, "feature_notes": {...},
          "thresholds": <THRESHOLDS echo>,
          "decision": {
            "architecture": "passive"|"active"|"rf"|"digital"|"infeasible",
            "rule": <winning row name>,
            "rationale": <formatted, human-readable engineering reason>,
            "runner_up": {"architecture", "rule", "rationale", "why_not"}
                         or None,
          },
          "rules_consulted": [<EVERY row, in table order: name, verdict,
                              fired, and the formatted rationale (fired) or
                              the failing clauses with actual-vs-threshold
                              values (passed)>],
          "handoff": <next-step request stub per verdict; None when
                      infeasible> — synthesize_filter request (SR-96) for
                      analog, size_digital_filter_path inputs (SR-136/SR-99)
                      for digital, the SR-95 path record for rf; part needs
                      as SR-89-interchange placeholder dicts (SR-137),
        }

    ``infeasible`` is an explicit verdict with the reason — a mask no
    architecture can realize is never force-fit. Raises ``ValueError`` on
    contradictory intake (see ``validate_requirements``).
    """
    reqs = validate_requirements(requirements)
    features, feature_notes = derive_features(reqs)
    context = _format_context(features)

    consulted: list = []
    fired: list = []
    for rule in DECISION_RULES:
        clause_results = [_eval_clause(features, c) for c in rule["when"]]
        did_fire = all(c["ok"] for c in clause_results)
        entry = {"rule": rule["name"], "verdict": rule["verdict"],
                 "fired": did_fire}
        if did_fire:
            entry["rationale"] = rule["rationale"].format(**context)
            fired.append((rule, entry["rationale"]))
        else:
            entry["failed_clauses"] = [c for c in clause_results if not c["ok"]]
        consulted.append(entry)

    winner_rule, winner_rationale = fired[0]
    verdict = winner_rule["verdict"]

    runner_up = None
    if verdict != "infeasible":
        for rule, rationale in fired[1:]:
            if rule["verdict"] not in (verdict, "infeasible"):
                runner_up = {
                    "architecture": rule["verdict"],
                    "rule": rule["name"],
                    "rationale": rationale,
                    "why_not": (f"outranked: '{winner_rule['name']}' fired "
                                f"first — {winner_rationale}"),
                }
                break

    return {
        "ok": True,
        "requirements": reqs,
        "features": features,
        "feature_notes": feature_notes,
        "thresholds": dict(THRESHOLDS),
        "decision": {
            "architecture": verdict,
            "rule": winner_rule["name"],
            "rationale": winner_rationale,
            "runner_up": runner_up,
        },
        "rules_consulted": consulted,
        "handoff": _build_handoff(verdict, reqs, features, winner_rule["name"]),
    }
