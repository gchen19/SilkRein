"""Filter synthesis (issue SR-96): prototypes, E-series, verification, emission.

Everything except the ngspice round-trip is pure math — no external tools.
The analytic verifier recomputes the response from the snapped component
values, so these tests exercise the design formulas end-to-end.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.filter_synthesis import (
    butterworth_g,
    check_bode_mask,
    chebyshev_g,
    e_series_values,
    format_value,
    lowpass_poles,
    required_order,
    snap_e_series,
    synthesize_filter,
)
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.simulation import SpiceBackend, simulate

requires_ngspice = pytest.mark.skipif(
    not SpiceBackend().available()["available"],
    reason="ngspice not on PATH",
)


# --- E-series -----------------------------------------------------------------


def test_e_series_tables():
    assert len(e_series_values("E12")) == 12
    assert len(e_series_values("E24")) == 24
    assert len(e_series_values("E96")) == 96
    assert 4.7 in e_series_values("E12")
    assert 1.05 in e_series_values("E96")
    with pytest.raises(ValueError):
        e_series_values("E13")


def test_snap_e_series():
    assert snap_e_series(4.63e3, "E24") == pytest.approx(4.7e3)
    assert snap_e_series(9.9, "E12") == pytest.approx(10.0)
    assert snap_e_series(1.04e4, "E96") == pytest.approx(1.05e4)
    assert snap_e_series(3.3e-9, "E24") == pytest.approx(3.3e-9)
    # snapping is idempotent
    for series in ("E12", "E24", "E48", "E96"):
        v = snap_e_series(2.71e-8, series)
        assert snap_e_series(v, series) == v
    with pytest.raises(ValueError):
        snap_e_series(0.0)


def test_format_value_spice_safe():
    assert format_value(1.59e-8) == "15.9n"
    assert format_value(10_000) == "10k"
    assert format_value(2.2e6) == "2.2Meg"  # not "M" (SPICE milli)
    assert format_value(3.3e-12, "F") == "3.3pF"


# --- prototypes ----------------------------------------------------------------


def test_butterworth_g_textbook():
    g3 = butterworth_g(3)
    assert g3 == pytest.approx([1.0, 2.0, 1.0], abs=1e-9)
    g2 = butterworth_g(2)
    assert g2 == pytest.approx([math.sqrt(2)] * 2, abs=1e-9)


def test_chebyshev_g_textbook():
    # Matthaei table, 0.5 dB ripple, n=3: 1.5963 / 1.0967 / 1.5963, equal load.
    g, g_load = chebyshev_g(3, 0.5)
    assert g == pytest.approx([1.5963, 1.0967, 1.5963], abs=2e-4)
    assert g_load == pytest.approx(1.0)
    # even order: unequal termination
    g2, g2_load = chebyshev_g(2, 0.5)
    assert g2 == pytest.approx([1.4029, 0.7071], abs=2e-4)
    assert g2_load == pytest.approx(1.9841, abs=2e-4)


def test_lowpass_poles_butterworth():
    poles = lowpass_poles("butterworth", 2)
    assert len(poles) == 1
    (p,) = poles
    assert abs(p) == pytest.approx(1.0, abs=1e-9)
    assert abs(p) / (2 * abs(p.real)) == pytest.approx(0.7071, abs=1e-3)
    # odd order carries the real pole last
    poles3 = lowpass_poles("butterworth", 3)
    assert len(poles3) == 2
    assert poles3[-1].imag == 0


def test_lowpass_poles_bessel_normalized():
    # n=2 Bessel: Q = 1/sqrt(3); ω0 ≈ 1.272 after −3 dB normalization.
    (p,) = lowpass_poles("bessel", 2)
    assert abs(p) / (2 * abs(p.real)) == pytest.approx(1 / math.sqrt(3), abs=2e-3)
    assert abs(p) == pytest.approx(1.272, abs=0.01)


def test_required_order():
    # butterworth: 40 dB one decade out → n=2; 40 dB one octave out → n=7
    assert required_order("butterworth", 1e3, 1e4, 40) == 2
    assert required_order("butterworth", 1e3, 2e3, 40) == 7
    # chebyshev always needs <= the butterworth order
    for atten in (30, 60):
        assert (required_order("chebyshev", 1e3, 3e3, atten)
                <= required_order("butterworth", 1e3, 3e3, atten))
    with pytest.raises(ValueError):
        required_order("butterworth", 1e4, 1e3, 40)


# --- passive ladders -------------------------------------------------------------


def test_butterworth_lp_ladder_textbook_values():
    """n=3, 50 Ω, 1 MHz: C=3.183n / L=15.92u / C=3.183n (shunt-first)."""
    res = synthesize_filter({
        "kind": "lowpass", "family": "butterworth", "topology": "passive_lc",
        "order": 3, "cutoff_hz": 1e6, "impedance_ohm": 50.0,
    })
    ladder = res["ladder"]
    assert [b["position"] for b in ladder] == ["shunt", "series", "shunt"]
    exact = [b["elements"][0]["exact_si"] for b in ladder]
    assert exact[0] == pytest.approx(1 / (50 * 2 * math.pi * 1e6), rel=1e-6)
    assert exact[1] == pytest.approx(2 * 50 / (2 * math.pi * 1e6), rel=1e-6)
    assert exact[2] == pytest.approx(exact[0], rel=1e-6)
    assert res["load_ohm"] == pytest.approx(50.0)
    assert res["verification"]["exact"]["meets_spec"], res["verification"]["exact"]


@pytest.mark.parametrize("family", ["butterworth", "chebyshev"])
@pytest.mark.parametrize("kind", ["lowpass", "highpass"])
@pytest.mark.parametrize("order", [2, 3, 5, 7])
def test_passive_grid_exact_meets_spec(family, kind, order):
    res = synthesize_filter({
        "kind": kind, "family": family, "topology": "passive_lc",
        "order": order, "cutoff_hz": 100e3, "impedance_ohm": 50.0,
        "ripple_db": 0.5,
    })
    v = res["verification"]["exact"]
    assert v["meets_spec"], (family, kind, order, v)


@pytest.mark.parametrize("kind", ["lowpass", "highpass"])
@pytest.mark.parametrize("order", [3, 5])
def test_passive_butterworth_snapped_meets_spec(kind, order):
    res = synthesize_filter({
        "kind": kind, "family": "butterworth", "topology": "passive_lc",
        "order": order, "cutoff_hz": 100e3, "impedance_ohm": 50.0,
    })
    v = res["verification"]["snapped"]
    assert v["meets_spec"], (kind, order, v)
    assert res["meets_spec"] == v["meets_spec"]


def test_passive_chebyshev_snapped_fine_series():
    """With E96 parts everywhere the snapped equiripple design still meets."""
    res = synthesize_filter({
        "kind": "lowpass", "family": "chebyshev", "topology": "passive_lc",
        "order": 5, "cutoff_hz": 100e3, "ripple_db": 0.5, "e_series": "E96",
    })
    assert res["verification"]["snapped"]["meets_spec"], res["verification"]


def test_passive_bandpass_and_bandstop():
    bp = synthesize_filter({
        "kind": "bandpass", "family": "butterworth", "topology": "passive_lc",
        "order": 3, "center_hz": 10e6, "bandwidth_hz": 2e6,
    })
    v = bp["verification"]["exact"]
    assert v["meets_spec"], v
    # 3 branches × 2 elements
    assert sum(len(b["elements"]) for b in bp["ladder"]) == 6

    bs = synthesize_filter({
        "kind": "bandstop", "family": "butterworth", "topology": "passive_lc",
        "order": 3, "center_hz": 10e6, "bandwidth_hz": 2e6,
    })
    v = bs["verification"]["exact"]
    assert v["meets_spec"], v
    assert v["notch_depth_db"] >= 20.0


def test_stopband_check_reported():
    res = synthesize_filter({
        "kind": "lowpass", "family": "butterworth", "topology": "passive_lc",
        "cutoff_hz": 1e3, "stopband_hz": 1e4, "stopband_atten_db": 40,
    })
    assert res["request"]["order"] == 2
    sb = [c for c in res["verification"]["snapped"]["checks"]
          if c["check"] == "stopband"]
    assert sb and sb[0]["ok"], sb


def test_bessel_passive_rejected():
    with pytest.raises(ValueError, match="bessel passive"):
        synthesize_filter({"kind": "lowpass", "family": "bessel",
                           "topology": "passive_lc", "order": 3,
                           "cutoff_hz": 1e3})


# --- active cascades -------------------------------------------------------------


def test_sallen_key_lp_stage_hits_poles():
    res = synthesize_filter({
        "kind": "lowpass", "family": "butterworth", "topology": "sallen_key",
        "order": 4, "cutoff_hz": 10e3, "e_series": "E96",
    })
    stages = res["stages"]
    assert len(stages) == 2
    qs = sorted(st["q"] for st in stages)
    assert qs[0] == pytest.approx(0.5412, rel=0.05)
    assert qs[1] == pytest.approx(1.3066, rel=0.05)
    for st in stages:
        assert st["f0_hz"] == pytest.approx(10e3, rel=0.05)
    assert res["verification"]["snapped"]["meets_spec"], res["verification"]


@pytest.mark.parametrize("family,order", [
    ("butterworth", 2), ("butterworth", 5),
    ("chebyshev", 3), ("chebyshev", 4),
    ("bessel", 3), ("bessel", 5),
])
def test_sallen_key_lp_grid(family, order):
    res = synthesize_filter({
        "kind": "lowpass", "family": family, "topology": "sallen_key",
        "order": order, "cutoff_hz": 10e3, "ripple_db": 1.0,
        "e_series": "E96",
    })
    assert res["verification"]["snapped"]["meets_spec"], (
        family, order, res["verification"])


def test_sallen_key_hp():
    res = synthesize_filter({
        "kind": "highpass", "family": "butterworth", "topology": "sallen_key",
        "order": 3, "cutoff_hz": 1e3, "e_series": "E96",
    })
    assert res["verification"]["snapped"]["meets_spec"], res["verification"]
    # odd order → one biquad + one RC stage
    types = sorted(st["type"] for st in res["stages"])
    assert types == ["rc_highpass", "sallen_key_hp"]


def test_mfb_lp():
    res = synthesize_filter({
        "kind": "lowpass", "family": "bessel", "topology": "mfb",
        "order": 5, "cutoff_hz": 5e3, "e_series": "E96",
    })
    assert res["verification"]["snapped"]["meets_spec"], res["verification"]
    biquads = [st for st in res["stages"] if st["type"] == "mfb_lp"]
    assert len(biquads) == 2
    for st in biquads:
        assert st["gain"] == pytest.approx(1.0, rel=0.1)


def test_mfb_bandpass_geffe():
    res = synthesize_filter({
        "kind": "bandpass", "family": "butterworth", "topology": "mfb",
        "order": 2, "center_hz": 1e3, "bandwidth_hz": 200.0,
        "e_series": "E96",
    })
    assert len(res["stages"]) == 2
    v = res["verification"]["snapped"]
    assert v["meets_spec"], v
    assert v["center_hz"] == pytest.approx(1e3, rel=0.10)
    assert v["bandwidth_hz"] == pytest.approx(200.0, rel=0.20)


def test_rc_first_order():
    res = synthesize_filter({
        "kind": "lowpass", "topology": "rc", "order": 1, "cutoff_hz": 1e3,
    })
    (st,) = res["stages"]
    r = st["components_si"]["R1"]
    c = st["components_si"]["C1"]
    assert 1 / (2 * math.pi * r * c) == pytest.approx(1e3, rel=0.10)
    assert res["verification"]["snapped"]["meets_spec"]


def test_active_bandstop_rejected():
    with pytest.raises(ValueError, match="bandstop"):
        synthesize_filter({"kind": "bandstop", "topology": "sallen_key",
                           "order": 2, "center_hz": 1e3, "bandwidth_hz": 100})


# --- emission -----------------------------------------------------------------


def _net_map(spec):
    return {n["name"]: n["nodes"] for n in spec["nets"]}


def test_passive_circuit_spec_parses_and_is_connected():
    res = synthesize_filter({
        "kind": "lowpass", "family": "butterworth", "topology": "passive_lc",
        "order": 5, "cutoff_hz": 100e3, "include_terminations": True,
    })
    spec = res["circuit_spec"]
    circuit = parse_spec(spec)
    assert len(circuit.parts) == 5 + 2  # ladder + RS1/RL1
    nets = _net_map(spec)
    assert "IN" in nets and "OUT" in nets and "GND" in nets and "SRC" in nets
    refs = {p["ref"] for p in spec["parts"]}
    for nodes in nets.values():
        for ref, pad in nodes:
            assert ref in refs
            assert pad in ("1", "2")


def test_active_circuit_spec_parses():
    res = synthesize_filter({
        "kind": "lowpass", "family": "butterworth", "topology": "sallen_key",
        "order": 4, "cutoff_hz": 10e3,
    })
    spec = res["circuit_spec"]
    circuit = parse_spec(spec)
    opamps = [p for p in spec["parts"] if p["ref"].startswith("U")]
    assert len(opamps) == 2
    for u in opamps:
        assert u["spice"]["name"] == "kicad_builtin_opamp"
    nets = _net_map(spec)
    for rail in ("VCC", "VEE", "GND", "IN", "OUT"):
        assert rail in nets, rail
    assert circuit.parts


def test_passive_spec_builds_project(tmp_path):
    res = synthesize_filter({
        "kind": "lowpass", "family": "butterworth", "topology": "passive_lc",
        "order": 3, "cutoff_hz": 1e6, "include_terminations": True,
    })
    built = build_project(res["circuit_spec"], tmp_path, project_name="lpf3")
    for key in ("sch", "pcb"):
        assert Path(built["files"][key]).exists()


def test_spice_deck_shapes():
    passive = synthesize_filter({
        "kind": "lowpass", "family": "butterworth", "topology": "passive_lc",
        "order": 3, "cutoff_hz": 1e6,
    })
    deck = passive["spice_deck"]
    assert "RS1 SRC IN 50" in deck
    assert "RL1 OUT 0 50" in deck
    assert "VIN SRC 0 DC 0 AC 1" in deck
    assert deck.rstrip().endswith(".end")

    active = synthesize_filter({
        "kind": "lowpass", "family": "butterworth", "topology": "sallen_key",
        "order": 2, "cutoff_hz": 10e3,
    })
    deck = active["spice_deck"]
    assert "kicad_builtin_opamp" in deck
    assert "VCC VCC 0 DC 15" in deck


def test_shunt_only_ladder_deck_is_wired():
    """Order-1 passive: no series branch — source injects at the OUT node."""
    res = synthesize_filter({
        "kind": "lowpass", "family": "butterworth", "topology": "passive_lc",
        "order": 1, "cutoff_hz": 1e3,
    })
    deck = res["spice_deck"]
    assert "RS1 SRC OUT 50" in deck
    assert "RL1 OUT 0 50" in deck


# --- ngspice round-trip (skipped where ngspice is absent) -----------------------


@requires_ngspice
def test_ngspice_roundtrip_passive_lp(tmp_path):
    res = synthesize_filter({
        "kind": "lowpass", "family": "butterworth", "topology": "passive_lc",
        "order": 3, "cutoff_hz": 100e3,
    })
    cir = tmp_path / "lpf.cir"
    cir.write_text(res["spice_deck"])
    sim = simulate(cir, {"kind": "ac", "start_hz": 1e3, "stop_hz": 1e7,
                         "points_per_decade": 20}, probes=["OUT"])
    assert sim["ok"], sim
    freq = sim["freq_hz"]
    mag = sim["data"]["OUT"]["magnitude_db"]
    ref = mag[0]
    f3 = next(f for f, m in zip(freq, mag) if m <= ref - 3.0)
    assert abs(f3 / 100e3 - 1.0) < 0.15, f3


@requires_ngspice
def test_ngspice_roundtrip_active_lp(tmp_path):
    res = synthesize_filter({
        "kind": "lowpass", "family": "butterworth", "topology": "sallen_key",
        "order": 2, "cutoff_hz": 10e3,
    })
    cir = tmp_path / "sk.cir"
    cir.write_text(res["spice_deck"])
    sim = simulate(cir, {"kind": "ac", "start_hz": 100, "stop_hz": 1e6,
                         "points_per_decade": 20},
                   models=["opamp"], probes=["OUT"])
    if not sim["ok"]:
        pytest.skip(f"kicad builtin opamp library unavailable: {sim.get('errors')}")
    freq = sim["freq_hz"]
    mag = sim["data"]["OUT"]["magnitude_db"]
    ref = mag[0]
    f3 = next(f for f, m in zip(freq, mag) if m <= ref - 3.0)
    assert abs(f3 / 10e3 - 1.0) < 0.15, f3


# --- real op-amp parameters (no "works virtually") -------------------------------


def _sk4(fc=10e3, **extra):
    return synthesize_filter({
        "kind": "lowpass", "family": "butterworth", "topology": "sallen_key",
        "order": 4, "cutoff_hz": fc, "e_series": "E96", **extra,
    })


def test_ideal_design_carries_warning_and_requirements():
    res = _sk4()
    assert res["opamp_model"] == "ideal"
    assert any("IDEAL op-amp" in w for w in res["warnings"])
    reqs = res["opamp_requirements"]
    assert reqs["min_gbw_hz"] is not None and reqs["min_gbw_hz"] > 10e3
    assert reqs["min_slew_v_per_us"] > 0
    # rc-only topology has no op-amp — no requirements block
    rc = synthesize_filter({"kind": "lowpass", "topology": "rc", "order": 1,
                            "cutoff_hz": 1e3})
    assert "opamp_requirements" not in rc


def test_finite_model_reduces_to_ideal_at_huge_gbw():
    res = _sk4(opamp={"gbw_hz": 1e12, "slew_v_per_us": 1e6,
                      "supply": {"vcc": 15, "vee": -15}})
    chk = res["opamp_check"]
    assert chk["response"]["max_passband_deviation_db"] < 0.01
    assert chk["ok"] and res["meets_spec"]


def test_slow_opamp_fails_the_response_and_gates_meets_spec():
    """300 kHz 4th-order SK on an LM358-class part (1 MHz GBW, 3.3x margin):
    the realized corner collapses ~-17% and the design must NOT claim
    meets_spec. (At 10x margin the same part passes with ~0.7 dB deviation
    and a -4% corner shift — captured below — which is exactly why the
    x100-GBW folklore exists.)"""
    res = _sk4(fc=300e3, opamp={"gbw_hz": 1e6})
    chk = res["opamp_check"]
    assert chk["response"]["max_passband_deviation_db"] > 2.0
    assert chk["response"]["verification"]["corner_hz"] < 0.9 * 300e3
    assert not chk["response"]["ok"]
    assert not chk["ok"]
    assert not res["meets_spec"]           # ideal-math pass is overridden
    assert res["verification"]["snapped"]["meets_spec"]  # ...which did pass
    # 10x margin: passes, but the deviation is real and reported
    res10 = _sk4(fc=100e3, opamp={"gbw_hz": 1e6})
    assert res10["opamp_check"]["response"]["ok"]
    assert 0.3 < res10["opamp_check"]["response"]["max_passband_deviation_db"] < 1.0


def test_required_gbw_is_honest():
    """The bisected minimum actually separates pass from fail."""
    res = _sk4()
    need = res["opamp_requirements"]["min_gbw_hz"]  # includes x5 safety
    ok = _sk4(opamp={"gbw_hz": need})
    bad = _sk4(opamp={"gbw_hz": need / 100})
    assert ok["opamp_check"]["response"]["ok"]
    assert not bad["opamp_check"]["response"]["ok"]


def test_slew_check():
    fast = _sk4(fc=1e6, signal={"v_peak": 5.0},
                opamp={"gbw_hz": 1e9, "slew_v_per_us": 100.0})
    slow = _sk4(fc=1e6, signal={"v_peak": 5.0},
                opamp={"gbw_hz": 1e9, "slew_v_per_us": 1.0})
    # ~2pi*f*|H(f)|*5V maximized in-band: ~24 V/us (|H| already droops
    # approaching the corner, so it's below the naive 31.4)
    assert fast["opamp_check"]["slew"]["needed_v_per_us"] > 20
    assert fast["opamp_check"]["slew"]["ok"]
    assert not slow["opamp_check"]["slew"]["ok"]
    assert not slow["meets_spec"]


def test_gbw_limits_large_signal_bandwidth_too():
    """GBW drags large-signal speed below the raw slew number: with a huge
    slew (would allow ~30+ MHz) the large-signal bandwidth is capped at
    GBW/noise-gain, and the realized response fails regardless."""
    res = _sk4(fc=1e6, signal={"v_peak": 5.0},
               opamp={"gbw_hz": 2e6, "slew_v_per_us": 1000.0})
    chk = res["opamp_check"]
    lsb = chk["slew"]["large_signal_bandwidth_hz"]
    assert lsb == pytest.approx(2e6)   # GBW cap, not the 30+ MHz slew bound
    assert not chk["response"]["ok"]   # 2x GBW margin wrecks the curve
    assert not chk["ok"] and not res["meets_spec"]


def test_output_swing_vs_rails():
    tight = _sk4(signal={"v_peak": 2.0},
                 opamp={"gbw_hz": 1e9, "supply": {"vcc": 2.5, "vee": -2.5},
                        "output_headroom_v": 1.0})
    rro = _sk4(signal={"v_peak": 2.0},
               opamp={"gbw_hz": 1e9, "supply": {"vcc": 2.5, "vee": -2.5},
                      "rail_to_rail_output": True,
                      "rail_to_rail_input": True})
    assert not tight["opamp_check"]["output_swing"]["ok"]
    assert rro["opamp_check"]["output_swing"]["ok"]


def test_common_mode_sk_vs_mfb():
    """SK's +input rides the signal; MFB sits at virtual ground — the same
    non-RRI part passes MFB and fails SK at low supply."""
    opamp = {"gbw_hz": 1e9, "supply": {"vcc": 3.3, "vee": 0.0},
             "cm_headroom_low_v": 0.0, "cm_headroom_high_v": 1.2,
             "rail_to_rail_output": True}
    signal = {"v_peak": 1.0, "bias_v": 1.65}
    sk = _sk4(signal=signal, opamp=opamp)
    mfb = synthesize_filter({
        "kind": "lowpass", "family": "butterworth", "topology": "mfb",
        "order": 4, "cutoff_hz": 10e3, "e_series": "E96",
        "signal": signal, "opamp": opamp,
    })
    assert not sk["opamp_check"]["input_common_mode"]["ok"]
    assert mfb["opamp_check"]["input_common_mode"]["ok"]


def test_noise_estimate_scales_with_en():
    quiet = _sk4(opamp={"gbw_hz": 1e9, "en_nv_rthz": 1.0})
    loud = _sk4(opamp={"gbw_hz": 1e9, "en_nv_rthz": 50.0})
    nq = quiet["opamp_check"]["noise"]
    nl = loud["opamp_check"]["noise"]
    assert nl["output_noise_vrms"] > nq["output_noise_vrms"]
    assert nq["snr_db"] > nl["snr_db"]
    assert nq["enbw_hz"] > 0


def test_skipped_checks_are_reported_not_silently_passed():
    res = _sk4(opamp={"gbw_hz": 1e9})
    chk = res["opamp_check"]
    assert set(chk["skipped"]) == {"slew", "output_swing",
                                   "input_common_mode", "supply_span", "noise"}
    assert chk["ok"]  # only the response check ran, and it passed


def test_part_below_its_minimum_supply_fails():
    """#584: a 2.7 V-minimum part on a 1.8 V rail used to pass unseen."""
    part = {"gbw_hz": 1e9, "rail_to_rail_output": True, "rail_to_rail_input": True,
            "supply": {"vcc": 1.8, "vee": 0.0}}
    small = {"v_peak": 0.2}
    low = _sk4(signal=small, opamp={**part, "supply_min_v": 2.7})
    chk = low["opamp_check"]
    assert chk["supply_span"] == {"span_v": 1.8, "part_min_v": 2.7,
                                  "part_max_v": None, "ok": False}
    assert not chk["ok"] and not low["meets_spec"]
    assert _sk4(signal=small, opamp={**part, "supply_min_v": 1.8})["opamp_check"]["ok"]
    over = _sk4(signal=small, opamp={**part, "supply_max_v": 1.6})
    assert over["opamp_check"]["supply_span"]["ok"] is False


def test_unread_opamp_key_is_named():
    res = _sk4(opamp={"gbw_hz": 1e9, "min_supply": 2.7,
                      "supply": {"vcc": 5, "vss": 0}})
    assert res["opamp_check"]["unknown_keys"] == ["min_supply", "supply.vss"]
    assert any("min_supply" in w and "not read" in w for w in res["warnings"])
    assert "unknown_keys" not in _sk4(opamp={"gbw_hz": 1e9})["opamp_check"]


# --- check_bode_mask (SR-98 session 4: measured sweep vs the mask) -----------------


def _butterworth_db(freq, fc, order):
    """Ideal butterworth lowpass magnitude in dB over ``freq``."""
    import numpy as np
    return (-10.0 * np.log10(1.0 + (np.asarray(freq) / fc) ** (2 * order))
            ).tolist()


def _grid(lo, hi, ppd=40):
    import numpy as np
    return np.logspace(math.log10(lo), math.log10(hi),
                       int(ppd * math.log10(hi / lo)) + 1).tolist()


def test_mask_check_butterworth_passes_its_own_mask():
    fc = 10e3
    mask = {"kind": "lowpass", "cutoff_hz": fc,
            "stopband_hz": 50e3, "stopband_atten_db": 40}
    freq = _grid(fc / 1e3, fc * 1e3)
    res = check_bode_mask(freq, _butterworth_db(freq, fc, 3), mask)
    assert res["ok"], res
    by_name = {b["band"]: b for b in res["bands"]}
    assert by_name["passband"]["ok"] and by_name["stopband"]["ok"]
    # order-3 at a 5x ratio: ~42 dB, so ~2 dB of stopband margin
    assert 0.5 < by_name["stopband"]["margin_db"] < 4.0
    assert by_name["transition"]["requirement"] is None
    assert abs(res["measured"]["corner_hz"] / fc - 1.0) < 0.05


def test_mask_check_underordered_fails_stopband_with_negative_margin():
    fc = 10e3
    mask = {"kind": "lowpass", "cutoff_hz": fc,
            "stopband_hz": 50e3, "stopband_atten_db": 40}
    freq = _grid(fc / 1e3, fc * 1e3)
    res = check_bode_mask(freq, _butterworth_db(freq, fc, 2), mask)
    assert not res["ok"]
    stop = next(b for b in res["bands"] if b["band"] == "stopband")
    assert not stop["ok"]
    # order-2 at 5x: ~28 dB vs 40 needed -> ~-12 dB margin, at the stop edge
    assert -14 < stop["margin_db"] < -10
    assert abs(stop["worst_at_hz"] / 50e3 - 1.0) < 0.05
    # the passband itself is still fine
    assert next(b for b in res["bands"] if b["band"] == "passband")["ok"]


def test_mask_check_ripple_limit_gates_the_passband():
    """A 2 dB in-band dip fails a 0.5 dB-ripple mask but passes a -3 dB one."""
    import numpy as np
    fc = 1e3
    freq = _grid(1.0, 1e6)
    mag = np.asarray(_butterworth_db(freq, fc, 2))
    dip = (np.abs(np.log10(np.asarray(freq) / (fc / 10))) < 0.05)
    mag[dip] -= 2.0
    strict = check_bode_mask(freq, mag.tolist(),
                             {"kind": "lowpass", "cutoff_hz": fc,
                              "ripple_db": 0.5})
    loose = check_bode_mask(freq, mag.tolist(),
                            {"kind": "lowpass", "cutoff_hz": fc})
    assert not strict["ok"]
    assert loose["ok"]
    assert strict["passband_limit_db"] == 0.5
    assert loose["passband_limit_db"] == pytest.approx(3.0103)


def test_mask_check_highpass_band_orientation():
    import numpy as np
    fc = 10e3
    freq = np.asarray(_grid(fc / 1e3, fc * 1e3))
    mag = (-10.0 * np.log10(1.0 + (fc / freq) ** 6)).tolist()  # order-3 HP
    res = check_bode_mask(freq.tolist(), mag,
                          {"kind": "highpass", "cutoff_hz": fc,
                           "stopband_hz": 2e3, "stopband_atten_db": 40})
    assert res["ok"], res
    stop = next(b for b in res["bands"] if b["band"] == "stopband")
    assert stop["f_hi_hz"] == pytest.approx(2e3)      # stopband is BELOW fc
    pb = next(b for b in res["bands"] if b["band"] == "passband")
    assert pb["f_lo_hz"] == pytest.approx(fc)


def test_mask_check_normalizes_out_absolute_gain():
    """+20 dB of flat gain must not change the shape verdict."""
    fc = 10e3
    mask = {"kind": "lowpass", "cutoff_hz": fc,
            "stopband_hz": 50e3, "stopband_atten_db": 40}
    freq = _grid(fc / 1e3, fc * 1e3)
    mag = [m + 20.0 for m in _butterworth_db(freq, fc, 3)]
    res = check_bode_mask(freq, mag, mask)
    assert res["ok"]
    assert res["reference_db"] == pytest.approx(20.0, abs=0.1)


def test_mask_check_raises_when_sweep_misses_the_stopband():
    fc = 10e3
    mask = {"kind": "lowpass", "cutoff_hz": fc,
            "stopband_hz": 50e3, "stopband_atten_db": 40}
    freq = _grid(fc / 100, fc * 2)  # tops out at 20 kHz < 50 kHz edge
    with pytest.raises(ValueError, match="stopband edge"):
        check_bode_mask(freq, _butterworth_db(freq, fc, 3), mask)


def test_mask_check_uses_synthesize_filter_vocabulary():
    """The mask straight out of the SR-96 request shape works verbatim, and the
    analytic snapped design passes the mask it was synthesized for."""
    import numpy as np
    req = {"kind": "lowpass", "family": "chebyshev", "topology": "passive_lc",
           "cutoff_hz": 100e3, "stopband_hz": 300e3,
           "stopband_atten_db": 45, "ripple_db": 0.5}
    res = synthesize_filter(dict(req))
    assert res["meets_spec"]
    # Re-measure the snapped ladder analytically and grade it with the mask.
    from kicad_mcp.authoring.filter_synthesis import _ladder_response
    branches = [
        {"position": br["position"], "connection": br["connection"],
         "elements": [{"type": el["type"], "value": el["value_si"]}
                      for el in br["elements"]]}
        for br in res["ladder"]]
    freq = np.logspace(2, 8, 1201)
    mag = 20 * np.log10(np.maximum(
        _ladder_response(branches, freq, 50.0, res["load_ohm"]), 1e-30))
    check = check_bode_mask(freq.tolist(), mag.tolist(), req)
    assert check["ok"], check
    for band in check["bands"]:
        if band["requirement"]:
            assert band["margin_db"] > -band["tol_db"]
