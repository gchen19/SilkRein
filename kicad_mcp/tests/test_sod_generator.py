"""Tests for the sod() generator + dispatcher route.

Mirrors test_footprints.py style — generate → save → re-parse → assert
geometry + numbering. Each test targets one specific contract of the SOD
family: polarized pin layout, cathode silkscreen marker, dispatcher
routing from the extraction-driven path.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.extraction import (
    BodyDimensions, FootprintExtraction, Pad as ExtPad, Pin,
    build_footprint_from_extraction,
)
from kicad_mcp.footprints import save_to_pretty, sod
from kicad_mcp.footprints.parse import parse_kicad_mod
from kicad_mcp.footprints.validate import find_silk_over_pads


# --- helpers --------------------------------------------------------------


def _parse_pads(kicad_mod_text: str) -> list[dict]:
    pat = re.compile(
        r'\(pad\s+"([^"]*)"\s+(\w+)\s+(\w+)\s+\(at\s+(-?[\d.]+)\s+(-?[\d.]+)(?:\s+(-?[\d.]+))?\)\s+\(size\s+(-?[\d.]+)\s+(-?[\d.]+)\)'
    )
    return [
        {
            "number": m.group(1),
            "type": m.group(2),
            "shape": m.group(3),
            "x": float(m.group(4)),
            "y": float(m.group(5)),
            "w": float(m.group(7)),
            "h": float(m.group(8)),
        }
        for m in pat.finditer(kicad_mod_text)
    ]


def _count_silk_lines(kicad_mod_text: str) -> int:
    """Count fp_line entries on F.SilkS — the cathode bar should add one."""
    return len(re.findall(r"\(fp_line[^\n]*F\.SilkS", kicad_mod_text))


# --- direct generator tests -----------------------------------------------


def test_sod123_two_pads_polarized(tmp_path: Path):
    """Standard SOD-123: pin 1 (cathode) at -X, pin 2 (anode) at +X."""
    fp = sod(
        name="D_SOD-123", body_length_mm=2.7, body_width_mm=1.6,
        pad_length_mm=1.2, pad_width_mm=0.9, pad_pitch_mm=2.62,
    )
    out = save_to_pretty(fp, tmp_path)
    pads = _parse_pads(out.read_text())
    assert [p["number"] for p in pads] == ["1", "2"]
    # Cathode (pin 1) sits at -X.
    assert pads[0]["x"] < 0 and pads[1]["x"] > 0
    # Pads symmetric about origin on the X axis, centered on Y.
    assert pads[0]["y"] == pads[1]["y"] == 0.0
    assert abs(pads[0]["x"]) == pads[1]["x"]
    # Sizes match the args.
    assert pads[0]["w"] == pads[1]["w"] == 1.2
    assert pads[0]["h"] == pads[1]["h"] == 0.9


def test_sod_emits_cathode_bar_silkscreen(tmp_path: Path):
    """Default cathode_bar=True draws a bracket around the cathode pad: a bar beyond
    its outer edge (drawn across the pad until #573) and two arms."""
    fp_with = sod(
        name="D_with_bar", body_length_mm=2.7, body_width_mm=1.6,
        pad_length_mm=1.2, pad_width_mm=0.9, pad_pitch_mm=2.62,
        cathode_bar=True,
    )
    fp_without = sod(
        name="D_no_bar", body_length_mm=2.7, body_width_mm=1.6,
        pad_length_mm=1.2, pad_width_mm=0.9, pad_pitch_mm=2.62,
        cathode_bar=False,
    )
    text_with = save_to_pretty(fp_with, tmp_path, filename="with").read_text()
    text_without = save_to_pretty(fp_without, tmp_path, filename="without").read_text()
    assert _count_silk_lines(text_with) == _count_silk_lines(text_without) + 3
    assert find_silk_over_pads(parse_kicad_mod(tmp_path / "with.kicad_mod")) == []


def test_sod_cathode_pin_number_override(tmp_path: Path):
    """Some manufacturers number anode=1 instead of cathode=1. Override
    swaps the labels but keeps the cathode visually on the -X side."""
    fp = sod(
        name="D_flipped",
        body_length_mm=2.7, body_width_mm=1.6,
        pad_length_mm=1.2, pad_width_mm=0.9, pad_pitch_mm=2.62,
        cathode_pin_number="2",  # cathode now numbered 2
    )
    out = save_to_pretty(fp, tmp_path)
    pads = _parse_pads(out.read_text())
    by_num = {p["number"]: p for p in pads}
    # Pad numbered "2" (= cathode in this override) sits at -X.
    assert by_num["2"]["x"] < 0
    assert by_num["1"]["x"] > 0


def test_sod_smaller_variant_geometry(tmp_path: Path):
    """SOD-323 has a tighter 1.80mm pitch — pads should match."""
    fp = sod(
        name="D_SOD-323", body_length_mm=1.8, body_width_mm=1.3,
        pad_length_mm=0.7, pad_width_mm=0.8, pad_pitch_mm=1.80,
    )
    out = save_to_pretty(fp, tmp_path)
    pads = _parse_pads(out.read_text())
    # Pitch = 1.80 → each pad at ±0.9 from origin.
    assert abs(pads[0]["x"] - (-0.9)) < 1e-6
    assert abs(pads[1]["x"] - 0.9) < 1e-6


def test_sod_pads_use_smd_layer_stack(tmp_path: Path):
    """SOD is SMD-only — pad type must be smd, not thru_hole."""
    fp = sod(
        name="D_layers",
        body_length_mm=2.7, body_width_mm=1.6,
        pad_length_mm=1.2, pad_width_mm=0.9, pad_pitch_mm=2.62,
    )
    out = save_to_pretty(fp, tmp_path)
    pads = _parse_pads(out.read_text())
    for p in pads:
        assert p["type"] == "smd"
        assert p["shape"] == "rect"


# --- dispatcher integration tests ----------------------------------------


def _bna_extraction(part_number: str = "BAS70", package: str = "SOD-123") -> FootprintExtraction:
    """Minimal extraction that should route to the SOD dispatcher."""
    return FootprintExtraction(
        part_number=part_number,
        package_family=package,
        pin_count=2,
        body_mm=BodyDimensions(width=1.6, length=2.7, height=1.0),
        pads=[
            ExtPad(number="1", position_mm=[-1.31, 0.0], size_mm=[1.2, 0.9],
                   shape="rect"),
            ExtPad(number="2", position_mm=[1.31, 0.0], size_mm=[1.2, 0.9],
                   shape="rect"),
        ],
        pins=[
            Pin(number="1", name="K", function="unclassified"),
            Pin(number="2", name="A", function="unclassified"),
        ],
    )


def test_dispatch_routes_sod123_to_sod_generator(tmp_path: Path):
    """Extraction with package_family='SOD-123' should land on the SOD path."""
    e = _bna_extraction(part_number="BAS70", package="SOD-123")
    out_path = tmp_path / "BAS70.pretty" / "BAS70.kicad_mod"
    result = build_footprint_from_extraction(e, out_path, run_kicad_drc=False)
    assert result.ok is True, result.error
    assert result.family_canonical == "SOD-123"
    assert result.family_matched == "SOD-123"
    pads = _parse_pads(result.kicad_mod_bytes.decode())
    assert [p["number"] for p in pads] == ["1", "2"]


def test_dispatch_handles_sod323_variant(tmp_path: Path):
    """SOD-323 is in _SOD_FAMILIES too — must route the same way."""
    e = _bna_extraction(package="SOD-323")
    e.body_mm.length = 1.8
    e.body_mm.width = 1.3
    e.pads[0].position_mm = [-0.9, 0.0]
    e.pads[1].position_mm = [0.9, 0.0]
    out_path = tmp_path / "BAS_SOD323.pretty" / "BAS_SOD323.kicad_mod"
    result = build_footprint_from_extraction(e, out_path, run_kicad_drc=False)
    assert result.ok is True
    assert result.family_canonical == "SOD-323"


def test_dispatch_routes_alternate_sod_variants(tmp_path: Path):
    """SOD-523, SOD-882 are in _SOD_FAMILIES — should also dispatch."""
    for variant in ["SOD-523", "SOD-882"]:
        e = _bna_extraction(package=variant)
        out_path = tmp_path / f"{variant}.pretty" / f"{variant}.kicad_mod"
        result = build_footprint_from_extraction(e, out_path, run_kicad_drc=False)
        assert result.ok is True, f"{variant}: {result.error}"
        assert result.family_canonical == variant


def test_dispatch_uses_pin_K_as_cathode_marker(tmp_path: Path):
    """When pins[] labels a pin 'K' (cathode), the cathode label moves to it."""
    e = _bna_extraction()
    # Flip — pin 2 is labeled cathode here.
    e.pins = [
        Pin(number="1", name="A", function="unclassified"),
        Pin(number="2", name="K", function="unclassified"),
    ]
    out_path = tmp_path / "D.pretty" / "D.kicad_mod"
    result = build_footprint_from_extraction(e, out_path, run_kicad_drc=False)
    assert result.ok is True
    pads = _parse_pads(result.kicad_mod_bytes.decode())
    by_num = {p["number"]: p for p in pads}
    # Cathode is pin 2 here. Generator should put pad 2 at -X (cathode side).
    assert by_num["2"]["x"] < 0
    assert by_num["1"]["x"] > 0


def test_sod_without_body_dimensions_is_drawn_from_its_pads(tmp_path: Path):
    """The copper is known, so a missing body is a warning about the outline, not a
    refusal (#573)."""
    e = _bna_extraction()
    e.body_mm = None  # type: ignore[assignment]
    out_path = tmp_path / "x.pretty" / "x.kicad_mod"
    result = build_footprint_from_extraction(e, out_path, run_kicad_drc=False)
    assert result.ok, result.error
    assert any("no body size" in w for w in result.warnings)
