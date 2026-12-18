"""Issue SR-2274 — the antenna gate's cell scales with the verdict wavelength.

The SR-767 gate meshed every board at a fixed 0.30 mm: λ0/408 at 2.45 GHz,
where the recipe was measured, λ0/1092 at 915 MHz on a board three times the
size — 22.45 M and 26.1 M cells against the 12 M budget on the SR-2184 sub-GHz
boards, so brief E got no verdict in two attempts and brief D's agent
re-meshed by hand at 0.5 mm. The rule is ``max(0.30 mm, λ0/420)``: bit-
identical at and above 2.38 GHz, wavelength-scaled below; clamped to the
budget by re-meshing, reported with a control. No solver: ``simulate_ports``
and ``tune_ifa`` are replaced by recorders.
"""
from __future__ import annotations

import inspect
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest

import kicad_mcp.openems.ifa as ifa_facade
import kicad_mcp.openems.server as srv
from kicad_mcp.openems import antenna_gate as ag
from kicad_mcp.openems import run as run_mod
from kicad_mcp.openems.antenna_gate import (
    CELL_LAMBDA_FRAC,
    RECIPE_DEFAULTS,
    mesh_cell_report,
    recipe_for,
    verdict_cell_mm,
)
from kicad_mcp.openems.ifa_tune import (
    VERDICT_MESH_LAMBDA_FRAC,
    VERDICT_MESH_RES_BG_MM,
    VERDICT_MESH_RES_FINE_MM,
    _mesh_bias,
    verdict_mesh_for,
)
from tests.util.rebind import rebind_everywhere

C_MM = 299_792_458e3
BLE = 2.44175e9
LORA = 915e6
LTE_LOW_F0 = 829e6


# --- the rule ----------------------------------------------------------------

@pytest.mark.parametrize("f0_hz", [5.5e9, 2.6e9, 2.4835e9, BLE, 2.4e9, 2.38e9])
def test_at_and_above_2_38_ghz_the_cell_is_the_recipes_0_30(f0_hz):
    """N = 420 was chosen so nothing already verdicted changes: λ0/420 at
    2.400 GHz is 0.297 mm, under the floor."""
    assert verdict_cell_mm(f0_hz) == 0.30
    assert recipe_for(f0_hz)["resolution_mm"] == RECIPE_DEFAULTS["resolution_mm"] == 0.30


@pytest.mark.parametrize("f0_hz, cell", [
    (LORA, 0.7801),        # 327.64 / 420
    (868e6, 0.8223),
    (LTE_LOW_F0, 0.8610),  # brief D's f0; the agent's hand cell was 0.5
    (700e6, 1.0197),
    (433e6, 1.6485),
])
def test_below_2_38_ghz_the_cell_is_lambda_over_420(f0_hz, cell):
    assert verdict_cell_mm(f0_hz) == pytest.approx(cell, abs=5e-4)
    assert verdict_cell_mm(f0_hz) == pytest.approx(C_MM / f0_hz / CELL_LAMBDA_FRAC)
    assert recipe_for(f0_hz)["resolution_mm"] == pytest.approx(cell, abs=5e-4)


def test_the_rule_is_continuous_at_the_floor():
    f_knee = C_MM / (0.30 * CELL_LAMBDA_FRAC)      # 2.379 GHz
    assert f_knee > 2.37e9 and f_knee < 2.39e9
    assert verdict_cell_mm(f_knee * 1.001) == 0.30
    assert verdict_cell_mm(f_knee * 0.999) == pytest.approx(0.30, abs=1e-3)
    assert verdict_cell_mm(f_knee * 0.999) > 0.30


def test_an_explicit_cell_is_honoured_and_none_means_the_rule():
    assert recipe_for(LORA, resolution_mm=0.5)["resolution_mm"] == 0.5
    assert recipe_for(LORA, resolution_mm=0.30)["resolution_mm"] == 0.30
    assert recipe_for(LORA, resolution_mm=None)["resolution_mm"] == pytest.approx(0.7801, abs=5e-4)
    # The floor is a knob too.
    assert verdict_cell_mm(LORA, floor_mm=1.0) == 1.0
    # The air still scales as before (SR-744): the rule sits beside it.
    assert recipe_for(LORA)["air_margin_mm"] == pytest.approx(81.9, abs=0.1)


def test_the_tuners_pinned_rule_equals_the_gates():
    """Pinned twice on purpose (the tuner must not import the gate) — this
    is the assertion that keeps them one rule."""
    assert VERDICT_MESH_LAMBDA_FRAC == CELL_LAMBDA_FRAC == 420
    assert RECIPE_DEFAULTS["resolution_mm"] == VERDICT_MESH_RES_FINE_MM
    for f0 in (5.5e9, BLE, 2.4e9, 1.8e9, LORA, 868e6, LTE_LOW_F0, 433e6):
        vm = verdict_mesh_for(f0)
        assert vm["res_fine_mm"] == pytest.approx(verdict_cell_mm(f0), abs=1e-4), f0
        assert vm["res_bg_mm"] == pytest.approx(5.0 * vm["res_fine_mm"], abs=1e-3), f0
    # At 2.4 GHz the pair is the pre-SR-2274 constants, exactly.
    assert verdict_mesh_for(BLE) == {"res_fine_mm": VERDICT_MESH_RES_FINE_MM,
                                     "res_bg_mm": VERDICT_MESH_RES_BG_MM}


# --- the report --------------------------------------------------------------

def test_mesh_cell_report_names_the_cell_its_ratio_and_the_rule():
    r = mesh_cell_report(LORA, verdict_cell_mm(LORA))
    assert r["cell_mm"] == pytest.approx(0.7801, abs=5e-4)
    assert r["lambda0_mm"] == pytest.approx(327.64, abs=0.01)
    assert r["lambda_over_cell"] == pytest.approx(420.0, abs=0.1)
    assert r["rule"] == "max(0.3 mm, λ0/420)"
    assert r["rule_cell_mm"] == r["cell_mm"]
    assert r["coarsened_past_rule"] is False and r["explicit"] is False
    assert r["control"] == {"name": "cell_at_rule", "passed": True,
                            "note": r["control"]["note"]}
    assert "λ0/420" in r["control"]["note"]


def test_a_coarser_cell_fails_the_control_and_says_why():
    clamped = mesh_cell_report(LORA, 1.1, attempts=[{"cell_mm": 0.78, "fit": False}])
    assert clamped["coarsened_past_rule"] is True
    assert clamped["control"]["passed"] is False
    assert "coarsened to fit the cell budget" in clamped["control"]["note"]
    assert clamped["lambda_over_cell"] == pytest.approx(297.9, abs=0.1)
    assert clamped["attempts"] == [{"cell_mm": 0.78, "fit": False}]
    by_hand = mesh_cell_report(LORA, 1.1, explicit=True)
    assert by_hand["control"]["passed"] is False
    assert "set by the caller" in by_hand["control"]["note"]
    # A finer explicit cell than the rule is not "coarsened past" it.
    finer = mesh_cell_report(LORA, 0.5, explicit=True)
    assert finer["coarsened_past_rule"] is False and finer["control"]["passed"]


# --- the budget clamp in the gate --------------------------------------------

def _series(f0, r):
    return lambda f: complex(r, 200.0 * (f / f0 - 1.0))


def _sweep(f0):
    f = np.linspace(0.55 * f0, 1.45 * f0, 401)
    z = np.array([_series(f0, 50.0)(x) for x in f])
    return {"ok": True,
            "z_in_freq_ohm": {"freq_hz": list(f), "re": list(z.real), "im": list(z.imag)},
            "engine_health": {"parsed": True, "verdict": "decayed", "healthy": True},
            "timestep_budget": None, "mesh": {"estimated_cells": 3_000_000},
            "warnings": [], "sim_path": "/x"}


def _budget_bound_solver(calls, *, fits_at_mm, cells_at_rule):
    """A simulate_ports that refuses below ``fits_at_mm`` the way
    ``build_general_mesh`` does (cells ∝ 1/cell³ from ``cells_at_rule``)."""
    rule = verdict_cell_mm(LORA)

    def fake(pcb, ports, **kw):
        cell = kw["resolution_mm"]
        calls.append(cell)
        est = int(cells_at_rule * (rule / cell) ** 3)
        if cell < fits_at_mm:
            est = max(est, kw["max_cells"] + 1)      # a refusal is always over budget
            return {"ok": False, "estimated_cells": est, "max_cells": kw["max_cells"],
                    "error": f"estimated cell count {est:,} exceeds budget {kw['max_cells']:,}"}
        return _sweep(LORA)
    return fake


@pytest.fixture
def pcb(tmp_path: Path) -> Path:
    p = tmp_path / "lora.kicad_pcb"
    p.write_text("(kicad_pcb (version 20241229))\n")
    return p


PORT = {"at": [13.84, 45.0], "width_mm": 1.45, "axis": "x"}


def test_the_rules_cell_fits_and_is_reported_on_the_verdict(monkeypatch, pcb):
    calls: list[float] = []
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports",
                      _budget_bound_solver(calls, fits_at_mm=0.7, cells_at_rule=2.5e6))
    r = ag.antenna_gate(pcb, antenna_ref="AE1", f0_hz=LORA, band_hz=[902e6, 928e6],
                        port=PORT, write_verdict=False)
    assert r["ok"] and r["stage"] == "verdict", r.get("error")
    assert calls == [pytest.approx(0.7801, abs=5e-4)]
    mc = r["mesh_cell"]
    assert mc["control"]["passed"] is True and mc["coarsened_past_rule"] is False
    assert mc["attempts"] == [{"cell_mm": pytest.approx(0.7801, abs=5e-4),
                               "estimated_cells": 3_000_000, "fit": True}]
    assert r["recipe"]["resolution_mm"] == pytest.approx(0.7801, abs=5e-4)
    assert any("λ0/420" in c for c in r["caveats"])
    assert not any("coarser" in w for w in r["warnings"])


def test_over_budget_at_the_rule_the_gate_coarsens_reports_and_warns(monkeypatch, pcb):
    calls: list[float] = []
    # 22.2 M at the rule's cell is E-1's polish refusal scaled (SR-2184); it
    # fits once the cell passes 1.0 mm.
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports",
                      _budget_bound_solver(calls, fits_at_mm=1.0, cells_at_rule=22.2e6))
    r = ag.antenna_gate(pcb, antenna_ref="AE1", f0_hz=LORA, band_hz=[902e6, 928e6],
                        port=PORT, write_verdict=False)
    assert r["ok"] and r["stage"] == "verdict", r.get("error")
    assert len(calls) == 2 and calls[0] == pytest.approx(0.7801, abs=5e-4)
    # cube-root of 22.2/12 is 1.228; with the 5 % headroom the next cell is ~1.01.
    assert 1.0 <= calls[1] <= 1.05, calls
    mc = r["mesh_cell"]
    assert mc["coarsened_past_rule"] is True and mc["control"]["passed"] is False
    assert mc["cell_mm"] == calls[1] == r["recipe"]["resolution_mm"]
    assert [a["fit"] for a in mc["attempts"]] == [False, True]
    assert mc["attempts"][0]["estimated_cells"] == pytest.approx(22.2e6, rel=0.01)
    assert mc["lambda_over_cell"] == pytest.approx(327.64 / calls[1], abs=0.1)
    assert any("coarser than the rule" in w for w in r["warnings"])
    assert any("coarser than the rule" in c for c in r["caveats"])
    # The verdict itself still stands: the clamp is a caveat, not a refusal.
    assert r["passed"] is True and r["refused_on"] is None


def test_the_clamp_gives_up_after_its_retries_and_names_the_rule(monkeypatch, pcb):
    calls: list[float] = []
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports",
                      _budget_bound_solver(calls, fits_at_mm=99.0, cells_at_rule=1e9))
    r = ag.antenna_gate(pcb, antenna_ref="AE1", f0_hz=LORA, port=PORT, write_verdict=False)
    assert r["ok"] is False and r["stage"] == "solve" and r["passed"] is None
    assert len(calls) == ag.CELL_BUDGET_RETRIES + 1 == 4
    assert all(b > a for a, b in pairwise(calls)), calls
    assert "did not fit max_cells=12,000,000" in r["error"] and "SR-2274" not in r["error"]
    assert r["mesh_cell"]["coarsened_past_rule"] is True
    assert [a["fit"] for a in r["mesh_cell"]["attempts"]] == [False] * 4


def test_an_explicit_cell_over_budget_is_refused_not_moved(monkeypatch, pcb):
    """The recipe_for convention: a knob the caller set is used as given.
    The refusal tells them what the rule would have picked."""
    calls: list[float] = []
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports",
                      _budget_bound_solver(calls, fits_at_mm=0.7, cells_at_rule=2.5e6))
    r = ag.antenna_gate(pcb, antenna_ref="AE1", f0_hz=LORA, port=PORT,
                        write_verdict=False, resolution_mm=0.30)
    assert r["ok"] is False and calls == [0.30]
    assert "0.7801 mm at 915 MHz" in r["error"] and "resolution_mm=None" in r["error"]
    assert r["mesh_cell"]["explicit"] is True
    assert r["mesh_cell"]["coarsened_past_rule"] is False   # finer, not coarser
    # An explicit cell that fits is used, reported, and passes the control
    # only if it is at or under the rule.
    calls.clear()
    r = ag.antenna_gate(pcb, antenna_ref="AE1", f0_hz=LORA, port=PORT,
                        write_verdict=False, resolution_mm=0.75)
    assert r["ok"] and calls == [0.75] and r["mesh_cell"]["control"]["passed"]
    calls.clear()
    r = ag.antenna_gate(pcb, antenna_ref="AE1", f0_hz=LORA, port=PORT,
                        write_verdict=False, resolution_mm=1.5)
    assert r["ok"] and calls == [1.5]
    assert r["mesh_cell"]["control"]["passed"] is False
    assert "set by the caller" in r["mesh_cell"]["control"]["note"]


def test_the_sidecar_keeps_mesh_cell(monkeypatch, pcb):
    import json
    calls: list[float] = []
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports",
                      _budget_bound_solver(calls, fits_at_mm=0.7, cells_at_rule=2.5e6))
    r = ag.antenna_gate(pcb, antenna_ref="AE1", f0_hz=LORA, port=PORT)
    stored = json.loads(Path(r["verdict_path"]).read_text())["antennas"]["AE1"]
    assert stored["mesh_cell"]["cell_mm"] == pytest.approx(0.7801, abs=5e-4)
    assert stored["mesh_cell"]["control"]["name"] == "cell_at_rule"


# --- the MCP surface ---------------------------------------------------------

def test_the_gate_tool_defaults_to_the_rule_not_0_30():
    params = inspect.signature(srv.openems_antenna_gate).parameters
    assert params["resolution_mm"].default is None
    assert params["max_cells"].default == RECIPE_DEFAULTS["max_cells"] == 12_000_000


def test_the_gate_tool_passes_none_through_to_the_rule(monkeypatch, pcb):
    calls: list[float] = []
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports",
                      _budget_bound_solver(calls, fits_at_mm=0.7, cells_at_rule=2.5e6))
    r = srv.openems_antenna_gate(str(pcb), antenna_ref="AE1", f0_hz=LORA,
                                 port=PORT, write_verdict=False)
    assert r["ok"], r.get("error")
    assert calls == [pytest.approx(0.7801, abs=5e-4)]
    assert r["mesh_cell"]["control"]["passed"] is True


@pytest.fixture
def recorded_tune(monkeypatch):
    calls: list[dict] = []

    def fake_tune(**kw):
        calls.append(kw)
        return {"ok": True, "converged": True, "best": None, "history": []}

    monkeypatch.setattr(ifa_facade, "tune_ifa", fake_tune)
    monkeypatch.setattr(srv.OpenEMSBackend, "available", lambda self: {"available": True})
    return calls


def test_the_synthesizers_polish_uses_the_same_cell_as_the_gate(recorded_tune):
    """SR-2206's tuner/gate agreement has to hold at sub-GHz too: E-1's polish
    at the fixed 0.30 mm was refused at 22.2 M cells (SR-2184)."""
    r = srv.openems_synthesize_ifa(f0_hz=LORA, trace_width_mm=0.6)
    assert r["ok"]
    (kw,) = recorded_tune
    assert kw["polish_res_fine_mm"] == pytest.approx(verdict_cell_mm(LORA), abs=1e-4)
    assert kw["polish_res_bg_mm"] == pytest.approx(5 * verdict_cell_mm(LORA), abs=1e-3)
    assert kw["polish_mesher"] == "gate" if "polish_mesher" in kw else True


def test_the_synthesizers_polish_at_2_4_ghz_is_unchanged(recorded_tune):
    r = srv.openems_synthesize_ifa(f0_hz=BLE, trace_width_mm=1.5)
    assert r["ok"]
    (kw,) = recorded_tune
    assert kw["polish_res_fine_mm"] == 0.30 and kw["polish_res_bg_mm"] == 1.5


# --- the tuner's mesh-bias block grades against f0's verdict cell --------------

def _tune_result(*, f0_hz, cell, arm=68.48, f_res=918.66e6):
    return {"best": {"setup": {"res_fine_mm": cell, "f0_hz": f0_hz},
                     "dims": {"arm_mm": arm, "trace_width_mm": 0.6},
                     "resonance": {"f_res_hz": f_res}}}


def test_mesh_bias_at_915_mhz_grades_against_the_scaled_cell():
    """E-1 tuned on a 0.6 mm cell; against the old 0.30 verdict cell that
    was a 0.14-0.36 % expected shift. The verdict cell is now 0.78 mm, so a
    0.6 mm tune is FINER than the verdict mesh: no excess, no shift."""
    out = _mesh_bias(_tune_result(f0_hz=LORA, cell=0.6), tol_pct=1.0, height=15.0)
    assert out["verdict_res_fine_mm"] == pytest.approx(0.7801, abs=5e-4)
    assert out["expected_shift_pct"] == [0.0, 0.0] and out["exceeds_tol"] is False
    coarse = _mesh_bias(_tune_result(f0_hz=LORA, cell=1.5), tol_pct=0.1, height=15.0)
    assert coarse["expected_shift_pct"][1] == pytest.approx(
        1.0 * (1.5 - 0.7801) / (68.48 + 15.0) * 100.0, abs=0.01)
    assert coarse["exceeds_tol"] is True and "(0.7801 mm)" in coarse["note"]


def test_mesh_bias_at_2_4_ghz_is_the_old_0_30():
    out = _mesh_bias(_tune_result(f0_hz=BLE, cell=1.5, arm=18.8, f_res=2.45e9),
                     tol_pct=1.0, height=5.0)
    assert out["verdict_res_fine_mm"] == 0.30
    assert out["expected_shift_pct"][0] == pytest.approx(0.4 * 1.2 / 23.8 * 100, abs=0.01)
