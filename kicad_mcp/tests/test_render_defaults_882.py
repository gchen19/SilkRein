"""Tests for distinct default render filenames (#882)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from silkrein.core import rendering
from silkrein.server.tools import authoring


class _FakeCli:
    def export_sch_pdf(self, sch, pdf_path, **kw):
        Path(pdf_path).write_bytes(b"%PDF-1.4\n")
        return SimpleNamespace(ok=True, stderr="")


def _fake_run(cmd, **kw):
    prefix = cmd[-1]
    Path(prefix + "-1.png").write_bytes(b"\x89PNG\r\n")
    return SimpleNamespace(returncode=0, stdout="", stderr="")


class _FakePlotter:
    def __init__(self, pcb, workdir, **kw):
        self.pcb, self.workdir = pcb, workdir
        self.cli = _FakeCli()

    def emit(self, layers, out, *, border):
        Path(out).write_bytes(b"\x89PNG\r\n")
        return {"ok": True}


def test_schematic_and_pcb_defaults_do_not_collide(tmp_path, monkeypatch):
    sch = tmp_path / "project.kicad_sch"
    pcb = tmp_path / "project.kicad_pcb"
    sch.write_text("(kicad_sch (version 20241229))", encoding="utf-8")
    pcb.write_text("(kicad_pcb (version 20241229))", encoding="utf-8")

    monkeypatch.setattr(rendering, "_require_pdftoppm", lambda: "pdftoppm")
    monkeypatch.setattr(rendering, "KiCadCli", _FakeCli)
    monkeypatch.setattr(rendering.subprocess, "run", _fake_run)
    rs = rendering.render_schematic(sch)
    assert rs["ok"] and rs["png_path"] == str(tmp_path / "project.sch.png")

    monkeypatch.setattr(rendering, "_PcbPlotter", _FakePlotter)
    rp = rendering.render_pcb(pcb)
    assert rp["ok"] and rp["png_path"] == str(tmp_path / "project.pcb.png")

    assert (tmp_path / "project.sch.png").is_file()
    assert (tmp_path / "project.pcb.png").is_file()


def test_tool_descriptions_name_the_defaults():
    assert ".sch.png" in authoring.render_schematic.__doc__
    assert ".pcb.png" in authoring.render_pcb.__doc__
