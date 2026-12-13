"""Digital-filter path sizing (issue SR-99, session 1): known-answer tests.

Every asserted number below was hand-computed from the closed formulas
(harris FIR estimate, SNR = 6.02N + 1.76, butterworth/chebyshev order
formulas, ZOH sinc droop) — not read back from the implementation.
"""

from __future__ import annotations

import math

import pytest

from kicad_mcp.authoring.digital_path import (
    bits_for_snr,
    fir_taps_estimate,
    size_digital_filter_path,
    snr_for_bits,
    zoh_droop_db,
)
from kicad_mcp.authoring.filter_synthesis import synthesize_filter


def _audio(**overrides):
    req = {
        "signal_bandwidth_hz": 20_000,
        "snr_db": 96,
        # transition defaults to 0.2*f_max = 4 kHz
        "fs_candidates_hz": [44_100, 96_000, 192_000],
    }
    req.update(overrides)
    return size_digital_filter_path(req)


# --- resolution ----------------------------------------------------------------


def test_bits_for_snr_audio_textbook():
    # (96 − 1.76)/6.02 = 15.654… → 16 bits (the CD-audio textbook case)
    assert bits_for_snr(96) == 16
    # achievable SNR of 16 bits: 6.02·16 + 1.76 = 98.08 dB
    assert snr_for_bits(16) == pytest.approx(98.08)
    # headroom policy is explicit and additive
    assert bits_for_snr(96, headroom_bits=2) == 18
    with pytest.raises(ValueError):
        bits_for_snr(-3)
    with pytest.raises(ValueError):
        bits_for_snr(96, headroom_bits=-1)


def test_resolution_block():
    r = _audio()
    res = r["resolution"]
    assert res["bits"] == 16
    assert res["bits_exact"] == pytest.approx((96 - 1.76) / 6.02)
    assert res["achievable_snr_db"] == pytest.approx(98.08)
    assert res["headroom_bits"] == 0
    assert "ceil" in res["policy"]  # the policy is documented, not implied
    # sensor case: (60 − 1.76)/6.02 = 9.674 → 10 bits, achievable 61.96 dB
    s = size_digital_filter_path(
        {"signal_bandwidth_hz": 1_000, "snr_db": 60,
         "transition_bandwidth_hz": 100,
         "fs_candidates_hz": [8_000, 64_000]})
    assert s["resolution"]["bits"] == 10
    assert s["resolution"]["achievable_snr_db"] == pytest.approx(61.96)


# --- FIR order / latency ---------------------------------------------------------


def test_fir_taps_harris_hand_computed():
    # harris: N ≈ A·fs/(22·Δf), ceil, bump to odd.
    # 96·44100/(22·4000) = 48.109 → 49 (already odd)
    assert fir_taps_estimate(96, 4_000, 44_100) == 49
    # 96·192000/(22·4000) = 209.45 → 210 → 211 (odd bump)
    assert fir_taps_estimate(96, 4_000, 192_000) == 211
    # sensor: 60·64000/(22·100) = 1745.45 → 1746 → 1747
    assert fir_taps_estimate(60, 100, 64_000) == 1747
    with pytest.raises(ValueError):
        fir_taps_estimate(0, 4_000, 44_100)
    with pytest.raises(ValueError):
        fir_taps_estimate(96, -1, 44_100)


def test_candidate_table_order_fs_latency_curve():
    r = _audio()
    by_fs = {c["fs_hz"]: c for c in r["fs_candidates"]}
    assert set(by_fs) == {44_100, 96_000, 192_000}

    c44 = by_fs[44_100]
    assert c44["fir_taps"] == 49
    assert c44["group_delay_samples"] == 24
    assert c44["latency_s"] == pytest.approx(24 / 44_100)          # 544.2 µs
    assert c44["macs_per_s"] == pytest.approx(49 * 44_100)         # 2.16 MMAC/s

    c192 = by_fs[192_000]
    assert c192["fir_taps"] == 211
    assert c192["latency_s"] == pytest.approx(105 / 192_000)       # 546.9 µs
    assert c192["macs_per_s"] == pytest.approx(211 * 192_000)      # 40.5 MMAC/s

    # The trade is visible in the table, not baked in: with a fixed-Hz
    # transition, latency is ~fs-invariant (A/(44·Δf) = 545.5 µs) while
    # digital cost grows with fs and analog AA order shrinks.
    for c in by_fs.values():
        assert c["latency_s"] == pytest.approx(96 / (44 * 4_000), rel=0.01)
    fs_sorted = [by_fs[f] for f in sorted(by_fs)]
    assert [c["aa_order"] for c in fs_sorted] == [60, 9, 6]  # monotone down
    macs = [c["macs_per_s"] for c in fs_sorted]
    assert macs == sorted(macs)                              # monotone up


# --- anti-alias co-design ---------------------------------------------------------


def test_aa_order_brickwall_vs_gentle():
    """fs=44.1k needs a brick-wall AA; oversampling buys a gentle one.

    Butterworth order n = ceil(log10(10^(A/10) − 1)/(2·log10(fstop/fpass))):
      44.1k: fstop = 24.1 kHz, ratio 1.205 → 9.6/0.16198 = 59.27 → 60
      96k:   fstop = 76 kHz,   ratio 3.8   → 9.6/1.15957 = 8.28  → 9
      192k:  fstop = 172 kHz,  ratio 8.6   → 9.6/1.86900 = 5.14  → 6
    """
    r = _audio()
    orders = {c["fs_hz"]: c["aa_order"] for c in r["fs_candidates"]}
    assert orders == {44_100: 60, 96_000: 9, 192_000: 6}
    stops = {c["fs_hz"]: c["aa_stopband_hz"] for c in r["fs_candidates"]}
    assert stops == {44_100: 24_100, 96_000: 76_000, 192_000: 172_000}


def test_aa_chebyshev_order():
    # chebyshev (0.5 dB): n = ceil(acosh(sqrt(10^9.6−1)/ε)/acosh(1.205))
    #   ε = sqrt(10^0.05 − 1) = 0.34931 → 12.797/0.62985 = 20.3 → 21
    r = _audio(aa_family="chebyshev", fs_candidates_hz=[44_100])
    (c44,) = r["fs_candidates"]
    assert c44["aa_order"] == 21
    assert r["anti_alias_filter_spec"]["family"] == "chebyshev"
    assert r["anti_alias_filter_spec"]["ripple_db"] == 0.5


def test_aa_spec_feeds_synthesize_filter_directly():
    """The emitted AA spec is the SR-96 synthesizer's request shape verbatim."""
    r = _audio()
    spec = r["anti_alias_filter_spec"]
    assert spec == {"kind": "lowpass", "family": "butterworth",
                    "cutoff_hz": 20_000, "stopband_hz": 172_000,
                    "stopband_atten_db": 96}
    syn = synthesize_filter(spec)
    # the synthesizer derives the same order from the same keys — co-design
    assert syn["request"]["order"] == r["anti_alias_order_estimate"] == 6
    assert syn["verification"]["snapped"]["meets_spec"]


def test_sensor_case_digital_wins_gentle_aa():
    """1 kHz signal, sharp 100 Hz digital transition: oversample, let the
    FIR do the sharp work, keep the analog AA at 2nd order.

      fs=64k:  taps = 60·64000/2200 = 1745.5 → 1747; AA ratio 63 →
               n = 6/(2·1.79934) = 1.67 → 2
      fs=8k:   taps = 60·8000/2200 = 218.2 → 219; AA ratio 7 →
               n = 6/(2·0.84510) = 3.55 → 4
    """
    s = size_digital_filter_path(
        {"signal_bandwidth_hz": 1_000, "snr_db": 60,
         "transition_bandwidth_hz": 100,
         "fs_candidates_hz": [8_000, 32_000, 64_000]})
    by_fs = {c["fs_hz"]: c for c in s["fs_candidates"]}
    assert by_fs[64_000]["aa_order"] == 2      # gentle analog filter
    assert by_fs[64_000]["fir_taps"] == 1747   # the sharpness lives in DSP
    assert by_fs[8_000]["aa_order"] == 4
    assert by_fs[8_000]["fir_taps"] == 219
    assert by_fs[32_000]["aa_order"] == 3
    # recommendation policy: lowest feasible fs (8 kHz — order 4 ≤ 8)
    assert s["recommended"]["fs_hz"] == 8_000
    assert s["recommended"]["feasible"] is True


# --- reconstruction / ZOH ---------------------------------------------------------


def test_zoh_droop_hand_computed():
    # sinc(172/192): x = π·0.895833 = 2.81433; sin(x) = 0.321444;
    # sinc = 0.114216 → −20·log10 = 18.8456 dB
    assert zoh_droop_db(172_000, 192_000) == pytest.approx(18.8456, abs=1e-3)
    assert zoh_droop_db(0.0, 192_000) == 0.0
    # sinc null at f = fs → effectively total attenuation, no crash
    # (float sin(π) ≈ 1.2e-16, so ~328 dB rather than a literal inf)
    assert zoh_droop_db(192_000, 192_000) > 300


def test_reconstruction_spec_with_zoh_credit():
    r = _audio()
    rec = r["reconstruction_filter_spec"]
    assert rec["kind"] == "lowpass"
    assert rec["cutoff_hz"] == 20_000
    assert rec["stopband_hz"] == 172_000
    # budget 96 dB − 18.8456 dB ZOH credit = 77.154 dB
    assert rec["stopband_atten_db"] == pytest.approx(77.154, abs=1e-2)
    # butterworth n = ceil(7.7154/1.86900) = ceil(4.128) = 5 — one pole
    # cheaper than the AA thanks to the hold droop
    assert r["reconstruction_order_estimate"] == 5
    assert r["zoh_droop_db"] == pytest.approx(18.8456, abs=1e-3)
    assert any("zero-order-hold" in n for n in r["reconstruction_notes"])
    # and it feeds the synthesizer directly too
    syn = synthesize_filter(rec)
    assert syn["request"]["order"] == 5


def test_reconstruction_without_zoh_credit():
    r = _audio(dac_zoh_credit=False)
    assert r["reconstruction_filter_spec"]["stopband_atten_db"] == 96
    assert r["reconstruction_order_estimate"] == 6  # same as the AA side


# --- recommendation ---------------------------------------------------------------


def test_recommendation_lowest_feasible_with_rationale():
    r = _audio()
    rec = r["recommended"]
    # 44.1k (order 60) and 96k (order 9) exceed max_aa_order=8 → 192k
    assert rec["fs_hz"] == 192_000
    assert rec["feasible"] is True
    assert rec["aa_order"] == 6
    joined = " ".join(rec["rationale"])
    assert "44100" in joined and "60" in joined      # rejections recorded
    assert "96000" in joined and "9" in joined
    assert "warnings" not in r


def test_latency_constraint_flags_candidates():
    # every candidate's latency is ~545 µs; a 100 µs budget kills them all
    r = _audio(max_latency_s=1e-4)
    for c in r["fs_candidates"]:
        assert c["meets_latency"] is False
        assert c["feasible"] is False
    assert r["recommended"]["feasible"] is False
    assert any("no candidate fs meets" in w for w in r["warnings"])
    # least-bad fallback = lowest AA order (192k)
    assert r["recommended"]["fs_hz"] == 192_000


def test_max_aa_order_override():
    r = _audio(max_aa_order=60)
    assert r["recommended"]["fs_hz"] == 44_100  # brick wall now allowed


# --- validation --------------------------------------------------------------------


def test_nyquist_floor_and_invalid_candidates():
    r = size_digital_filter_path(
        {"signal_bandwidth_hz": 20_000, "snr_db": 96,
         "fs_candidates_hz": [40_000, 100_000]})
    assert r["nyquist_hz"] == 40_000
    bad = next(c for c in r["fs_candidates"] if c["fs_hz"] == 40_000)
    assert bad["valid"] is False
    assert "Nyquist" in bad["note"]
    assert r["recommended"]["fs_hz"] == 100_000
    with pytest.raises(ValueError, match="Nyquist"):
        size_digital_filter_path(
            {"signal_bandwidth_hz": 20_000, "snr_db": 96,
             "fs_candidates_hz": [30_000, 40_000]})


def test_input_validation():
    with pytest.raises(ValueError, match="signal_bandwidth_hz"):
        size_digital_filter_path({"snr_db": 96})
    with pytest.raises(ValueError, match="snr_db"):
        size_digital_filter_path({"signal_bandwidth_hz": 20_000})
    with pytest.raises(ValueError):
        size_digital_filter_path(
            {"signal_bandwidth_hz": -1, "snr_db": 96})
    with pytest.raises(ValueError):
        size_digital_filter_path(
            {"signal_bandwidth_hz": 20_000, "snr_db": 96,
             "transition_bandwidth_hz": 0})


def test_default_candidates_and_recorded_defaults():
    r = size_digital_filter_path({"signal_bandwidth_hz": 20_000, "snr_db": 96})
    fs = [c["fs_hz"] for c in r["fs_candidates"]]
    # nyquist 40 kHz × (1.1, 1.25, 1.5, 2, 3, 4, 6, 8)
    assert fs == [44_000, 50_000, 60_000, 80_000,
                  120_000, 160_000, 240_000, 320_000]
    assert all(f > r["nyquist_hz"] for f in fs)
    joined = " ".join(r["request"]["defaults_applied"])
    assert "transition_bandwidth_hz" in joined
    assert "aa_stopband_atten_db" in joined


# --- part-requirement interchange shape ---------------------------------------------


def test_converter_requirements_interchange_shape():
    r = _audio(interface=["i2s", "spi"], channels=2)
    for key, part_class in (("adc_requirement", "adc"),
                            ("dac_requirement", "dac")):
        pr = r[key]
        assert pr["part_class"] == part_class
        assert pr["package_ceiling"] is None
        assert pr["availability"] is None
        assert pr["priorities"] == ["resolution_bits", "sample_rate_hz",
                                    "snr_db"]
        cons = {c["field"]: c for c in pr["constraints"]}
        assert cons["resolution_bits"] == {
            "field": "resolution_bits", "op": ">=", "value": 16,
            "unit": "bit"}
        assert cons["sample_rate_hz"] == {
            "field": "sample_rate_hz", "op": ">=", "value": 192_000,
            "unit": "Hz"}
        assert cons["snr_db"] == {
            "field": "snr_db", "op": ">=", "value": 96, "unit": "dB"}
        assert cons["channels"] == {
            "field": "channels", "op": ">=", "value": 2, "unit": None}
        assert cons["interface"] == {
            "field": "interface", "op": "enum", "value": ["i2s", "spi"],
            "unit": None}


def test_interface_string_becomes_eq_constraint():
    r = _audio(interface="spi")
    cons = {c["field"]: c for c in r["adc_requirement"]["constraints"]}
    assert cons["interface"]["op"] == "=="
    assert cons["interface"]["value"] == "spi"
    # no interface given → no interface constraint
    r2 = _audio()
    fields = [c["field"] for c in r2["adc_requirement"]["constraints"]]
    assert "interface" not in fields


# --- processor part requirement (issue SR-99, 5th checkbox) ---------------------------


def test_processor_requirement_macs_from_recommended_candidate():
    """The processor throughput floor is the recommended candidate's MAC/s.

    Recommended fs = 192 kHz (order 6 ≤ 8); 211 taps → 211·192000 =
    40,512,000 MAC/s — derived, not guessed.
    """
    r = _audio()
    pr = r["processor_requirement"]
    macs = r["digital_filter"]["macs_per_s"]
    assert macs == pytest.approx(211 * 192_000)  # 40.512 MMAC/s
    cons = {c["field"]: c for c in pr["constraints"]}
    assert cons["compute_macs_per_s"]["op"] == ">="
    assert cons["compute_macs_per_s"]["value"] == pytest.approx(macs)
    assert cons["compute_macs_per_s"]["value"] == r["recommended"]["fir_taps"] * \
        r["recommended"]["fs_hz"]
    # sample-rate headroom + data-path width from the resolution block
    assert cons["sample_rate_hz"] == {
        "field": "sample_rate_hz", "op": ">=", "value": 192_000, "unit": "Hz"}
    assert cons["word_width_bits"] == {
        "field": "word_width_bits", "op": ">=", "value": 16, "unit": "bit"}


def test_processor_requirement_interchange_shape():
    """Interchange-shape parity with the converter requirements (SR-89)."""
    r = _audio()
    pr = r["processor_requirement"]
    assert pr["part_class"] == "dsp"          # default class
    assert pr["package_ceiling"] is None
    assert pr["availability"] is None
    assert pr["priorities"] == ["throughput", "price", "stock"]
    # same top-level keys as the converter requirement blocks
    assert set(pr) == set(r["adc_requirement"])
    # every constraint carries the field/op/value/unit quad
    for c in pr["constraints"]:
        assert set(c) == {"field", "op", "value", "unit"}


def test_processor_class_override_and_validation():
    for cls in ("dsp", "mcu", "fpga"):
        r = _audio(processor_class=cls)
        assert r["processor_requirement"]["part_class"] == cls
        assert r["request"]["processor_class"] == cls
    with pytest.raises(ValueError, match="processor_class"):
        _audio(processor_class="asic")
