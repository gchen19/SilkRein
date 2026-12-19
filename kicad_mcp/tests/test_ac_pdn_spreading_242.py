"""#242 — a cap's distance from the load changes its branch in ``analyze_ac_pdn``.

Each cap used to sit at one node with the load, so moving a 100 nF cap from
2 mm to 40 mm away changed nothing. ``load_ref`` / ``load_at_mm`` now add the
plane spreading inductance ``(μ0·d/2π)·ln(s²/(r_cap·r_load))`` between each
cap's rail pad and the load's. The openEMS cross-check of that closed form is
``test_openems_plane_spreading_242.py``.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from kicad_mcp.analysis.ac_pdn import analyze_ac_pdn, plane_spreading_inductance

_MU0 = 4e-7 * math.pi
_RUN = {"v_ripple_v": 0.05, "i_transient_a": 1.0}


def _cap(ref: str, x: float, y: float) -> str:
    """A 0402 100 nF cap whose +3V3 pad sits at exactly (x, y)."""
    return (
        f'\t(footprint "Capacitor_SMD:C_0402_1005Metric" (layer "F.Cu") (at {x + 0.5} {y})\n'
        f'\t\t(property "Reference" "{ref}" (at 0 -1 0) (layer "F.SilkS"))\n'
        f'\t\t(property "Value" "100nF" (at 0 1 0) (layer "F.SilkS"))\n'
        f'\t\t(pad "1" smd rect (at -0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "+3V3"))\n'
        f'\t\t(pad "2" smd rect (at 0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 2 "GND")))')


def _write_board(path: Path, caps: list[tuple[str, float, float]], *,
                 pour: bool = True) -> Path:
    """Load U1 with its +3V3 pad at (10, 20) over a 60 × 30 mm +3V3 pour on
    In1.Cu, 0.1 mm under an equal GND pour on F.Cu;
    ``caps`` = [(ref, x, y)] of each cap's +3V3 pad."""
    u1 = (
        '\t(footprint "Package_SO:SOIC-8" (layer "F.Cu") (at 9 20)\n'
        '\t\t(property "Reference" "U1" (at 0 -3 0) (layer "F.SilkS"))\n'
        '\t\t(property "Value" "LOAD" (at 0 3 0) (layer "F.SilkS"))\n'
        '\t\t(pad "1" smd rect (at 1 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "+3V3"))\n'
        '\t\t(pad "2" smd rect (at -1 0) (size 0.6 0.6) (layers "F.Cu") (net 2 "GND")))')
    zone = [
        '\t(zone (net 1) (net_name "+3V3") (layer "In1.Cu")',
        '\t\t(uuid "00000000-0000-0000-0000-0000000000a1")',
        '\t\t(polygon (pts (xy 5 5) (xy 65 5) (xy 65 35) (xy 5 35))))',
        '\t(zone (net 2) (net_name "GND") (layer "F.Cu")',
        '\t\t(uuid "00000000-0000-0000-0000-0000000000a2")',
        '\t\t(polygon (pts (xy 5 5) (xy 65 5) (xy 65 35) (xy 5 35))))',
    ] if pour else []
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
        ('\t\t(layer "dielectric 2" (type "core") (thickness 1.2) '
         '(material "FR4") (epsilon_r 4.5))'),
        '\t\t(layer "In2.Cu" (type "copper") (thickness 0.035))',
        ('\t\t(layer "dielectric 3" (type "prepreg") (thickness 0.1) '
         '(material "FR4") (epsilon_r 4.5))'),
        '\t\t(layer "B.Cu" (type "copper") (thickness 0.035))',
        "\t))",
        '\t(net 0 "")', '\t(net 1 "+3V3")', '\t(net 2 "GND")',
        u1, *(_cap(r, x, y) for r, x, y in caps), *zone, ")",
    ]) + "\n")
    return path


# --- closed form ------------------------------------------------------------


def test_spreading_closed_form():
    """(μ0·d/2π)·ln(s²/(r_a·r_b)); equal radii reduce to (μ0·d/π)·ln(s/r)."""
    got = plane_spreading_inductance(8.0, 0.2, via_radius_mm=0.25)
    assert got == pytest.approx(_MU0 * 0.2e-3 / math.pi * math.log(8.0 / 0.25))
    assert got == pytest.approx(277e-12, rel=0.01)
    mixed = plane_spreading_inductance(8.0, 0.2, via_radius_mm=0.1,
                                       load_via_radius_mm=0.4)
    assert mixed == pytest.approx(_MU0 * 0.2e-3 / (2 * math.pi)
                                  * math.log(64.0 / 0.04))
    # Closer than the via radii: one node, no negative inductance.
    assert plane_spreading_inductance(0.1, 0.2) == 0.0
    assert plane_spreading_inductance(5.0, 0.0) == 0.0


# --- board ------------------------------------------------------------------


def test_moving_a_cap_from_2_to_40_mm_raises_its_branch(tmp_path):
    """Done-when: 2 mm → 40 mm raises the branch inductance by exactly
    (μ0·d/π)·ln(40/2) — 120 pH over a 0.1 mm gap — and shows in |Z(f)|."""
    near = _write_board(tmp_path / "near.kicad_pcb", [("C1", 12.0, 20.0)])
    far = _write_board(tmp_path / "far.kicad_pcb", [("C1", 50.0, 20.0)])
    r_near = analyze_ac_pdn(near, "+3V3", load_ref="U1", **_RUN)
    r_far = analyze_ac_pdn(far, "+3V3", load_ref="U1", **_RUN)
    assert r_near["ok"] and r_far["ok"], (r_near, r_far)
    c_near = r_near["branches"]["caps"][0]
    c_far = r_far["branches"]["caps"][0]
    assert c_near["load_sep_mm"] == pytest.approx(2.0)
    assert c_far["load_sep_mm"] == pytest.approx(40.0)

    want = _MU0 * 0.1e-3 / math.pi * math.log(40.0 / 2.0)
    assert want == pytest.approx(119.8e-12, rel=0.01)
    assert c_far["spreading_l_h"] - c_near["spreading_l_h"] == pytest.approx(want)
    assert c_far["esl_h"] - c_near["esl_h"] == pytest.approx(want)
    assert c_far["srf_hz"] < c_near["srf_hz"]

    # The move shows in |Z(f)|. With the plane-C branch the cap ↔ plane
    # anti-resonance moves down and up; without it (cap + VRM alone) the far
    # cap's curve is higher everywhere above its SRF.
    assert r_far["peak"]["freq_hz"] < r_near["peak"]["freq_hz"]
    assert r_far["peak"]["z_ohm"] > r_near["peak"]["z_ohm"]
    bare = {"include_plane_cap": False, "load_ref": "U1", **_RUN}
    b_near = analyze_ac_pdn(near, "+3V3", **bare)
    b_far = analyze_ac_pdn(far, "+3V3", **bare)
    zn = dict(zip(b_near["freq_hz"], b_near["z_ohm"], strict=True))
    zf = dict(zip(b_far["freq_hz"], b_far["z_ohm"], strict=True))
    hf = [f for f in zn if 1e8 <= f <= 1e9]
    assert hf and all(zf[f] > zn[f] for f in hf)
    assert r_far["load"]["applied"] is True
    assert r_far["load"]["gap_mm"] == pytest.approx(0.1)


def test_without_a_load_nothing_changes(tmp_path):
    pcb = _write_board(tmp_path / "b.kicad_pcb", [("C1", 50.0, 20.0)])
    res = analyze_ac_pdn(pcb, "+3V3", **_RUN)
    assert res["load"] is None
    cap = res["branches"]["caps"][0]
    assert "spreading_l_h" not in cap and "load_sep_mm" not in cap
    assert cap["esl_h"] == pytest.approx(0.4e-9)


def test_load_at_mm_matches_load_ref(tmp_path):
    pcb = _write_board(tmp_path / "b.kicad_pcb", [("C1", 30.0, 20.0)])
    by_ref = analyze_ac_pdn(pcb, "+3V3", load_ref="U1", **_RUN)
    by_xy = analyze_ac_pdn(pcb, "+3V3", load_at_mm=(10.0, 20.0), **_RUN)
    assert (by_ref["branches"]["caps"][0]["spreading_l_h"]
            == pytest.approx(by_xy["branches"]["caps"][0]["spreading_l_h"]))
    assert by_xy["load"]["source"] == "load_at_mm"


def test_nearest_load_pad_wins(tmp_path):
    """Each cap measures to the nearest of the load's rail pads."""
    pcb = _write_board(tmp_path / "b.kicad_pcb",
                       [("C1", 12.0, 20.0), ("C2", 50.0, 20.0)])
    res = analyze_ac_pdn(pcb, "+3V3", load_ref="U1", **_RUN)
    seps = {c["ref"]: c["load_sep_mm"] for c in res["branches"]["caps"]}
    assert seps == {"C1": pytest.approx(2.0), "C2": pytest.approx(40.0)}


def test_plane_less_rail_warns_and_adds_nothing(tmp_path):
    pcb = _write_board(tmp_path / "b.kicad_pcb", [("C1", 50.0, 20.0)], pour=False)
    res = analyze_ac_pdn(pcb, "+3V3", load_ref="U1", **_RUN)
    assert res["ok"], res
    assert res["load"]["applied"] is False
    assert "spreading_l_h" not in res["branches"]["caps"][0]
    assert any("spreading inductance not added" in w for w in res["warnings"])


def test_load_without_a_rail_pad_warns(tmp_path):
    pcb = _write_board(tmp_path / "b.kicad_pcb", [("C1", 50.0, 20.0)])
    res = analyze_ac_pdn(pcb, "+3V3", load_ref="NOPE", **_RUN)
    assert res["load"]["applied"] is False
    assert any("no pad on the rail" in w for w in res["warnings"])
