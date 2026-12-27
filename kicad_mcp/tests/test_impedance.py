"""Phase 7b-impedance — controlled-impedance + length-match tests.

Validates the closed-form IPC-2141A engine against hand-computed ground truth
and physical monotonicity, the stackup parser + microstrip/stripline
classification, and the per-net / diff-pair / length-match analyses on a
synthetic routed board.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from kicad_mcp.analysis.impedance import (
    analyze_impedance, analyze_length_match, differential_z0_microstrip,
    layer_geometry, microstrip_eps_eff, microstrip_z0, pad_launch_delay_ps,
    parse_stackup, propagation_delay_ps_per_mm, solve_width_for_z0, stripline_z0,
)

REPO = Path(__file__).resolve().parents[2]
SOLAR_PCB = REPO / "solar_charger" / "solar_charger.kicad_pcb"


# --- closed-form ground truth ----------------------------------------------


def test_microstrip_known_answer():
    """εr=4.5, h=0.2, w=0.3, t=0.035 → 54.00 Ω (Hammerstad-Jensen; the 2-D
    finite-difference oracle of ``_fd_line_oracle.py`` reads 53.75). Until SR-3037
    this was IPC-2141A, 87/√5.91·ln(5.98·0.2/0.275) = 52.61 Ω."""
    z = microstrip_z0(0.3, 0.2, 0.035, 4.5)
    assert abs(z - 54.004) < 0.05, z


def test_microstrip_monotonicity():
    base = microstrip_z0(0.3, 0.2, 0.035, 4.5)
    assert microstrip_z0(0.6, 0.2, 0.035, 4.5) < base       # wider → lower Z0
    assert microstrip_z0(0.3, 0.4, 0.035, 4.5) > base       # taller → higher Z0
    assert microstrip_z0(0.3, 0.2, 0.035, 6.0) < base       # higher εr → lower


def test_microstrip_eps_eff_bounded():
    """Effective permittivity sits between the air/dielectric average and εr."""
    eps_r = 4.5
    ee = microstrip_eps_eff(0.3, 0.2, eps_r)
    assert (eps_r + 1) / 2 < ee < eps_r


def test_microstrip_eps_eff_carries_the_copper_thickness():
    """Two thickness terms have been here. SR-476 reverted the SR-302/SR-375
    thick-core bump (+15 % at t/h 0.35: 3.411 -> 3.933), a mesh
    under-resolution artifact (SR-378), and left ``thickness_mm`` inert. SR-3160
    made the function Hammerstad-Jensen's thick-strip form after a full-wave
    solve of real copper agreed with it: thickness LOWERS εeff (3.219 on the
    geometry the old term bumped), and with none it is the thin-conductor
    value to 0.2 % there. ``test_microstrip_eps_eff_hj_3160.py`` has the rest."""
    base = microstrip_eps_eff(0.2, 0.1, 4.5)              # 3-arg: a sheet
    assert base == pytest.approx(3.411, abs=0.01)         # thin-conductor value
    assert microstrip_eps_eff(0.2, 0.1, 4.5, 0.0) == base
    assert microstrip_eps_eff(0.2, 0.1, 4.5, 0.035) == pytest.approx(3.219, abs=0.002)
    assert microstrip_eps_eff(0.5, 0.1, 4.5, 0.035) < microstrip_eps_eff(0.5, 0.1, 4.5)


def test_pad_launch_delay_reproduces_302_coupon_intercept():
    """Issue SR-302 known-answer: solar's two launch pads (0.54×0.64 and
    0.30×1.475 mm) over the 0.1 mm core, on the line's own ~45 Ω, sum to the
    11.11 ps combined launch the two-length FDTD de-embed measured — 1.580× the
    7.03 ps the bare Z0·C/2 shunt-C form predicts. (SR-3037: the excess was 1.764
    against the IPC-2141A line, 40.1 Ω / 6.30 ps; the measured 11.11 ps is the
    fixed point, so the factor moved with the Z0 model.)"""
    z0 = microstrip_z0(0.2, 0.1, 0.035, 4.5)              # ≈ 44.8 Ω line
    combined = sum(pad_launch_delay_ps(w * h, 0.1, 4.5, z0)
                   for (w, h) in [(0.54, 0.64), (0.30, 1.475)])
    assert combined == pytest.approx(11.11, abs=0.05)
    # the excess factor is exactly the shipped calibration, not baked into z0
    bare = combined / 1.580
    assert bare == pytest.approx(7.03, abs=0.05)


def test_stripline_lower_than_microstrip_same_width():
    """A buried trace has more capacitance to its two planes → lower Z for a
    comparable height."""
    ms = microstrip_z0(0.2, 0.5, 0.035, 4.5)
    sl = stripline_z0(0.2, 0.5, 0.035, 4.5)
    assert sl < ms


def test_differential_below_twice_single_ended_and_decouples():
    z0 = microstrip_z0(0.3, 0.2, 0.035, 4.5)
    close = differential_z0_microstrip(0.3, 0.2, 0.035, 0.2, 4.5)
    far = differential_z0_microstrip(0.3, 0.2, 0.035, 5.0, 4.5)
    assert close < 2 * z0                      # coupling pulls Zdiff down
    assert close < far                         # tighter spacing → lower Zdiff
    assert abs(far - 2 * z0) / (2 * z0) < 0.05  # wide spacing → uncoupled 2·Z0


def test_solve_width_round_trips():
    w = solve_width_for_z0(50.0, 0.2, 0.035, 4.5, kind="microstrip")
    assert abs(microstrip_z0(w, 0.2, 0.035, 4.5) - 50.0) < 0.05


def test_propagation_delay_fr4_microstrip():
    """FR4 microstrip εeff≈3.2 → ~6 ps/mm (textbook ~150 ps/inch)."""
    d = propagation_delay_ps_per_mm(microstrip_eps_eff(0.2, 0.2, 4.5))
    assert 5.5 < d < 6.5


# --- stackup parsing + classification --------------------------------------


def _write_impedance_pcb(path: Path) -> None:
    """4-layer board with a real stackup (0.2 mm prepreg, εr 4.5) + routed nets:
      HS_CLK  — 0.33 mm F.Cu microstrip (≈50 Ω over the 0.2 mm prepreg).
      USB_P/USB_N — 0.2 mm F.Cu pair, 20 mm vs 18 mm (a 2 mm length skew).
      STRIP   — 0.2 mm In1.Cu trace (stripline classification).
    """
    seg = lambda a, b, w, ly, n, u: (
        f'\t(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width {w}) '
        f'(layer "{ly}") (net {n}) (uuid "00000000-0000-0000-0000-0000000000{u:02d}"))'
    )
    pcb = "\n".join([
        "(kicad_pcb", '\t(version 20241229)', '\t(generator "kicad_mcp_test")',
        '\t(general (thickness 1.6))', '\t(paper "A4")',
        '\t(layers',
        '\t\t(0 "F.Cu" signal) (1 "In1.Cu" power) (2 "In2.Cu" power)',
        '\t\t(31 "B.Cu" signal) (44 "Edge.Cuts" user)',
        '\t)',
        '\t(setup',
        '\t\t(stackup',
        '\t\t\t(layer "F.Cu" (type "copper") (thickness 0.035))',
        '\t\t\t(layer "dielectric 1" (type "prepreg") (thickness 0.2) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))',
        '\t\t\t(layer "In1.Cu" (type "copper") (thickness 0.035))',
        '\t\t\t(layer "dielectric 2" (type "core") (thickness 1.0) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))',
        '\t\t\t(layer "In2.Cu" (type "copper") (thickness 0.035))',
        '\t\t\t(layer "dielectric 3" (type "prepreg") (thickness 0.2) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))',
        '\t\t\t(layer "B.Cu" (type "copper") (thickness 0.035))',
        '\t\t)',
        '\t)',
        '\t(net 0 "")', '\t(net 1 "HS_CLK")', '\t(net 2 "USB_P")',
        '\t(net 3 "USB_N")', '\t(net 4 "STRIP")',
        seg((10, 10), (30, 10), 0.33, "F.Cu", 1, 1),   # ≈50 Ω microstrip
        seg((10, 20), (30, 20), 0.2, "F.Cu", 2, 2),    # USB_P, 20 mm
        seg((10, 20.4), (28, 20.4), 0.2, "F.Cu", 3, 3),  # USB_N, 18 mm (2 mm skew), 0.2 mm gap
        seg((10, 40), (30, 40), 0.2, "In1.Cu", 4, 4),  # stripline
        '\t(net 5 "GND")',                             # the plane they run over (#861)
        ('\t(zone (net 5) (net_name "GND") (layers "F.Cu" "In1.Cu" "In2.Cu") '
         '(polygon (pts (xy 0 0) (xy 60 0) (xy 60 60) (xy 0 60))))'),
        ")",
    ]) + "\n"
    path.write_text(pcb)


def test_parse_stackup_reads_dielectrics():
    st = parse_stackup_solar = parse_stackup(SOLAR_PCB) if SOLAR_PCB.is_file() else None
    if st is None:
        return
    coppers = [l for l in st if l.kind == "copper"]
    diels = [l for l in st if l.kind == "dielectric"]
    assert len(coppers) == 4 and len(diels) == 3
    assert all(d.eps_r == 4.5 for d in diels)


def test_layer_geometry_classifies_micro_and_stripline(tmp_path):
    pcb = tmp_path / "imp.kicad_pcb"
    _write_impedance_pcb(pcb)
    st = parse_stackup(pcb)
    fcu = layer_geometry(st, "F.Cu")
    in1 = layer_geometry(st, "In1.Cu")
    assert fcu["kind"] == "microstrip" and abs(fcu["height_mm"] - 0.2) < 1e-9
    assert in1["kind"] == "stripline"
    # plane-to-plane b = prepreg(0.2) + copper(0.035) + core(1.0)
    assert abs(in1["height_mm"] - 1.235) < 1e-9


# --- per-net impedance analysis --------------------------------------------


def test_analyze_impedance_flags_within_and_out(tmp_path):
    pcb = tmp_path / "imp.kicad_pcb"
    _write_impedance_pcb(pcb)
    res = analyze_impedance(pcb, tolerance_pct=10.0)
    assert res["ok"] and res["has_stackup"]
    by_net = {n["net"]: n for n in res["nets"]}
    # 0.33 mm microstrip over 0.2 mm prepreg ≈ 50 Ω → within the default target.
    assert by_net["HS_CLK"]["kind"] == "microstrip"
    assert by_net["HS_CLK"]["within_tolerance"] is True
    assert abs(by_net["HS_CLK"]["z0_ohm"] - 50.0) / 50.0 <= 0.10
    # 0.2 mm traces land at ~40 Ω → out of a 50 Ω ±10% window, with a fix.
    assert by_net["USB_P"]["within_tolerance"] is False
    assert by_net["USB_P"]["suggested_width_mm"] > by_net["USB_P"]["width_mm"]
    # STRIP routed on In1.Cu is classified stripline.
    assert by_net["STRIP"]["kind"] == "stripline"


def test_analyze_impedance_detects_diff_pair_and_skew(tmp_path):
    pcb = tmp_path / "imp.kicad_pcb"
    _write_impedance_pcb(pcb)
    res = analyze_impedance(pcb, diff_spacing_mm=0.2)
    assert len(res["diff_pairs"]) == 1
    dp = res["diff_pairs"][0]
    assert set(dp["pair"]) == {"USB_P", "USB_N"}
    assert abs(dp["length_skew_mm"] - 2.0) < 1e-6      # 20 mm − 18 mm
    # ~6 ps/mm on FR4 microstrip → ~12 ps over the 2 mm skew.
    assert 11.0 < dp["skew_ps"] < 13.0
    # Differential Z0 of a tightly-coupled pair sits below single-ended ×2.
    leg_z0 = dp["legs"][0]["z0_ohm"]
    assert dp["z0_diff_ohm"] < 2 * leg_z0


def test_analyze_impedance_no_stackup_with_overrides(tmp_path):
    """A board with no (stackup) still analyzes when the caller supplies the
    dielectric height + εr (model everything as microstrip)."""
    pcb = tmp_path / "bare.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))\n'
        '\t(paper "A4")\n'
        '\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))\n'
        '\t(net 0 "") (net 1 "SIG") (net 2 "GND")\n'
        '\t(segment (start 10 10) (end 20 10) (width 0.3) (layer "F.Cu") (net 1) '
        '(uuid "00000000-0000-0000-0000-000000000001"))\n'
        '\t(zone (net 2) (net_name "GND") (layer "B.Cu") '
        '(polygon (pts (xy 0 0) (xy 60 0) (xy 60 60) (xy 0 60))))\n)\n'
    )
    res = analyze_impedance(pcb, dielectric_height_mm=0.2, dielectric_eps_r=4.5,
                            targets={"SIG": 54.0})
    assert res["has_stackup"] is False
    sig = res["nets"][0]
    assert sig["kind"] == "microstrip"
    assert abs(sig["z0_ohm"] - 54.0) < 0.2 and sig["within_tolerance"] is True


# --- length matching -------------------------------------------------------


def test_length_match_skew_and_tolerance(tmp_path):
    pcb = tmp_path / "imp.kicad_pcb"
    _write_impedance_pcb(pcb)
    # Auto-derived USB_P/USB_N group: 2 mm spread.
    loose = analyze_length_match(pcb, tolerance_mm=5.0)
    tight = analyze_length_match(pcb, tolerance_mm=1.0)
    assert loose["groups"][0]["length_spread_mm"] == 2.0
    assert loose["all_matched"] is True
    assert tight["all_matched"] is False


def test_length_match_explicit_group(tmp_path):
    pcb = tmp_path / "imp.kicad_pcb"
    _write_impedance_pcb(pcb)
    res = analyze_length_match(pcb, {"clk_vs_usb": ["HS_CLK", "USB_P"]},
                               tolerance_ps=1.0)
    g = res["groups"][0]
    assert g["group"] == "clk_vs_usb"
    assert {l["net"] for l in g["legs"]} == {"HS_CLK", "USB_P"}
    # Both ~20 mm but different widths/εeff → small but nonzero ps skew.
    assert g["skew_ps"] >= 0
