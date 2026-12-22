"""The ideal op-amp a synthesized active filter asks for
(``filter_synth_opamp_select``), and the ranking of real parts against it."""
from __future__ import annotations

import math

import pytest
from silkroute.authoring.authoring.filter_synth_opamp import _4KT
from silkroute.authoring.authoring.filter_synth_opamp_select import (
    REFERENCE_OPAMPS,
    _dc_input_resistance,
    opamp_ideal_profile,
    rank_opamp_candidates,
)
from silkroute.authoring.authoring.filter_synthesis import synthesize_filter

SK_LP4 = {"cutoff_hz": 10000.0, "family": "butterworth", "kind": "lowpass",
          "order": 4, "topology": "sallen_key"}


def _clauses(profile):
    return {c["field"]: c for c in profile["requirement"]["constraints"]}


def _adv(profile):
    return {a["field"]: a for a in profile["advisory"]}


def test_profile_rides_along_with_every_active_synthesis():
    r = synthesize_filter(dict(SK_LP4))
    p = r["opamp_profile"]
    assert p["requirement"]["part_class"] == "opamp"
    # the GBW floor is the existing bisected figure, not a second estimate
    assert _clauses(p)["gain_bandwidth_hz"]["value"] == pytest.approx(
        r["opamp_requirements"]["min_gbw_hz"], rel=1e-6)
    assert p["ideal"]["channels"] == 2 and p["ideal"]["package_hint"] == "dual"
    assert all(c["why"] for c in p["derivation"])


def test_passive_filters_carry_no_profile():
    r = synthesize_filter({"kind": "lowpass", "family": "butterworth",
                           "topology": "rc", "cutoff_hz": 1000, "order": 1})
    assert "opamp_profile" not in r


def test_split_supply_needs_neither_rail_to_rail_side():
    r = synthesize_filter({**SK_LP4, "supply": {"vcc": 15, "vee": -15},
                           "signal": {"v_peak": 5}})
    p = r["opamp_profile"]
    c = _clauses(p)
    assert c["supply_voltage_v"]["value"] == [30.0, 30.0]
    assert "rail_to_rail_output" not in c
    assert _adv(p)["rail_to_rail_input"]["value"] is False


def test_single_5v_supply_demands_rail_to_rail_in_and_out():
    r = synthesize_filter({**SK_LP4, "supply": {"vcc": 5, "vee": 0},
                           "signal": {"v_peak": 2.2, "bias_v": 2.5}})
    p = r["opamp_profile"]
    assert _clauses(p)["rail_to_rail_output"]["value"] is True
    assert _adv(p)["rail_to_rail_input"]["value"] is True


def test_cmrr_matters_for_sallen_key_not_for_mfb():
    sk = synthesize_filter(dict(SK_LP4))["opamp_profile"]
    mfb = synthesize_filter({**SK_LP4, "topology": "mfb"})["opamp_profile"]
    assert _adv(sk)["cmrr_db"]["value"] == pytest.approx(60.0, abs=0.5)
    assert _adv(mfb)["cmrr_db"]["value"] == 0.0


def test_bias_current_budget_uses_the_stage_resistors():
    st = {"type": "sallen_key_lp",
          "components": {"R1": 10e3, "R2": 20e3, "C1": 1e-9, "C2": 1e-9}}
    assert _dc_input_resistance(st)["r_plus"] == pytest.approx(30e3)
    mfb = {"type": "mfb_lp", "components": {"R1": 10e3, "R2": 10e3, "R3": 5e3,
                                            "C1": 1e-9, "C2": 1e-9}}
    dc = _dc_input_resistance(mfb)
    assert dc["r_minus"] == pytest.approx(5e3 + 5e3)
    assert dc["ng_dc"] == pytest.approx(2.0)
    p = opamp_ideal_profile([st], "lowpass", {"cutoff_hz": 1e4, "signal": {"v_peak": 1.0}},
                            design={"offset_budget_v": 0.01})
    # half of 10 mV over 30 kΩ at unity DC gain
    assert _clauses(p)["input_bias_current"]["value"] == pytest.approx(0.005 / 30e3, rel=1e-2)
    assert _clauses(p)["input_offset_voltage"]["value"] == pytest.approx(0.005)


def test_snr_target_sets_a_noise_floor_and_matched_noise_is_advisory():
    p = synthesize_filter({**SK_LP4, "signal": {"v_peak": 1.0},
                           "design": {"snr_db": 100}})["opamp_profile"]
    assert _clauses(p)["input_noise_density_nv_sqrthz"]["op"] == "<="
    r_min = min(v for st in synthesize_filter(dict(SK_LP4))["stages"]
                for k, v in st["components_si"].items() if k.startswith("R"))
    assert _adv(p)["input_noise_density_nv_sqrthz"]["value"] == pytest.approx(
        math.sqrt(_4KT * r_min) * 1e9, rel=1e-2)


def test_unreachable_snr_is_reported_not_faked():
    p = synthesize_filter({**SK_LP4, "signal": {"v_peak": 0.001},
                           "design": {"snr_db": 140}})["opamp_profile"]
    assert "input_noise_density_nv_sqrthz" not in _clauses(p)
    assert any("resistors alone" in n for n in p["notes"])


def test_power_budget_caps_quiescent_current_per_channel():
    p = synthesize_filter({**SK_LP4, "supply": {"vcc": 5, "vee": 0},
                           "design": {"power_budget_w": 0.01}})["opamp_profile"]
    assert _clauses(p)["quiescent_current"]["value"] == pytest.approx(0.001)


def test_ranking_rules_out_lm358_for_the_order_4_10k_filter():
    """The LM358 the references name is too slow for sk_lp_10k (GBW ~0.7 MHz
    against a ~0.78 MHz floor) — and adequate for a 1 kHz order-2 stage."""
    p = synthesize_filter({**SK_LP4, "supply": {"vcc": 15, "vee": -15},
                           "signal": {"v_peak": 5}})["opamp_profile"]
    res = rank_opamp_candidates(p)
    assert res["ok"]
    assert "LM358" in {f["candidate"]["mpn"] for f in res["fails"]}
    assert res["best_with_advisory"] is not None
    slow = synthesize_filter({**SK_LP4, "cutoff_hz": 1000.0, "order": 2,
                              "supply": {"vcc": 15, "vee": -15}})["opamp_profile"]
    assert "LM358" in {r["mpn"] for r in rank_opamp_candidates(slow)["ranked_with_advisory"]}


def test_single_supply_ranking_demotes_parts_without_rail_to_rail_input():
    p = synthesize_filter({**SK_LP4, "cutoff_hz": 1000.0,
                           "supply": {"vcc": 5, "vee": 0},
                           "signal": {"v_peak": 2.2, "bias_v": 2.5}})["opamp_profile"]
    rows = rank_opamp_candidates(p)["ranked_with_advisory"]
    rri = {o["mpn"]: o["advisory"]["rail_to_rail_input"] for o in REFERENCE_OPAMPS}
    seen_fail = False
    for row in rows:                       # every RRI-passing part ranks first
        if row["advisory_failed"]:
            seen_fail = True
        else:
            assert not seen_fail
    assert all(rri[r["mpn"]] for r in rows if not r["advisory_failed"])


def test_a_shared_pareto_front_has_no_best_with_advisory():
    p = synthesize_filter({**SK_LP4, "cutoff_hz": 1000.0, "order": 2,
                           "supply": {"vcc": 15, "vee": -15}})["opamp_profile"]
    res = rank_opamp_candidates(p, ranking="pareto")
    assert len(res["ranking"]["pareto_front"]) > 1 and res["best"] is None
    assert res["best_with_advisory"] is None
    [only] = [o for o in REFERENCE_OPAMPS if o["mpn"] == "OPA197"]
    assert rank_opamp_candidates(p, [only], ranking="pareto")["best_with_advisory"] == "OPA197"
    assert rank_opamp_candidates(p)["best_with_advisory"] is not None


def test_a_front_part_that_fails_an_advisory_check_hides_no_rival():
    # BAD beats C on price and GBW, and fails unity-gain stability; without it
    # B and C trade price for GBW, so neither is the best
    prof = {"requirement": {"part_class": "opamp", "priorities": ["price", "gain_bandwidth_hz"]},
            "advisory": [{"field": "unity_gain_stable", "op": "==", "value": True}], "ideal": {}}

    def part(mpn, price, gbw, stable=True):
        return {"mpn": mpn, "unit_price": price, "currency": "USD", "quantity_available": 9,
                "product_status": "Active", "advisory": {"unity_gain_stable": stable},
                "parameters": {"Gain Bandwidth Product": gbw}}

    bad, b, c = part("BAD", 1, "9 MHz", False), part("B", 0.5, "1 MHz"), part("C", 2, "8 MHz")
    res = rank_opamp_candidates(prof, [bad, b, c], ranking="pareto")
    assert set(res["ranking"]["pareto_front"]) == {"BAD", "B"}
    assert res["best_with_advisory"] is None
    assert rank_opamp_candidates(prof, [bad, c], ranking="pareto")["best_with_advisory"] == "C"
    assert rank_opamp_candidates(prof, [bad], ranking="pareto")["best_with_advisory"] is None


def test_profile_requirement_is_valid_triage_input():
    from silkroute.parts.footprints.triage import triage_parts
    p = synthesize_filter(dict(SK_LP4))["opamp_profile"]
    assert triage_parts(p["requirement"], list(REFERENCE_OPAMPS))["ok"]
