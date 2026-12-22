"""``check_rf_coexistence`` against arithmetic done by hand.

Frequencies are checked against products worked out on paper from the band
edges; levels against closed forms and, for the trapezoid, against the Fourier
transform of a sampled waveform rather than the module's own series.
"""
from __future__ import annotations

import json
import math

import numpy as np
import pytest
from silkroute.analysis.analysis.rf_frequency_plan import (
    BAND_SOURCES,
    PRESETS,
    ktb_dbm,
    preset_names,
    resolve_radio,
)
from silkroute.analysis.analysis.rf_system import (
    check_rf_coexistence,
    desense_db,
    trapezoid_harmonic,
)

ISM = {"name": "V", "rx_hz": [2.4e9, 2.4835e9], "nf_db": 6, "bandwidth_hz": 1e6}


def run(radios, sources=None, **kw):
    out = check_rf_coexistence(radios, sources, max_findings=500, **kw)
    assert out["ok"], out.get("error")
    json.dumps(out, allow_nan=False)
    return out


def pick(out, kind, source=None, victim=None, order=None):
    return [f for f in out["findings"] if f["kind"] == kind
            and source in (None, f["source"]) and victim in (None, f["victim"])
            and order in (None, f.get("order"))]


def one(*args, **kw):
    rows = pick(*args, **kw)
    assert len(rows) == 1, rows
    return rows[0]


# --- clock harmonics ---------------------------------------------------------

@pytest.mark.parametrize("f0_mhz, lines", [
    (16, [2400, 2416, 2432, 2448, 2464, 2480]),
    (32, [2400, 2432, 2464]),
    (26, [2418, 2444, 2470]),
])
def test_clock_harmonics_in_the_ism_band(f0_mhz, lines):
    f = one(run(["BLE"], [{"name": "x", "f0_hz": f0_mhz * 1e6}]), "source_harmonic")
    assert [round(r["hz"] / 1e6) for r in f["lines"]] == lines
    assert [r["order"] for r in f["lines"]] == [m // f0_mhz for m in lines]


def test_a_16_mhz_crystal_hits_five_ble_channels_and_one_advertising_channel():
    out = run(["BLE"], [{"name": "x", "f0_hz": 16e6}])
    # RF channel k is 2402 + 2k; data channels skip k = 0, 12, 39. 2400 is on none.
    assert one(out, "source_harmonic")["channels_hit"] == ["6", "13", "21", "29", "39 (adv)"]
    assert out["victims"][0]["channels_clear_of_sources"] == 35


def test_zigbee_and_wifi_channels_of_the_same_crystal():
    out = run(["Zigbee", "Wi-Fi 2.4 GHz"], [{"name": "x", "f0_hz": 32e6}])
    # Zigbee n: 2405 + 5(n-11) +/- 1. 2432 and 2464 fall 2 MHz and 1 MHz off centre.
    assert one(out, "source_harmonic", victim="Zigbee")["channels_hit"] == ["23"]
    # Wi-Fi n: 2407 + 5n +/- 10. 2432 is in 3..7, 2464 in 10..13, 2400 in none.
    assert one(out, "source_harmonic", victim="Wi-Fi 2.4 GHz")["channels_hit"] == [
        "3", "4", "5", "6", "7", "10", "11", "12", "13"]


def test_a_line_between_channels_is_not_a_failure():
    radio = {"preset": "BLE", "rx_hz": [2.3995e9, 2.4025e9]}
    src = [{"name": "x", "f0_hz": 16e6, "amplitude_v": 3.3}]
    f = one(run([radio], src, coupling=-60), "source_harmonic")
    assert f["channels_hit"] == [] and f["severity"] == "info" and "desense_db" not in f
    # 3.3 V square, order 150: -27.1 dBm at 0 dB coupling, over the -40 dBm of a front end.
    out = run([radio], src, coupling=0)
    f = one(out, "source_harmonic")
    assert f["level_at_victim_dbm"] == -27.1 and f["severity"] == "warning"
    assert "missing" not in f and out["coexistence_ok"] is None
    out = run([{**radio, "max_inband_blocker_dbm": -40}], src, coupling=0)
    assert out["coexistence_ok"] is False


def test_down_spread_reaches_a_band_the_nominal_line_misses():
    # 100 MHz x 24.9 = none; x25 = 2500 above the band; 1 % down spread covers 2475-2500.
    src = {"name": "x", "f0_hz": 100e6}
    assert [r["order"] for r in one(run([ISM], [src]), "source_harmonic")["lines"]] == [24]
    spread = one(run([ISM], [{**src, "spread_pct": 1}]), "source_harmonic")
    assert [r["order"] for r in spread["lines"]] == [24, 25]
    centre = one(run([ISM], [{**src, "spread_pct": 1, "spread_mode": "center"}]),
                 "source_harmonic")
    assert [r["order"] for r in centre["lines"]] == [24]      # 2487.5 is the low edge of 25


def test_a_slow_pwm_comb_is_counted_without_listing_it():
    f = one(run([ISM], [{"name": "pwm", "kind": "pwm", "f0_hz": 100e3}]), "source_harmonic")
    assert f["lines_in_band"] == 836 and len(f["lines"]) == 12
    assert f["severity"] == "info" and f["resolved"] is False


# --- levels ------------------------------------------------------------------

def test_thermal_noise_and_desense_closed_forms():
    assert ktb_dbm(1) == pytest.approx(-173.975, abs=0.001)
    assert ktb_dbm(1e6) == pytest.approx(-113.975, abs=0.001)
    assert desense_db(-100, -100) == pytest.approx(3.0103, abs=1e-4)
    assert desense_db(-110, -100) == pytest.approx(0.4139, abs=1e-4)
    assert desense_db(-80, -100) == pytest.approx(20.0432, abs=1e-4)


@pytest.mark.parametrize("duty, rise_frac", [(0.5, 0.1), (0.3, 0.05), (0.2, 0.0), (0.7, 0.2)])
def test_trapezoid_against_the_fourier_transform_of_a_sampled_edge(duty, rise_frac):
    n_s, amp, f0 = 200_000, 3.3, 10e6
    t = (np.arange(n_s) + 0.5) / n_s
    edge = max(rise_frac, 1e-9)
    # half-height points at 0.15 and 0.15 + duty
    wave = amp * np.clip(np.minimum((t - 0.15) / edge, (0.15 + duty - t) / edge) + 0.5, 0, 1)
    spectrum = 2 * np.abs(np.fft.rfft(wave)) / n_s
    for n in range(1, 40):
        exact, envelope = trapezoid_harmonic(amp, duty, rise_frac / f0, f0, n)
        assert exact == pytest.approx(spectrum[n], abs=2e-4)
        assert envelope >= exact - 1e-12


def test_the_level_and_desense_of_one_line_by_hand():
    # Order 100 of a 24 MHz, 1 V, zero-rise square: 2/(pi*100) V peak -> V^2/100 W.
    out = run([ISM], [{"name": "x", "f0_hz": 24e6, "amplitude_v": 1.0}], coupling={"x": -60})
    f = one(out, "source_harmonic")
    at_net = 10 * math.log10((2 / (math.pi * 100)) ** 2 / 100 * 1e3)
    assert f["level_at_net_dbm"] == pytest.approx(at_net, abs=0.05)       # -33.9 dBm
    noise = -173.975 + 60 + 6
    assert f["noise_dbm"] == pytest.approx(noise, abs=0.05)
    loss = 10 * math.log10(1 + 10 ** ((at_net - 60 - noise) / 10))
    assert f["desense_db"] == pytest.approx(loss, abs=0.02)
    assert out["coexistence_ok"] is False
    assert out["victims"][0]["total_desense_db"] == pytest.approx(loss, abs=0.02)


def test_the_printed_coupling_limit_is_just_enough_and_one_db_more_is_not():
    src = [{"name": "x", "f0_hz": 24e6, "amplitude_v": 1.0}]
    limit = one(run([ISM], src), "source_harmonic")["max_coupling_db"]
    assert run([ISM], src)["coexistence_ok"] is None
    assert run([ISM], src, coupling={"x|V": limit})["coexistence_ok"] is True
    assert run([ISM], src, coupling={"x|V": limit + 1})["coexistence_ok"] is False


def test_spreading_wider_than_the_receiver_lowers_the_level_by_the_bandwidth_ratio():
    src = {"name": "x", "f0_hz": 24e6, "amplitude_v": 1.0}
    plain = one(run([ISM], [src]), "source_harmonic")["level_at_net_dbm"]
    # 0.5 % of 2400 MHz is 12 MHz, in a 1 MHz receiver: -10.8 dB.
    spread = one(run([ISM], [{**src, "spread_pct": 0.5}]), "source_harmonic")["level_at_net_dbm"]
    assert plain - spread == pytest.approx(10 * math.log10(12), abs=0.1)


# --- transmit harmonics ------------------------------------------------------

@pytest.mark.parametrize("tx, victim, order, span", [
    ("LTE B13", "GNSS L1", 2, [1559, 1574]),           # 1554-1574 clipped to the band
    ("LTE B14", "GNSS L1", 2, [1576, 1596]),
    ("LTE B5", "BLE", 3, [2472, 2483.5]),              # 2472-2547
    ("LoRa US915", "Wi-Fi 5 GHz", 6, [5470, 5568]),    # 5412-5568
    ("LoRa US915", "LTE B3", 2, [1805, 1856]),         # 1804-1856
    ("Wi-Fi 2.4 GHz", "Wi-Fi 5 GHz", 2, None),         # 4800-4967
    ("Wi-Fi 2.4 GHz", "Wi-Fi 6 GHz", 3, None),         # 7200-7450.5
])
def test_transmit_harmonics_land_where_the_multiplication_says(tx, victim, order, span):
    rows = pick(run([tx, victim], max_order=6), "tx_harmonic", tx, victim, order)
    assert ([r["overlap_mhz"] for r in rows] == [[span]]) if span else rows == []


def test_gps_l1_sits_between_the_b13_and_b14_second_harmonics():
    b13 = one(run(["LTE B13", "GNSS L1"]), "tx_harmonic")
    # C/A main lobe starts at 1574.397, the harmonic ends at 1574.
    assert b13["channels_near_mhz"] == {"GPS L1 C/A": 0.397}
    b14 = one(run(["LTE B14", "GNSS L1"]), "tx_harmonic")
    assert "GPS L1 C/A" in b14["channels_hit"]


def test_the_sixth_harmonic_is_only_searched_when_asked():
    radios = ["LoRa US915", "Wi-Fi 5 GHz"]
    assert pick(run(radios), "tx_harmonic", "LoRa US915") == []
    assert run(radios)["max_order"] == 5
    f = one(run(radios, max_order=6), "tx_harmonic", "LoRa US915")
    assert f["channels_hit"] == ["100", "104", "108", "112"]


def test_a_harmonic_that_stops_just_short_of_a_gps_only_receiver_is_still_raised():
    gps = {"name": "gps", "rx_hz": [1574.397e6, 1576.443e6], "nf_db": 2, "bandwidth_hz": 2.046e6}
    out = run(["LTE B13", gps], isolation_db=60)               # B13 x2 ends at 1574
    f = one(out, "tx_harmonic")
    assert f["stops_short"] and f["severity"] == "warning" and out["coexistence_ok"] is None
    quiet = {"preset": "LTE B13", "harmonic_dbm_mhz": -60}
    # -60 + 3.1 - 60 = -116.9 dBm against -108.9: under the 1 dB budget even in band.
    assert one(run([quiet, gps], isolation_db=60), "tx_harmonic")["severity"] == "info"
    # A given level is an upper bound here, so it warns and is not added to the total.
    loud = run([quiet, gps], isolation_db=30)
    assert loud["coexistence_ok"] is None and loud["victims"][1]["total_desense_db"] is None


def test_harmonic_isolation_by_hand_and_the_legal_limit_never_fails_a_design():
    # -30 dBm/MHz against GPS: noise -174 + 2 per Hz, 1 dB allows I/N = -5.87 dB.
    f = one(run(["LTE B14", "GNSS L1"]), "tx_harmonic")
    need = (-30 - 60) - (-173.975 + 2 - 5.868)
    assert f["required_isolation_db"] == pytest.approx(need, abs=0.1)
    shipped = run(["LTE B14", {"preset": "GNSS L1", "rx_filter_db": 50}], isolation_db=20)
    assert one(shipped, "tx_harmonic")["severity"] == "warning"
    assert shipped["coexistence_ok"] is None
    # An assumed level is counted, never added to the figure a link budget takes.
    assert shipped["victims"][1]["interferers_at_an_assumed_level"] == 1
    assert shipped["victims"][1]["total_desense_db"] is None
    given = {"preset": "LTE B14", "harmonic_dbm_mhz": {"2": -60}}
    hard = run([given, {"preset": "GNSS L1", "rx_filter_db": 50}], isolation_db=20)
    assert one(hard, "tx_harmonic")["severity"] == "error" and hard["coexistence_ok"] is False


# --- mixing, blocking, sharing -----------------------------------------------

def test_two_tone_products_by_hand():
    # Wi-Fi 2400-2483.5 minus B5 824-849 is 1551-1659.5: all of the L1 band.
    f = one(run(["Wi-Fi 2.4 GHz", "LTE B5", "GNSS L1"]), "intermodulation", victim="GNSS L1")
    first = f["products"][0]
    assert (f["order"], first["overlap_mhz"]) == (2, [[1559.0, 1610.0]])
    assert first["product"] == "Wi-Fi 2.4 GHz - LTE B5"
    # Wi-Fi minus B13 777-787 is 1613-1706.5: misses, and nothing is reported at order 2.
    out = run(["Wi-Fi 2.4 GHz", "LTE B13", "GNSS L1"], max_order=2)
    assert pick(out, "intermodulation", victim="GNSS L1") == []


def test_third_order_products_of_two_narrow_tones():
    radios = [{"name": "a", "tx_hz": [900e6, 901e6]}, {"name": "b", "tx_hz": [910e6, 911e6]},
              {"name": "v", "rx_hz": [885e6, 895e6]}]
    f = one(run(radios), "intermodulation")
    # 2a - b = 1800-911 .. 1802-910 = 889..892; 3a - 2b = 878..883 is outside.
    assert [(p["product"], p["overlap_mhz"]) for p in f["products"]] == [
        ("2*a - b", [[889.0, 892.0]])]


def test_a_difference_that_crosses_zero_is_folded_onto_positive_frequencies():
    # 863-870 minus 868-890 is -27..+2 MHz, which is 0..27 MHz on air: over 13.56.
    radios = [{"name": "a", "tx_hz": [863e6, 870e6]}, {"name": "b", "tx_hz": [868e6, 890e6]},
              "NFC"]
    f = one(run(radios, max_order=2), "intermodulation")
    assert f["products"][0]["overlap_mhz"] == [[12.713, 14.408]]


def test_a_low_product_between_channels_does_not_hide_a_higher_one_on_a_channel():
    # a = 897.05, b = 226.1 MHz: 2a - b = 1568.0 is between BeiDou and Galileo (a gap),
    # a + 3b = 1575.35 is on GPS.
    radios = [{"name": "a", "tx_hz": [897.04e6, 897.06e6]},
              {"name": "b", "tx_hz": [226.09e6, 226.11e6]}, "GNSS L1"]
    f = one(run(radios), "intermodulation")
    assert [p["order"] for p in f["products"]] == [3, 4] and f["order"] == 4
    assert f["channels_hit"] == ["GPS L1 C/A", "Galileo E1"] and f["resolved"] is False


def test_an_unchecked_noise_path_is_named():
    quiet = run([{"preset": "BLE", "tx_noise_dbm_hz": -150}, "GNSS L1"], isolation_db=60)
    assert not any("wideband" in n for n in quiet["not_checked"])
    assert "noise of BLE" in run(["BLE", "GNSS L1"], isolation_db=60)["not_checked"][0]


def test_total_desense_is_zero_when_all_is_settled_and_null_when_not():
    src = [{"name": "x", "f0_hz": 90e6}]                       # x17 = 1530, x18 = 1620
    assert run(["GNSS L1"], src)["victims"][0]["total_desense_db"] == 0.0
    src = [{"name": "x", "f0_hz": 105e6}]                      # x15 = 1575
    assert run(["GNSS L1"], src)["victims"][0]["total_desense_db"] is None


def test_blocking_margin_and_the_required_isolation():
    need = one(run(["LTE B13", "BLE"]), "blocking", "LTE B13")["required_isolation_db"]
    assert need == 53.0                                    # 23 dBm against -30 dBm
    fine = run(["LTE B13", "BLE"], isolation_db={"BLE|LTE B13": 53})
    assert one(fine, "blocking", "LTE B13")["severity"] == "info"
    bad = run(["LTE B13", "BLE"], isolation_db=52)
    assert one(bad, "blocking", "LTE B13")["severity"] == "warning"     # a planning limit
    assert bad["coexistence_ok"] is None
    bad = run(["LTE B13", {"preset": "BLE", "max_blocker_dbm": -30}], isolation_db=52)
    assert one(bad, "blocking", "LTE B13")["severity"] == "error"
    assert bad["coexistence_ok"] is False
    helped = run(["LTE B13", {"preset": "BLE", "rx_filter_db": 40}], isolation_db=13)
    assert one(helped, "blocking", "LTE B13")["level_at_victim_dbm"] == -30.0


def test_a_gap_too_narrow_to_filter_is_raised():
    f = one(run([{"preset": "LTE B7", "rx_hz": None}, "BLE"]), "blocking", "LTE B7")
    assert f["gap_mhz"] == 16.5 and f["severity"] == "warning"


def test_two_radios_in_one_band_need_arbitration_unless_grouped():
    out = run(["BLE", "Wi-Fi 2.4 GHz"], isolation_db=60)
    assert len(pick(out, "in_band_transmitter")) == 2 and out["coexistence_ok"] is None
    # 18 dBm in 20 MHz, 13 dB of it outside 1 MHz; noise -105.98, I/N -5.87.
    f = one(out, "in_band_transmitter", "Wi-Fi 2.4 GHz")
    assert f["co_channel_isolation_db"] == pytest.approx(18 - 13.01 + 105.975 + 5.868, abs=0.11)
    assert f["required_isolation_db"] == 58.0
    shared = [{"preset": p, "group": "ism"} for p in ("BLE", "Wi-Fi 2.4 GHz")]
    out = run(shared)
    assert out["findings"] == [] and out["coexistence_ok"] is True
    assert any("never run at the same time" in a for a in out["assumptions"])


def test_wideband_transmit_noise():
    radios = [{"preset": "LTE B13", "tx_noise_dbm_hz": -150}, "BLE"]
    f = one(run(radios, isolation_db=24.0), "tx_noise")
    # -150 - 24 = -174 dBm/Hz against -173.975 + 8.
    assert f["desense_db"] == pytest.approx(10 * math.log10(1 + 10 ** (-8.025 / 10)), abs=0.01)


def test_findings_are_ranked_and_cut_with_a_count():
    ble = {"preset": "BLE", "max_blocker_dbm": -30}
    out = check_rf_coexistence([ble, "Wi-Fi 2.4 GHz", "LTE B13", "GNSS L1"], isolation_db=20,
                               max_findings=3)
    ranks = [("error", "warning", "info").index(f["severity"]) for f in out["findings"]]
    assert ranks == sorted(ranks) and len(ranks) == 3
    assert out["findings_dropped"] == sum(out["counts"].values()) - 3 > 0


# --- the table ---------------------------------------------------------------

def test_every_preset_has_a_source_sane_ranges_and_channels_inside_its_band():
    for name, r in PRESETS.items():
        assert r.source and any(name.startswith(k) for k in BAND_SOURCES)
        for lo, hi in (*r.tx_hz, *r.rx_hz):
            assert 1e6 < lo < hi < 8.3e9
        for _, lo, hi in r.channels:
            # E5b's upper lobe runs 2.4 MHz past the RNSS allocation.
            assert any(lo >= a and hi <= b + 2.5e6 for a, b in r.rx_hz), name
        if r.sensitivity_dbm is not None and r.tx_hz:
            assert -35 < r.sensitivity_dbm - r.noise_dbm() < 15


def test_lte_duplex_spacing_is_the_standard_one():
    # TS 36.101 table 5.7.3-1, TX-RX carrier separation in MHz, typed separately.
    spacing = {1: 190, 2: 80, 3: 95, 4: 400, 5: 45, 7: 120, 8: 45, 12: 30, 13: -31, 14: -30,
               17: 30, 20: -41, 28: 55, 66: 400, 71: -46}
    for band, mhz in spacing.items():
        r = resolve_radio(f"LTE B{band}")
        assert r.rx_hz[0][0] - r.tx_hz[0][0] == mhz * 1e6, band


def test_names_are_forgiving_but_never_guessed():
    assert resolve_radio("wifi 2.4").name == "Wi-Fi 2.4 GHz"
    assert resolve_radio("lte-b13").name == "LTE B13"
    assert resolve_radio("LTE band 13").name == "LTE B13"
    dotted = resolve_radio({"preset": "BLE", "harmonic_dbm_mhz": {"02": -50}})
    assert dotted.harmonic_dbm_mhz == {"2": -50.0}
    assert len(preset_names()) < 20
    for vague in ("Wi-Fi 6", "wifi", "LTE", "GNSS", "NB-IoT"):
        assert "ambiguous" in check_rf_coexistence([vague])["error"]


# --- refusals ----------------------------------------------------------------

X = {"name": "x", "f0_hz": 16e6}


@pytest.mark.parametrize("args, kw, words", [
    (([],), {}, "non-empty"),
    ((["LTE B99"],), {}, "unknown radio preset"),
    (([{"preset": "BLE", "power": 3}],), {}, "unknown key(s) power"),
    (([{"name": "r", "tx_hz": [2400, 2483]}],), {}, "Hz, not MHz"),
    (([{"name": "r", "tx_hz": [2.5e9, 2.4e9]}],), {}, "backwards"),
    (([{"name": "r"}],), {}, "neither tx_hz nor rx_hz"),
    (([{"preset": "BLE", "sensitivity_dbm": 96}],), {}, "outside"),
    (([{"preset": "BLE", "nf_db": float("nan")}],), {}, "finite"),
    ((["BLE", "BLE"],), {}, "used twice"),
    ((["BLE"], [{**X, "freq": 1}]), {}, "unknown key(s) freq"),
    ((["BLE"], [{"name": "x"}]), {}, "f0_hz"),
    ((["BLE"], [{**X, "rise_s": 1e-6}]), {}, "edge must fit"),
    ((["BLE"], [{**X, "duty": 50}]), {}, "fraction"),
    ((["BLE"], [{**X, "kind": "noise"}]), {}, "kind must be"),
    ((["BLE"], [X]), {"coupling": 30}, "negative in dB"),
    ((["BLE"], [X]), {"coupling": {"y": -30}}, "'y'"),
    ((["BLE", "GNSS L1"],), {"isolation_db": -20}, "positive loss"),
    ((["BLE", "GNSS L1"],), {"isolation_db": {"BLE|GPS": 20}}, "names here"),
    ((["BLE", "GNSS L1"],), {"isolation_db": {"BLE|GNSS L1": 20, "GNSS L1|BLE": 30}}, "twice"),
    ((["BLE"], [{**X, "f0_hz": 10 ** 400}]), {}, "finite"),
    ((["BLE"], [{**X, "spread_mode": ["down"]}]), {}, "spread_mode"),
    (([{"preset": "BLE", "harmonic_dbm_mhz": {"\u00b2": -50}}],), {}, "harmonic order"),
    (([{"name": "BLE", "tx_dbm": 8}],), {}, "'preset': 'BLE'"),
    ((["BLE"],), {}, "nothing to compare"),
    (([{"name": "beacon", "tx_hz": [1e9, 1.1e9]}], [X]), {}, "nothing to compare"),
    ((["BLE"], [X]), {"max_order": 2.5}, "whole number"),
    ((["BLE"], [X]), {"max_desense_db": 0}, "max_desense_db"),
])
def test_bad_input_is_refused_by_name(args, kw, words):
    out = check_rf_coexistence(*args, **kw)
    assert out["ok"] is False and words in out["error"], out
