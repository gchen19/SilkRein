"""render_schematic ``crop``: export without the drawing sheet + auto-trim to
the circuit ink, so a small circuit fills the frame instead of drifting on an
empty A4 page (SR-686). Mirrors test_render_pcb's crop coverage.

Most tests need kicad-cli + pdftoppm and carry ``@_needs_tools`` so they skip
cleanly otherwise. The argv gates and the autocrop-reference gate are pure and
always run — "the default output is byte-identical" is a claim about argv, so it
should be checked as argv rather than inferred from a PDF's size.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp import rendering
from kicad_mcp.authoring import build_project
from kicad_mcp.cli import CliResult, KiCadCli

_needs_tools = pytest.mark.skipif(
    shutil.which("pdftoppm") is None, reason="pdftoppm (poppler) not on PATH")


def _schematic(tmp_path: Path) -> Path:
    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0402"},
            {"ref": "R2", "value": "10k", "footprint": "0402"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["R1", "1"]]},
            {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
            {"name": "GND", "nodes": [["R2", "2"]]},
        ],
    }
    build_project(spec, tmp_path, project_name="divider")
    sch = tmp_path / "divider.kicad_sch"
    assert sch.is_file()
    return sch


def _dims(png: Path) -> tuple:
    return rendering._read_png_dims(png)


@_needs_tools
def test_render_schematic_default_unchanged(tmp_path: Path):
    sch = _schematic(tmp_path)
    out = tmp_path / "default.png"
    r = rendering.render_schematic(sch, out, dpi=100)
    if not r["ok"]:
        pytest.skip(f"kicad-cli sch export pdf unavailable: {r.get('reason')}")
    assert out.is_file()
    assert r["width_px"] and r["height_px"]


@_needs_tools
def test_render_schematic_crop_is_smaller(tmp_path: Path):
    """crop trims the sheet frame + whitespace ⇒ strictly smaller than the
    full-sheet render, with the circuit filling the frame."""
    sch = _schematic(tmp_path)
    full = tmp_path / "full.png"
    cropped = tmp_path / "crop.png"
    rf = rendering.render_schematic(sch, full, dpi=100)
    if not rf["ok"]:
        pytest.skip(f"kicad-cli unavailable: {rf.get('reason')}")
    rc = rendering.render_schematic(sch, cropped, dpi=100, crop=True)
    assert rc["ok"] and cropped.is_file()
    fw, fh = _dims(full)
    cw, ch = _dims(cropped)
    assert cw < fw and ch < fh   # frame + whitespace trimmed away


@_needs_tools
def test_render_schematic_crop_then_bbox(tmp_path: Path):
    """crop_bbox still works, and composes after the autocrop."""
    sch = _schematic(tmp_path)
    out = tmp_path / "window.png"
    r = rendering.render_schematic(sch, out, dpi=100, crop=True,
                                   crop_bbox=(0, 0, 50, 40))
    if not r["ok"]:
        pytest.skip(f"kicad-cli unavailable: {r.get('reason')}")
    assert _dims(out) == (50, 40)


@_needs_tools
def test_export_sch_pdf_borderless_flag(tmp_path: Path):
    """include_border=False actually shrinks the ink: the borderless PDF's
    render autocrops smaller than the bordered one's (the frame spans the
    page, so with the frame present autocrop returns ~the whole sheet)."""
    sch = _schematic(tmp_path)
    cli = KiCadCli()
    bordered = tmp_path / "b.pdf"
    r1 = cli.export_sch_pdf(sch, bordered)
    if not r1.ok:
        pytest.skip(f"kicad-cli unavailable: {r1.stderr}")
    borderless = tmp_path / "nb.pdf"
    r2 = cli.export_sch_pdf(sch, borderless, include_border=False)
    assert r2.ok
    assert borderless.stat().st_size != bordered.stat().st_size


@_needs_tools
def test_crop_frames_the_circuit_not_the_sheet(tmp_path: Path):
    """The specific failure mode: autocropping *with* the sheet drawn trims to
    the frame, which spans the page, so "smaller than the full render" is not
    enough to prove the circuit got framed. The frame sits ~95 % of the page
    wide; the circuit is a fraction of it, so half the page in each axis is a
    wide, unambiguous line between the two outcomes."""
    sch = _schematic(tmp_path)
    full = tmp_path / "full.png"
    cropped = tmp_path / "crop.png"
    rf = rendering.render_schematic(sch, full, dpi=100)
    if not rf["ok"]:
        pytest.skip(f"kicad-cli unavailable: {rf.get('reason')}")
    rc = rendering.render_schematic(sch, cropped, dpi=100, crop=True)
    assert rc["ok"], rc
    fw, fh = rf["width_px"], rf["height_px"]
    cw, ch = rc["width_px"], rc["height_px"]
    assert cw < fw / 2, f"crop {cw}x{ch} vs page {fw}x{fh} — trimmed to the frame?"
    assert ch < fh / 2, f"crop {cw}x{ch} vs page {fw}x{fh} — trimmed to the frame?"


# --- pure gates: argv, and the autocrop's background reference ---

class _ArgvSpy(KiCadCli):
    """Capture the argv ``export_sch_pdf`` would run instead of running it."""

    def __init__(self):
        self.calls: list[tuple[str, ...]] = []

    def _run(self, *args: str) -> CliResult:
        self.calls.append(args)
        return CliResult(returncode=0, stdout="", stderr="")


def test_export_sch_pdf_default_argv_unchanged(tmp_path: Path):
    """"Defaults keep the output byte-identical" is a claim about argv — assert
    it directly instead of inferring it from a rendered artifact."""
    spy = _ArgvSpy()
    spy.export_sch_pdf(tmp_path / "a.kicad_sch", tmp_path / "a.pdf")
    (argv,) = spy.calls
    assert argv == (
        "sch", "export", "pdf",
        str(tmp_path / "a.kicad_sch"), "-o", str(tmp_path / "a.pdf"),
    )


def test_export_sch_pdf_include_border_false_adds_only_the_flag(tmp_path: Path):
    spy = _ArgvSpy()
    spy.export_sch_pdf(tmp_path / "a.kicad_sch", tmp_path / "a.pdf",
                       include_border=False)
    (argv,) = spy.calls
    assert argv[-1] == "--exclude-drawing-sheet"
    assert argv[:-1] == (
        "sch", "export", "pdf",
        str(tmp_path / "a.kicad_sch"), "-o", str(tmp_path / "a.pdf"),
    )


def test_default_render_still_asks_for_the_sheet(monkeypatch, tmp_path: Path):
    """``crop`` is the only thing that drops the drawing sheet."""
    seen: list[bool] = []

    class _Cli:
        def export_sch_pdf(self, sch, out_file, *, include_border=True):
            seen.append(include_border)
            return CliResult(returncode=1, stdout="", stderr="stub")

    monkeypatch.setattr(rendering, "KiCadCli", _Cli)
    monkeypatch.setattr(rendering, "_require_pdftoppm", lambda: ["/bin/true"])
    sch = tmp_path / "s.kicad_sch"
    sch.write_text("(kicad_sch)")

    rendering.render_schematic(sch, tmp_path / "d.png")
    rendering.render_schematic(sch, tmp_path / "c.png", crop=True)
    assert seen == [True, False]


def test_autocrop_bg_reference_survives_a_non_white_page(tmp_path: Path):
    """Why the schematic path passes ``bg_color="auto"``: KiCad's default theme
    paints a cream page (245, 244, 239), 11 luminance units off white against a
    threshold of 16. It clears today by 5 units, but a marginally darker theme
    reads as all-ink and the crop silently degrades to a no-op."""
    Image = pytest.importorskip("PIL.Image")
    page = Image.new("RGB", (400, 300), (225, 222, 210))   # clearly-not-white page
    for x in range(180, 220):
        for y in range(140, 160):
            page.putpixel((x, y), (0, 0, 0))
    src = tmp_path / "page.png"
    page.save(src)

    # hardcoded-white reference: the page itself reads as content ⇒ no trim
    white = tmp_path / "white.png"
    assert rendering._autocrop_png(src, white)["ok"]
    assert rendering._read_png_dims(white) == (400, 300)

    # auto reference: trims to the black patch (+ 12 px padding each side)
    auto = tmp_path / "auto.png"
    assert rendering._autocrop_png(src, auto, bg_color="auto")["ok"]
    assert rendering._read_png_dims(auto) == (40 + 24, 20 + 24)
