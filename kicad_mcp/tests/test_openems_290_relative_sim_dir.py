"""Issue #290 — ``run_cavity_point(sim_dir=…)`` crashed on a relative path.

``openEMS.FDTD.Run`` chdirs into ``sim_path`` and then checks
``Path(os.getcwd()).resolve() == Path(sim_path).resolve()``. A relative
``sim_path`` is resolved *from inside itself* by then, so it names
``<dir>/<dir>`` and the binding raises "Current working directory is different
from `sim_path`". The fix makes the path absolute before ``Run`` (in
``engine_call``, the one funnel every ``Run`` goes through) and in the
``@manages_sim_workdir`` wrapper (so the result's ``sim_path`` does not depend
on the caller's CWD).

No solver runs here: ``_BindingFDTD`` copies the binding's chdir and its check
line for line, which is the whole of the failure.
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from silkroute.em.openems import cavity, health, run
from silkroute.em.openems.workdir import manages_sim_workdir

#: The binding's message (openEMS.pyx, ``FDTD.Run``), shortened.
_BINDING_ERROR = "Current working directory is different from `sim_path`."


class _BindingFDTD:
    """``openEMS.openEMS`` as far as ``Run``'s path handling goes (openEMS.pyx:
    mkdir if missing, ``chdir``, then the cwd-vs-sim_path check)."""

    def __init__(self):
        self.ran_in: list[str] = []

    def Run(self, sim_path, cleanup=False, **kw):  # the binding's own name
        if not os.path.exists(sim_path):
            os.mkdir(sim_path)
        os.chdir(sim_path)
        if Path(os.getcwd()).resolve() != Path(sim_path).resolve():
            raise RuntimeError(_BINDING_ERROR)
        Path("fields.dump").write_text("x")   # an artefact, relative to cwd
        self.ran_in.append(os.getcwd())


def test_the_fake_reproduces_the_binding_failure(tmp_path, monkeypatch):
    """Guard on the guard: the stand-in raises on a relative path exactly as
    the real binding did, so the tests below can only pass because of the fix."""
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match="different from `sim_path`"):
        _BindingFDTD().Run("rel_dir")


def test_engine_call_runs_in_a_relative_sim_path_and_restores_cwd(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fake = _BindingFDTD()
    health.engine_call(fake, "runs/cavity", verbose=0)
    assert os.getcwd() == str(tmp_path)
    assert fake.ran_in == [str(tmp_path / "runs" / "cavity")]
    assert (tmp_path / "runs" / "cavity" / "fields.dump").is_file()


def test_explicit_relative_sim_dir_reaches_the_body_absolute(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seen = {}

    @manages_sim_workdir("kicad_mcp_test_290_")
    def solve(*, sim_dir=None):
        seen["sim_dir"] = sim_dir
        return {"ok": True, "sim_path": sim_dir}

    res = solve(sim_dir="keep/me")
    assert seen["sim_dir"] == str(tmp_path / "keep" / "me")
    assert res["sim_path"] == str(tmp_path / "keep" / "me")
    assert res["sim_dir_kept"] is True


def test_run_cavity_point_honours_a_relative_sim_dir(tmp_path, monkeypatch):
    """The issue's call: the run happens in the caller's ``sim_dir``, its
    artefacts stay there, the result points at it, and the CWD is restored."""
    monkeypatch.chdir(tmp_path)
    fake = _BindingFDTD()
    freq = np.linspace(1e8, 4e9, 401)
    # One resonance at 2 GHz: a parallel-RLC |Z| peak.
    w, w0, q = 2 * np.pi * freq, 2 * np.pi * 2e9, 40.0
    z = 1.0 / (1.0 / 50.0 + 1j * q / 50.0 * (w / w0 - w0 / w))

    @manages_sim_workdir("kicad_mcp_openems_ports_")
    def fake_simulate_ports(pcb_path, ports, *, sim_dir=None, **kw):
        health.engine_call(fake, sim_dir, verbose=0)
        return {"ok": True, "sim_path": sim_dir,
                "z_in_freq_ohm": {"freq_hz": freq.tolist(),
                                  "re": z.real.tolist(),
                                  "im": z.imag.tolist()}}

    monkeypatch.setattr(run, "simulate_ports", fake_simulate_ports)
    res = cavity.run_cavity_point("board.kicad_pcb", port_at_mm=(10, 12),
                                  sim_dir="cavity_run", n_peaks=1)
    want = tmp_path / "cavity_run"
    assert res["ok"], res
    assert res["sim_path"] == str(want)
    assert res["result"]["sim_dir_kept"] is True
    assert fake.ran_in == [str(want)]
    assert (want / "fields.dump").is_file()
    assert os.getcwd() == str(tmp_path)
    assert abs(res["peak_freqs_hz"][0] - 2e9) < 2e7
