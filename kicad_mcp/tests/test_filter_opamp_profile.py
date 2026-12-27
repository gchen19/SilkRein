"""The ideal op-amp a synthesized active filter asks for
(``filter_synth_opamp_select``), and the ranking of real parts against it."""
from __future__ import annotations

import math

import numpy as np
import pytest
from silkrein.authoring.authoring.filter_synth_opamp import (
    _4KT,
    _analysis_grid,
    _cascade_finite,
    _output_noise,
    _stage_noise,
)
from silkrein.authoring.authoring.filter_synth_opamp_select import (
    REFERENCE_OPAMPS,
    _dc_input_resistance,
    opamp_ideal_profile,
    rank_opamp_candidates,
)
from silkrein.authoring.authoring.filter_synthesis import synthesize_filter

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


def test_an_unstated_dc_budget_rejects_no_part():
    """#584: the 1 % default is an assumption, so its limits are goals."""
    p = synthesize_filter({**SK_LP4, "cutoff_hz": 1000.0, "order": 2,
                           "supply": {"vcc": 5, "vee": 0},
                           "signal": {"v_peak": 0.5}})["opamp_profile"]
    assert not {"input_offset_voltage", "input_bias_current"} & set(_clauses(p))
    assert "goal" in _adv(p)["input_offset_voltage"]["why"]
    row = next(r for r in rank_opamp_candidates(p)["ranked_with_advisory"]
               if r["mpn"] == "MCP6002")
    offset = next(c for c in row["advisory"] if c["field"] == "input_offset_voltage")
    assert offset["actual"] == pytest.approx(4.5e-3) and not offset["ok"]
    assert row["advisory_failed"] == []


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
    assert any("resistors alone" in n for n in p["unmet"])
    assert p["unmet"] == [n for n in p["notes"] if "no op-amp fixes this" in n]


def _nodal_resistor_noise(st, f):
    """Output noise (V^2/Hz) of an MFB stage's resistors, ideal op-amp."""
    c, s = st["components"], 2j * math.pi * f
    if st["type"] == "mfb_lp":            # rows: KCL at the summing node, at -IN
        a = [[1 / c["R1"] + 1 / c["R2"] + 1 / c["R3"] + s * c["C1"], -1 / c["R2"]],
             [-1 / c["R3"], -s * c["C2"]]]
        drive = {"R1": [1, 0], "R2": [1, 0], "R3": [1, -1]}
    else:
        a = [[1 / c["R1"] + 1 / c["R3"] + s * (c["C1"] + c["C2"]), -s * c["C2"]],
             [-s * c["C1"], -1 / c["R2"]]]
        drive = {"R1": [1, 0], "R2": [0, 1], "R3": [1, 0]}
    return sum(_4KT / c[r] * abs(np.linalg.solve(np.array(a), np.array(i))[1]) ** 2
               for r, i in drive.items())


@pytest.mark.parametrize("req", [
    {"kind": "lowpass", "cutoff_hz": 1e3, "gain": 1},
    {"kind": "lowpass", "cutoff_hz": 1e3, "gain": 10},
    {"kind": "bandpass", "center_hz": 1e4, "bandwidth_hz": 2e3, "gain": 2}])
def test_resistor_noise_is_referred_to_the_output(req):
    """#584: it used to be 4kT x the sum of the resistors, whatever the gain."""
    res = synthesize_filter({**req, "family": "butterworth", "topology": "mfb", "order": 2})
    freq = _analysis_grid(req["kind"], req)
    for s in res["stages"]:
        st = {"type": s["type"], "components": s["components_si"]}
        got = _stage_noise(st, freq, None)["resistor_v2"]
        for i in range(0, len(freq), 300):
            assert got[i] == pytest.approx(_nodal_resistor_noise(st, freq[i]), rel=1e-6)
        # the stage's own gain: a band-pass's stages share the total (#863)
        assert _output_noise([st], req["kind"], req)["gain"] == pytest.approx(
            s["gain"], rel=0.02)


def test_a_later_stages_gain_raises_the_earlier_stages_noise():
    req = {"cutoff_hz": 1e3}
    freq = _analysis_grid("lowpass", req)
    st = [{"type": s["type"], "components": s["components_si"]} for s in synthesize_filter(
        {"kind": "lowpass", "cutoff_hz": 1e3, "gain": 10, "family": "butterworth",
         "topology": "mfb", "order": 2})["stages"]]
    own = _stage_noise(st[0], freq, None)["resistor_v2"]
    after2 = 1 + np.abs(_cascade_finite(st, freq, None)[0]) ** 2      # 101 in the passband
    band = freq <= 10e3
    trapz = getattr(np, "trapezoid", None) or np.trapz          # numpy<2
    assert _output_noise(st * 2, "lowpass", req)["resistor_v2"] == pytest.approx(
        trapz((own * after2)[band], freq[band]), rel=1e-6)


@pytest.mark.parametrize(("topology", "family", "order", "stage_gain", "snr_db"), [
    # ngspice .noise of the same deck, 0.5 Hz to 50 kHz, op-amp with this en alone
    ("sallen_key", "butterworth", 2, 1.0, 102.0), ("sallen_key", "butterworth", 4, 1.0, 98.6),
    ("sallen_key", "butterworth", 8, 1.0, 92.1), ("mfb", "butterworth", 4, 4.0, 80.1),
    ("mfb", "butterworth", 8, 1.0, 82.1), ("mfb", "chebyshev", 6, 4.0, 54.9)])
def test_the_snr_agrees_with_a_spice_noise_run(topology, family, order, stage_gain, snr_db):
    """#584: with a flat noise gain the order-8 Sallen-Key read 12 dB better: a
    high-Q stage multiplies its op-amp's noise near the corner."""
    gain = stage_gain ** (order // 2)
    noise = synthesize_filter({
        "kind": "lowpass", "family": family, "topology": topology, "cutoff_hz": 5e3,
        "order": order, "gain": gain, "signal": {"v_peak": 1.0 / gain},
        **({"ripple_db": 1} if family == "chebyshev" else {}),
        "opamp": {"gbw_hz": 50e6, "supply": {"vcc": 15, "vee": -15}, "en_nv_rthz": 20},
    })["opamp_check"]["noise"]
    assert noise["snr_db"] == pytest.approx(snr_db, abs=0.3)
    assert noise["noise_to_hz"] == pytest.approx(50e3, rel=0.01)


def test_power_budget_caps_the_quiescent_current_of_each_package():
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
    from silkrein.parts.footprints.triage import triage_parts
    p = synthesize_filter(dict(SK_LP4))["opamp_profile"]
    assert triage_parts(p["requirement"], list(REFERENCE_OPAMPS))["ok"]
