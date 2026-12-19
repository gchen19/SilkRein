"""#241 — optional PNG output on the PDN tools.

``analyze_ac_pdn_tool(out_png=…)`` draws |Z(f)| (Z_target, each cap faint,
anti-resonances, the band above the plane cavity mode f10 shaded);
``analyze_pdn_tool(out_png=…)`` draws the drop field over the board outline.
These tests check the file is written and non-empty, that its path is on the
result, that the picture shows the analyzer's numbers (the AC curve re-swept
here is the curve the analyzer graded; the DC field at each sink is the
analyzer's own coupled drop), and that a call without ``out_png`` never
imports matplotlib.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("matplotlib")

from silkroute.analysis.analysis import pdn_plot
from silkroute.analysis.analysis.ac_pdn import analyze_pdn_impedance
from silkroute.analysis.analysis.pdn_analyze import analyze_pdn

REPO = Path(__file__).resolve().parents[2]
SOLAR_PCB = REPO / "solar_charger" / "solar_charger.kicad_pcb"
needs_solar = pytest.mark.skipif(not SOLAR_PCB.is_file(), reason="solar_charger absent")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _call(tool: str, args: dict) -> dict:
    import kicad_mcp.server as S
    res = asyncio.run(S.mcp._tool_manager.call_tool(tool, args))
    if not isinstance(res, dict):                     # content-block form
        res = json.loads(res[0].text)
    return res


def _is_png(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 1000 and path.read_bytes()[:8] == PNG_MAGIC


def _ac_result() -> dict:
    return analyze_pdn_impedance(
        caps=[{"ref": "C1", "c": 10e-6, "esr": 0.01, "esl": 1e-9},
              {"ref": "C2", "c": 100e-9, "esr": 0.04, "esl": 0.4e-9}],
        v_ripple_v=0.05, i_transient_a=1.0, vrm={"r": 2e-3, "l": 2e-9},
        plane_cap_f=1e-9, f_start_hz=1e4, f_stop_hz=1e10, model_ceiling_hz=3e9)


def test_ac_plot_redraws_the_graded_curve():
    res = _ac_result()
    f, ztot, per_cap = pdn_plot._ac_curves(res)
    at = np.searchsorted(f, res["freq_hz"])         # every returned point is drawn
    assert np.array_equal(f[at], res["freq_hz"]) and len(f) > res["points"]
    assert np.allclose(ztot[at], res["z_ohm"], rtol=1e-5)
    assert ztot.max() == pytest.approx(max(res["z_ohm"]), rel=1e-5)
    assert [ref for ref, _z in per_cap] == ["C1", "C2"]


def test_ac_plot_writes_a_png(tmp_path):
    res = _ac_result()
    assert res["out_of_model_points"] > 0                 # the shaded band exists
    out = pdn_plot.plot_ac_pdn(res, tmp_path / "z.png")
    assert _is_png(out)


def test_out_png_resolution(tmp_path, monkeypatch):
    seen = {}

    def fake_dir(category, label):
        seen["args"] = (category, label)
        return tmp_path

    monkeypatch.setattr(pdn_plot, "category_render_dir", fake_dir)
    assert pdn_plot.resolve_out_png(None, "b/x.kicad_pcb", "s") is None
    assert pdn_plot.resolve_out_png(False, "b/x.kicad_pcb", "s") is None
    assert pdn_plot.resolve_out_png(True, "b/x.kicad_pcb", "s") == tmp_path / "s.png"
    assert seen["args"] == ("pcb", "pdn-x")
    assert pdn_plot.resolve_out_png(str(tmp_path), "x.kicad_pcb", "s") == tmp_path / "s.png"
    deep = tmp_path / "a" / "b" / "pic.png"
    assert pdn_plot.resolve_out_png(str(deep), "x.kicad_pcb", "s") == deep
    assert deep.parent.is_dir()
    assert pdn_plot.ac_png_stem("+3V3") == "ac_pdn_p3V3"


def test_a_failed_draw_is_png_error_not_a_lost_result(tmp_path):
    res = {"ok": True, "rail": "X"}                       # missing the curve keys
    out = pdn_plot.attach_ac_png(res, "x.kicad_pcb", str(tmp_path / "z.png"))
    assert out is res and "png" not in res and res["png_error"].startswith("KeyError")
    bad = {"ok": False, "error": "nope"}
    assert pdn_plot.attach_ac_png(bad, "x.kicad_pcb", True) == {"ok": False, "error": "nope"}


@needs_solar
def test_ac_tool_writes_the_png_on_a_decoupled_rail(tmp_path):
    out = tmp_path / "ac.png"
    res = _call("analyze_ac_pdn_tool", {
        "pcb_path": str(SOLAR_PCB), "rail": "+5V", "v_ripple_v": 0.05,
        "i_transient_a": 0.5, "f_stop_hz": 1e10, "out_png": str(out)})
    assert res["ok"] and res["png"] == str(out), res.get("png_error")
    assert _is_png(out)
    assert res["plane_cavity_f10_hz"] and res["plane_cavity_f10_hz"] < 1e10


@needs_solar
def test_dc_tool_writes_the_png_on_batt(tmp_path):
    out = tmp_path / "dc.png"
    res = _call("analyze_pdn_tool", {
        "pcb_path": str(SOLAR_PCB),
        "discover": {"net_pattern": "+BATT", "total_current_a": 2.0},
        "out_png": str(out)})
    assert res["ok"] and res["png"] == str(out), res.get("png_error")
    assert _is_png(out)


@needs_solar
def test_dc_field_is_the_analyzers_coupled_solution():
    res = analyze_pdn(SOLAR_PCB, discover={"net_pattern": "+5V", "total_current_a": 1.0},
                      coupled=True)
    field = pdn_plot.dc_drop_field(SOLAR_PCB, res)
    reached = [p for p in res["paths"] if p["reachable"]]
    assert reached
    for p in reached:
        node = field["sink_nodes"][(p["sink"]["ref"], p["sink"]["pad"])]
        assert field["voltages"][node] * 1e3 == pytest.approx(p["voltage_drop_mv"], rel=1e-9)


def test_no_png_call_never_imports_matplotlib():
    code = (
        "import sys, kicad_mcp\n"
        "from silkroute.analysis.analysis import pdn_plot\n"
        "from silkroute.analysis.analysis.ac_pdn import analyze_pdn_impedance\n"
        "r = analyze_pdn_impedance(caps=[{'c': 1e-6, 'esr': 0.01, 'esl': 1e-9}],\n"
        "                          v_ripple_v=0.05, i_transient_a=1.0)\n"
        "r['ok'] and pdn_plot.attach_ac_png(r, 'x.kicad_pcb', None)\n"
        "assert 'png' not in r\n"
        "assert 'matplotlib' not in sys.modules, 'matplotlib imported eagerly'\n")
    env = {**os.environ, "PYTHONPATH": str(REPO / "kicad_mcp")}
    proc = subprocess.run([sys.executable, "-c", code], env=env, cwd=str(REPO),
                          capture_output=True, text=True, timeout=120, check=False)
    assert proc.returncode == 0, proc.stderr


def test_track_is_coloured_by_a_linear_drop_along_it():
    # One colour per track would paint a 0 -> 2.4 mV run at 1.2 mV end to end.
    pieces = pdn_plot._track_pieces([(0.0, 0.0), (4.0, 0.0)], 0.0, 2.4e-3, step_mm=1.0)
    assert len(pieces) == 8
    assert pieces[0][0][0] == (0.0, 0.0)
    assert pieces[-1][0][1] == (4.0, 0.0)
    for (a, b), mv in pieces:
        assert mv == pytest.approx(0.6 * 0.5 * (a[0] + b[0]), rel=1e-9)  # 0.6 mV/mm at the middle
    # A short edge stays one piece, at the mean of its ends.
    (_seg, mv), = pdn_plot._track_pieces([(0.0, 0.0), (0.1, 0.0)], 1e-3, 2e-3, step_mm=1.0)
    assert mv == pytest.approx(1.5)
