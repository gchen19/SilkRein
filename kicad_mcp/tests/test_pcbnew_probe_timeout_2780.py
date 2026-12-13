"""SR-2780 — a slow pcbnew probe must not read as "KiCad not installed".

``find_kicad_python`` probed each candidate with a 5 s timeout and folded a
timeout into "no pcbnew", so on a loaded box autoroute raised
``FileNotFoundError: Could not locate a Python with the pcbnew SWIG module``.
These tests mock ``subprocess.run``; no real KiCad or load is needed.
"""
from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import dsn, pcbnew_probe

FAKE_PY = "/fake/kicad/python3"


@pytest.fixture
def one_candidate(monkeypatch):
    """Exactly one candidate interpreter, no env override, empty cache."""
    monkeypatch.delenv("KICAD_BUNDLED_PYTHON", raising=False)
    monkeypatch.delenv(pcbnew_probe.PROBE_TIMEOUT_ENV, raising=False)
    monkeypatch.setattr(dsn, "_DEFAULT_MAC_PYTHON", "/nonexistent/mac/python3")
    monkeypatch.setattr(dsn, "_DEFAULT_LINUX_PYTHONS", (FAKE_PY,))
    monkeypatch.setattr(dsn.shutil, "which", lambda _name: None)
    real_exists = dsn.Path.exists
    monkeypatch.setattr(
        dsn.Path, "exists",
        lambda self: str(self) == FAKE_PY or (
            not str(self).startswith("/nonexistent") and real_exists(self)),
    )
    monkeypatch.setattr(pcbnew_probe, "_OK_CACHE", {})


def _slow_import(seconds: float, calls: list):
    """subprocess.run stand-in: `import pcbnew` takes *seconds* to finish."""
    def run(cmd, **kw):
        calls.append(kw.get("timeout"))
        if kw.get("timeout") is not None and kw["timeout"] < seconds:
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        return SimpleNamespace(returncode=0, stdout="10.0.1\n", stderr="")
    return run


def test_import_slower_than_5s_still_finds_kicad(one_candidate, monkeypatch):
    calls: list = []
    monkeypatch.setattr(pcbnew_probe.subprocess, "run", _slow_import(8.0, calls))
    assert dsn.find_kicad_python() == FAKE_PY


def test_successful_probe_is_cached(one_candidate, monkeypatch):
    calls: list = []
    monkeypatch.setattr(pcbnew_probe.subprocess, "run", _slow_import(0.0, calls))
    dsn.find_kicad_python()
    dsn.find_kicad_python()
    assert len(calls) == 1


def test_timeout_is_retried_with_a_longer_budget(one_candidate, monkeypatch):
    monkeypatch.setenv(pcbnew_probe.PROBE_TIMEOUT_ENV, "2")
    calls: list = []
    monkeypatch.setattr(pcbnew_probe.subprocess, "run", _slow_import(4.0, calls))
    assert dsn.find_kicad_python() == FAKE_PY
    assert calls == [2.0, 2.0 * pcbnew_probe.RETRY_FACTOR]


def test_a_probe_that_always_times_out_says_so(one_candidate, monkeypatch):
    calls: list = []
    monkeypatch.setattr(pcbnew_probe.subprocess, "run", _slow_import(1e9, calls))
    with pytest.raises(pcbnew_probe.PcbnewProbeTimeout) as ei:
        dsn.find_kicad_python()
    msg = str(ei.value)
    assert "Timed out" in msg and FAKE_PY in msg
    assert "Could not locate" not in msg
    # Still caught by every existing `except FileNotFoundError` skip path.
    assert isinstance(ei.value, FileNotFoundError)
    assert isinstance(ei.value, TimeoutError)
    assert len(calls) == 2


def test_a_genuinely_missing_pcbnew_is_still_reported_missing(
        one_candidate, monkeypatch):
    def run(cmd, **kw):
        return SimpleNamespace(returncode=1, stdout="",
                               stderr="ModuleNotFoundError: pcbnew")
    monkeypatch.setattr(pcbnew_probe.subprocess, "run", run)
    with pytest.raises(FileNotFoundError) as ei:
        dsn.find_kicad_python()
    assert not isinstance(ei.value, TimeoutError)
    assert "Could not locate" in str(ei.value)


@pytest.mark.parametrize("raw, want", [
    ("", pcbnew_probe.DEFAULT_PROBE_TIMEOUT_S),
    ("90", 90.0),
    ("junk", pcbnew_probe.DEFAULT_PROBE_TIMEOUT_S),
    ("-1", pcbnew_probe.DEFAULT_PROBE_TIMEOUT_S),
])
def test_probe_timeout_env(monkeypatch, raw, want):
    monkeypatch.setenv(pcbnew_probe.PROBE_TIMEOUT_ENV, raw)
    assert pcbnew_probe.probe_timeout_s() == want
