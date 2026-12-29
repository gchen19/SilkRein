"""Subprocess timeout hardening (GitHub SR-238, server reliability).

The single stdio MCP server can only run one thing at a time, so a wedged
external process (kicad-cli, pdftoppm, sips) with no timeout freezes the whole
server indefinitely. These tests assert:

* the ``kicad-cli`` wrapper and the render/crop helpers pass a ``timeout=`` and
  cap it via constant / env override;
* a ``subprocess.TimeoutExpired`` is mapped onto the caller's normal structured
  error shape (``CliResult`` / ``{"ok": False, ...}``) rather than escaping raw;
* the documented bytes-under-``text=True`` quirk is decoded, not concatenated —
  the exception carries ``bytes`` streams and the wrappers must not ``TypeError``.

Fast / default-selected: pure monkeypatch, no external binaries required.
"""
from __future__ import annotations

import subprocess

import pytest

import kicad_mcp.cli as cli_mod
import kicad_mcp.rendering as rendering
from kicad_mcp.cli import KiCadCli


def _raise_timeout(cmd, timeout, **_kwargs):
    """Stand-in for subprocess.run that always times out.

    Crucially ``output`` / ``stderr`` are ``bytes`` — that is exactly how
    ``TimeoutExpired`` surfaces them even under ``text=True`` (Python quirk),
    and the whole point of the decode path under test.
    """
    raise subprocess.TimeoutExpired(
        cmd=cmd,
        timeout=timeout,
        output=b"partial stdout bytes \xff",
        stderr=b"partial stderr bytes \xff",
    )


# --- constants / env override -------------------------------------------------

def test_cli_timeout_constant_default():
    assert cli_mod._CLI_TIMEOUT_S == 600.0
    assert cli_mod._cli_timeout_s() == 600.0


def test_cli_timeout_env_override(monkeypatch):
    monkeypatch.setenv("KICAD_MCP_CLI_TIMEOUT_S", "42")
    assert cli_mod._cli_timeout_s() == 42.0


def test_cli_timeout_env_bad_value_falls_back(monkeypatch):
    monkeypatch.setenv("KICAD_MCP_CLI_TIMEOUT_S", "not-a-number")
    assert cli_mod._cli_timeout_s() == 600.0


def test_render_timeout_constant():
    assert rendering._RENDER_TIMEOUT_S == 180.0


def test_cli_run_passes_timeout(monkeypatch):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured.update(kwargs)
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(cli_mod.subprocess, "run", fake_run)
    KiCadCli(binary="/bin/true")._run("version")
    assert captured.get("timeout") == 600.0


# --- CliResult timeout mapping ------------------------------------------------

def test_cli_run_maps_timeout_to_cliresult(monkeypatch):
    monkeypatch.setattr(cli_mod.subprocess, "run", _raise_timeout)
    res = KiCadCli(binary="/bin/true")._run("drc", "board.kicad_pcb")

    # Structured, not a raised TimeoutExpired.
    assert not res.ok
    assert res.returncode != 0
    assert "timed out" in res.stderr
    # bytes decoded, not raw repr; no TypeError reached us.
    assert "partial stderr bytes" in res.stderr
    assert isinstance(res.stdout, str)


# --- rendering helpers timeout mapping ---------------------------------------

def test_render_schematic_pdftoppm_timeout(monkeypatch, tmp_path):
    sch = tmp_path / "x.kicad_sch"
    sch.write_text("(kicad_sch)")

    monkeypatch.setattr(rendering, "_require_pdftoppm", lambda: ["/usr/bin/pdftoppm"])

    class _FakeCli:
        def __init__(self, *a, **k):
            pass

        def export_sch_pdf(self, sch, pdf_path, *a, **k):
            pdf_path.write_bytes(b"%PDF-1.4")
            return cli_mod.CliResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(rendering, "KiCadCli", _FakeCli)
    monkeypatch.setattr(rendering.subprocess, "run", _raise_timeout)

    out = rendering.render_schematic(sch, tmp_path / "out.png")
    assert out["ok"] is False
    assert "timed out" in out["reason"]
    assert "partial stderr bytes" in out["reason"]  # bytes decoded cleanly


def test_render_pcb_pdftoppm_timeout(monkeypatch, tmp_path):
    pcb = tmp_path / "x.kicad_pcb"
    pcb.write_text("(kicad_pcb)")

    monkeypatch.setattr(rendering, "_require_pdftoppm", lambda: ["/usr/bin/pdftoppm"])

    class _FakeCli:
        def __init__(self, *a, **k):
            pass

        def export_pcb_pdf(self, pcb, pdf_path, *a, **k):
            pdf_path.write_bytes(b"%PDF-1.4")
            return cli_mod.CliResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(rendering, "KiCadCli", _FakeCli)
    monkeypatch.setattr(rendering.subprocess, "run", _raise_timeout)

    out = rendering.render_pcb(pcb, tmp_path / "out.png")
    assert out["ok"] is False
    assert "timed out" in out["reason"]
    assert "partial stderr bytes" in out["reason"]


def test_crop_png_sips_timeout(monkeypatch, tmp_path):
    # Force the sips branch: no Pillow, sips present.
    monkeypatch.setattr(rendering.shutil, "which", lambda name: "/usr/bin/sips")
    monkeypatch.setitem(
        __import__("sys").modules, "PIL", None  # make `from PIL import Image` raise
    )
    monkeypatch.setattr(rendering.subprocess, "run", _raise_timeout)

    src = tmp_path / "src.png"
    src.write_bytes(b"\x89PNG\r\n\x1a\n")
    out = rendering._crop_png(src, tmp_path / "dst.png", (0, 0, 10, 10))
    assert out["ok"] is False
    assert "timed out" in out["reason"]
    assert "partial stderr bytes" in out["reason"]
