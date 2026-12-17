"""SR-1850 — ``simulate_coupled_lines``' branches the solver-tier tests never take.

The SR-1850 gate (``scratchpad/oe_replay_1850.py``: the openEMS solver recorded once, replayed
after) runs the three ``openems``-marked coupled-line tests and reaches 119 of the function's
123 statements. These pin the other four, and pass on the function before its extraction and
after:

* no openEMS backend → its error dict, before any geometry is read (default tier, no solver);
* a board without a coupled pair → the extractor's error, refused (default tier, no solver);
* a line re-referencing that fails → the line-referenced result is ``None``, the 50 Ω result
  stands (solver tier);
* line metrics that cannot be derived → no line metrics and no re-referencing (solver tier).

The two solver-tier tests reuse ``test_openems_diff``'s board and settings, so under the
gate's replay they hit the same recorded runs.
"""
from __future__ import annotations

import numpy as np
import pytest

from kicad_mcp.openems import run_coupled
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings
from tests.test_openems_diff import COUPLED_LINES

_NO_BACKEND = "openEMS is not installed"
_NO_PAIR = "no coupled pair on this board"
_NO_LINE_DATA = "no line-referenced port data in this binding"
_KW = {"f_max_hz": 10e9, "lambda_frac": 40, "nr_timesteps": 40000, "end_criteria": 1e-4,
       "n_freq": 401, "verbose": 0}


def test_no_backend_returns_its_error_before_reading_the_board(monkeypatch):
    monkeypatch.setattr(run_coupled, "_require_backend",
                        lambda: {"ok": False, "error": _NO_BACKEND})

    def must_not_run(path):
        raise AssertionError(path)             # the geometry must not be read without a backend
    monkeypatch.setattr(run_coupled, "_extract_coupled_lines", must_not_run)
    assert run_coupled.simulate_coupled_lines(COUPLED_LINES) == {
        "ok": False, "error": _NO_BACKEND, "sim_dir_kept": False}


def test_a_board_without_a_coupled_pair_is_refused(monkeypatch):
    monkeypatch.setattr(run_coupled, "_require_backend", lambda: None)

    def no_pair(path):
        raise ValueError(_NO_PAIR)
    monkeypatch.setattr(run_coupled, "_extract_coupled_lines", no_pair)
    assert run_coupled.simulate_coupled_lines(COUPLED_LINES) == {
        "ok": False, "error": _NO_PAIR, "sim_dir_kept": False}


@pytest.mark.openems
@requires_openems_bindings
def test_a_failed_line_re_reference_drops_only_the_line_referenced_result(monkeypatch):
    def singular(*a, **k):
        raise np.linalg.LinAlgError("singular")
    monkeypatch.setattr(run_coupled, "renormalize_sparams", singular)
    r = run_coupled.simulate_coupled_lines(COUPLED_LINES, **_KW)
    assert_run_healthy(r)                       # #257: grade the run first
    assert r["ok"] and r["line"] and r["line"]["z0_ohm"] > 0
    assert r["s4_line_db"] is None and r["line_reference_ohm"] is None
    assert r["validation"]["reciprocal_lt_1dB"]          # the 50-ohm result stands


@pytest.mark.openems
@requires_openems_bindings
def test_underivable_line_metrics_skip_the_re_reference(monkeypatch):
    # the metrics come from the driven port's UN-referenced CalcPort; make exactly that call
    # fail (a binding without the field-derived quantities) — the 50-ohm calls still work
    from openEMS import ports as oe_ports
    real = oe_ports.MSLPort.CalcPort

    def calc(self, sim_path, freq, ref_impedance=None, *a, **k):
        if ref_impedance is None:
            raise RuntimeError(_NO_LINE_DATA)
        return real(self, sim_path, freq, ref_impedance, *a, **k)
    monkeypatch.setattr(oe_ports.MSLPort, "CalcPort", calc)
    r = run_coupled.simulate_coupled_lines(COUPLED_LINES, **_KW)
    assert_run_healthy(r)                       # #257: grade the run first
    assert r["ok"] and r["line"] is None
    assert r["s4_line_db"] is None and r["line_reference_ohm"] is None
