"""Tests for the parametric footprint generators.

Each test: generate → save → re-parse the .kicad_mod → assert pad numbering
and geometry are what we asked for.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.footprints import qfn, save_to_pretty, soic, twopad


def _parse_pads(kicad_mod_text: str) -> list[dict]:
    """Extract pads from a .kicad_mod S-expression (minimal regex parse)."""
    # Matches: (pad N type shape (at X Y[ R]) (size W H) ...
    pat = re.compile(
        r"\(pad\s+(\S+)\s+(\w+)\s+(\w+)\s+\(at\s+(-?[\d.]+)\s+(-?[\d.]+)(?:\s+(-?[\d.]+))?\)\s+\(size\s+(-?[\d.]+)\s+(-?[\d.]+)\)"
    )
    return [
        {
            "number": m.group(1),
            "type": m.group(2),
            "shape": m.group(3),
            "x": float(m.group(4)),
            "y": float(m.group(5)),
            "rot": float(m.group(6)) if m.group(6) else 0.0,
            "w": float(m.group(7)),
            "h": float(m.group(8)),
        }
        for m in pat.finditer(kicad_mod_text)
    ]


def test_twopad_0603(tmp_path: Path):
    """Standard 0603 passive — pads 1 left, 2 right."""
    fp = twopad(
        name="R_0603_1608Metric",
        body_length_mm=1.6, body_width_mm=0.8,
        pad_length_mm=0.80, pad_width_mm=0.95, pad_pitch_mm=1.6,
    )
    out = save_to_pretty(fp, tmp_path)
    pads = _parse_pads(out.read_text())
    assert [p["number"] for p in pads] == ["1", "2"]
    assert pads[0]["x"] < 0 and pads[1]["x"] > 0
    assert pads[0]["y"] == pads[1]["y"] == 0.0
    assert pads[0]["w"] == pads[1]["w"] == 0.8


def test_soic8_numbering(tmp_path: Path):
    """SOIC-8: pins 1-4 down left, 5-8 up right (counter-clockwise)."""
    fp = soic(
        name="SOIC-8_3.9x4.9mm_P1.27mm",
        pincount=8, pitch_mm=1.27,
        pad_length_mm=1.55, pad_width_mm=0.60, pad_span_mm=5.15,
        body_length_mm=3.9, body_width_mm=4.9,
    )
    out = save_to_pretty(fp, tmp_path)
    pads = _parse_pads(out.read_text())
    assert len(pads) == 8
    by_num = {p["number"]: p for p in pads}
    # Left column — all negative x, strictly increasing y from pin 1 → 4.
    for n in range(1, 5):
        assert by_num[str(n)]["x"] < 0
    assert by_num["1"]["y"] < by_num["2"]["y"] < by_num["3"]["y"] < by_num["4"]["y"]
    # Right column — positive x, strictly DECREASING y from pin 5 → 8.
    for n in range(5, 9):
        assert by_num[str(n)]["x"] > 0
    assert by_num["5"]["y"] > by_num["6"]["y"] > by_num["7"]["y"] > by_num["8"]["y"]
    # Adjacent pins (1-to-8 corner) are on opposite X sides, equal Y.
    assert abs(by_num["1"]["y"] - by_num["8"]["y"]) < 1e-6


def test_soic_rejects_odd_pincount():
    with pytest.raises(ValueError):
        soic(
            name="bad", pincount=7, pitch_mm=1.27,
            pad_length_mm=1, pad_width_mm=0.5, pad_span_mm=5,
            body_length_mm=4, body_width_mm=4,
        )


def test_qfn20_four_sides_ccw(tmp_path: Path):
    """QFN-20 with 5 pins per side, counter-clockwise numbering."""
    fp = qfn(
        name="QFN-20_4x4mm_P0.5mm_EP2.5mm",
        pincount=20, pitch_mm=0.5,
        pad_length_mm=0.70, pad_width_mm=0.25,
        pad_span_mm=3.7, body_size_mm=4.0, ep_size_mm=2.5,
    )
    out = save_to_pretty(fp, tmp_path)
    # The exposed pad's paste windows carry no number (#573).
    pads = [p for p in _parse_pads(out.read_text()) if p["number"].strip('"')]
    # 20 perimeter pads + 1 exposed pad = 21 total.
    assert len(pads) == 21
    by_num = {p["number"]: p for p in pads}

    # Sides: left=1-5, bottom=6-10, right=11-15, top=16-20.
    for n in range(1, 6):
        assert by_num[str(n)]["x"] < 0, f"pin {n} should be on left"
    for n in range(6, 11):
        assert by_num[str(n)]["y"] > 0, f"pin {n} should be on bottom"
    for n in range(11, 16):
        assert by_num[str(n)]["x"] > 0, f"pin {n} should be on right"
    for n in range(16, 21):
        assert by_num[str(n)]["y"] < 0, f"pin {n} should be on top"

    # Counter-clockwise: left column Y increases 1→5; bottom row X increases 6→10;
    # right column Y decreases 11→15; top row X decreases 16→20.
    assert by_num["1"]["y"] < by_num["5"]["y"]
    assert by_num["6"]["x"] < by_num["10"]["x"]
    assert by_num["11"]["y"] > by_num["15"]["y"]
    assert by_num["16"]["x"] > by_num["20"]["x"]

    # Exposed pad is pincount + 1, centered at origin.
    ep = by_num["21"]
    assert ep["x"] == 0.0 and ep["y"] == 0.0
    assert ep["w"] == ep["h"] == 2.5


def test_qfn_rejects_non_multiple_of_4():
    with pytest.raises(ValueError):
        qfn(
            name="bad", pincount=18, pitch_mm=0.5,
            pad_length_mm=1, pad_width_mm=0.3,
            pad_span_mm=4, body_size_mm=4,
        )


def test_generated_footprints_validate_via_kicad_cli(tmp_path: Path):
    """Round-trip: generate a footprint, run kicad-cli to render it to SVG.

    Using kicad-cli's SVG export as a structural validator — if the file
    is malformed KiCad will reject it.
    """
    import subprocess

    from kicad_mcp.cli import find_kicad_cli
    try:
        cli_path = find_kicad_cli()
    except FileNotFoundError:
        pytest.skip("kicad-cli not on PATH or at the macOS default location")

    fp = twopad(
        name="TEST_0805",
        body_length_mm=2.0, body_width_mm=1.25,
        pad_length_mm=1.0, pad_width_mm=1.3, pad_pitch_mm=1.95,
    )
    pretty = tmp_path / "test.pretty"
    save_to_pretty(fp, pretty)

    svg_dir = tmp_path / "svg"
    svg_dir.mkdir()
    res = subprocess.run(
        [
            cli_path,
            "fp", "export", "svg",
            "--output", str(svg_dir),
            "--footprint", "TEST_0805",
            str(pretty),
        ],
        capture_output=True, text=True,
    )
    assert res.returncode == 0, f"kicad-cli rejected generated footprint:\n{res.stderr}"
    svg_files = list(svg_dir.glob("*.svg"))
    assert svg_files, "kicad-cli produced no SVG"
