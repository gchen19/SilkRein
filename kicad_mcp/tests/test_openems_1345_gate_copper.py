"""Issue SR-1345 — the SR-767 gate grades real copper, not PEC.

The conductor half of the SR-1182 argument. `RECIPE_DEFAULTS` carried
`loss_tangent: "stackup"` since SR-1182 but no conductivity key, so every verdict
on record was graded with PEC copper although `simulate_ports` has taken
`copper_conductivity_s_per_m` since SR-1181 (PR SR-1308).

Measured on SR-744's 915 MHz fold (design/openems_1181_conductor_loss_2026-08-30.md):
PEC → σ = 5.8e7 moves the graded in-band |S11| 0.08 dB in the SAME direction
as the substrate (R walks toward the port, 38.87 → 40.50 Ω) and η_rad 3.85
points, for no solve-time cost. Unlike tan δ a stackup declares copper
THICKNESS, not σ, so the default is a constant rather than a `"stackup"`
sentinel.

Three things this pins:

* the default is present, forwarded to the solve, and overridable (`None` is a
  deliberate PEC run);
* the sidecar records which conductor the verdict was measured on, in the same
  two keys the IFA rig writes;
* a recorded verdict on the OTHER conductor model reads `stale` — in both
  directions, and for a different σ — with a reason naming both values.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.openems.antenna_gate import (
    DEFAULT_COPPER_CONDUCTIVITY_S_PER_M,
    RECIPE_DEFAULTS,
    _conductor_caveat,
    _conductor_sigma,
    _loss_model_stale,
    _with_conductor_model,
    check_antenna_verdicts,
    pcb_sha256,
    recipe_for,
    write_verdict_sidecar,
)
from tests.util.rebind import rebind_everywhere

REPO = Path(__file__).resolve().parents[2]
COUPON = (REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
          / "microstrip_50ohm.kicad_pcb")          # declares tan δ 0.02
SIGMA = 5.8e7
F0 = 2.45e9
BLE = [2.400e9, 2.4835e9]


# --- the default: present, forwarded, overridable ---------------------------

def test_the_gate_defaults_to_annealed_copper():
    assert RECIPE_DEFAULTS["copper_conductivity_s_per_m"] == SIGMA
    assert DEFAULT_COPPER_CONDUCTIVITY_S_PER_M == SIGMA
    # …and the substrate default is untouched by it (SR-1182).
    assert RECIPE_DEFAULTS["loss_tangent"] == "stackup"
    assert recipe_for(915e6)["copper_conductivity_s_per_m"] == SIGMA
    # An explicit σ wins over the default…
    assert recipe_for(915e6, copper_conductivity_s_per_m=4.1e7)[
        "copper_conductivity_s_per_m"] == 4.1e7
    # …and a deliberate PEC run is one keyword away.
    assert recipe_for(915e6, copper_conductivity_s_per_m=None)[
        "copper_conductivity_s_per_m"] is None


def test_the_mcp_tool_pins_the_same_defaults_as_the_recipe():
    """The tool signature carries its own literals (FastMCP reads them for
    the schema), so the seam and the library can drift — pin them together."""
    from kicad_mcp.openems.server import openems_antenna_gate
    params = inspect.signature(openems_antenna_gate).parameters
    assert params["copper_conductivity_s_per_m"].default == (
        RECIPE_DEFAULTS["copper_conductivity_s_per_m"])
    assert params["loss_tangent"].default == RECIPE_DEFAULTS["loss_tangent"]
    assert params["dielectric_model"].default == (
        RECIPE_DEFAULTS["dielectric_model"])


def _series(f_res, r, q=8.0):
    def z(f):
        x = q * r * (f / f_res - f_res / f)
        return complex(r, x)
    return z


def _sweep_result(z_of, f0, loss_model=None):
    f = np.linspace(0.55 * f0, 1.45 * f0, 401)
    z = np.array([z_of(x) for x in f])
    out = {"ok": True, "z_in_freq_ohm": {"freq_hz": list(f),
                                         "re": list(z.real),
                                         "im": list(z.imag)},
           "engine_health": {"parsed": True, "verdict": "decayed", "healthy": True},
           "timestep_budget": None, "mesh": {"estimated_cells": 1},
           "warnings": [], "sim_path": "/x"}
    if loss_model is not None:
        out["loss_model"] = loss_model
    return out


def _run_gate(monkeypatch, tmp_path, *, sim_loss_model, **recipe):
    """Drive `antenna_gate` against a mocked solve; return (kwargs, verdict)."""
    from kicad_mcp.openems import antenna_gate as ag
    from kicad_mcp.openems import run as run_mod
    pcb = tmp_path / "tag.kicad_pcb"
    pcb.write_text("(kicad_pcb (version 20241229))\n")
    seen: dict = {}

    def fake(*a, **k):
        seen.update(k)
        return _sweep_result(_series(F0, 50.0), F0, loss_model=sim_loss_model)
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports", fake)
    port = {"at": [1.0, 1.0], "width_mm": 0.5, "axis": "x"}
    r = ag.antenna_gate(pcb, antenna_ref="E1", f0_hz=F0, band_hz=BLE,
                        port=port, write_verdict=True, **recipe)
    return seen, r


def test_the_gate_forwards_sigma_to_the_solve_and_records_what_it_drew(
        monkeypatch, tmp_path):
    # What `export_to_csxcad` reports for a lossy-copper run.
    drawn = {"copper": "ConductingSheet", "copper_conductivity_s_per_m": SIGMA,
             "loss_tangent": 0.02, "lossless": False}
    seen, r = _run_gate(monkeypatch, tmp_path, sim_loss_model=drawn)
    assert seen["copper_conductivity_s_per_m"] == SIGMA
    assert seen["loss_tangent"] == "stackup"          # the SR-1182 half, untouched
    assert r["passed"] is True
    lm = r["loss_model"]
    assert lm["copper_conductivity_s_per_m"] == SIGMA
    assert lm["pec_conductor"] is False
    assert lm["loss_tangent"] == 0.02                 # substrate block kept
    assert any("sigma 5.8e+07" in c and "SR-1345" not in c for c in r["caveats"]), r["caveats"]
    # …and the sidecar carries it, which is what the stale check reads.
    doc = json.loads(next(tmp_path.glob("*antenna_verdict.json")).read_text())
    rec = doc["antennas"]["E1"]["loss_model"]
    assert rec["copper_conductivity_s_per_m"] == SIGMA
    assert rec["pec_conductor"] is False


def test_an_explicit_none_is_a_pec_run_and_is_recorded_as_one(
        monkeypatch, tmp_path):
    drawn = {"copper": "PEC", "copper_conductivity_s_per_m": None,
             "loss_tangent": 0.02}
    seen, r = _run_gate(monkeypatch, tmp_path, sim_loss_model=drawn,
                        copper_conductivity_s_per_m=None)
    assert seen["copper_conductivity_s_per_m"] is None
    assert r["recipe"]["copper_conductivity_s_per_m"] is None
    lm = r["loss_model"]
    assert lm["pec_conductor"] is True
    assert lm["copper_conductivity_s_per_m"] is None
    pec = [c for c in r["caveats"] if "PEC copper" in c]
    assert pec and "UPPER BOUND" in pec[0] and "0.08 dB" in pec[0], r["caveats"]


def test_the_conductor_model_is_read_off_the_solve_not_the_request(
        monkeypatch, tmp_path):
    """The recipe asked for σ, the export says it drew PEC (a stackup with no
    copper, say): the sidecar must record what was DRAWN."""
    drawn = {"copper": "PEC", "copper_conductivity_s_per_m": SIGMA}
    _, r = _run_gate(monkeypatch, tmp_path, sim_loss_model=drawn)
    assert r["loss_model"]["pec_conductor"] is True
    assert r["loss_model"]["copper_conductivity_s_per_m"] is None
    # Only a solver that reported no conductor key at all falls back to the
    # request — the pre-SR-1345 mocked shape.
    _, r2 = _run_gate(monkeypatch, tmp_path, sim_loss_model={"loss_tangent": 0.02})
    assert r2["loss_model"]["copper_conductivity_s_per_m"] == SIGMA
    assert r2["loss_model"]["pec_conductor"] is False


def test_conductor_sigma_reads_both_sidecar_shapes():
    # export_to_csxcad / simulate_ports shape
    assert _conductor_sigma({"copper": "ConductingSheet",
                             "copper_conductivity_s_per_m": SIGMA}) == SIGMA
    assert _conductor_sigma({"copper": "PEC",
                             "copper_conductivity_s_per_m": None}) is None
    # simulate_ifa shape
    assert _conductor_sigma({"pec_conductor": False,
                             "copper_conductivity_s_per_m": 4.1e7}) == 4.1e7
    assert _conductor_sigma({"pec_conductor": True}) is None
    # a block with no conductor key at all — every verdict before SR-1345 — was PEC
    assert _conductor_sigma({"loss_tangent": 0.02}) is None
    assert _conductor_sigma({}) is None
    assert _conductor_sigma(None) is None
    # an explicit 0 is PEC too
    assert _conductor_sigma({"copper_conductivity_s_per_m": 0}) is None
    assert _with_conductor_model(None, {"copper_conductivity_s_per_m": SIGMA}) == {
        "copper_conductivity_s_per_m": SIGMA, "pec_conductor": False}
    assert "PEC" in _conductor_caveat({}) and "sigma" in _conductor_caveat(
        {"copper_conductivity_s_per_m": SIGMA})


# --- a recipe change no longer hides behind the board SHA (conductor side) --

def test_a_pec_verdict_is_stale_against_todays_copper_default():
    current = {"loss_model": {"loss_tangent": 0.02,
                              "copper_conductivity_s_per_m": SIGMA}}
    assert _loss_model_stale(current, 0.02) is None
    # PEC recorded (explicitly, or by predating the key) vs σ now.
    for pec in ({"loss_model": {"loss_tangent": 0.02, "copper": "PEC",
                                "copper_conductivity_s_per_m": None}},
                {"loss_model": {"loss_tangent": 0.02, "pec_conductor": True}},
                {"loss_model": {"loss_tangent": 0.02}}):
        why = _loss_model_stale(pec, 0.02)
        assert why and "PEC" in why and "5.8e+07" in why and "SR-1345" not in why, why
    # σ recorded vs PEC now (the caller asked for a PEC gate).
    why = _loss_model_stale(current, 0.02, copper_conductivity_s_per_m=None)
    assert why and "5.8e+07" in why and "PEC" in why, why
    # A different σ is stale, and the reason names both.
    why = _loss_model_stale(current, 0.02, copper_conductivity_s_per_m=4.1e7)
    assert why and "5.8e+07" in why and "4.1e+07" in why, why
    # A JSON round trip is not a change.
    assert _loss_model_stale(
        {"loss_model": {"loss_tangent": 0.02,
                        "copper_conductivity_s_per_m": SIGMA * (1 + 1e-9)}},
        0.02) is None
    # PEC recorded and PEC asked for agree.
    assert _loss_model_stale({"loss_model": {"loss_tangent": 0.02}}, 0.02,
                             copper_conductivity_s_per_m=None) is None


def test_the_stale_rule_follows_the_recipe_default_not_a_copy(monkeypatch):
    """Resolved at call time from RECIPE_DEFAULTS — the rule and the recipe
    cannot drift apart."""
    monkeypatch.setitem(RECIPE_DEFAULTS, "copper_conductivity_s_per_m", None)
    assert _loss_model_stale({"loss_model": {"loss_tangent": 0.02}}, 0.02) is None
    assert _loss_model_stale({"loss_model": {
        "loss_tangent": 0.02, "copper_conductivity_s_per_m": SIGMA}}, 0.02)


def test_the_substrate_reason_wins_when_both_halves_are_stale():
    """Every pre-SR-1345 verdict on a laminate board is stale twice over; the
    reason reported is the larger term (0.61 dB vs 0.08 dB)."""
    why = _loss_model_stale({"loss_model": {}}, 0.02)
    assert why and "SR-1182" not in why and "LOSSLESS" in why, why


def test_check_antenna_verdicts_reports_the_conductor_staleness(tmp_path):
    """End to end through the sidecar: a stored PEC PASS must not read as
    `passed`, must warn rather than block fab, and goes current when
    re-recorded on today's copper."""
    board = tmp_path / "ant.kicad_pcb"
    board.write_text(COUPON.read_text())          # declares tan δ 0.02
    report = {
        "antenna_ref": "AE1", "f0_hz": 915e6, "pcb_sha256": pcb_sha256(board),
        "passed": True, "stage": "verdict",
        "s11": {"in_band_max_db": -6.05}, "resonance": {"detuning_pct": 0.3},
        # laminate current (SR-1182), copper PEC — the pre-SR-1345 record
        "loss_model": {"loss_tangent": 0.02, "lossless": False},
    }
    write_verdict_sidecar(board, report)
    out = check_antenna_verdicts(board, [{"ref": "AE1", "f0_hz": 915e6}])
    row = out["antennas"][0]
    assert row["status"] == "stale", row
    assert "PEC" in row["detail"] and "5.8e+07" in row["detail"]
    assert "SR-1345" not in row["detail"]
    assert out["ok"] is False
    # Blast radius, pinned as SR-1182 did: warn, do not refuse.
    assert any("stale" in w for w in out["warnings"]), out["warnings"]
    assert out["errors"] == []

    report["loss_model"] = {"loss_tangent": 0.02, "lossless": False,
                            "copper_conductivity_s_per_m": SIGMA,
                            "pec_conductor": False}
    write_verdict_sidecar(board, report)
    row2 = check_antenna_verdicts(board, [{"ref": "AE1", "f0_hz": 915e6}])["antennas"][0]
    assert row2["status"] == "passed", row2


def test_sidecar_keeps_the_conductor_model(tmp_path):
    """The staleness check can only work if the sidecar stores what it needs."""
    board = tmp_path / "ant.kicad_pcb"
    board.write_text(COUPON.read_text())
    write_verdict_sidecar(board, {
        "antenna_ref": "AE1", "f0_hz": 915e6, "passed": True,
        "loss_model": {"loss_tangent": 0.02, "lossless": False,
                       "copper_conductivity_s_per_m": SIGMA,
                       "pec_conductor": False},
    })
    doc = json.loads(next(tmp_path.glob("*antenna_verdict.json")).read_text())
    lm = doc["antennas"]["AE1"]["loss_model"]
    assert lm["copper_conductivity_s_per_m"] == pytest.approx(SIGMA)
    assert lm["pec_conductor"] is False
