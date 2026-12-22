"""Tests for the do214() generator + dispatcher route.

Mirrors test_sod_generator.py — DO-214 is the larger sibling of SOD
(both are polarized 2-pad SMT diode packages, cathode = pin 1 = -X by
JEDEC convention). Coverage focuses on:

  - geometry per JEDEC dimensions for SMA / SMB / SMC
  - cathode pin / silkscreen bar contract preserved
  - dispatcher routes both short ("SMA") and JEDEC ("DO-214AC") family
    names to the same generator
  - kicad-cli DRC + pad-overlap validator clean on all three variants
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.extraction import (
    BodyDimensions, FootprintExtraction, Pad as ExtPad, Pin,
    build_footprint_from_extraction,
)
from kicad_mcp.footprints import (
    do214, find_pad_overlaps, run_drc, save_to_pretty,
)
from kicad_mcp.footprints.parse import parse_kicad_mod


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
    return len(re.findall(r"\(fp_line[^\n]*F\.SilkS", kicad_mod_text))


def _kicad_cli_available() -> bool:
    return shutil.which("kicad-cli") is not None


need_kicad_cli = pytest.mark.skipif(
    not _kicad_cli_available(), reason="kicad-cli not installed",
)


# JEDEC nominal land-pattern dimensions per IPC-7351.
# (name, body_length, body_width, pad_length, pad_width, pad_pitch)
_SMA = ("D_SMA", 2.6, 4.2, 2.5, 1.8, 4.0)
_SMB = ("D_SMB", 3.6, 4.6, 2.4, 2.5, 4.6)
_SMC = ("D_SMC", 6.0, 4.6, 2.4, 3.2, 6.6)


# --- direct generator tests ----------------------------------------------


@pytest.mark.parametrize("variant", [_SMA, _SMB, _SMC],
                         ids=lambda v: v[0])
def test_do214_variants_have_polarized_pad_layout(variant, tmp_path: Path):
    name, bl, bw, pl, pw, pp = variant
    fp = do214(name=name, body_length_mm=bl, body_width_mm=bw,
               pad_length_mm=pl, pad_width_mm=pw, pad_pitch_mm=pp)
    out = save_to_pretty(fp, tmp_path)
    pads = _parse_pads(out.read_text())
    assert [p["number"] for p in pads] == ["1", "2"]
    # Cathode (pin 1) on -X, anode on +X
    assert pads[0]["x"] == pytest.approx(-pp / 2)
    assert pads[1]["x"] == pytest.approx(pp / 2)
    # Pads are the SMT rect shape with the specified dims
    assert pads[0]["w"] == pytest.approx(pl)
    assert pads[0]["h"] == pytest.approx(pw)


def test_do214_emits_cathode_bar_silkscreen(tmp_path: Path):
    name, bl, bw, pl, pw, pp = _SMA
    fp = do214(name=name, body_length_mm=bl, body_width_mm=bw,
               pad_length_mm=pl, pad_width_mm=pw, pad_pitch_mm=pp)
    out = save_to_pretty(fp, tmp_path)
    text = out.read_text()
    # The cathode bracket: a bar outside the pad and two arms (#573).
    assert _count_silk_lines(text) == 3


def test_do214_cathode_bar_omitted_when_disabled(tmp_path: Path):
    name, bl, bw, pl, pw, pp = _SMA
    fp = do214(name=name, body_length_mm=bl, body_width_mm=bw,
               pad_length_mm=pl, pad_width_mm=pw, pad_pitch_mm=pp,
               cathode_bar=False)
    out = save_to_pretty(fp, tmp_path)
    text = out.read_text()
    assert _count_silk_lines(text) == 0


def test_do214_cathode_pin_number_override(tmp_path: Path):
    """When the datasheet flips numbering (anode=1, cathode=2),
    pin 2 sits at -X and pin 1 at +X."""
    name, bl, bw, pl, pw, pp = _SMA
    fp = do214(name=name, body_length_mm=bl, body_width_mm=bw,
               pad_length_mm=pl, pad_width_mm=pw, pad_pitch_mm=pp,
               cathode_pin_number="2")
    out = save_to_pretty(fp, tmp_path)
    pads = _parse_pads(out.read_text())
    by_num = {p["number"]: p for p in pads}
    assert by_num["2"]["x"] == pytest.approx(-pp / 2)
    assert by_num["1"]["x"] == pytest.approx(pp / 2)


@pytest.mark.parametrize("variant", [_SMA, _SMB, _SMC],
                         ids=lambda v: v[0])
def test_do214_no_pad_overlap(variant, tmp_path: Path):
    name, bl, bw, pl, pw, pp = variant
    fp = do214(name=name, body_length_mm=bl, body_width_mm=bw,
               pad_length_mm=pl, pad_width_mm=pw, pad_pitch_mm=pp)
    out = save_to_pretty(fp, tmp_path)
    parsed = parse_kicad_mod(out)
    assert find_pad_overlaps(parsed) == []


@pytest.mark.parametrize("variant", [_SMA, _SMB, _SMC],
                         ids=lambda v: v[0])
def test_do214_drc_clean(variant, tmp_path: Path):
    """kicad-cli pcb drc on a single-part PCB containing each variant."""
    if not _kicad_cli_available():
        pytest.skip("kicad-cli not installed")
    name, bl, bw, pl, pw, pp = variant
    fp = do214(name=name, body_length_mm=bl, body_width_mm=bw,
               pad_length_mm=pl, pad_width_mm=pw, pad_pitch_mm=pp)
    out = save_to_pretty(fp, tmp_path)
    res = run_drc(out)
    assert res.ok, f"DRC violations on {name}: {res.violations}"


# --- dispatcher routing ---------------------------------------------------


def _build_do214_extraction(part_number: str, family: str, variant) -> FootprintExtraction:
    name, bl, bw, pl, pw, pp = variant
    half_pp = pp / 2
    return FootprintExtraction(
        part_number=part_number,
        package_family=family,
        pin_count=2,
        body_mm=BodyDimensions(length=bl, width=bw),
        pads=[
            ExtPad(number="1", position_mm=[-half_pp, 0], size_mm=[pl, pw], shape="rect"),
            ExtPad(number="2", position_mm=[ half_pp, 0], size_mm=[pl, pw], shape="rect"),
        ],
        pins=[
            Pin(number="1", name="K", function="unclassified"),
            Pin(number="2", name="A", function="unclassified"),
        ],
    )


@pytest.mark.parametrize("family,variant", [
    ("SMA", _SMA),
    ("SMB", _SMB),
    ("SMC", _SMC),
    ("DO-214AC", _SMA),
    ("DO-214AA", _SMB),
    ("DO-214AB", _SMC),
])
def test_dispatcher_routes_do214_families(family, variant, tmp_path: Path):
    """Both short ("SMA") and JEDEC ("DO-214AC") family names land in
    the do214 generator path."""
    ext = _build_do214_extraction("TESTDIODE", family, variant)
    out_path = tmp_path / "TESTDIODE.kicad_mod"
    res = build_footprint_from_extraction(ext, out_path)
    assert res.ok, res.error
    assert res.family_matched == family
    assert res.family_canonical == family


def test_dispatcher_honors_cathode_named_pin(tmp_path: Path):
    """When pins[] labels the cathode pin (name = K / C / CATHODE),
    the dispatcher passes that through to do214()."""
    ext = FootprintExtraction(
        part_number="REVERSED_DIODE",
        package_family="SMA",
        pin_count=2,
        body_mm=BodyDimensions(length=4.2, width=2.6),
        pads=[
            ExtPad(number="1", position_mm=[-2.0, 0], size_mm=[2.5, 1.8], shape="rect"),
            ExtPad(number="2", position_mm=[ 2.0, 0], size_mm=[2.5, 1.8], shape="rect"),
        ],
        pins=[
            Pin(number="1", name="A", function="unclassified"),
            Pin(number="2", name="CATHODE", function="unclassified"),
        ],
    )
    out_path = tmp_path / "REVERSED.kicad_mod"
    res = build_footprint_from_extraction(ext, out_path)
    assert res.ok, res.error
    pads = _parse_pads(out_path.read_text())
    by_num = {p["number"]: p for p in pads}
    # Cathode (now pin 2) is at -X
    assert by_num["2"]["x"] == pytest.approx(-2.0)
    assert by_num["1"]["x"] == pytest.approx(2.0)


def test_do214_without_body_dims_is_drawn_from_its_pads(tmp_path: Path):
    ext = FootprintExtraction(
        part_number="NOBODY", package_family="SMA", pin_count=2,
        body_mm=None,    # missing
        pads=[
            ExtPad(number="1", position_mm=[-2.0, 0], size_mm=[2.5, 1.8], shape="rect"),
            ExtPad(number="2", position_mm=[ 2.0, 0], size_mm=[2.5, 1.8], shape="rect"),
        ],
        pins=[],
    )
    res = build_footprint_from_extraction(ext, tmp_path / "x.kicad_mod")
    assert res.ok, res.error             # the copper is known; only the outline is not (#573)
    assert any("no body size" in w for w in res.warnings)
