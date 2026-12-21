"""Issue SR-2197 — ``openems_simulate`` ignored ``n_freq``: the result was
strided to ~60 points whatever was asked (901 over 2.0–6.5 GHz came back as
61 on a 75 MHz grid, too coarse to place a band edge), and
``timestep_budget`` was ``None`` because the MCP tool never set the
excitation multiple that turns the SR-1095 probe on.

The pure part (the S-parameter assembly) is graded without an engine; the
MCP seam is graded with ``simulate_ports`` recorded; the real tool is graded
under the ``openems`` marker.
"""
from __future__ import annotations

import inspect
from pathlib import Path

import numpy as np
import pytest

import kicad_mcp.openems.run as run_facade
import kicad_mcp.openems.server as srv
from kicad_mcp.openems.run_ports import port_s_params
from tests._fdtd_gate_health import assert_run_healthy

REPO = Path(__file__).resolve().parents[2]
MICROSTRIP = REPO / "kicad_mcp" / "examples" / "phase_7c_openems" / "microstrip_50ohm.kicad_pcb"


class _Port:
    def __init__(self, inc, ref):
        self.uf_inc = np.asarray(inc, dtype=complex)
        self.uf_ref = np.asarray(ref, dtype=complex)


@pytest.mark.parametrize("n_freq", [61, 401, 901, 1001])
def test_s_params_carry_every_requested_point(n_freq):
    """The eval's 901 used to come back as 61 (= 901 // 15 + 1)."""
    inc = np.ones(n_freq)
    ref = 0.1 * np.exp(1j * np.linspace(0.0, np.pi, n_freq))     # |S11| = −20 dB
    s_db, s_deg = port_s_params([_Port(inc, ref), _Port(inc, 0.5 * inc)], 0)
    assert len(s_db["S11"]) == len(s_deg["S11"]) == n_freq
    assert len(s_db["S21"]) == n_freq
    assert s_db["S11"] == pytest.approx([-20.0] * n_freq, abs=1e-3)
    assert s_db["S21"] == pytest.approx([-6.021] * n_freq, abs=1e-3)
    assert s_deg["S11"][0] == pytest.approx(0.0, abs=0.01)
    assert abs(s_deg["S11"][-1]) == pytest.approx(180.0, abs=0.01)


def test_the_mcp_tool_forwards_n_freq_and_an_excitation_multiple(monkeypatch):
    calls = []

    def fake(pcb_path, ports, **kw):
        calls.append(kw)
        return {"ok": True}

    monkeypatch.setattr(run_facade, "simulate_ports", fake)
    srv.openems_simulate("x.kicad_pcb", [{"at": [0, 0]}], f_min_hz=2.0e9,
                         f_max_hz=6.5e9, n_freq=901)
    (kw,) = calls
    assert kw["n_freq"] == 901
    # The SR-1095 probe is on by default, as it is on the IFA (3.0) and the
    # gate (4.0) — that is what populates `timestep_budget`.
    assert kw["excitation_multiple"] == 3.0
    params = inspect.signature(srv.openems_simulate).parameters
    assert params["excitation_multiple"].default == 3.0
    srv.openems_simulate("x.kicad_pcb", [{"at": [0, 0]}], excitation_multiple=None)
    assert calls[-1]["excitation_multiple"] is None


def test_the_probe_reads_the_pulse_the_engine_cut_not_the_cut():
    """#430: with nr_timesteps shorter than the pulse the engine cuts the
    pulse to the budget and prints the CUT length as the signal length; the
    probe read 30 000 for a 31 593-step pulse and budgeted 3 × 30 000."""
    from silkroute.em.openems.health import budget_timesteps, parse_excitation_probe

    cut = ("Operator::CalcGaussianPulsExcitation: Requested excitation pusle "
           "would be 31593 timesteps or 1.4324e-09 s long. Cutting to max "
           "number of timesteps!\n"
           "Excitation signal length is: 30000 timesteps (1.36018e-09s)\n")
    p = parse_excitation_probe(cut)
    assert p == {"excite_timesteps": 31593, "excite_seconds": 1.4324e-09,
                 "clipped_to": 30000}
    assert budget_timesteps(30000, p["excite_timesteps"], 3.0)["used"] == 94779
    whole = "Excitation signal length is: 15666 timesteps (7.1e-10s)\n"
    assert parse_excitation_probe(whole) == {
        "excite_timesteps": 15666, "excite_seconds": 7.1e-10, "clipped_to": None}
    assert parse_excitation_probe("") == {
        "excite_timesteps": None, "excite_seconds": None, "clipped_to": None}


def test_the_docstring_says_so():
    doc = srv.openems_simulate.__doc__
    assert "exactly ``n_freq`` points" in doc and "SR-2197" in doc
    assert "timestep_budget" in doc and "excitation_multiple" in doc


@pytest.mark.openems
def test_the_real_sweep_honours_n_freq_and_reports_its_budget():
    """The tool end to end on the 7c microstrip (~10 s): 301 points asked,
    301 delivered, on the grid the span implies, with the budget measured."""
    pytest.importorskip("openEMS")
    r = srv.openems_simulate(
        str(MICROSTRIP), [{"at": [5.0, 5.0], "width_mm": 0.33, "axis": "y"},
                          {"at": [45.0, 5.0], "width_mm": 0.33, "axis": "y"}],
        f_min_hz=1e9, f_max_hz=4e9, n_freq=301, lambda_frac=40,
        nr_timesteps=30000, end_criteria=1e-4)
    assert r["ok"], r.get("error")
    assert_run_healthy(r)                       # #257: grade the run first
    assert r["n_freq"] == 301 and len(r["freq_hz"]) == 301
    assert len(r["s_db"]["S11"]) == len(r["s_db"]["S21"]) == 301
    assert r["f_step_hz"] == pytest.approx(3e9 / 300)
    assert r["timestep_budget"] is not None
    assert r["timestep_budget"]["requested"] == 30000
    # #430: the probe reads the whole pulse (31 593 steps here), not the
    # 30 000 the probe's own budget cut it to, so the run covers it 3×.
    eh = r["engine_health"]
    assert r["timestep_budget"]["excite_timesteps"] == eh["excite_timesteps"]
    assert eh["run_timesteps"] >= 3 * eh["excite_timesteps"]
