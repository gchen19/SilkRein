"""#882 — with no ``out_png``, a sheet and its board render to two files.

A project's ``.kicad_sch`` and ``.kicad_pcb`` share a stem. Both tools used to
default to ``<stem>.png``, so the second picture replaced the first and neither
result said so. The renders here are real (kicad-cli + a PDF renderer).
"""
from __future__ import annotations

import inspect
import shutil
from pathlib import Path

import pytest
from silkrein.core import pdf_png, rendering
from silkrein.server.tools import authoring

_PROJECT = (Path(__file__).resolve().parents[2]
            / "evals/fixtures/planted_defects/buck_5v_2a/project")

_needs_render = pytest.mark.skipif(
    shutil.which("kicad-cli") is None or pdf_png.command() is None,
    reason="needs kicad-cli and a PDF renderer")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    dst = tmp_path / "project"
    shutil.copytree(_PROJECT, dst)
    return dst


@_needs_render
@pytest.mark.parametrize("sheet_first", [True, False])
def test_sheet_and_board_leave_two_pictures(project: Path, sheet_first: bool):
    def sheet():
        return authoring.render_schematic(str(project / "buck_5v.kicad_sch"), dpi=50)

    def board():
        return authoring.render_pcb(str(project / "buck_5v.kicad_pcb"), dpi=50)

    first, second = (sheet, board) if sheet_first else (board, sheet)
    r1 = first()
    assert r1["ok"], r1
    before = Path(r1["png_path"]).read_bytes()
    r2 = second()
    assert r2["ok"], r2

    assert Path(r1["png_path"]).read_bytes() == before
    assert Path(r2["png_path"]).read_bytes() != before
    assert {p.name for p in project.glob("*.png")} == {
        "buck_5v.sch.png", "buck_5v.pcb.png"}
    assert {Path(r["png_path"]).name for r in (r1, r2)} == {
        "buck_5v.sch.png", "buck_5v.pcb.png"}


@_needs_render
def test_per_layer_siblings_follow_the_default_name(project: Path):
    r = authoring.render_pcb(str(project / "buck_5v.kicad_pcb"), dpi=50, per_layer=True)
    assert r["ok"], r
    assert Path(r["layers"]["F.Cu"]).name == "buck_5v.pcb_F_Cu.png"
    assert all(Path(p).is_file() for p in r["layers"].values())


@_needs_render
def test_an_explicit_out_png_is_used_as_given(project: Path, tmp_path: Path):
    out = tmp_path / "mine.png"
    r = authoring.render_schematic(str(project / "buck_5v.kicad_sch"), str(out), dpi=50)
    assert r["ok"], r
    assert r["png_path"] == str(out.resolve())
    assert not list(project.glob("*.png"))


@pytest.mark.parametrize("module", [authoring, rendering])
@pytest.mark.parametrize(("tool", "name"), [
    ("render_schematic", "<sch_stem>.sch.png"),
    ("render_pcb", "<pcb_stem>.pcb.png"),
])
def test_the_description_names_the_default_file(module, tool: str, name: str):
    assert name in inspect.getdoc(getattr(module, tool))
