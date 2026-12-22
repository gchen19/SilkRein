"""SR-2376 — the gate train re-execs itself once under ``nice 10``.

A gate train is a long batch; dropping its priority keeps an interactive
machine usable. Raising niceness is irreversible in-process, so every case
runs in a fresh interpreter.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[1]
TRAIN = PKG / "scripts" / "sch_gd_gate_train.sh"

pytestmark = pytest.mark.skipif(not hasattr(os, "nice"), reason="POSIX niceness only")


def _clean_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if k not in ("GITHUB_ACTIONS", "SILKREIN_NO_NICE", "_GATE_TRAIN_NICED",
                        "SILKROUTE_NO_NICE")}  # legacy-name
    env.update(extra)
    return env


def _train_dryrun_nice_calls(tmp_path: Path, **env: str) -> list[str]:
    """Run the train's DRYRUN with a PATH shim that logs each ``nice`` call."""
    shim = tmp_path / "bin"
    shim.mkdir()
    log = tmp_path / "nice.log"
    real = subprocess.run(["bash", "-c", "command -v nice"], capture_output=True,
                          text=True, check=True).stdout.strip()
    (shim / "nice").write_text(f'#!/bin/sh\necho "$*" >> "{log}"\nexec "{real}" "$@"\n')
    (shim / "nice").chmod(0o755)
    e = _clean_env(GATE_TRAIN_DRYRUN="1", **env)
    e["PATH"] = f"{shim}{os.pathsep}{e['PATH']}"
    subprocess.run(["bash", str(TRAIN), "smoke"], cwd=PKG, env=e,
                   capture_output=True, text=True, timeout=300, check=False)
    return log.read_text().splitlines() if log.exists() else []


def test_the_gate_train_re_execs_once_under_nice_10(tmp_path):
    calls = _train_dryrun_nice_calls(tmp_path)
    assert len(calls) == 1, calls
    assert calls[0].startswith("-n 10 bash ") and calls[0].endswith(" smoke")


@pytest.mark.parametrize("env", [{"GITHUB_ACTIONS": "true"}, {"SILKREIN_NO_NICE": "1"}])
def test_the_gate_train_under_ci_or_opted_out_is_not_niced(tmp_path, env):
    assert _train_dryrun_nice_calls(tmp_path, **env) == []
