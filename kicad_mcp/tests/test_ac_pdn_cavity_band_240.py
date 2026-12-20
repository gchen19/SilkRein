"""#240 — ``analyze_ac_pdn`` grades only below the plane pair's first cavity mode.

The lumped ``ε·A/d`` plane branch is faithful below ``f10 = c/(2√εr·Lx)``
(SR-91, ``design/openems_ac_pdn_cavity_2026-07-13.md``); above it the model
shows a |Z| minimum where the field solution peaks. These tests pin the band:
the closed form, the per-point ``out_of_model`` flag, the verdict that ignores
the flagged points, and the boards that must not change.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.analysis import ac_pdn
from kicad_mcp.analysis.ac_pdn import (
    OUT_OF_MODEL_WARNING,
    analyze_ac_pdn,
    analyze_pdn_impedance,
    plane_cavity_modes,
)

_C0 = 299_792_458.0


def _write_board(path: Path, *, pour_mm: tuple[float, float] | None,
                 n_caps: int = 2) -> Path:
    """4-layer board (0.1 mm FR-4 prepreg, εr 4.5 under F.Cu/In1.Cu) with a
    +3V3 pour of ``pour_mm`` on In1.Cu facing an equal GND pour on F.Cu (neither
    when ``None``) and ``n_caps``
    0402 100 nF decoupling caps."""
    fps = [
        f'\t(footprint "Capacitor_SMD:C_0402_1005Metric" (layer "F.Cu") (at {20 + 5 * i} 20)\n'
        f'\t\t(property "Reference" "C{i + 1}" (at 0 -1 0) (layer "F.SilkS"))\n'
        f'\t\t(property "Value" "100nF" (at 0 1 0) (layer "F.SilkS"))\n'
        f'\t\t(pad "1" smd rect (at -0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "+3V3"))\n'
        f'\t\t(pad "2" smd rect (at 0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 2 "GND")))'
        for i in range(n_caps)
    ]
    zone = []
    if pour_mm is not None:
        w, h = pour_mm
        zone = [
            f'\t(zone (net {net}) (net_name "{name}") (layer "{layer}")\n'
            f'\t\t(uuid "00000000-0000-0000-0000-0000000000a{net}")\n'
            f'\t\t(polygon (pts (xy 10 10) (xy {10 + w} 10) (xy {10 + w} {10 + h}) '
            f'(xy 10 {10 + h}))))'
            for net, name, layer in ((1, "+3V3", "In1.Cu"), (2, "GND", "F.Cu"))]
    path.write_text("\n".join([
        "(kicad_pcb", "\t(version 20241229)", '\t(generator "kicad_mcp_test")',
        "\t(general (thickness 1.6))", '\t(paper "A4")',
        "\t(layers",
        '\t\t(0 "F.Cu" signal) (1 "In1.Cu" power) (2 "In2.Cu" power)',
        '\t\t(31 "B.Cu" signal) (44 "Edge.Cuts" user)',
        "\t)",
        "\t(setup (stackup",
        '\t\t(layer "F.Cu" (type "copper") (thickness 0.035))',
        ('\t\t(layer "dielectric 1" (type "prepreg") (thickness 0.1) '
         '(material "FR4") (epsilon_r 4.5))'),
        '\t\t(layer "In1.Cu" (type "copper") (thickness 0.035))',
        '\t\t(layer "dielectric 2" (type "core") (thickness 1.2) (material "FR4") (epsilon_r 4.5))',
        '\t\t(layer "In2.Cu" (type "copper") (thickness 0.035))',
        ('\t\t(layer "dielectric 3" (type "prepreg") (thickness 0.1) '
         '(material "FR4") (epsilon_r 4.5))'),
        '\t\t(layer "B.Cu" (type "copper") (thickness 0.035))',
        "\t))",
        '\t(net 0 "")', '\t(net 1 "+3V3")', '\t(net 2 "GND")',
        *fps, *zone, ")",
    ]) + "\n")
    return path


_RUN = {"v_ripple_v": 0.05, "i_transient_a": 1.0}


# --- closed form ------------------------------------------------------------


def test_cavity_modes_closed_form():
    """f10 = c/(2√εr·Lx): 100 × 80 mm FR-4 (εr 4.5) → 0.707 / 0.884 GHz."""
    f10, f01 = plane_cavity_modes(100.0, 80.0, 4.5)
    assert f10 == pytest.approx(_C0 / (2 * math.sqrt(4.5) * 0.100))
    assert f10 == pytest.approx(0.7066e9, rel=1e-3)
    assert f01 == pytest.approx(0.8833e9, rel=1e-3)
    # The SR-91 fixture: 50 × 30 mm at εr 4.4 → 1.43 GHz (LIMITATIONS.md).
    assert plane_cavity_modes(50.0, 30.0, 4.4)[0] == pytest.approx(1.4292e9, rel=1e-3)
    assert plane_cavity_modes(0.0, 30.0, 4.4) == (math.inf, math.inf)


# --- engine -----------------------------------------------------------------


def test_engine_excludes_points_above_the_ceiling():
    """A cap whose inductive rise breaches the target only above the ceiling:
    graded over the whole sweep it fails, with the ceiling it passes, and the
    breaching peak is reported apart."""
    caps = [{"c": 10e-6, "esr": 5e-3, "esl": 1.0e-9},
            {"c": 100e-9, "esr": 20e-3, "esl": 0.4e-9}]
    run = {"caps": caps, "v_ripple_v": 0.5, "i_transient_a": 1.0, "f_start_hz": 1e5}
    full = analyze_pdn_impedance(**run)
    assert full["within_target"] is False
    assert full["out_of_model_points"] == 0 and not any(full["out_of_model"])
    assert full["model_ceiling_hz"] is None

    cut = analyze_pdn_impedance(**run, model_ceiling_hz=1e8)
    assert cut["within_target"] is True
    assert cut["margin"] > 1.0
    assert cut["peak"]["freq_hz"] <= 1e8
    assert cut["model_ceiling_hz"] == 1e8
    assert cut["out_of_model_points"] > 0
    assert all(a["freq_hz"] <= 1e8 for a in cut["anti_resonances"])
    assert all(a["freq_hz"] > 1e8 for a in cut["anti_resonances_out_of_model"])
    assert [f > 1e8 for f in cut["freq_hz"]] == cut["out_of_model"]
    assert any(OUT_OF_MODEL_WARNING in w for w in cut["warnings"])
    # The curve itself is still swept and returned in full: the two differ only
    # in which peaks they add to the thinned grid.
    z_cut = dict(zip(cut["freq_hz"], cut["z_ohm"], strict=True))
    z_full = dict(zip(full["freq_hz"], full["z_ohm"], strict=True))
    both = z_cut.keys() & z_full.keys()
    assert len(both) > 60 and max(both) == cut["freq_hz"][-1] == full["freq_hz"][-1]
    assert all(z_cut[f] == z_full[f] for f in both)


def test_engine_with_no_in_model_point_has_no_verdict():
    res = analyze_pdn_impedance(
        caps=[{"c": 100e-9, "esr": 20e-3, "esl": 0.4e-9}], v_ripple_v=0.05,
        i_transient_a=1.0, f_start_hz=2e9, f_stop_hz=3e9, model_ceiling_hz=1e9)
    assert res["ok"] is True
    assert res["within_target"] is None and res["margin"] is None
    assert res["peak"] is None
    assert all(res["out_of_model"])


# --- board ------------------------------------------------------------------


def test_large_board_flags_the_band_above_f10(tmp_path):
    """Done-when: a 100 × 80 mm plane pair reports f10 below 1 GHz and the
    points above it are flagged and left out of the verdict.

    (The issue says ≈ 0.9 GHz; that is f01 here. f10 along the 100 mm side is
    0.707 GHz at εr 4.5 — the issue's own '< 1 GHz past Lx ≈ 72 mm'.)"""
    pcb = _write_board(tmp_path / "big.kicad_pcb", pour_mm=(100.0, 80.0))
    res = analyze_ac_pdn(pcb, "+3V3", **_RUN)
    assert res["ok"], res
    f10 = res["plane_cavity_f10_hz"]
    assert f10 == pytest.approx(0.7066e9, rel=1e-3)
    assert res["plane_cavity_f01_hz"] == pytest.approx(0.8833e9, rel=1e-3)
    cav = res["plane_cavity"]
    assert cav["lx_mm"] == pytest.approx(100.0) and cav["ly_mm"] == pytest.approx(80.0)
    assert cav["long_axis"] == "x" and cav["approximate"] is False
    assert cav["eps_r"] == pytest.approx(4.5) and cav["gap_mm"] == pytest.approx(0.1)

    assert res["model_ceiling_hz"] == pytest.approx(f10)
    assert res["out_of_model_points"] > 0
    assert [f > f10 for f in res["freq_hz"]] == res["out_of_model"]
    assert any(res["out_of_model"]) and res["freq_hz"][-1] > f10
    assert res["peak"]["freq_hz"] <= f10
    assert all(a["freq_hz"] <= f10 for a in res["anti_resonances"])
    assert any(OUT_OF_MODEL_WARNING in w for w in res["warnings"])


def test_large_board_verdict_matches_a_sweep_stopped_at_f10(tmp_path):
    """Excluding the band grades the same as never sweeping it: the verdict and
    the worst peak of the full sweep match a sweep that stops at f10. The
    plane-C ↔ cap anti-resonance (~200 MHz) is sharp: read off the two grids it
    was 2.71 and 3.07 Ω; refined (#285) it is one height."""
    pcb = _write_board(tmp_path / "big.kicad_pcb", pour_mm=(100.0, 80.0))
    full = analyze_ac_pdn(pcb, "+3V3", **_RUN)
    f10 = full["plane_cavity_f10_hz"]
    short = analyze_ac_pdn(pcb, "+3V3", f_stop_hz=f10, **_RUN)
    assert short["out_of_model_points"] == 0
    assert full["within_target"] == short["within_target"]
    assert full["peak"]["freq_hz"] == pytest.approx(short["peak"]["freq_hz"], rel=1e-4)
    assert full["peak"]["z_ohm"] == pytest.approx(short["peak"]["z_ohm"], rel=1e-4)


def test_include_plane_cap_false_keeps_the_band(tmp_path):
    """Dropping the plane branch does not remove the cavity from the board."""
    pcb = _write_board(tmp_path / "big.kicad_pcb", pour_mm=(100.0, 80.0))
    res = analyze_ac_pdn(pcb, "+3V3", include_plane_cap=False, **_RUN)
    assert res["branches"]["plane_cap_f"] is None
    assert res["plane_cavity_f10_hz"] == pytest.approx(0.7066e9, rel=1e-3)
    assert res["out_of_model_points"] > 0


def _graded(res: dict) -> dict:
    keys = ("peak", "within_target", "margin", "anti_resonances", "freq_hz",
            "z_ohm", "branches", "points")
    return {k: res[k] for k in keys}


def test_small_board_is_unchanged(tmp_path, monkeypatch):
    """Done-when: a 30 × 20 mm pair (f10 = 2.36 GHz) grades exactly as with no
    cavity bound at all over the default 1 GHz sweep."""
    pcb = _write_board(tmp_path / "small.kicad_pcb", pour_mm=(30.0, 20.0))
    res = analyze_ac_pdn(pcb, "+3V3", **_RUN)
    assert res["plane_cavity_f10_hz"] == pytest.approx(2.356e9, rel=1e-3)
    assert res["out_of_model_points"] == 0 and not any(res["out_of_model"])
    assert res["anti_resonances_out_of_model"] == []
    assert not any(OUT_OF_MODEL_WARNING in w for w in res["warnings"])

    monkeypatch.setattr(ac_pdn, "rail_plane_cavity", lambda *a, **k: None)
    unbounded = analyze_ac_pdn(pcb, "+3V3", **_RUN)
    assert unbounded["plane_cavity"] is None
    assert _graded(res) == _graded(unbounded)
    assert res["warnings"] == unbounded["warnings"]


def test_plane_less_rail_does_nothing_new(tmp_path):
    pcb = _write_board(tmp_path / "bare.kicad_pcb", pour_mm=None)
    res = analyze_ac_pdn(pcb, "+3V3", **_RUN)
    assert res["ok"], res
    assert res["plane_cavity"] is None
    assert res["plane_cavity_f10_hz"] is None and res["plane_cavity_f01_hz"] is None
    assert res["model_ceiling_hz"] is None and res["out_of_model_points"] == 0


def test_non_rectangular_extent_is_flagged_approximate():
    """An L-shaped pour is bounded by its box and says so."""
    class Z:
        outline = ((0, 0), (60, 0), (60, 10), (10, 10), (10, 40), (0, 40))
    cav = ac_pdn.rail_plane_cavity([Z()], (0.1, 4.5))
    assert cav["lx_mm"] == pytest.approx(60.0) and cav["ly_mm"] == pytest.approx(40.0)
    assert cav["approximate"] is True and "bounding box" in cav["approximation"]
    assert ac_pdn.rail_plane_cavity([Z()], None) is None
    assert np.isfinite(cav["f10_hz"])
