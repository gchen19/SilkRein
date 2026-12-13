"""Tests for the parametric DIP generator + its MCP exposure (SR-530).

The ``dip()`` generator has existed since the extraction-glue work but was
only reachable through ``generate_part``'s datasheet pipeline; SR-530 exposes it
as ``generate_footprint_dip``, the only through-hole parametric tool on the
MCP surface.

Verification mirrors the SMT generators' path: generate → save → re-parse →
assert geometry, then pad-overlap + ``kicad-cli`` DRC.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.footprints import dip, find_pad_overlaps, run_drc, save_to_pretty
from kicad_mcp.footprints.parse import parse_kicad_mod
from kicad_mcp.server import generate_footprint_dip


def _kicad_cli_available() -> bool:
    return shutil.which("kicad-cli") is not None


need_kicad_cli = pytest.mark.skipif(
    not _kicad_cli_available(), reason="kicad-cli not installed",
)


_PAD_RE = re.compile(
    r"\(pad\s+\"?(\S+?)\"?\s+(\w+)\s+(\w+)\s*"
    r"\(at\s+(-?[\d.]+)\s+(-?[\d.]+)\)\s*"
    r"\(size\s+(-?[\d.]+)\s+(-?[\d.]+)\)\s*"
    r"\(drill\s+(-?[\d.]+)\)"
)


def _parse_pads(text: str) -> list[dict]:
    return [
        {
            "number": m.group(1), "type": m.group(2), "shape": m.group(3),
            "x": float(m.group(4)), "y": float(m.group(5)),
            "w": float(m.group(6)), "h": float(m.group(7)),
            "drill": float(m.group(8)),
        }
        for m in _PAD_RE.finditer(text)
    ]


def _fab_extents(text: str) -> tuple[float, float]:
    """(width_x, height_y) of the F.Fab outline."""
    xs: list[float] = []
    ys: list[float] = []
    # One fp_line at a time (one text line in the legacy form, several in the
    # current one, SR-3035): a DOTALL ``.*?`` would swallow the courtyard lines
    # emitted before the Fab body (SR-2658 draws the Fab after F.CrtYd).
    for blk in re.split(r"\((?=fp_|pad )", text):
        if not blk.startswith("fp_line") or "F.Fab" not in blk:
            continue
        for m in re.finditer(r"\((?:start|end)\s+(-?[\d.]+)\s+(-?[\d.]+)\)", blk):
            xs.append(float(m.group(1)))
            ys.append(float(m.group(2)))
    return max(xs) - min(xs), max(ys) - min(ys)


# --- direct generator -----------------------------------------------------


def test_dip8_pad_grid_and_numbering(tmp_path: Path):
    """DIP-8 narrow: 4 pins per row, rows at +-3.81 mm, CCW numbering."""
    fp = dip(
        name="DIP-8_W7.62mm", pincount=8, pitch_mm=2.54, row_spacing_mm=7.62,
        pad_diameter_mm=1.6, drill_diameter_mm=0.8,
        body_length_mm=10.16, body_width_mm=6.35,
    )
    pads = _parse_pads(save_to_pretty(fp, tmp_path).read_text())
    assert len(pads) == 8
    by_num = {p["number"]: p for p in pads}
    assert set(by_num) == {str(n) for n in range(1, 9)}
    # Left column (pins 1-4) at -3.81, right column (5-8) at +3.81.
    for n in ("1", "2", "3", "4"):
        assert by_num[n]["x"] == pytest.approx(-3.81)
    for n in ("5", "6", "7", "8"):
        assert by_num[n]["x"] == pytest.approx(3.81)
    # Left column descends in y, right column ascends back up (CCW).
    assert by_num["1"]["y"] < by_num["4"]["y"]
    assert by_num["5"]["y"] > by_num["8"]["y"]
    # Pin 1 faces pin 8; pin 4 faces pin 5.
    assert by_num["1"]["y"] == pytest.approx(by_num["8"]["y"])
    assert by_num["4"]["y"] == pytest.approx(by_num["5"]["y"])
    # Pitch honored.
    assert by_num["2"]["y"] - by_num["1"]["y"] == pytest.approx(2.54)


def test_dip_pads_are_through_hole_with_pin1_marker(tmp_path: Path):
    fp = dip(
        name="DIP-14", pincount=14, pitch_mm=2.54, row_spacing_mm=7.62,
        pad_diameter_mm=1.6, drill_diameter_mm=0.8,
        body_length_mm=17.78, body_width_mm=6.35,
    )
    pads = _parse_pads(save_to_pretty(fp, tmp_path).read_text())
    assert len(pads) == 14
    assert all(p["type"] == "thru_hole" for p in pads)
    assert all(p["drill"] == 0.8 for p in pads)
    by_num = {p["number"]: p for p in pads}
    # Pin 1 rectangular (orientation anchor), everything else round.
    assert by_num["1"]["shape"] == "rect"
    assert {p["shape"] for n, p in by_num.items() if n != "1"} == {"circle"}


def test_dip_rejects_odd_pincount():
    with pytest.raises(ValueError, match="even"):
        dip(name="bad", pincount=7, pitch_mm=2.54, row_spacing_mm=7.62,
            pad_diameter_mm=1.6, drill_diameter_mm=0.8,
            body_length_mm=10.0, body_width_mm=6.0)


def test_dip_rejects_drill_wider_than_pad():
    with pytest.raises(ValueError, match="annular"):
        dip(name="bad", pincount=8, pitch_mm=2.54, row_spacing_mm=7.62,
            pad_diameter_mm=0.8, drill_diameter_mm=0.9,
            body_length_mm=10.0, body_width_mm=6.0)


def test_dip_no_pad_overlaps(tmp_path: Path):
    fp = dip(name="DIP-8", pincount=8, pitch_mm=2.54, row_spacing_mm=7.62,
             pad_diameter_mm=1.6, drill_diameter_mm=0.8,
             body_length_mm=10.16, body_width_mm=6.35)
    out = save_to_pretty(fp, tmp_path)
    assert find_pad_overlaps(parse_kicad_mod(out)) == []


# --- MCP tool -------------------------------------------------------------


def test_mcp_dip_defaults_match_kicad_package_dip(tmp_path: Path):
    """Bare ``generate_footprint_dip(name, 8, out)`` reproduces the stock
    KiCad ``Package_DIP:DIP-8_W7.62mm`` geometry: 2.54 pitch, 7.62 rows,
    1.6/0.8 pad+drill, 6.35 x 10.16 body."""
    res = generate_footprint_dip("DIP-8_W7.62mm", 8, str(tmp_path))
    assert res["ok"] is True, res.get("error")
    assert res["pad_count"] == 8
    assert res["pad_type"] == "thru_hole"
    assert res["mount"] == "tht"
    r = res["resolved"]
    assert r["pitch_mm"] == 2.54
    assert r["row_spacing_mm"] == 7.62
    assert r["pad_diameter_mm"] == 1.6
    assert r["drill_diameter_mm"] == 0.8
    assert r["body_length_mm"] == pytest.approx(10.16)
    assert r["body_width_mm"] == pytest.approx(6.35)
    assert r["body_defaulted"] is True

    text = Path(res["path"]).read_text()
    pads = _parse_pads(text)
    assert len(pads) == 8
    assert all(p["type"] == "thru_hole" for p in pads)
    wx, hy = _fab_extents(text)
    assert wx == pytest.approx(6.35, abs=0.01)
    assert hy == pytest.approx(10.16, abs=0.01)


def test_mcp_dip_wide_row_spacing_override(tmp_path: Path):
    """600-mil (wide) DIP-24 with explicit body dimensions."""
    res = generate_footprint_dip(
        "DIP-24_W15.24mm", 24, str(tmp_path),
        row_spacing_mm=15.24, body_length_mm=31.75, body_width_mm=13.97,
    )
    assert res["ok"] is True, res.get("error")
    assert res["resolved"]["body_defaulted"] is False
    pads = _parse_pads(Path(res["path"]).read_text())
    assert len(pads) == 24
    assert {round(p["x"], 3) for p in pads} == {-7.62, 7.62}


def test_mcp_dip_non_catalog_geometry(tmp_path: Path):
    """The reason the tool exists: a pitch/drill combination the stock
    ``Package_DIP`` library does not carry."""
    res = generate_footprint_dip(
        "DIP-8_P1.778mm_D1.0mm", 8, str(tmp_path),
        pitch_mm=1.778, row_spacing_mm=5.08,
        pad_diameter_mm=1.4, drill_diameter_mm=1.0,
    )
    assert res["ok"] is True, res.get("error")
    pads = _parse_pads(Path(res["path"]).read_text())
    by_num = {p["number"]: p for p in pads}
    assert by_num["2"]["y"] - by_num["1"]["y"] == pytest.approx(1.778)
    assert all(p["drill"] == 1.0 for p in pads)
    assert {round(p["x"], 3) for p in pads} == {-2.54, 2.54}


def test_mcp_dip_odd_pincount_returns_structured_error(tmp_path: Path):
    """Bad input is a structured refusal, not a traceback across the wire."""
    res = generate_footprint_dip("DIP-7", 7, str(tmp_path))
    assert res["ok"] is False
    assert res["path"] is None
    assert res["pad_count"] == 0
    assert "even" in res["error"]


def test_mcp_dip_drill_wider_than_pad_returns_structured_error(tmp_path: Path):
    res = generate_footprint_dip(
        "DIP-8_bad", 8, str(tmp_path),
        pad_diameter_mm=0.8, drill_diameter_mm=1.0,
    )
    assert res["ok"] is False
    assert "annular" in res["error"]


@need_kicad_cli
@pytest.mark.parametrize("pincount,row_spacing", [(8, 7.62), (16, 7.62), (24, 15.24)])
def test_mcp_dip_drc_clean(pincount: int, row_spacing: float, tmp_path: Path):
    """kicad-cli pcb drc on a single-part PCB containing each variant."""
    res = generate_footprint_dip(
        f"DIP-{pincount}", pincount, str(tmp_path), row_spacing_mm=row_spacing,
    )
    assert res["ok"] is True, res.get("error")
    drc = run_drc(Path(res["path"]))
    assert drc.ok, f"DRC violations on DIP-{pincount}: {drc.violations}"
