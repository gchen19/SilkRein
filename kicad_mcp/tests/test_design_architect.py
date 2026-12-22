"""Design architect (SR-98 session 1): intake validation + the auditable
architecture decision table.

Quality bar: every golden fixture asserts the *rationale content*, not just
the verdict label — a decision nobody can trace to an engineering reason is
a test failure. Analog handoff stubs are round-tripped through the real
``synthesize_filter`` (the architect itself never calls executors; the test
proves the emitted shape is consumable).
"""

from __future__ import annotations

import copy
import math

import pytest
from silkroute.parts.footprints.triage_model import PartRequirement

from kicad_mcp.authoring.design_architect import (
    ARCHITECTURES,
    DECISION_RULES,
    REGIME_BANDS,
    THRESHOLDS,
    decide_architecture,
    derive_features,
    validate_requirements,
)
from kicad_mcp.authoring.filter_synthesis import required_order, synthesize_filter


def _lp(cutoff, stop=None, atten=None, **mask_extra):
    mask = {"kind": "lowpass", "cutoff_hz": cutoff, **mask_extra}
    if stop is not None:
        mask.update(stopband_hz=stop, stopband_atten_db=atten)
    return mask


# --- intake validation --------------------------------------------------------------


@pytest.mark.parametrize("req, msg", [
    ({}, "bode_mask"),
    ({"bode_mask": {"kind": "combline"}}, "kind must be one of"),
    ({"bode_mask": {"kind": "lowpass"}}, "needs bode_mask.cutoff_hz"),
    ({"bode_mask": {"kind": "lowpass", "cutoff_hz": 1e3, "center_hz": 1e3}},
     "bandpass/bandstop-only"),
    ({"bode_mask": {"kind": "bandpass", "center_hz": 1e3}},
     "needs bode_mask.bandwidth_hz"),
    ({"bode_mask": {"kind": "bandpass", "center_hz": 1e3,
                    "bandwidth_hz": 100, "cutoff_hz": 1e3}},
     "lowpass/highpass-only"),
    ({"bode_mask": {"kind": "bandpass", "center_hz": 1e3,
                    "bandwidth_hz": 2500}},
     "lower band edge"),
    ({"bode_mask": _lp(1e3, 1e4, None) | {"stopband_atten_db": None}},
     "must be given together"),
    # stopband inside the passband, both directions
    ({"bode_mask": _lp(10e3, 5e3, 40)}, "stopband sits inside the passband"),
    ({"bode_mask": {"kind": "highpass", "cutoff_hz": 1e3,
                    "stopband_hz": 2e3, "stopband_atten_db": 40}},
     "stopband sits inside the passband"),
    # attenuation not exceeding the ripple
    ({"bode_mask": _lp(1e3, 1e4, 0.3, ripple_db=1.0)}, "ripple channel"),
    # bandpass stopband edges are not modeled
    ({"bode_mask": {"kind": "bandpass", "center_hz": 1e3, "bandwidth_hz": 100,
                    "stopband_hz": 5e3, "stopband_atten_db": 40}},
     "lowpass/highpass-only"),
    ({"bode_mask": _lp(1e3, order=0)}, "int >= 1"),
    ({"bode_mask": _lp(-5)}, "positive finite"),
    ({"bode_mask": _lp(1e3), "frobnicate": 1}, "unknown requirement key"),
    ({"bode_mask": _lp(1e3) | {"slope_db_per_octave": 6}},
     "unknown bode_mask key"),
    ({"bode_mask": _lp(1e3),
      "constraints": {"cost_sensitivity": "extreme"}}, "cost_sensitivity"),
    ({"bode_mask": _lp(1e3), "constraints": {"supplies_v": [3.3, 0]}},
     "non-zero"),
    ({"bode_mask": _lp(1e3), "constraints": {"power_budget_w": 0}},
     "positive finite"),
    ({"bode_mask": _lp(1e3), "snr_db": -3}, "positive finite"),
    ({"bode_mask": _lp(1e3), "signal": {"power_w": -1}}, "positive finite"),
])
def test_validation_rejects_with_explicit_message(req, msg):
    with pytest.raises(ValueError, match=".*"):
        try:
            validate_requirements(req)
        except ValueError as err:
            assert msg in str(err), f"message {err} lacks {msg!r}"
            raise


def test_validation_normalizes_and_round_trips():
    raw = {"bode_mask": {"kind": "lowpass", "cutoff_hz": 1000,
                         "stopband_hz": 10_000, "stopband_atten_db": 40}}
    norm = validate_requirements(raw)
    # Defaults materialized...
    assert norm["gain_db"] == 0.0
    assert norm["constraints"]["cost_sensitivity"] == "medium"
    assert norm["constraints"]["tunable"] is False
    assert norm["constraints"]["reconfigurable"] is False
    assert isinstance(norm["bode_mask"]["cutoff_hz"], float)
    # ...and the normalized dict re-validates to itself (to/from plain dicts).
    assert validate_requirements(copy.deepcopy(norm)) == norm


# --- derived features (computed, not guessed) ----------------------------------------


def test_required_order_reuses_filter_synthesis():
    reqs = validate_requirements(
        {"bode_mask": _lp(10e3, 14e3, 60, ripple_db=0.2)})
    features, notes = derive_features(reqs)
    assert features["required_order"] == required_order(
        "chebyshev", 10e3, 14e3, 60, 0.2)
    assert features["required_order_butterworth"] == required_order(
        "butterworth", 10e3, 14e3, 60)
    assert "filter_synthesis.required_order" in notes["required_order"]


def test_required_order_highpass_uses_inverted_ratio():
    reqs = validate_requirements({"bode_mask": {
        "kind": "highpass", "cutoff_hz": 10e3,
        "stopband_hz": 7e3, "stopband_atten_db": 80}})
    features, _ = derive_features(reqs)
    assert features["transition_ratio"] == pytest.approx(10e3 / 7e3)
    assert features["required_order"] == required_order(
        "chebyshev", 1.0, 10e3 / 7e3, 80, 0.5)


@pytest.mark.parametrize("corner, regime", [
    (0.5, "very_low"),
    (5.0, "very_low"),
    (30.0, "audio"),
    (10e3, "audio"),
    (1e6, "high_speed"),
    (100e6, "rf_lumped"),
    (2.4e9, "rf_distributed"),
])
def test_regime_bands(corner, regime):
    features, _ = derive_features(
        validate_requirements({"bode_mask": _lp(corner)}))
    assert features["regime"] == regime


def test_bandpass_q_and_blocked_reasons():
    reqs = validate_requirements({
        "bode_mask": {"kind": "bandpass", "center_hz": 10e3,
                      "bandwidth_hz": 200},
        "signal": {"power_w": 30},
        "constraints": {"power_budget_w": 1e-3},
    })
    features, _ = derive_features(reqs)
    assert features["q"] == pytest.approx(50.0)
    assert features["digital_feasible"] is False
    blocked = features["digital_blocked_because"]
    assert "signal power" in blocked and "30 W" in blocked
    assert "power budget" in blocked and "1 mW" in blocked


# --- decision-table hygiene -----------------------------------------------------------


def test_table_rows_are_wellformed_and_traceable():
    names = [r["name"] for r in DECISION_RULES]
    assert len(names) == len(set(names)), "rule names must be unique"
    probe_features, _ = derive_features(
        validate_requirements({"bode_mask": _lp(1e3, 10e3, 40)}))
    for rule in DECISION_RULES:
        assert rule["verdict"] in ARCHITECTURES
        # every row must carry a real engineering rationale
        assert len(rule["rationale"]) > 60, rule["name"]
        for feature, op, ref in rule["when"]:
            assert feature in probe_features, (rule["name"], feature)
            assert op in ("==", "!=", "<", "<=", ">", ">=", "in", "not_in")
            if isinstance(ref, str) and ref.endswith(("_hz", "_w", "_db",
                                                      "_min", "_max",
                                                      "_ceiling")):
                assert ref in THRESHOLDS, (rule["name"], ref)
    # the table is exhaustive: the last row is unconditional
    assert DECISION_RULES[-1]["when"] == ()


def test_every_rule_is_consulted_in_order():
    res = decide_architecture({"bode_mask": _lp(1e3, 10e3, 40)})
    assert [e["rule"] for e in res["rules_consulted"]] \
        == [r["name"] for r in DECISION_RULES]
    assert sum(1 for e in res["rules_consulted"] if e["fired"]) >= 1
    for entry in res["rules_consulted"]:
        if entry["fired"]:
            assert entry["rationale"]
        else:
            assert entry["failed_clauses"], entry
            for clause in entry["failed_clauses"]:
                assert {"feature", "op", "ref", "ref_value",
                        "actual", "ok"} <= set(clause)


def test_none_feature_ordering_comparison_is_recorded():
    # No stopband spec -> required_order is None -> brick_wall_digital must
    # record WHY it passed, not silently skip.
    res = decide_architecture({
        "bode_mask": {"kind": "bandpass", "center_hz": 1e3,
                      "bandwidth_hz": 400, "order": 4},
        "constraints": {"tunable": True},
    })
    entry = next(e for e in res["rules_consulted"]
                 if e["rule"] == "brick_wall_digital")
    assert entry["fired"] is False
    clause = entry["failed_clauses"][0]
    assert clause["feature"] == "required_order" and clause["actual"] is None
    assert "not derivable" in clause["note"]


def test_regime_bands_tile_the_axis():
    assert REGIME_BANDS[0][1] == 0.0
    for (_, _, hi), (_, lo, _) in zip(REGIME_BANDS, REGIME_BANDS[1:]):
        assert hi == lo, "regime bands must tile without gaps"


# --- golden fixtures ------------------------------------------------------------------
#
# Each fixture pins verdict, winning rule, AND key rationale content — the
# decision must be explainable, not just labeled.

GOLDEN_FIXTURES = [
    {
        "name": "audio_brick_wall",
        "requirements": {
            "bode_mask": _lp(20e3, 24e3, 90, ripple_db=0.1),
            "snr_db": 96,
        },
        "architecture": "digital",
        "rule": "brick_wall_digital",
        "rationale_contains": ["order-21", "tolerance-fragile", "ADC/DAC"],
    },
    {
        "name": "moderate_active_lp_with_gain",
        "requirements": {
            "bode_mask": _lp(10e3, 100e3, 40),
            "gain_db": 20,
            "constraints": {"supplies_v": [5, -5]},
        },
        "architecture": "active",
        "rule": "gain_needs_active",
        "rationale_contains": ["20 dB of in-band gain", "amplification",
                              "part-requirement handoff"],
    },
    {
        "name": "high_power_mains_filter",
        "requirements": {
            "bode_mask": _lp(1e3, 150e3, 60),
            "signal": {"power_w": 2000},
            "constraints": {"cost_sensitivity": "high"},
        },
        "architecture": "passive",
        "rule": "high_power_passive",
        "rationale_contains": ["2 kW", "rated for the power"],
    },
    {
        "name": "band_select_2g4",
        "requirements": {
            "bode_mask": {"kind": "bandpass", "center_hz": 2.44e9,
                          "bandwidth_hz": 80e6, "order": 3},
            "source_impedance_ohm": 50,
            "load_impedance_ohm": 50,
        },
        "architecture": "rf",
        "rule": "rf_distributed",
        "rationale_contains": ["2.44 GHz", "wavelength", "the RF path"],
    },
    {
        "name": "very_low_frequency_sensor",
        "requirements": {"bode_mask": _lp(0.5, 5, 40)},
        "architecture": "digital",
        "rule": "very_low_frequency_digital",
        "rationale_contains": ["318 ms", "leakage", "ADC/DAC"],
    },
    {
        "name": "tunable_eq_band",
        "requirements": {
            "bode_mask": {"kind": "bandpass", "center_hz": 1e3,
                          "bandwidth_hz": 400, "order": 4},
            "constraints": {"tunable": True},
        },
        "architecture": "digital",
        "rule": "tunable_digital",
        "rationale_contains": ["tunable", "re-loads coefficients"],
    },
    {
        "name": "anti_hum_rc",
        "requirements": {
            "bode_mask": _lp(30, order=1),
            "constraints": {"cost_sensitivity": "high"},
        },
        "architecture": "passive",
        "rule": "simple_passive",
        "rationale_contains": ["order-1", "minimum-part"],
    },
    # --- boundary / tension cases ---
    {
        # Sharp enough for digital, but the power budget closes that path;
        # a passive ladder is still under the buildability ceiling.
        "name": "sharp_but_power_starved",
        "requirements": {
            "bode_mask": _lp(10e3, 14e3, 60),
            "constraints": {"power_budget_w": 50e-6},
        },
        "architecture": "passive",
        "rule": "sharp_power_starved_passive",
        "rationale_contains": ["chebyshev order 10", "50 uW",
                              "zero supply power"],
    },
    {
        # Gain wanted at 2.4 GHz: the filter is RF work; gain moves to an
        # LNA — the why-not-active is in the winning rationale itself.
        "name": "gain_needed_but_rf_regime",
        "requirements": {
            "bode_mask": {"kind": "bandpass", "center_hz": 2.4e9,
                          "bandwidth_hz": 100e6},
            "gain_db": 15,
        },
        "architecture": "rf",
        "rule": "rf_distributed_with_gain",
        "rationale_contains": ["15 dB", "LNA"],
    },
    {
        # Tunability says digital, physics says the 500 W can't pass
        # through a DSP: high-power wins, and the audit trail must show
        # tunable_digital was consulted and why it lost.
        "name": "tunable_but_high_power",
        "requirements": {
            "bode_mask": _lp(1e3, 20e3, 40),
            "signal": {"power_w": 500},
            "constraints": {"tunable": True},
        },
        "architecture": "passive",
        "rule": "high_power_passive",
        "rationale_contains": ["500 W"],
    },
    # --- infeasible: explicit verdict, never a forced pick ---
    {
        "name": "infeasible_order_explosion",
        "requirements": {
            "bode_mask": _lp(20e3, 21e3, 100),
            "constraints": {"power_budget_w": 100e-6},
        },
        "architecture": "infeasible",
        "rule": "infeasible_order_explosion",
        "rationale_contains": ["order-43", "100 uW", "No architecture"],
    },
    {
        "name": "infeasible_gain_without_power",
        "requirements": {
            "bode_mask": _lp(1e3, 10e3, 40),
            "gain_db": 20,
            "constraints": {"power_budget_w": 1e-6},
        },
        "architecture": "infeasible",
        "rule": "infeasible_gain_unpowered",
        "rationale_contains": ["1 uW", "contradictory"],
    },
    # --- remaining canonical rows ---
    {
        "name": "moderate_audio_no_gain",
        "requirements": {"bode_mask": _lp(3e3, 15e3, 50)},
        "architecture": "active",
        "rule": "moderate_order_active",
        "rationale_contains": ["order-4", "Sallen-Key", "inductors"],
    },
    {
        "name": "mid_frequency_lc",
        "requirements": {"bode_mask": _lp(5e6, 25e6, 40)},
        "architecture": "passive",
        "rule": "lc_band_passive",
        "rationale_contains": ["5 MHz", "zero supply current"],
    },
    {
        "name": "rf_lumped_100mhz",
        "requirements": {"bode_mask": _lp(100e6, 300e6, 30)},
        "architecture": "passive",
        "rule": "high_frequency_lumped_passive",
        "rationale_contains": ["100 MHz", "GBW"],
    },
    {
        "name": "high_q_bandpass",
        "requirements": {"bode_mask": {"kind": "bandpass",
                                       "center_hz": 10e3,
                                       "bandwidth_hz": 200}},
        "architecture": "digital",
        "rule": "high_q_digital",
        "rationale_contains": ["Q = 50", "tolerances"],
    },
    {
        "name": "zero_power_fallback",
        "requirements": {
            "bode_mask": _lp(100, 1e3, 50),
            "constraints": {"power_budget_w": 5e-6},
        },
        "architecture": "passive",
        "rule": "passive_fallback",
        "rationale_contains": ["do-no-harm"],
    },
]


@pytest.mark.parametrize(
    "fixture", GOLDEN_FIXTURES, ids=[f["name"] for f in GOLDEN_FIXTURES])
def test_golden_fixture(fixture):
    res = decide_architecture(fixture["requirements"])
    decision = res["decision"]
    assert decision["architecture"] == fixture["architecture"], decision
    assert decision["rule"] == fixture["rule"], decision
    for fragment in fixture["rationale_contains"]:
        assert fragment in decision["rationale"], (
            f"rationale lacks {fragment!r}: {decision['rationale']}")
    # the audit trail always covers the whole table
    assert [e["rule"] for e in res["rules_consulted"]] \
        == [r["name"] for r in DECISION_RULES]


def test_runner_up_is_recorded_with_why_not():
    res = decide_architecture(GOLDEN_FIXTURES[0]["requirements"])
    runner = res["decision"]["runner_up"]
    assert runner is not None
    assert runner["architecture"] == "active"
    assert runner["rule"] == "moderate_order_active"
    assert "brick_wall_digital" in runner["why_not"]
    assert runner["rationale"]  # the loser explains itself too


def test_runner_up_for_active_pick_is_passive():
    res = decide_architecture(GOLDEN_FIXTURES[1]["requirements"])
    runner = res["decision"]["runner_up"]
    assert runner is not None and runner["architecture"] == "passive"


def test_tension_case_audit_shows_why_digital_lost():
    fixture = next(f for f in GOLDEN_FIXTURES
                   if f["name"] == "tunable_but_high_power")
    res = decide_architecture(fixture["requirements"])
    entry = next(e for e in res["rules_consulted"]
                 if e["rule"] == "tunable_digital")
    assert entry["fired"] is False
    failed = {c["feature"] for c in entry["failed_clauses"]}
    assert failed == {"digital_feasible"}
    assert "signal power" in res["features"]["digital_blocked_because"]


def test_infeasible_has_no_forced_pick():
    for name in ("infeasible_order_explosion", "infeasible_gain_without_power"):
        fixture = next(f for f in GOLDEN_FIXTURES if f["name"] == name)
        res = decide_architecture(fixture["requirements"])
        assert res["decision"]["architecture"] == "infeasible"
        assert res["decision"]["runner_up"] is None
        assert res["handoff"] is None


# --- downstream handoff shapes (data only) --------------------------------------------

_INTERCHANGE_KEYS = {"part_class", "constraints", "package_ceiling",
                     "availability", "priorities"}


def _fixture_result(name):
    fixture = next(f for f in GOLDEN_FIXTURES if f["name"] == name)
    return decide_architecture(fixture["requirements"])


def test_active_handoff_round_trips_through_synthesize_filter():
    res = _fixture_result("moderate_active_lp_with_gain")
    handoff = res["handoff"]
    assert handoff["tool"] == "synthesize_filter"
    request = handoff["request"]
    assert request["topology"] == "mfb"
    assert request["gain"] == pytest.approx(10.0)  # 20 dB -> linear
    synth = synthesize_filter(request)  # test-only: the architect never calls it
    assert synth["ok"] and synth["meets_spec"], synth["verification"]


def test_active_no_gain_handoff_is_sallen_key_and_round_trips():
    res = _fixture_result("moderate_audio_no_gain")
    request = res["handoff"]["request"]
    assert request["topology"] == "sallen_key"
    assert "gain" not in request
    synth = synthesize_filter(request)
    assert synth["ok"] and synth["meets_spec"]


def test_passive_handoff_round_trips_through_synthesize_filter():
    res = _fixture_result("high_power_mains_filter")
    request = res["handoff"]["request"]
    assert request["topology"] == "passive_lc"
    assert request["impedance_ohm"] == 50.0
    synth = synthesize_filter(request)
    assert synth["ok"] and synth["meets_spec"]
    assert res["handoff"]["part_requirements"] == []


def test_simple_mask_without_stopband_gets_order_defaulted():
    res = _fixture_result("anti_hum_rc")
    request = res["handoff"]["request"]
    assert request["order"] == 1
    synth = synthesize_filter(request)
    assert synth["ok"] and synth["meets_spec"]


def test_power_starved_handoff_pins_the_chebyshev_family():
    # The rationale promised an order-10 ladder; the emitted request must
    # realize that order, not the order-21 butterworth default.
    res = _fixture_result("sharp_but_power_starved")
    request = res["handoff"]["request"]
    assert request["family"] == "chebyshev"
    synth = synthesize_filter(request)
    assert synth["ok"] and synth["meets_spec"]
    assert synth["request"]["order"] == res["features"]["required_order"] == 10


def test_digital_handoff_matches_size_digital_filter_path_inputs():
    res = _fixture_result("audio_brick_wall")
    handoff = res["handoff"]
    assert handoff["tool"] == "size_digital_filter_path"
    reqs = handoff["requirements"]
    assert reqs["signal_bandwidth_hz"] == 20e3
    assert reqs["snr_db"] == 96.0
    assert reqs["transition_bandwidth_hz"] == pytest.approx(4e3)
    assert reqs["digital_stopband_atten_db"] == 90.0
    # part placeholders are in the SR-89/SR-137 interchange shape
    classes = {p["part_class"] for p in handoff["part_requirements"]}
    assert classes == {"adc", "dac", "dsp"}
    for placeholder in handoff["part_requirements"]:
        assert set(placeholder) == _INTERCHANGE_KEYS
        assert placeholder["constraints"] == []


def test_digital_handoff_snr_falls_back_to_stopband_atten():
    res = _fixture_result("very_low_frequency_sensor")
    reqs = res["handoff"]["requirements"]
    assert reqs["snr_db"] == 40.0
    assert any("stopband attenuation" in n for n in res["handoff"]["notes"])


def test_digital_bandpass_signal_bandwidth_is_upper_band_edge():
    res = _fixture_result("tunable_eq_band")
    assert res["handoff"]["requirements"]["signal_bandwidth_hz"] \
        == pytest.approx(1e3 + 200)


def test_digital_highpass_defaults_signal_top_edge():
    res = decide_architecture({"bode_mask": {
        "kind": "highpass", "cutoff_hz": 10e3,
        "stopband_hz": 7e3, "stopband_atten_db": 80}})
    assert res["decision"]["architecture"] == "digital"
    handoff = res["handoff"]
    assert handoff["requirements"]["signal_bandwidth_hz"] == pytest.approx(100e3)
    assert handoff["requirements"]["transition_bandwidth_hz"] \
        == pytest.approx(3e3)
    assert any("10x cutoff" in n for n in handoff["notes"])


def test_opamp_placeholder_uses_interchange_shape():
    res = _fixture_result("moderate_active_lp_with_gain")
    placeholders = res["handoff"]["part_requirements"]
    assert len(placeholders) == 1
    assert set(placeholders[0]) == _INTERCHANGE_KEYS | {"operating_point"}
    assert placeholders[0]["part_class"] == "opamp"
    assert any("derived here" in n for n in res["handoff"]["notes"])
    # session 2: constraints are now derived, not an empty placeholder
    assert placeholders[0]["constraints"], "opamp constraints must be derived"


def _constraint(requirement, field):
    matches = [c for c in requirement["constraints"] if c["field"] == field]
    assert len(matches) == 1, f"{field}: {matches}"
    return matches[0]


def test_opamp_requirement_derives_gbw_slew_noise_and_supply():
    """SR-98 session 2: op-amp GBW/slew/noise/supply constraints are computed
    from the validated inputs, not placeholdered — asserted against
    hand-computed numbers, in the SR-89 interchange shape."""
    res = decide_architecture({
        "bode_mask": _lp(10e3, 100e3, 40),
        "gain_db": 20,
        "snr_db": 80,
        "signal": {"v_peak": 1.0, "f_max_hz": 10e3},
        "constraints": {"supplies_v": [5, -5]},
    })
    assert res["decision"]["architecture"] == "active"
    reqs = res["handoff"]["part_requirements"]
    assert len(reqs) == 1
    opamp = reqs[0]
    # SR-89 interchange-shape parity: outer keys + per-clause {field,op,value,unit}
    assert set(opamp) == _INTERCHANGE_KEYS | {"operating_point"}
    assert opamp["operating_point"] == {"supply": {"value": 10.0, "unit": "V"}}
    assert PartRequirement.from_dict(opamp).to_dict()["operating_point"]
    assert opamp["part_class"] == "opamp"
    for clause in opamp["constraints"]:
        assert set(clause) == {"field", "op", "value", "unit"}
        assert clause["op"] in ("==", "<=", ">=", "range")

    # GBW >= 100 * corner * 10^(gain_db/20) = 100 * 10e3 * 10 = 1e7 Hz
    gbw = _constraint(opamp, "gain_bandwidth_hz")
    assert gbw["op"] == ">=" and gbw["unit"] == "Hz"
    assert gbw["value"] == pytest.approx(1e7)

    # slew >= 2*pi*f_max*v_peak = 2*pi*10e3*1 = 62831.85 V/s = 0.0628 V/us
    slew = _constraint(opamp, "slew_rate_v_per_us")
    assert slew["op"] == ">=" and slew["unit"] == "V/us"
    assert slew["value"] == round(2 * math.pi * 10e3 * 1.0 / 1e6, 6)

    # input noise <= (v_peak/sqrt2)/10^(snr/20)/sqrt(f_max) in nV/sqrtHz
    noise = _constraint(opamp, "input_noise_density_nv_sqrthz")
    assert noise["op"] == "<=" and noise["unit"] == "nV/sqrtHz"
    expected_nv = (1.0 / math.sqrt(2)) / (10 ** (80 / 20)) / math.sqrt(10e3) * 1e9
    assert noise["value"] == pytest.approx(expected_nv)

    # supply span (VCC - VEE) + rail-to-rail need from constraints.supplies_v
    supply = _constraint(opamp, "supply_voltage_v")
    assert supply["op"] == "range" and supply["value"] == [10.0, 10.0]
    rro = _constraint(opamp, "rail_to_rail_output")
    # peak output = 1 V * 10 = 10 V >> 5 V rail -> rail-to-rail demanded
    assert rro["value"] is True


@pytest.mark.parametrize(("supplies", "v_peak", "needed"), [
    ([5.0], 0.7, False),        # 1.1..3.9 V around 2.5 V: a classic output does
    ([3.3], 0.7, True),         # 0.25..3.05 V around 1.65 V: it does not
    ([5.0, -5.0], 0.7, False),
    ([5.0, -5.0], 2.2, True),   # 4.4 V of 5 V
])
def test_opamp_requirement_never_asks_for_no_rail_to_rail(supplies, v_peak, needed):
    """#584: the clause is there only when it is required, and the swing is
    judged around the bias point, not against the whole rail."""
    res = decide_architecture({
        "bode_mask": _lp(1e3, 10e3, 40), "gain_db": 20 * math.log10(2),
        "signal": {"v_peak": v_peak, "f_max_hz": 1e3},
        "constraints": {"supplies_v": supplies}})
    clauses = [c for c in res["handoff"]["part_requirements"][0]["constraints"]
               if c["field"] == "rail_to_rail_output"]
    assert clauses == ([{"field": "rail_to_rail_output", "op": "==",
                         "value": True, "unit": None}] if needed else [])


def test_opamp_requirement_omits_noise_when_no_snr():
    res = _fixture_result("moderate_active_lp_with_gain")
    fields = {c["field"] for c in res["handoff"]["part_requirements"][0]["constraints"]}
    assert "input_noise_density_nv_sqrthz" not in fields  # no snr_db given
    assert {"gain_bandwidth_hz", "slew_rate_v_per_us"} <= fields


def test_decide_architecture_exposed_as_mcp_tool():
    """Slice 2: the architect is reachable from the MCP server surface as a
    thin passthrough (parity with synthesize_power_tree/size_digital tools)."""
    from kicad_mcp import server

    assert callable(server.decide_architecture)
    res = server.decide_architecture({
        "bode_mask": _lp(10e3, 100e3, 40),
        "gain_db": 20,
        "constraints": {"supplies_v": [5, -5]},
    })
    # a real verdict comes back for a canonical requirements mask
    assert res["ok"] is True
    assert res["decision"]["architecture"] == "active"
    assert res["decision"]["rule"] == "gain_needs_active"
    assert res["decision"]["rationale"]
    # passthrough is byte-identical to the underlying function
    assert res == decide_architecture({
        "bode_mask": _lp(10e3, 100e3, 40),
        "gain_db": 20,
        "constraints": {"supplies_v": [5, -5]},
    })


def test_rf_handoff_carries_mask_and_gain_note():
    res = _fixture_result("gain_needed_but_rf_regime")
    handoff = res["handoff"]
    assert handoff["path"] == "rf_distributed"
    assert "issue" not in handoff  # SR-3578: no private tracker number in output
    assert handoff["bode_mask"]["center_hz"] == 2.4e9
    assert any("LNA" in n for n in handoff["notes"])
    res2 = _fixture_result("band_select_2g4")
    assert res2["handoff"]["source_impedance_ohm"] == 50.0
    assert not any("LNA" in n for n in res2["handoff"]["notes"])
