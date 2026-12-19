"""#285 — ``analyze_ac_pdn``'s verdict does not depend on its sweep or defaults.

Peaks are refined and stand in the returned curve, return nets default to every
ground-named net, a default VRM is reported, ``Z_target`` may move with
frequency, and the MCP tool passes ``cap_geometry``.
"""
from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.analysis.ac_pdn import analyze_ac_pdn, analyze_pdn_impedance

_RUN = {"v_ripple_v": 0.05, "i_transient_a": 1.0}
_SHARP = {
    "caps": [{"c": 10e-6, "esr": 2e-3, "esl": 1.0e-9},
             {"c": 100e-9, "esr": 5e-3, "esl": 0.4e-9}],
    "vrm": {"r": 2e-3, "l": 2e-9}, "plane_cap_f": 1e-9}
_OUTLINE = "(xy 10 10) (xy 50 10) (xy 50 40) (xy 10 40)"


def _cap(ref: str, x: float, ret: int) -> str:
    name = {2: "GND", 3: "AGND", 4: "PGND"}[ret]
    return (
        f'(footprint "Capacitor_SMD:C_0402_1005Metric" (layer "F.Cu") (at {x} 20)\n'
        f'(property "Reference" "{ref}" (at 0 0 0)) (property "Value" "100nF" (at 0 0 0))\n'
        f'(pad "1" smd rect (at -0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "+3V3"))\n'
        f'(pad "2" smd rect (at 0.5 0) (size 0.6 0.6) (layers "F.Cu") (net {ret} "{name}")))')


def _board(path: Path, returns=(2, 2)) -> Path:
    path.write_text("\n".join([
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 0.27))',
        '(layers (0 "F.Cu" signal) (31 "B.Cu" signal))',
        '(setup (stackup (layer "F.Cu" (type "copper") (thickness 0.035))',
        '(layer "dielectric 1" (type "core") (thickness 0.2) (material "FR4") (epsilon_r 4.5))',
        '(layer "B.Cu" (type "copper") (thickness 0.035))))',
        '(net 0 "") (net 1 "+3V3") (net 2 "GND") (net 3 "AGND") (net 4 "PGND")',
        *(_cap(f"C{i + 1}", 20 + 5 * i, r) for i, r in enumerate(returns)),
        f'(zone (net 1) (net_name "+3V3") (layer "F.Cu") (polygon (pts {_OUTLINE}))',
        f'(filled_polygon (layer "F.Cu") (pts {_OUTLINE})))',
        f'(zone (net 2) (net_name "GND") (layer "B.Cu") (polygon (pts {_OUTLINE}))',
        f'(filled_polygon (layer "B.Cu") (pts {_OUTLINE})))',
        ")"]) + "\n")
    return path


def _tool(args: dict) -> dict:
    import kicad_mcp.server as S
    res = asyncio.run(S.mcp._tool_manager.call_tool("analyze_ac_pdn_tool", args))
    return res if isinstance(res, dict) else json.loads(res[0].text)


# --- the sweep ---------------------------------------------------------------


def _parallel_rlc(c_a, l_b, r_a, r_b):
    """|Z| at the peak of (r_a + C) ∥ (r_b + L), by a brute-force fine sweep."""
    f0 = 1 / (2 * math.pi * math.sqrt(l_b * c_a))
    f = f0 * np.linspace(0.9, 1.1, 400_001)
    w = 2 * math.pi * f
    z = np.abs(1 / (1 / (r_a + 1 / (1j * w * c_a)) + 1 / (r_b + 1j * w * l_b)))
    return f[np.argmax(z)], z.max()


@pytest.mark.parametrize("ppd", [5, 20, 50, 200])
def test_peak_is_the_closed_form_parallel_resonance(ppd):
    """A VRM inductance against one ideal capacitor: the peak sits at
    1/(2π√(LC)) with height ≈ L/(C·(r1 + r2)), on any grid."""
    res = analyze_pdn_impedance(
        caps=[{"c": 1e-6, "esr": 5e-3, "esl": 0.0}], vrm={"r": 5e-3, "l": 10e-9},
        points_per_decade=ppd, f_stop_hz=1e8, **_RUN)
    (peak,) = res["anti_resonances"]
    f_want, z_want = _parallel_rlc(1e-6, 10e-9, 5e-3, 5e-3)
    assert peak["freq_hz"] == pytest.approx(f_want, rel=1e-5)
    assert peak["z_ohm"] == pytest.approx(z_want, rel=1e-6)
    assert z_want == pytest.approx(10e-9 / (1e-6 * 10e-3), rel=0.01)


def test_peak_height_does_not_depend_on_the_grid(tmp_path):
    """Done-when 1: within 2 % at 20, 50 and 200 points per decade."""
    pcb = _board(tmp_path / "b.kicad_pcb")
    for run in (lambda n: analyze_pdn_impedance(**_SHARP, points_per_decade=n, **_RUN),
                lambda n: analyze_ac_pdn(pcb, "+3V3", points_per_decade=n, **_RUN)):
        got = [run(n) for n in (20, 50, 200)]
        ref = got[-1]
        for r in got:
            assert len(r["anti_resonances"]) == len(ref["anti_resonances"]) >= 2
            for a, b in zip(r["anti_resonances"], ref["anti_resonances"], strict=True):
                assert a["z_ohm"] == pytest.approx(b["z_ohm"], rel=1e-4)
            assert r["peak"]["z_ohm"] == pytest.approx(ref["peak"]["z_ohm"], rel=1e-4)
            assert (r["margin"], r["within_target"]) == (ref["margin"], ref["within_target"])


def test_band_edge_is_graded_at_the_ceiling_not_the_grid_point_below():
    """Rising |Z| at the model ceiling: the peak is the ceiling's, on any grid."""
    peaks = [analyze_pdn_impedance(
        caps=[{"c": 1e-6, "esr": 5e-3, "esl": 1e-9}], points_per_decade=n,
        f_start_hz=1e8, model_ceiling_hz=3.3e8, **_RUN)["peak"] for n in (5, 50)]
    assert peaks[0] == peaks[1]
    assert peaks[0]["freq_hz"] == 3.3e8
    assert peaks[0]["z_ohm"] == pytest.approx(2 * math.pi * 3.3e8 * 1e-9, rel=1e-3)


def test_returned_curve_contains_every_reported_peak(tmp_path):
    """Done-when 2."""
    res = analyze_ac_pdn(_board(tmp_path / "b.kicad_pcb"), "+3V3", **_RUN)
    curve = dict(zip(res["freq_hz"], res["z_ohm"], strict=True))
    assert len(curve) < 120 and list(curve) == sorted(curve)
    for p in [res["peak"], res["worst"], *res["anti_resonances"],
              *res["anti_resonances_out_of_model"]]:
        assert curve[p["freq_hz"]] == pytest.approx(p["z_ohm"], abs=1e-6)
    assert res["peak"]["z_ohm"] == pytest.approx(max(
        z for z, oom in zip(res["z_ohm"], res["out_of_model"], strict=True) if not oom),
        abs=1e-6)


# --- Z_target(f) -------------------------------------------------------------


def test_target_breakpoints_grade_each_frequency_on_its_own():
    """An inductive |Z| = ωL under a target that rises with it passes; the flat
    target it starts from fails. The margin is the worst ratio, at the corner."""
    run = {"caps": [], "vrm": {"r": 1e-6, "l": 1e-9}, "f_start_hz": 1e5,
           "f_stop_hz": 1e8, "v_ripple_v": 0.01, "i_transient_a": 1.0}
    flat = analyze_pdn_impedance(**run)
    assert flat["within_target"] is False and flat["z_target_points"] is None
    rising = analyze_pdn_impedance(**run, z_target_points=[[1e6, 0.01], [1e8, 1.0]])
    assert rising["within_target"] is True
    assert rising["z_target_ohm"] == pytest.approx(0.01)
    # Slope 1 on both: the ratio is 0.01 / (2π·1e6·1e-9) all the way up.
    assert rising["margin"] == pytest.approx(0.01 / (2 * math.pi * 1e-3), rel=1e-3)
    step = analyze_pdn_impedance(**run, z_target_points=[[1e6, 0.01], [3e7, 0.01], [1e8, 1.0]])
    assert step["within_target"] is False
    assert step["worst"]["freq_hz"] == pytest.approx(3e7, rel=1e-6)
    assert step["worst"]["z_target_ohm"] == pytest.approx(0.01)
    assert step["peak"]["freq_hz"] == pytest.approx(1e8)        # still the highest |Z|


@pytest.mark.parametrize("bad", [[[1e6, 0.1], [1e5, 0.1]], [[0, 0.1]], [[1e6, -1]], [[1e6]], 5])
def test_bad_breakpoints_are_refused(tmp_path, bad):
    res = analyze_ac_pdn(_board(tmp_path / "b.kicad_pcb"), "+3V3", z_target_points=bad, **_RUN)
    assert res["ok"] is False and "z_target_points" in res["error"]


# --- return nets, VRM --------------------------------------------------------


def test_agnd_returned_rail_counts_its_caps(tmp_path):
    """Done-when 3: caps returning to AGND / PGND count by default."""
    pcb = _board(tmp_path / "b.kicad_pcb", returns=(2, 3, 4))
    res = analyze_ac_pdn(pcb, "+3V3", **_RUN)
    assert res["return_nets"] == ["AGND", "GND", "PGND"]
    assert {c["ref"]: c["return_net"] for c in res["branches"]["caps"]} == {
        "C1": "GND", "C2": "AGND", "C3": "PGND"}
    assert any("taken as one node" in w for w in res["warnings"])
    only = analyze_ac_pdn(pcb, "+3V3", return_net="GND", **_RUN)
    assert only["cap_count"] == 1 and only["return_nets"] == ["GND"]
    two = analyze_ac_pdn(pcb, "+3V3", return_nets=["AGND", "PGND", "NOPE"], **_RUN)
    assert two["cap_count"] == 2
    assert two["plane_pairs"] == []                       # the B.Cu pour is GND
    assert any("'NOPE' not found" in w for w in two["warnings"])
    none = analyze_ac_pdn(pcb, "+3V3", return_net="NOPE", **_RUN)
    assert none["ok"] is False and "not found" in none["error"]


def test_default_vrm_is_reported(tmp_path):
    pcb = _board(tmp_path / "b.kicad_pcb")
    res = analyze_ac_pdn(pcb, "+3V3", **_RUN)
    assert res["vrm_model"] == "default" and any("no vrm given" in w for w in res["warnings"])
    given = analyze_ac_pdn(pcb, "+3V3", vrm={"r": 1e-3, "l": 1e-9}, **_RUN)
    assert given["vrm_model"] == "caller"
    assert not any("no vrm given" in w for w in given["warnings"])


# --- the MCP seam ------------------------------------------------------------


def test_the_mcp_tool_passes_the_new_arguments(tmp_path):
    pcb = str(_board(tmp_path / "b.kicad_pcb", returns=(2, 3)))
    args = {"pcb_path": pcb, "rail": "+3V3", **_RUN}
    base = _tool(args)
    got = _tool({**args, "return_nets": ["GND"], "z_target_points": [[1e4, 0.05], [1e9, 5.0]],
                 "cap_geometry": {"C1": {"pin_to_cap_mm": 6.0, "cap_to_via_mm": 4.0}},
                 "out_png": str(tmp_path / "z.png")})
    assert base["cap_count"] == 2 and got["cap_count"] == 1
    assert got["branches"]["caps"][0]["source"] == "mounted"
    assert got["branches"]["caps"][0]["esl_h"] > base["branches"]["caps"][0]["esl_h"]
    assert got["z_target_points"] == [[1e4, 0.05], [1e9, 5.0]]
    assert "png" in got or "matplotlib" in got["png_error"]


def test_cap_geometry_is_checked(tmp_path):
    pcb = _board(tmp_path / "b.kicad_pcb")
    def run(geom, **kw):
        return analyze_ac_pdn(pcb, "+3V3", cap_geometry=geom, **kw, **_RUN)
    for bad in ({"C1": {"pin_to_cap_mm": 1.0}}, {"C1": {"pin_to_cap": 1.0}}, {"C1": 3}):
        res = run(bad)
        assert res["ok"] is False and "cap_geometry['C1']" in res["error"]
    assert any("C99" in w for w in run({"C99": {"via_radius_mm": 0.2}})["warnings"])
    # A via radius alone is for the spreading term (it used to raise KeyError).
    res = run({"C1": {"via_radius_mm": 0.3}}, load_at_mm=(40.0, 20.0))
    caps = {c["ref"]: c for c in res["branches"]["caps"]}
    assert caps["C1"]["source"] == "default"
    assert caps["C1"]["spreading_l_h"] < caps["C2"]["spreading_l_h"] * 1.05
