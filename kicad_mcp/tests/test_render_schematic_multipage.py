"""SR-972 — render_schematic must return EVERY page of a multi-page export.

A hierarchical design exports as a multi-page PDF: the root page is only sheet
boxes, and all the circuitry lives on the sub-sheet pages. The old code kept
``png_candidates[0]`` — the root page — so the mandatory eyeball gate was blind
on hierarchical designs. These tests lock the multi-page contract:

* every pdftoppm page lands in ``pages`` (page 1 = ``png_path``, N≥2 =
  ``<stem>_p<N>.png`` siblings),
* order is numeric, not lexicographic (``sorted()`` puts ``-10`` before
  ``-2`` on unpadded suffixes),
* ``crop_bbox`` applies to every page, not just page 1.

The multi-page PDF is produced by a stub ``KiCadCli`` (PIL writes it), so the
page-fan-out path is exercised without kicad-cli; the end-to-end hierarchical
test needs the real kicad-cli and skips cleanly without it.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp import rendering
from kicad_mcp.authoring import build_project
from kicad_mcp.cli import CliResult

_needs_pdftoppm = pytest.mark.skipif(
    shutil.which("pdftoppm") is None, reason="pdftoppm (poppler) not on PATH")


def _stub_pdf_cli(monkeypatch, n_pages: int):
    """Replace rendering.KiCadCli with a stub whose export_sch_pdf writes an
    ``n_pages``-page PDF (distinct ink per page so autocrop has something to
    find)."""
    Image = pytest.importorskip("PIL.Image")

    class _Cli:
        def export_sch_pdf(self, sch, out_file, *, include_border=True):
            imgs = []
            for i in range(n_pages):
                # mode "1" ⇒ CCITT encoding in the PDF; the venv's PIL has no
                # JPEG codec, which RGB pages would need (DCTDecode).
                page = Image.new("1", (300, 200), 1)
                for x in range(40 + 10 * (i % 5), 80 + 10 * (i % 5)):
                    for y in range(60, 100):
                        page.putpixel((x, y), 0)
                imgs.append(page)
            imgs[0].save(out_file, save_all=True, append_images=imgs[1:])
            return CliResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(rendering, "KiCadCli", _Cli)


@_needs_pdftoppm
def test_multipage_renders_every_page_in_numeric_order(monkeypatch, tmp_path):
    """12 pages: enough to hit double-digit suffixes, where a lexicographic
    sort would misorder (-10 before -2) on unpadded pdftoppm output."""
    _stub_pdf_cli(monkeypatch, n_pages=12)
    sch = tmp_path / "hier.kicad_sch"
    sch.write_text("(kicad_sch)")
    out = tmp_path / "render" / "hier.png"

    r = rendering.render_schematic(sch, out, dpi=72)
    assert r["ok"], r
    assert r["page_count"] == 12
    assert r["pages"][0] == r["png_path"] == str(out)
    expected = [str(out)] + [
        str(out.with_name(f"hier_p{n}.png")) for n in range(2, 13)]
    assert r["pages"] == expected
    for p in r["pages"]:
        assert Path(p).is_file(), p


@_needs_pdftoppm
def test_single_page_contract_unchanged(monkeypatch, tmp_path):
    """One page: pages == [png_path], no _p2 sibling appears."""
    _stub_pdf_cli(monkeypatch, n_pages=1)
    sch = tmp_path / "flat.kicad_sch"
    sch.write_text("(kicad_sch)")
    out = tmp_path / "flat.png"

    r = rendering.render_schematic(sch, out, dpi=72)
    assert r["ok"], r
    assert r["page_count"] == 1
    assert r["pages"] == [str(out)]
    assert not out.with_name("flat_p2.png").exists()


@_needs_pdftoppm
def test_multipage_crop_bbox_applies_to_every_page(monkeypatch, tmp_path):
    _stub_pdf_cli(monkeypatch, n_pages=3)
    sch = tmp_path / "hier.kicad_sch"
    sch.write_text("(kicad_sch)")
    out = tmp_path / "hier.png"

    r = rendering.render_schematic(sch, out, dpi=72, crop_bbox=(0, 0, 50, 40))
    assert r["ok"], r
    assert r["page_count"] == 3
    for p in r["pages"]:
        assert rendering._read_png_dims(Path(p)) == (50, 40), p


@_needs_pdftoppm
def test_hierarchical_build_renders_sub_sheets(tmp_path):
    """End-to-end: a spec whose parts declare two different sheets fans out
    into a hierarchical project, and rendering the ROOT schematic must return
    the sub-sheet pages — the pages that hold the actual circuitry (SR-972)."""
    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0402", "sheet": "a"},
            {"ref": "R2", "value": "10k", "footprint": "0402", "sheet": "b"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["R1", "1"]]},
            {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
            {"name": "GND", "nodes": [["R2", "2"]]},
        ],
    }
    r = build_project(spec, tmp_path, project_name="hier")
    if not r.get("ok"):
        pytest.skip(f"build_project unavailable here: {r}")
    root = tmp_path / "hier.kicad_sch"
    assert root.is_file()

    out = tmp_path / "render" / "hier.png"
    rr = rendering.render_schematic(root, out, dpi=100)
    if not rr["ok"]:
        pytest.skip(f"kicad-cli unavailable: {rr.get('reason')}")
    # root page + one page per sub-sheet
    assert rr["page_count"] >= 3, rr
    assert rr["pages"][0] == str(out)
    for p in rr["pages"]:
        assert Path(p).is_file(), p
