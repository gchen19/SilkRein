"""Tests for ``kicad-cli`` binary discovery (``kicad_mcp.cli``).

Most tests are OS-independent: the ``_windows_fallback_paths`` tests fake an
install tree under ``tmp_path`` and call the resolver directly, so they
exercise the Windows-enumeration logic on the Linux CI box too.

Two tests must force the resolver's ``os.name == "nt"`` dispatch branch. They
monkeypatch ``os.name = "nt"``, which also makes ``pathlib.Path()`` dispatch to
``WindowsPath`` — un-instantiable on a POSIX host (``NotImplementedError``). So
they're marked ``skipif(os.name != "nt")`` and run for real only on the native
Windows smoke workflow (``.github/workflows/ci-windows.yml``), which runs this
file on every PR and push to main.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from kicad_mcp import cli
from kicad_mcp.cli import (
    _version_sort_key,
    _windows_fallback_paths,
    find_kicad_cli,
)


def _make_win_install(root: Path, version: str) -> Path:
    """Create a fake ``<root>/KiCad/<version>/bin/kicad-cli.exe`` and return it."""
    exe = root / "KiCad" / version / "bin" / "kicad-cli.exe"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("")  # contents irrelevant; only is_file() matters
    return exe


def _isolate_win_env(monkeypatch, program_files: Path) -> None:
    """Point the Windows install-root env vars at ``program_files`` and clear
    the rest so a real KiCad install on the dev box can't leak into the test."""
    monkeypatch.setenv("ProgramFiles", str(program_files))
    for var in ("ProgramFiles(x86)", "ProgramW6432", "LocalAppData"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv("KICAD_BIN", raising=False)


def test_version_sort_key_orders_newest_first():
    paths = [
        Path("/x/KiCad/9.0/bin/kicad-cli.exe"),
        Path("/x/KiCad/10.0/bin/kicad-cli.exe"),
        Path("/x/KiCad/7.0/bin/kicad-cli.exe"),
    ]
    ordered = sorted(paths, key=_version_sort_key, reverse=True)
    assert [p.parent.parent.name for p in ordered] == ["10.0", "9.0", "7.0"]


def test_windows_fallback_picks_newest_version(tmp_path, monkeypatch):
    _isolate_win_env(monkeypatch, tmp_path)
    _make_win_install(tmp_path, "9.0")
    newest = _make_win_install(tmp_path, "10.0")

    found = _windows_fallback_paths()

    assert found  # non-empty
    assert Path(found[0]) == newest  # newest version wins


def test_windows_fallback_generic_patch_version(tmp_path, monkeypatch):
    """The version dir is major.minor, so any 10.0.x patch resolves through the
    same ``10.0`` path — the resolver is not pinned to a specific patch."""
    _isolate_win_env(monkeypatch, tmp_path)
    exe = _make_win_install(tmp_path, "10.0")

    found = _windows_fallback_paths()

    assert Path(found[0]) == exe


def test_windows_fallback_empty_when_no_install(tmp_path, monkeypatch):
    _isolate_win_env(monkeypatch, tmp_path)  # tmp_path has no KiCad/ subtree
    assert _windows_fallback_paths() == []


def test_find_kicad_cli_env_override_wins(tmp_path, monkeypatch):
    fake = tmp_path / "custom-kicad-cli"
    fake.write_text("")
    monkeypatch.setenv("KICAD_BIN", str(fake))
    # Even with something on PATH, the explicit env override takes precedence.
    monkeypatch.setattr(cli.shutil, "which", lambda _name: "/somewhere/kicad-cli")
    assert find_kicad_cli() == str(fake)


@pytest.mark.skipif(
    os.name != "nt",
    reason="forces the os.name=='nt' branch; patching os.name on POSIX makes "
    "pathlib instantiate WindowsPath. Covered natively by the Windows smoke CI.",
)
def test_find_kicad_cli_ignores_nonexistent_env(tmp_path, monkeypatch):
    """A stale ``KICAD_BIN`` pointing at a missing file is skipped; with nothing
    on PATH and no install tree, resolution raises."""
    monkeypatch.setattr(cli.shutil, "which", lambda _name: None)
    # Force the Windows fallback branch at an empty root, regardless of host OS.
    monkeypatch.setattr(os, "name", "nt")
    _isolate_win_env(monkeypatch, tmp_path)  # empty tmp_path, KICAD_BIN cleared
    monkeypatch.setenv("KICAD_BIN", str(tmp_path / "does-not-exist"))
    with pytest.raises(FileNotFoundError):
        find_kicad_cli()


@pytest.mark.skipif(
    os.name != "nt",
    reason="forces the os.name=='nt' branch; patching os.name on POSIX makes "
    "pathlib instantiate WindowsPath. Covered natively by the Windows smoke CI.",
)
def test_find_kicad_cli_windows_branch(tmp_path, monkeypatch):
    exe = _make_win_install(tmp_path, "10.0")
    monkeypatch.setattr(cli.shutil, "which", lambda _name: None)
    # Force the Windows fallback branch regardless of the host OS.
    monkeypatch.setattr(os, "name", "nt")
    _isolate_win_env(monkeypatch, tmp_path)

    assert Path(find_kicad_cli()) == exe


def test_find_kicad_cli_path_wins_over_fallback(monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda _name: "/on/path/kicad-cli")
    monkeypatch.delenv("KICAD_BIN", raising=False)
    assert find_kicad_cli() == "/on/path/kicad-cli"


class _FakeProc:
    def __init__(self):
        self.returncode = 0
        self.stdout = "ok"
        self.stderr = ""


def test_run_retries_transient_launch_oserror(monkeypatch):
    """_run retries the launch on transient OSError (Windows spawn races, e.g.
    WinError 232) and succeeds once the spawn goes through."""
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)  # no real backoff
    calls = {"n": 0}

    def flaky_run(*_a, **_k):
        calls["n"] += 1
        if calls["n"] < 3:  # first two launches fail transiently
            raise OSError(232, "The pipe is being closed")
        return _FakeProc()

    monkeypatch.setattr(cli.subprocess, "run", flaky_run)
    res = cli.KiCadCli(binary="kicad-cli")._run("version")
    assert res.returncode == 0 and res.stdout == "ok"
    assert calls["n"] == 3  # two failures + one success


def test_run_raises_after_exhausting_retries(monkeypatch):
    """A persistent launch OSError is re-raised after the retry budget, not
    swallowed — a genuinely missing/broken binary must still surface."""
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)

    def always_fail(*_a, **_k):
        raise OSError(232, "The pipe is being closed")

    monkeypatch.setattr(cli.subprocess, "run", always_fail)
    with pytest.raises(OSError):
        cli.KiCadCli(binary="kicad-cli")._run("version")
