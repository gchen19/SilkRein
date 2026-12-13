"""Issue SR-2206 — the verdict rig is a MESHER as well as a cell.

The SR-2189 polish finished the tune at the gate's cell (0.30 mm) and background
(1.5 mm) but on the tuner's own mesher. The attribution ladder measured the
gate's general mesher (thirds-rule straddles, 35 µm foil z-lines) reading the
same copper −0.6 % (2.44 GHz) / −1.5 % (5.5 GHz) below the tuner's mesher at
the same cell. ``simulate_ifa(mesher="gate")`` grids the tuner's geometry with
the gate's :func:`build_general_mesh`; the polish uses it by default.

Mocked: the polish forwards the mesher and records it. Geometry-only (bindings,
no solve): the gate mesher produces the gate's z structure on the tuner's rig.
"""
from __future__ import annotations

import math
from itertools import pairwise

import pytest

from kicad_mcp.openems import ifa as _IFA
from kicad_mcp.openems.ifa_tune import tune_ifa
from tests.conftest import requires_openems_bindings
from tests.test_openems_ifa import rebind_everywhere

F0 = 2.45e9


def _fake(monkeypatch, c_mm_hz=6.9e10, height_mm=5.0):
    calls = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, **kw):
        arm = float(arm_mm) if arm_mm is not None else 60.0
        f_res = c_mm_hz / (arm + height_mm)
        s = math.sin(0.5 * math.pi * (feed_frac * arm) / (arm + height_mm))
        r = 200.0 * s * s
        calls.append({"arm_mm": arm, "sim_dir": sim_dir, "mesher": kw.get("mesher"),
                      "res_fine_mm": kw.get("res_fine_mm")})
        return {"ok": True,
                "dims": {"arm_mm": round(arm, 4), "height_mm": height_mm},
                "setup": {"res_fine_mm": kw.get("res_fine_mm", 0.6),
                          "mesher": kw.get("mesher", "tuner")},
                "resonance": {"f_res_hz": f_res, "f_res_from": "s11_minimum",
                              "detuning_pct": round(100.0 * (f_res - f0_hz) / f0_hz, 2),
                              "s11_at_f0_db": -15.0, "s11_min_db": -15.0,
                              "r_at_res_ohm": round(r, 3), "bw_10db_hz": 3.0e7}}

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    return calls


def test_polish_grids_like_the_gate_by_default(monkeypatch):
    calls = _fake(monkeypatch)
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=1.0, sim_dir="/x/run", height_mm=5.0,
                 polish_res_fine_mm=0.30, polish_res_bg_mm=1.5)
    assert t["ok"] and t["polish"]["ok"]
    coarse = [c for c in calls if "/polish_i" not in (c["sim_dir"] or "")]
    polish = [c for c in calls if "/polish_i" in (c["sim_dir"] or "")]
    assert coarse and polish
    # The coarse loop never asks for a mesher (the tuner's own); the polish asks
    # for the gate's, and says so in the evidence block.
    assert {c["mesher"] for c in coarse} == {None}
    assert {c["mesher"] for c in polish} == {"gate"}
    assert t["polish"]["mesher"] == "gate"


def test_polish_mesher_can_be_held_at_the_tuner(monkeypatch):
    calls = _fake(monkeypatch)
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=1.0, sim_dir="/x/run", height_mm=5.0,
                 polish_res_fine_mm=0.30, polish_mesher="tuner")
    polish = [c for c in calls if "/polish_i" in (c["sim_dir"] or "")]
    assert polish and {c["mesher"] for c in polish} == {"tuner"}
    assert t["polish"]["mesher"] == "tuner"


def test_no_polish_means_no_mesher_request(monkeypatch):
    calls = _fake(monkeypatch)
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=1.0, sim_dir="/x/run", height_mm=5.0)
    assert t["ok"] and "polish" not in t
    assert {c["mesher"] for c in calls} == {None}


@requires_openems_bindings
def test_gate_mesher_builds_the_gates_grid_on_the_tuners_geometry():
    """Geometry only, no solve: the ``gate`` mesher puts the thirds-rule
    straddles on the copper edges and the foil z-lines at both sheets, which
    the tuner mesher never does — and both keep the sheets on a line."""
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS

    from kicad_mcp.openems import ifa_sim
    from kicad_mcp.openems.ifa_geometry import _feed_width_mm, _ifa_layout
    from kicad_mcp.openems.mesh import thirds_offsets

    h = 1.6
    dims = ifa_sim._resolved_dims(f0_hz=F0, eps_r=4.4, h_mm=h, height_mm=5.0,
                                  trace_width_mm=1.5, feed_frac=0.25,
                                  arm_mm=18.836, feed_arc_mm=None)
    lay = _ifa_layout(dims, gnd_len_mm=20.0, gnd_width_mm=35.0,
                      feed_width_mm=_feed_width_mm(50.0, h, 4.4),
                      edge_gap_mm=1.0, meander=None)
    grids = {}
    for mesher in ("tuner", "gate"):
        fdtd = openEMS(NrTS=10, EndCriteria=1e-5)
        fdtd.SetGaussExcite(F0, F0 * 0.5)
        csx = ContinuousStructure()
        fdtd.SetCSX(csx)
        ifa_sim._build_ifa(fdtd, csx, dims, lay, eps_r=4.4, h_mm=h, res_fine=0.3,
                           res_bg=1.5, margin=30.0, loss_tangent=0.02, f_eval_hz=F0,
                           copper_conductivity_s_per_m=5.8e7, mesher=mesher)
        g = csx.GetGrid()
        grids[mesher] = {ax: [float(v) for v in g.GetLines(ax)] for ax in "xyz"}

    def has(lines, v, tol=1e-6):
        return any(abs(x - v) < tol for x in lines)

    arm_x2 = max(q[2] for q in lay["arm_rects"])           # the arm's open end
    for mesher in ("tuner", "gate"):
        z = grids[mesher]["z"]
        assert has(z, 0.0) and has(z, h), f"{mesher}: a sheet is off its line"
        assert has(grids[mesher]["x"], arm_x2)
    # Foil lines (the exported stack's 35 µm copper) only on the gate grid …
    assert has(grids["gate"]["z"], -0.035) and has(grids["gate"]["z"], h + 0.035)
    assert not has(grids["tuner"]["z"], -0.035)
    # … and the gate grid grades z from 0.035 mm at the sheets, the tuner from h/3.
    def min_dz(mesher):
        z = sorted(grids[mesher]["z"])
        return min(b - a for a, b in pairwise(z))

    dz_gate, dz_tuner = min_dz("gate"), min_dz("tuner")
    assert dz_gate == pytest.approx(0.035, abs=1e-6)
    assert dz_tuner == pytest.approx(h / 3.0, abs=1e-6)
    # Thirds-rule straddles beside the arm's open end only on the gate grid.
    for off in thirds_offsets(0.3):
        assert has(grids["gate"]["x"], arm_x2 + off, tol=0.02)
    assert not any(has(grids["tuner"]["x"], arm_x2 + off, tol=1e-6) for off in thirds_offsets(0.3))


@requires_openems_bindings
def test_unknown_mesher_is_refused_before_a_solve():
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS

    from kicad_mcp.openems import ifa_sim
    from kicad_mcp.openems.ifa_geometry import _feed_width_mm, _ifa_layout

    dims = ifa_sim._resolved_dims(f0_hz=F0, eps_r=4.4, h_mm=1.6, height_mm=5.0,
                                  trace_width_mm=1.5, feed_frac=0.25, arm_mm=18.836,
                                  feed_arc_mm=None)
    lay = _ifa_layout(dims, gnd_len_mm=20.0, gnd_width_mm=35.0,
                      feed_width_mm=_feed_width_mm(50.0, 1.6, 4.4), edge_gap_mm=1.0,
                      meander=None)
    fdtd = openEMS(NrTS=10, EndCriteria=1e-5)
    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    with pytest.raises(ValueError, match="mesher"):
        ifa_sim._build_ifa(fdtd, csx, dims, lay, eps_r=4.4, h_mm=1.6, res_fine=0.3,
                           res_bg=1.5, margin=30.0, f_eval_hz=F0, mesher="bogus")
