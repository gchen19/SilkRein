"""``rf_link_budget`` against textbook figures worked out separately."""
from __future__ import annotations

import json
import math

import pytest
from silkroute.analysis.analysis.rf_link_budget import (
    exposure_screen,
    free_space_loss_db,
    rf_link_budget,
)

IDEAL = {"tx_dbm": 0, "sensitivity_dbm": -90, "frequency_hz": 2.45e9, "total_efficiency": 1.0}


def run(*args, **kw):
    out = rf_link_budget(*args, **kw)
    assert out["ok"], out.get("error")
    json.dumps(out, allow_nan=False)
    return out


def test_free_space_loss_is_the_textbook_constant():
    # 32.45 + 20 log10(MHz) + 20 log10(km)
    for mhz, km in ((2450, 1.0), (915, 10.0), (1575.42, 0.1)):
        assert free_space_loss_db(km * 1e3, mhz * 1e6) == pytest.approx(
            32.45 + 20 * math.log10(mhz) + 20 * math.log10(km), abs=0.01)


def test_half_efficiency_costs_3_db_of_trp_and_of_tis():
    dev = run({"tx_dbm": 23, "sensitivity_dbm": -97, "total_efficiency": 0.5})["device"]
    assert (dev["trp_dbm"], dev["tis_dbm"]) == (19.99, -93.99)
    # The carrier-style bar: 18 dBm TRP from 23 dBm conducted is 31.6 %.
    assert run({"tx_dbm": 23, "total_efficiency": 0.3162})["device"]["trp_dbm"] == 18.0


def test_desense_hits_tis_only_and_body_loss_hits_both():
    base = {"tx_dbm": 10, "sensitivity_dbm": -95, "total_efficiency": 1.0}
    dev = run({**base, "desense_db": 4, "body_loss_db": 3, "cable_loss_db": 1})["device"]
    assert dev["trp_dbm"] == 6.0 and dev["tis_dbm"] == -87.0
    losses = run({**base, "desense_db": 6.0206, "body_loss_db": 3})["device_losses"]
    assert [r["loss"] for r in losses] == ["self-desense", "body loss"]
    assert losses[0]["free_space_range_lost_pct"] == 50.0


def test_three_ways_to_give_the_same_antenna():
    base = {"tx_dbm": 0, "sensitivity_dbm": -90}
    # |S11| = -10 dB passes 90 %; 0.5556 * 0.9 = 0.5. Gain 0 dBi of 3.0103 dBi directivity.
    forms = [{"total_efficiency": 0.5},
             {"radiation_efficiency": 0.5 / 0.9, "s11_db": -10.0},
             {"realized_gain_dbi": 0.0, "directivity_dbi": 3.0103}]
    assert {run({**base, **f})["device"]["trp_dbm"] for f in forms} == {-3.01}


def test_free_space_margin_and_range_by_hand():
    out = run(IDEAL, IDEAL, distance_m=10, fade_margin_db=10)
    loss = 32.45 + 20 * math.log10(2450) - 40
    for link in out["links"]:
        assert link["path_loss_db"] == pytest.approx(loss, abs=0.01)
        assert link["margin_db"] == pytest.approx(80 - loss, abs=0.02)
        assert link["range_m"] == pytest.approx(10 * 10 ** ((80 - loss) / 20), rel=0.002)
    assert out["link_closed"] is True and out["two_way_range_m"] == out["links"][0]["range_m"]


def test_the_range_is_where_the_margin_is_zero_in_every_model():
    for kw in ({}, {"path_model": "log_distance", "path_exponent": 3.5},
               {"path_model": "indoor", "wall_loss_db": 8}):
        reach = run(IDEAL, IDEAL, **kw)["two_way_range_m"]
        at = run(IDEAL, IDEAL, distance_m=reach, **kw)["links"][0]
        assert at["margin_db"] == pytest.approx(0, abs=0.2)


def test_indoor_model_is_1_m_free_space_plus_30_db_a_decade_plus_walls():
    out = run(IDEAL, IDEAL, distance_m=10, path_model="indoor", wall_loss_db=7)
    assert out["links"][0]["path_loss_db"] == pytest.approx(40.23 + 30 + 7, abs=0.01)


def test_the_weaker_direction_sets_the_two_way_range():
    out = run({**IDEAL, "desense_db": 6.0206}, IDEAL)
    up, down = (r["range_m"] for r in out["links"])
    assert down == pytest.approx(up / 2, rel=0.002) and out["two_way_range_m"] == down


def test_a_given_path_loss_needs_no_frequency():
    end = {"tx_dbm": 0, "sensitivity_dbm": -90, "total_efficiency": 1.0}
    out = run(end, end, path_loss_db=85, fade_margin_db=10)
    assert out["links"][0]["margin_db"] == -5.0 and out["link_closed"] is False
    assert out["findings"][0]["severity"] == "error"


def test_a_receiver_only_radio_has_a_tis_and_no_trp():
    dev = run({"radio": "GNSS L1", "total_efficiency": 0.25})["device"]
    assert dev["tis_dbm"] == pytest.approx(-148 + 6.02, abs=0.01) and "trp_dbm" not in dev


def test_preset_figures_are_named_as_assumptions_and_overrides_are_not():
    out = run({"radio": "BLE", "tx_dbm": 8, "total_efficiency": 0.5, "realized_gain_dbi": 1})
    assert out["device"]["conducted_dbm"] == 8.0
    assert out["assumptions"] == [
        "device: sensitivity_dbm from the BLE preset are planning values"]


# --- limits and exposure -----------------------------------------------------

def test_24_ghz_eirp_ceilings():
    dev = {"radio": "Wi-Fi 2.4 GHz", "tx_dbm": 20, "total_efficiency": 0.8,
           "realized_gain_dbi": 2.0}
    limits = run(dev)["device"]["power_limits"]
    assert [(r["limit_dbm"], r["margin_db"]) for r in limits] == [
        (36.0, 14.0), (30.0, 10.0), (20.0, -2.0)]
    assert run(dev)["findings"][0]["severity"] == "error"
    assert "power_limits" not in run({**dev, "radio": "LoRa US915"})["device"]
    # 2 W into a poor antenna is under the EIRP limit and over the conducted one.
    hot = run({**dev, "tx_dbm": 33, "total_efficiency": 0.3, "realized_gain_dbi": -2})
    assert [r["margin_db"] for r in hot["device"]["power_limits"]][:2] == [5.0, -3.0]
    blind = run({"radio": "BLE", "total_efficiency": 0.5})
    assert any("no EIRP limit is checked" in a for a in blind["assumptions"])


def test_an_unknown_direction_and_a_foreign_peer_are_said_out_loud():
    out = run(BLE, {"sensitivity_dbm": -90, "total_efficiency": 1}, distance_m=10)
    assert any("peer to device: not graded" in f["summary"] for f in out["findings"])
    out = run(BLE, {**BLE, "radio": "Wi-Fi 2.4 GHz"}, distance_m=10)
    assert any("share spectrum" in a for a in out["assumptions"])


def test_the_old_kdb_ratio_by_hand():
    # 10 mW, 5 mm, 2.45 GHz: 2 * 1.565 = 3.13. 9 mW: 2.82.
    ten = exposure_screen(10.0, 2.45e9, 5)["kdb_447498_d01_v06"]
    assert ten["ratio"] == 3.1 and not ten["excluded_1g"] and ten["excluded_10g_extremity"]
    assert ten["max_power_mw_1g_before_rounding"] == 9.6
    nine = exposure_screen(10 * math.log10(9), 2.45e9, 2)       # under 5 mm counts as 5
    assert nine["kdb_447498_d01_v06"]["excluded_1g"] and nine["separation_used_mm"] == 5
    assert "kdb_447498_d01_v06" not in exposure_screen(20, 2.45e9, 60)


@pytest.mark.parametrize("mm, mw", [(5, 3), (10, 10), (20, 38), (25, 59), (50, 219)])
def test_the_rule_formula_at_2450_mhz(mm, mw):
    # The FCC guidance row for 2450 MHz in whole mW, typed in rather than computed.
    got = exposure_screen(0, 2.45e9, mm)["cfr_1_1307_b3"]["exempt_below_mw"]
    assert round(got) == mw


def test_the_rule_compares_the_larger_of_conducted_power_and_erp():
    # 4 dBm is 2.51 mW, under the 2.8 mW at 5 mm; into 8 dBi the ERP is 9.85 dBm, 9.66 mW.
    dev = {"radio": "BLE", "tx_dbm": 4, "total_efficiency": 0.9}
    plain = run(dev, separation_mm=5)["exposure"]["cfr_1_1307_b3"]
    assert plain["exempt"] is True and plain["erp_known"] is False
    aimed = run({**dev, "realized_gain_dbi": 8}, separation_mm=5)["exposure"]["cfr_1_1307_b3"]
    assert aimed["compared_mw"] == pytest.approx(9.66, abs=0.01) and aimed["exempt"] is False


def test_exposure_uses_the_duty_cycle_and_warns_when_not_cleared():
    dev = {"radio": "Wi-Fi 2.4 GHz", "tx_dbm": 20, "total_efficiency": 0.5}
    hot = run(dev, separation_mm=5)
    assert hot["exposure"]["time_averaged_mw"] == 100.0
    assert any(f["severity"] == "warning" and "SAR" in f["summary"] for f in hot["findings"])
    assert run(dev, separation_mm=5, tx_duty=0.01)["exposure"]["below_1_mw"] is True


# --- refusals ----------------------------------------------------------------

BLE = {"radio": "BLE", "total_efficiency": 0.5}


@pytest.mark.parametrize("args, kw, words", [
    (({**BLE, "total_efficiency": 1.2},), {}, "0..1, not percent"),
    (({**BLE, "total_efficiency": 45},), {}, "not percent"),
    (({"radio": "BLE"},), {}, "no antenna efficiency"),
    (({"radio": "BLE", "radiation_efficiency": 0.6},), {}, "leaves out the mismatch"),
    (({"radio": "BLE", "s11_db": -12},), {}, "says nothing about radiation"),
    (({"radio": "BLE", "realized_gain_dbi": 5, "directivity_dbi": 2},), {}, "over 1"),
    (({**BLE, "realized_gain_dbi": -8},), {}, "peak below its average"),
    (({**BLE, "realized_gain_dbi": 5, "directivity_dbi": 5},), {}, "so they agree"),
    (({**BLE, "radiation_efficiency": 0.1, "s11_db": -9},), {}, "mismatch only lowers"),
    (({**BLE, "frequency_hz": 915e6},), {}, "outside BLE's bands"),
    (({**BLE, "desense_db": None},), {}, "not known"),
    ((BLE, BLE), {"path_loss_db": 80, "path_model": "indoor", "wall_loss_db": 9}, "whole loss"),
    (({**BLE, "sensitivity_dbm": 95},), {}, "far below 0 dBm"),
    (({**BLE, "desense_db": -3},), {}, "positive in dB"),
    (({**BLE, "gain": 2},), {}, "unknown key(s) gain"),
    (({"radio": "NFC", "total_efficiency": 0.5},), {}, "near field"),
    (({"total_efficiency": 0.5},), {}, "give a radio"),
    (({"radio": "GNSS L1", "tx_dbm": 3, "total_efficiency": 0.5},), {}, "is a receiver"),
    ((BLE,), {"distance_m": 10}, "needs a peer"),
    ((BLE, BLE), {"distance_m": 0.05}, "wavelength"),
    ((BLE, BLE), {"distance_m": 10, "path_loss_db": 60}, "not both"),
    ((BLE, BLE), {"path_model": "log_distance"}, "path_exponent"),
    ((BLE, BLE), {"path_model": "hata"}, "path_model must be"),
    ((BLE, BLE), {"wall_loss_db": 5}, "no walls"),
    ((BLE,), {"separation_mm": -1}, "separation_mm"),
    ((BLE,), {"tx_duty": 40}, "fraction of the time"),
    (("BLE",), {}, "must be a dict"),
    (({"radio": "LTE B13", "total_efficiency": 0.5},) * 2, {}, "outside LTE B13's receive band"),
])
def test_impossible_input_is_refused(args, kw, words):
    out = rf_link_budget(*args, **kw)
    assert out["ok"] is False and words in out["error"], out
