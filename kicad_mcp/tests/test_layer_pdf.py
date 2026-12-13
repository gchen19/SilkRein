"""Phase 14d follow-up — per-layer board PDF export.

`cli.export_pcb_pdf` learns ``mode`` (single / multipage / separate) and reads
the board's own copper layers so a 4-/6-layer board plots every layer (the
default fab stack only listed F.Cu/B.Cu before). The ``export_board_layers_pdf``
MCP tool wraps this for "view the board layers" — one page per copper layer.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


def _spec(layers: int, profile: str) -> dict:
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "at_mm": [100, 50]},
            {"ref": "J1", "value": "USB", "footprint": "SOIC-8", "at_mm": [120, 50]},
        ],
        "nets": [
            {"name": "+5V", "nodes": [["U1", "1"], ["J1", "1"]]},
            {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]},
        ],
        "board": {"layers": layers, "fab_profile": profile},
    }


def _pages(pdf: Path) -> int:
    out = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.startswith("Pages"):
            return int(line.split(":")[1].strip())
    raise AssertionError("no page count")


_NEED_PDFINFO = pytest.mark.skipif(
    shutil.which("pdfinfo") is None, reason="pdfinfo (poppler) not on PATH")


# --- copper-layer detection -------------------------------------------------

def test_copper_layers_6layer(cli: KiCadCli, tmp_path: Path):
    pcb = tmp_path / "six.kicad_pcb"
    build_pcb(_spec(6, "jlcpcb_6layer"), pcb)
    assert cli.pcb_copper_layers(pcb) == \
        ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]


def test_copper_layers_2layer(cli: KiCadCli, tmp_path: Path):
    pcb = tmp_path / "two.kicad_pcb"
    build_pcb(_spec(2, "jlcpcb_2layer"), pcb)
    assert cli.pcb_copper_layers(pcb) == ["F.Cu", "B.Cu"]


def test_default_fab_layers_include_inner_copper(cli: KiCadCli, tmp_path: Path):
    """The fab-drawing default now lists inner copper (it omitted it before)."""
    pcb = tmp_path / "four.kicad_pcb"
    build_pcb(_spec(4, "jlcpcb_4layer"), pcb)
    default = cli._default_pcb_pdf_layers(pcb)
    assert "In1.Cu" in default and "In2.Cu" in default
    assert default.endswith("Edge.Cuts")


# --- PDF modes --------------------------------------------------------------

@_NEED_PDFINFO
def test_multipage_one_page_per_copper_layer(cli: KiCadCli, tmp_path: Path):
    pcb = tmp_path / "six.kicad_pcb"
    build_pcb(_spec(6, "jlcpcb_6layer"), pcb)
    pdf = tmp_path / "layers.pdf"
    res = cli.export_pcb_pdf(pcb, pdf, layers=",".join(cli.pcb_copper_layers(pcb)),
                             mode="multipage")
    assert res.ok, res.stderr
    assert _pages(pdf) == 6


@_NEED_PDFINFO
def test_single_mode_one_page(cli: KiCadCli, tmp_path: Path):
    pcb = tmp_path / "six.kicad_pcb"
    build_pcb(_spec(6, "jlcpcb_6layer"), pcb)
    pdf = tmp_path / "single.pdf"
    res = cli.export_pcb_pdf(pcb, pdf, mode="single")
    assert res.ok and _pages(pdf) == 1


def test_unknown_mode_falls_back_to_single(cli: KiCadCli, tmp_path: Path):
    pcb = tmp_path / "two.kicad_pcb"
    build_pcb(_spec(2, "jlcpcb_2layer"), pcb)
    pdf = tmp_path / "fb.pdf"
    res = cli.export_pcb_pdf(pcb, pdf, mode="bogus")
    assert res.ok and pdf.is_file()


# --- the MCP tool -----------------------------------------------------------

def _tool():
    from kicad_mcp import server
    t = server.export_board_layers_pdf
    return getattr(t, "fn", t)  # unwrap FastMCP tool if wrapped


@_NEED_PDFINFO
def test_export_board_layers_pdf_tool(tmp_path: Path):
    pcb = tmp_path / "six.kicad_pcb"
    build_pcb(_spec(6, "jlcpcb_6layer"), pcb)
    out = tmp_path / "six-layers.pdf"
    res = _tool()(str(pcb), out_file=str(out), mode="multipage")
    assert res["ok"] is True
    assert res["copper_layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
    assert Path(res["path"]).is_file()
    assert _pages(out) == 6


def test_tool_default_out_path(tmp_path: Path):
    pcb = tmp_path / "two.kicad_pcb"
    build_pcb(_spec(2, "jlcpcb_2layer"), pcb)
    res = _tool()(str(pcb))  # no out_file → <stem>-layers.pdf next to the board
    assert res["ok"] and res["path"].endswith("two-layers.pdf")
    assert Path(res["path"]).is_file()
