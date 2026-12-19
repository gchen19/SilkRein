"""Phase 7b-acpdn — AC PDN impedance-profile tests.

Validates the lumped-RLC engine against hand-computed transmission-line / RLC
physics (self-resonant frequency, ESR floor, capacitive/inductive asymptotes,
parallel-cap scaling, anti-resonance peak, plane capacitance) and the board
wrapper's cap discovery + per-package model + caller override on a synthetic
routed board.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.analysis.ac_pdn import (
    analyze_ac_pdn, analyze_pdn_impedance, cap_impedance, default_cap_model,
    package_from_footprint, parse_capacitance, plane_capacitance,
    self_resonant_freq,
)

REPO = Path(__file__).resolve().parents[2]
SOLAR_PCB = REPO / "solar_charger" / "solar_charger.kicad_pcb"


# --- closed-form engine ground truth ---------------------------------------


def test_cap_srf_and_esr_floor():
    """|Z| of a series RLC cap bottoms at ESR at f0 = 1/(2π√(LC))."""
    c, esr, esl = 100e-9, 20e-3, 0.7e-9
    f0 = self_resonant_freq(c, esl)
    assert f0 == pytest.approx(1.0 / (2 * math.pi * math.sqrt(esl * c)))
    z_at_f0 = abs(cap_impedance(np.array([f0]), c, esr, esl)[0])
    assert z_at_f0 == pytest.approx(esr, abs=1e-9)


def test_cap_asymptotes():
    """Below SRF the cap is capacitive (|Z|≈1/ωC); above it is inductive (ωL)."""
    c, esr, esl = 100e-9, 20e-3, 0.7e-9
    f_lo, f_hi = 1e4, 1e9
    z_lo = abs(cap_impedance(np.array([f_lo]), c, esr, esl)[0])
    z_hi = abs(cap_impedance(np.array([f_hi]), c, esr, esl)[0])
    assert z_lo == pytest.approx(1.0 / (2 * math.pi * f_lo * c), rel=0.02)
    assert z_hi == pytest.approx(2 * math.pi * f_hi * esl, rel=0.02)


def test_parallel_caps_scale_impedance():
    """N identical caps in parallel cut |Z| by 1/N below resonance."""
    cap = {"c": 100e-9, "esr": 20e-3, "esl": 0.7e-9}
    one = analyze_pdn_impedance(caps=[cap], v_ripple_v=0.05, i_transient_a=1.0)
    ten = analyze_pdn_impedance(caps=[cap] * 10, v_ripple_v=0.05, i_transient_a=1.0)
    assert one["z_ohm"][0] / ten["z_ohm"][0] == pytest.approx(10.0, rel=1e-3)


def test_anti_resonance_peak_between_two_caps():
    """A big bulk cap + a small ceramic produce a parallel anti-resonance peak
    between their self-resonant frequencies, above either cap alone there."""
    res = analyze_pdn_impedance(
        caps=[{"c": 10e-6, "esr": 10e-3, "esl": 1.0e-9},
              {"c": 100e-9, "esr": 20e-3, "esl": 0.5e-9}],
        v_ripple_v=0.05, i_transient_a=1.0,
    )
    assert res["ok"]
    srf_big = self_resonant_freq(10e-6, 1.0e-9)
    srf_small = self_resonant_freq(100e-9, 0.5e-9)
    peaks = [a for a in res["anti_resonances"]
             if srf_big < a["freq_hz"] < srf_small]
    assert peaks, res["anti_resonances"]


def test_plane_capacitance_formula():
    """C = ε₀·εr·A/d. 1000 mm² @ εr 4.5, 0.1 mm → ~0.40 nF."""
    c = plane_capacitance(1000.0, 4.5, 0.1)
    expected = 8.8541878128e-12 * 4.5 * (1000e-6) / (0.1e-3)
    assert c == pytest.approx(expected)
    assert c * 1e9 == pytest.approx(0.398, abs=0.01)


def test_target_verdict_and_margin():
    """A flat Z_target = V_ripple/I_transient; a single small cap can't hold a
    tight target across the band → within_target False with margin < 1."""
    res = analyze_pdn_impedance(
        caps=[{"c": 100e-9, "esr": 20e-3, "esl": 0.7e-9}],
        v_ripple_v=0.01, i_transient_a=1.0,  # 10 mΩ target
    )
    assert res["z_target_ohm"] == pytest.approx(0.01)
    assert res["within_target"] is False
    assert res["margin"] < 1.0


def test_engine_needs_a_branch():
    res = analyze_pdn_impedance(caps=[], v_ripple_v=0.05, i_transient_a=1.0)
    assert res["ok"] is False


# --- parsers ----------------------------------------------------------------


def test_parse_capacitance_forms():
    assert parse_capacitance("100nF") == pytest.approx(100e-9)
    assert parse_capacitance("4.7uF") == pytest.approx(4.7e-6)
    assert parse_capacitance("0.1uF") == pytest.approx(100e-9)
    assert parse_capacitance("22pF") == pytest.approx(22e-12)
    assert parse_capacitance("4u7") == pytest.approx(4.7e-6)   # RKM
    assert parse_capacitance("100n") == pytest.approx(100e-9)
    assert parse_capacitance("DNP") is None


def test_package_from_footprint():
    assert package_from_footprint("Capacitor_SMD:C_0402_1005Metric") == "0402"
    assert package_from_footprint("kicad_mcp:C_0805") == "0805"
    assert package_from_footprint("Whatever") is None


def test_default_cap_model_fallback():
    esr, esl, pkg = default_cap_model("0603")
    assert pkg == "0603" and esl == pytest.approx(0.7e-9)
    # Unknown package → small-package default + flagged package name.
    esr2, esl2, pkg2 = default_cap_model("9999")
    assert pkg2 == "0402"


# --- board wrapper ----------------------------------------------------------


def _write_pdn_board(path: Path, cap_specs: list[tuple]) -> None:
    """Routed board with a +3V3 rail, a GND return, a +3V3 pour, and the given
    decoupling caps. ``cap_specs`` = [(ref, value, footprint_lib), ...]; each cap
    gets pad 1 on +3V3 and pad 2 on GND."""
    fps = []
    for i, (ref, value, lib) in enumerate(cap_specs):
        x = 20 + i * 5
        fps.append(
            f'\t(footprint "{lib}" (layer "F.Cu") (at {x} 20)\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -1 0) (layer "F.SilkS"))\n'
            f'\t\t(property "Value" "{value}" (at 0 1 0) (layer "F.SilkS"))\n'
            f'\t\t(pad "1" smd rect (at -0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "+3V3"))\n'
            f'\t\t(pad "2" smd rect (at 0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 2 "GND")))'
        )
    pcb = "\n".join([
        "(kicad_pcb", '\t(version 20241229)', '\t(generator "kicad_mcp_test")',
        '\t(general (thickness 1.6))', '\t(paper "A4")',
        '\t(layers',
        '\t\t(0 "F.Cu" signal) (1 "In1.Cu" power) (2 "In2.Cu" power)',
        '\t\t(31 "B.Cu" signal) (44 "Edge.Cuts" user)',
        '\t)',
        '\t(setup (stackup',
        '\t\t(layer "F.Cu" (type "copper") (thickness 0.035))',
        '\t\t(layer "dielectric 1" (type "prepreg") (thickness 0.1) (material "FR4") (epsilon_r 4.5))',
        '\t\t(layer "In1.Cu" (type "copper") (thickness 0.035))',
        '\t\t(layer "dielectric 2" (type "core") (thickness 1.2) (material "FR4") (epsilon_r 4.5))',
        '\t\t(layer "In2.Cu" (type "copper") (thickness 0.035))',
        '\t\t(layer "dielectric 3" (type "prepreg") (thickness 0.1) (material "FR4") (epsilon_r 4.5))',
        '\t\t(layer "B.Cu" (type "copper") (thickness 0.035))',
        '\t))',
        '\t(net 0 "")', '\t(net 1 "+3V3")', '\t(net 2 "GND")',
        *fps,
        # +3V3 pour on In1.Cu, 40 mm × 30 mm = 1200 mm².
        '\t(zone (net 1) (net_name "+3V3") (layer "In1.Cu")',
        '\t\t(uuid "00000000-0000-0000-0000-0000000000a1")',
        '\t\t(polygon (pts (xy 10 10) (xy 50 10) (xy 50 40) (xy 10 40))))',
        # ... facing a GND pour of the same outline on F.Cu, 0.1 mm away.
        '\t(zone (net 2) (net_name "GND") (layer "F.Cu")',
        '\t\t(uuid "00000000-0000-0000-0000-0000000000a2")',
        '\t\t(polygon (pts (xy 10 10) (xy 50 10) (xy 50 40) (xy 10 40))))',
        ")",
    ]) + "\n"
    path.write_text(pcb)


def test_board_discovers_caps_and_grades(tmp_path):
    pcb = tmp_path / "pdn.kicad_pcb"
    _write_pdn_board(pcb, [
        ("C1", "100nF", "Capacitor_SMD:C_0402_1005Metric"),
        ("C2", "10uF", "Capacitor_SMD:C_0805_2012Metric"),
    ])
    res = analyze_ac_pdn(pcb, "+3V3", v_ripple_v=0.05, i_transient_a=1.0)
    assert res["ok"], res
    assert res["cap_count"] == 2
    refs = {c["ref"]: c for c in res["branches"]["caps"]}
    assert refs["C1"]["package"] == "0402" and refs["C1"]["value_f"] == pytest.approx(100e-9)
    assert refs["C2"]["package"] == "0805" and refs["C2"]["value_f"] == pytest.approx(10e-6)
    # Per-package defaults applied (0402 ESL = 0.4 nH).
    assert refs["C1"]["esl_h"] == pytest.approx(0.4e-9)
    assert refs["C1"]["source"] == "default"
    # Plane cap discovered from the 1200 mm² In1.Cu pour over the 0.1 mm gap.
    assert res["branches"]["plane_cap_f"] > 0


def test_board_more_caps_lowers_peak(tmp_path):
    """Exit criterion: adding decoupling measurably lowers the impedance peak."""
    few = tmp_path / "few.kicad_pcb"
    many = tmp_path / "many.kicad_pcb"
    _write_pdn_board(few, [("C1", "100nF", "Capacitor_SMD:C_0402_1005Metric")])
    _write_pdn_board(many, [(f"C{i}", "100nF", "Capacitor_SMD:C_0402_1005Metric")
                            for i in range(1, 9)])
    r_few = analyze_ac_pdn(few, "+3V3", v_ripple_v=0.05, i_transient_a=1.0,
                           include_plane_cap=False)
    r_many = analyze_ac_pdn(many, "+3V3", v_ripple_v=0.05, i_transient_a=1.0,
                            include_plane_cap=False)
    assert r_many["peak"]["z_ohm"] < r_few["peak"]["z_ohm"]


def test_board_caller_override(tmp_path):
    """cap_models overrides the per-package default ESR/ESL/C for a ref."""
    pcb = tmp_path / "pdn.kicad_pcb"
    _write_pdn_board(pcb, [("C1", "100nF", "Capacitor_SMD:C_0402_1005Metric")])
    res = analyze_ac_pdn(pcb, "+3V3", v_ripple_v=0.05, i_transient_a=1.0,
                         cap_models={"C1": {"esl": 0.2e-9, "esr": 5e-3}})
    c1 = res["branches"]["caps"][0]
    assert c1["esl_h"] == pytest.approx(0.2e-9)
    assert c1["esr_ohm"] == pytest.approx(5e-3)
    assert c1["source"] == "override"


def test_board_rail_not_found(tmp_path):
    pcb = tmp_path / "pdn.kicad_pcb"
    _write_pdn_board(pcb, [("C1", "100nF", "Capacitor_SMD:C_0402_1005Metric")])
    res = analyze_ac_pdn(pcb, "NOPE", v_ripple_v=0.05, i_transient_a=1.0)
    assert res["ok"] is False and "not found" in res["error"]


@pytest.mark.skipif(not SOLAR_PCB.is_file(), reason="solar_charger PCB missing")
def test_solar_charger_rail_profile():
    res = analyze_ac_pdn(SOLAR_PCB, "+5V", v_ripple_v=0.05, i_transient_a=1.0)
    assert res["ok"], res
    assert res["cap_count"] >= 1
    assert res["peak"]["z_ohm"] > 0
    assert res["branches"]["caps"][0]["srf_hz"] > 0
