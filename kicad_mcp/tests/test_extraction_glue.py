"""Phase 10b glue tests — FootprintExtraction → .kicad_mod + review sheet.

These tests run entirely offline: the dispatch + SVG + review-sheet helpers
are exercised against the committed ``SAMPLE_FIXTURES`` dict in
:mod:`tests.test_extraction`. The only external tooling needed is
``kicad-cli`` (for SVG structural validation) and ``pdftoppm`` (for the
datasheet-page PNG in the review sheet); tests skip cleanly when either is
missing so CI without KiCad / poppler still stays green.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.extraction import (
    BodyDimensions, BuildResult, ExposedPad, FootprintExtraction, Pad,
    build_footprint_from_extraction, render_footprint_to_svg,
    render_review_sheet,
)
from kicad_mcp.extraction.generate import _normalize_family
from silkroute.parts.extraction.models import MechanicalHole

from .test_extraction import SAMPLE_FIXTURES


# --- availability gates -----------------------------------------------------


_KICAD_CLI_MACOS = Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")


def _kicad_cli_available() -> bool:
    return _KICAD_CLI_MACOS.exists() or shutil.which("kicad-cli") is not None


def _pdftoppm_available() -> bool:
    return shutil.which("pdftoppm") is not None


need_kicad_cli = pytest.mark.skipif(
    not _kicad_cli_available(), reason="kicad-cli not installed",
)
need_pdftoppm = pytest.mark.skipif(
    not _pdftoppm_available(), reason="pdftoppm (poppler) not installed",
)


# --- corpus PDF lookup ------------------------------------------------------


_CORPUS_ROOT = Path(__file__).parent / "datasets" / "phase_10b"


def _corpus_pdf(tier: str, part_dir: str) -> Path:
    return _CORPUS_ROOT / tier / part_dir / "datasheet.pdf"


# --- unit: family normalization --------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("SOIC-8", "SOIC-8"),
        ("SOIC8", "SOIC-8"),
        ("Soic 8", "SOIC-8"),
        ("soic-8", "SOIC-8"),
        ("TSSOP-20", "TSSOP-20"),
        ("tssop20", "TSSOP-20"),
        ("QFN-20-1EP", "QFN-20-1EP"),
        ("qfn 20 1ep", "QFN-20-1EP"),
        ("0603", "0603"),
        ("0603 Metric", "0603"),
        ("DIP-8", "DIP-8"),
        ("TO-92", "TO-92"),
        ("", ""),
    ],
)
def test_normalize_family(raw, expected):
    assert _normalize_family(raw) == expected


# --- dispatch: supported families ------------------------------------------


def _parse_pads(kicad_mod_text: str) -> list[dict]:
    pat = re.compile(
        r"\(pad\s+(\S+)\s+(\w+)\s+(\w+)\s+\(at\s+(-?[\d.]+)\s+(-?[\d.]+)(?:\s+(-?[\d.]+))?\)\s+\(size\s+(-?[\d.]+)\s+(-?[\d.]+)\)"
    )
    return [
        {
            "number": m.group(1), "type": m.group(2), "shape": m.group(3),
            "x": float(m.group(4)), "y": float(m.group(5)),
            "w": float(m.group(7)), "h": float(m.group(8)),
        }
        for m in pat.finditer(kicad_mod_text)
    ]


def _copper(kicad_mod_text: str) -> list[dict]:
    """The pads that carry a number: an exposed pad's paste windows have none (#573)."""
    return [p for p in _parse_pads(kicad_mod_text) if p["number"] != '""']


def test_dispatch_soic_from_fixture(tmp_path: Path):
    """LM358 (SOIC-8) fixture round-trips through the dispatcher into a
    .kicad_mod whose pad count and coarse geometry match the fixture."""
    ext = SAMPLE_FIXTURES["LM358"]
    out = tmp_path / "x.pretty" / "LM358_SOIC-8.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)

    assert res.ok, res.error
    assert res.family_canonical == "SOIC-8"
    assert res.family_matched == "SOIC"
    assert res.path and res.path.exists()

    pads = _parse_pads(res.path.read_text())
    assert len(pads) == 8
    # Pad span on X matches fixture positions (±2.7).
    xs = sorted({round(p["x"], 3) for p in pads})
    assert xs == [-2.7, 2.7]
    # Pad size matches fixture [1.55, 0.6].
    assert pads[0]["w"] == 1.55
    assert pads[0]["h"] == 0.6


def test_dispatch_tssop_from_fixture(tmp_path: Path):
    """SN74LVC245APWR (TSSOP-20) fixture → 20-pad .kicad_mod, 0.65 mm pitch."""
    ext = SAMPLE_FIXTURES["SN74LVC245APWR"]
    out = tmp_path / "tssop.pretty" / "SN74LVC245A_TSSOP-20.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)

    assert res.ok, res.error
    assert res.family_canonical == "TSSOP-20"
    pads = _parse_pads(res.path.read_text())
    assert len(pads) == 20
    # Pitch check: adjacent left-column pads differ by 0.65 mm in Y.
    left = sorted((p for p in pads if p["x"] < 0), key=lambda p: p["y"])
    dys = [round(b["y"] - a["y"], 3) for a, b in zip(left, left[1:])]
    assert dys == [0.65] * 9


def test_dispatch_to220_three_lead(tmp_path: Path):
    """LM7805-style 3-lead TO-220 at 2.54 mm pitch → 3-pad THT footprint
    with pad 1 rectangular (orientation marker)."""
    ext = FootprintExtraction(
        part_number="LM7805", package_family="TO-220", pin_count=3,
        body_mm=BodyDimensions(width=4.6, length=10.16, height=9.0),
        pads=[
            Pad(number="1", position_mm=[-2.54, 0.0],
                size_mm=[1.7, 1.7], shape="circle", drill_mm=1.1),
            Pad(number="2", position_mm=[0.0, 0.0],
                size_mm=[1.7, 1.7], shape="circle", drill_mm=1.1),
            Pad(number="3", position_mm=[2.54, 0.0],
                size_mm=[1.7, 1.7], shape="circle", drill_mm=1.1),
        ],
        pins=[],
    )
    out = tmp_path / "to220.pretty" / "LM7805.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok, res.error
    assert res.family_canonical == "TO-220"
    assert res.family_matched == "TO-220"

    mod = res.path.read_text()
    pads = _parse_pads(mod)
    assert len(pads) == 3
    # All three pads are THT.
    assert all(p["type"] == "thru_hole" for p in pads)
    # Pad 1 is the rectangular orientation marker, 2 and 3 are circular.
    p1 = next(p for p in pads if p["number"] == "1")
    p2 = next(p for p in pads if p["number"] == "2")
    assert p1["shape"] == "rect"
    assert p2["shape"] in {"circle", "oval"}
    # Pitch: pin 1 sits at -2.54, pin 3 at +2.54.
    xs = sorted({round(p["x"], 3) for p in pads})
    assert xs == [-2.54, 0.0, 2.54]
    # No pad-overlap warnings (1.7 mm pads on 2.54 mm pitch fit cleanly).
    assert res.warnings == [], res.warnings


def test_dispatch_to220_with_mounting_hole(tmp_path: Path):
    """A TO-220 tab's mounting hole is a ``mechanical_holes`` entry (#573): one
    unplated hole at its place, beside the three leads."""
    ext = FootprintExtraction(
        part_number="LM317", package_family="TO-220-3", pin_count=3,
        body_mm=BodyDimensions(width=4.6, length=10.16, height=9.0),
        pads=[
            Pad(number=str(i + 1), position_mm=[(i - 1) * 2.54, 0.0],
                size_mm=[1.7, 1.7], shape="circle", drill_mm=1.1)
            for i in range(3)
        ],
        mechanical_holes=[MechanicalHole(position_mm=[0.0, -8.7], drill_mm=[3.6])],
        pins=[],
    )
    out = tmp_path / "to220mh.pretty" / "LM317.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok, res.error
    mod = res.path.read_text()
    # NPTH pad has empty pin number; the lead pads count 3, total pad count 4.
    assert mod.count("(pad ") == 4
    assert "np_thru_hole" in mod
    # Hole at (0, -8.7).
    assert "(at 0 -8.7)" in mod
    assert "(drill 3.6)" in mod


def test_to220_tab_given_as_an_exposed_pad_is_not_drilled(tmp_path: Path):
    """Its size is the tab's, not a drill's: a 10 mm tab used to become a 10 mm hole
    (#573). The tab of a standing part has no land, so it is left out and named."""
    ext = FootprintExtraction(
        part_number="LM317", package_family="TO-220-3", pin_count=3,
        pads=[Pad(number=str(i + 1), position_mm=[(i - 1) * 2.54, 0.0],
                  size_mm=[1.7, 1.7], shape="circle", drill_mm=1.1) for i in range(3)],
        exposed_pad=ExposedPad(size_mm=[10.0, 12.0], position_mm=[0.0, -8.7]))
    res = build_footprint_from_extraction(ext, tmp_path / "x.kicad_mod", run_kicad_drc=False)
    assert res.ok, res.error
    assert "np_thru_hole" not in res.path.read_text()
    assert any("mechanical_holes" in w for w in res.warnings)


def test_dispatch_to220_refuses_when_pads_missing(tmp_path: Path):
    """TO-220 with no pad data refuses cleanly (structured error, no file)."""
    ext = FootprintExtraction(
        part_number="LM7805", package_family="TO-220", pin_count=3,
        body_mm=BodyDimensions(width=10.2, length=15.9, height=4.6),
        pads=[], pins=[],
    )
    out = tmp_path / "x.pretty" / "lm7805.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok is False
    assert res.path is None
    assert "TO-220" in (res.family_matched or "")
    assert "pads" in (res.error or "").lower() or "lead" in (res.error or "").lower()


def test_dispatch_lqfp_synthetic_32(tmp_path: Path):
    """Synthetic LQFP-32 (0.8 mm pitch, 9×9 body) → 32 perimeter pads, no EP."""
    pitch = 0.8
    half_span = 4.4  # canonical LQFP-32 pad center at ±4.4 mm
    # Generate 8 left-column pads at x = -half_span (matches extractor's per-side enumeration).
    pads = [
        Pad(
            number=str(i + 1),
            position_mm=[-half_span, (i - 3.5) * pitch],
            size_mm=[1.5, 0.45], shape="rect",
        )
        for i in range(8)
    ]
    ext = FootprintExtraction(
        part_number="SYN_LQFP32", package_family="LQFP-32", pin_count=32,
        body_mm=BodyDimensions(width=7.0, length=7.0),  # body, not including leads
        pitch_mm=pitch,
        pads=pads, pins=[],
    )
    out = tmp_path / "lqfp.pretty" / "SYN_LQFP32.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok, res.error
    assert res.family_canonical == "LQFP-32"
    assert res.family_matched == "LQFP"

    mod = res.path.read_text()
    pads_out = _parse_pads(mod)
    # 32 perimeter pads, no exposed pad.
    assert len(pads_out) == 32
    # Pads should be present on both ±X and ±Y rows.
    xs = {round(p["x"], 3) for p in pads_out}
    ys = {round(p["y"], 3) for p in pads_out}
    assert any(x < 0 for x in xs) and any(x > 0 for x in xs)
    assert any(y < 0 for y in ys) and any(y > 0 for y in ys)
    # All SMT (no drill).
    assert all(p["type"] == "smd" for p in pads_out)
    # No overlap warnings; that 24 of the 32 pads were not extracted is said (#573).
    assert len(res.warnings) == 1, res.warnings
    assert res.warnings[0].startswith("8 of 32 pads were extracted")
    assert res.copper_source == "parametric"


def test_dispatch_lqfp_refuses_odd_pincount(tmp_path: Path):
    """LQFP requires pincount % 4 == 0; off-grid pincount surfaces a clean
    structured refusal."""
    ext = FootprintExtraction(
        part_number="WEIRD", package_family="LQFP-31", pin_count=31,
        body_mm=BodyDimensions(width=7.0, length=7.0),
        pitch_mm=0.8,
        pads=[Pad(number="1", position_mm=[-4.4, 0.0],
                  size_mm=[1.5, 0.45], shape="rect")],
        pins=[],
    )
    out = tmp_path / "bad.pretty" / "WEIRD.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok is False
    assert "LQFP" in (res.family_matched or "")
    assert "multiple of 4" in (res.error or "").lower() or "must be" in (res.error or "").lower()


def test_dispatch_sot223_keeps_leads_and_tab(tmp_path: Path):
    """SOT-223 has the same DPAK topology (N leads + 1 large tab) — AMS1117 LDO
    is the canonical example."""
    ext = FootprintExtraction(
        part_number="AMS1117-3.3", package_family="SOT-223-3", pin_count=3,
        body_mm=BodyDimensions(width=3.5, length=6.5, height=1.55),
        pads=[
            Pad(number="1", position_mm=[-2.30, 3.15], size_mm=[1.0, 2.0], shape="rect"),
            Pad(number="2", position_mm=[0.0, 3.15], size_mm=[1.0, 2.0], shape="rect"),
            Pad(number="3", position_mm=[2.30, 3.15], size_mm=[1.0, 2.0], shape="rect"),
            Pad(number="2", position_mm=[0.0, -3.15], size_mm=[3.7, 3.8], shape="rect"),
        ],
        pins=[],
    )
    out = tmp_path / "sot223.pretty" / "AMS1117.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok, res.error
    assert res.family_canonical == "SOT-223-3"
    assert res.family_matched == "SOT-223-3"
    pads = _copper(res.path.read_text())
    # 3 lead pads + 1 tab pad = 4.
    assert len(pads) == 4
    # Drawn with its leads at the bottom, built in KiCad's pose: leads left, tab right.
    tab = next(p for p in pads if p["w"] == 3.8 and p["h"] == 3.7)
    leads = [p for p in pads if p is not tab]
    assert all(l["x"] < 0 for l in leads)
    assert tab["x"] > 0


def test_dispatch_hsoic_with_thermal_pad(tmp_path: Path):
    """HSOIC-8 (SOIC-EP / PowerSO) with rectangular exposed thermal pad →
    9 pads total (8 leads + 1 EP)."""
    ext = FootprintExtraction(
        part_number="TPS54231", package_family="HSOIC-8", pin_count=8,
        body_mm=BodyDimensions(width=3.9, length=4.9, height=1.27),
        pitch_mm=1.27,
        pads=[
            Pad(number=str(i + 1),
                position_mm=[-2.7 if i < 4 else 2.7,
                             (i % 4 - 1.5) * 1.27 * (-1 if i >= 4 else 1)],
                size_mm=[1.55, 0.6], shape="rect")
            for i in range(8)
        ],
        exposed_pad=ExposedPad(size_mm=[2.5, 3.0], position_mm=[0, 0]),
        pins=[],
    )
    out = tmp_path / "hsoic.pretty" / "TPS54231.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok, res.error
    assert res.family_canonical == "HSOIC-8"
    assert res.family_matched == "HSOIC"
    mod = res.path.read_text()
    # 8 leads + 1 EP = 9 pads.
    assert len(_copper(mod)) == 9
    # EP is pad 9, centered, with the rectangular 2.5×3.0 dims.
    assert "pad 9 " in mod
    # Verify pad 9 is rectangular EP (square EP would have w==h after the
    # generator's "if equal, treat as square" simplification).
    pads = _parse_pads(mod)
    ep = next(p for p in pads if p["number"] == "9")
    assert ep["w"] == 2.5
    assert ep["h"] == 3.0


def test_dispatch_soic_without_ep_still_works(tmp_path: Path):
    """Backward-compat: plain SOIC-8 (no exposed_pad) still emits 8-pad
    footprint without an EP."""
    ext = SAMPLE_FIXTURES["LM358"]
    out = tmp_path / "lm.pretty" / "LM358.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok, res.error
    pads = _parse_pads(res.path.read_text())
    # 8 leads, no EP.
    assert len(pads) == 8
    assert not any(p["number"] == "9" for p in pads)


def test_dispatch_to252_dpak_3lead(tmp_path: Path):
    """Canonical 3-lead DPAK (TO-252-3, e.g. AOD409 MOSFET): 3 small lead
    pads in a bottom row + 1 large drain tab on top. Tab pin number = 2."""
    ext = FootprintExtraction(
        part_number="AOD409", package_family="TO-252-3", pin_count=3,
        body_mm=BodyDimensions(width=6.1, length=6.7, height=2.3),
        pads=[
            # Three lead pads at +Y with 2.286 mm pitch (DPAK canonical).
            Pad(number="1", position_mm=[-2.286, 2.6],
                size_mm=[1.6, 2.5], shape="rect"),
            Pad(number="2", position_mm=[0.0, 2.6],
                size_mm=[1.6, 2.5], shape="rect"),
            Pad(number="3", position_mm=[2.286, 2.6],
                size_mm=[1.6, 2.5], shape="rect"),
            # Large drain tab at -Y. Same pin number as pin 2 by convention.
            Pad(number="2", position_mm=[0.0, -2.6],
                size_mm=[5.5, 6.0], shape="rect"),
        ],
        pins=[],
    )
    out = tmp_path / "dpak.pretty" / "AOD409.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok, res.error
    assert res.family_canonical == "TO-252-3"
    assert res.family_matched == "TO-252-3"

    mod = res.path.read_text()
    pads = _copper(mod)
    # 3 leads + 1 tab = 4 pads.
    assert len(pads) == 4
    # All SMT.
    assert all(p["type"] == "smd" for p in pads)
    # KiCad's pose, whatever way the drawing lies: the lead row at -X, the tab at +X.
    leads = [p for p in pads if p["x"] < 0]
    assert len(leads) == 3
    # Lead pitch = 2.286, pin 1 at the top.
    ys = sorted(p["y"] for p in leads)
    assert abs(ys[1] - ys[0] - 2.286) < 0.01
    assert next(p["y"] for p in leads if p["number"] == "1") == ys[0]
    tabs = [p for p in pads if p["x"] > 0]
    assert len(tabs) == 1
    assert tabs[0]["w"] == 6.0 and tabs[0]["h"] == 5.5
    assert tabs[0]["number"] == "2"
    assert [i["kind"] for i in res.issues] == ["turned"]


def test_dispatch_to252_d2pak_5lead(tmp_path: Path):
    """5-lead D2PAK (TO-263-5) — wider variant with 5 small leads + tab."""
    ext = FootprintExtraction(
        part_number="LM2596S", package_family="TO-263-5", pin_count=5,
        body_mm=BodyDimensions(width=10.16, length=15.24, height=4.57),
        pads=[
            Pad(number=str(i + 1), position_mm=[(i - 2) * 1.70, 4.5],
                size_mm=[1.3, 2.6], shape="rect")
            for i in range(5)
        ] + [
            Pad(number="3", position_mm=[0.0, -4.5],
                size_mm=[9.5, 8.0], shape="rect"),
        ],
        pins=[],
    )
    out = tmp_path / "d2pak.pretty" / "LM2596S.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok, res.error
    assert res.family_canonical == "TO-263-5"
    mod = res.path.read_text()
    pads = _copper(mod)
    # 5 leads + 1 tab = 6 pads.
    assert len(pads) == 6


def test_dispatch_to252_refuses_when_no_clear_tab(tmp_path: Path):
    """When all pads have similar areas (no obvious tab), refuse — emitting
    a DPAK without identifying the drain tab would produce a wrong footprint."""
    ext = FootprintExtraction(
        part_number="WEIRD", package_family="TO-252", pin_count=3,
        body_mm=BodyDimensions(width=6.0, length=6.0),
        pads=[
            Pad(number=str(i + 1), position_mm=[(i - 1) * 2.0, 0.0],
                size_mm=[1.6, 2.5], shape="rect")
            for i in range(3)
        ],  # All same area — no big tab.
        pins=[],
    )
    out = tmp_path / "bad.pretty" / "WEIRD.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok is False
    assert "TO-252" in (res.family_matched or "")
    assert "drain" in (res.error or "").lower() or "tab" in (res.error or "").lower()


@pytest.mark.parametrize(
    "family,canonical",
    [
        ("VQFN-32", "VQFN-32"),
        ("TQFN-16", "TQFN-16"),
        ("HVQFN-48", "HVQFN-48"),
        ("MLF-20", "MLF-20"),
        ("LGA-16", "LGA-16"),
    ],
)
def test_dispatch_qfn_aliases(tmp_path: Path, family: str, canonical: str):
    """VQFN / TQFN / HVQFN / MLF / LGA all route through the QFN generator."""
    pincount = int(canonical.rsplit("-", 1)[1])
    n_per_side = pincount // 4
    pitch = 0.5
    half_span = (n_per_side - 1) * pitch / 2 + 1.0  # leave room for the pad
    # Build pads on just the left side; dispatcher uses max|pos| for span.
    pads = [
        Pad(number=str(i + 1),
            position_mm=[-half_span, (i - (n_per_side - 1) / 2) * pitch],
            size_mm=[0.3, 0.25], shape="roundrect")
        for i in range(n_per_side)
    ]
    ext = FootprintExtraction(
        part_number=f"SYN_{canonical}", package_family=family, pin_count=pincount,
        body_mm=BodyDimensions(width=3.0, length=3.0),
        pitch_mm=pitch, pads=pads, pins=[],
    )
    out = tmp_path / f"{canonical}.pretty" / f"SYN_{canonical}.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok, res.error
    assert res.family_canonical == canonical
    # Prefix-based routing — the matched label is the prefix.
    assert res.family_matched in {"VQFN", "TQFN", "HVQFN", "MLF", "LGA"}
    # All four sides emitted regardless of the per-side pad input.
    mod = res.path.read_text()
    pads_out = _parse_pads(mod)
    assert len(pads_out) == pincount


def test_dispatch_qfn_rectangular_body(tmp_path: Path):
    """Rectangular-bodied QFN (e.g. DFN-8 4×3 mm) lays out pads on a
    rectangular grid — span on X differs from span on Y."""
    # Build a synthetic DFN-8 where left/right rows sit at ±1.85 (X span 3.7)
    # and the body is 4 (X) × 3 (Y); pad row Y span 2.4.
    pads = [
        Pad(number=str(i + 1),
            position_mm=[-1.85 + (i // 2) * 3.7, -0.6 + (i % 2) * 1.2],
            size_mm=[0.8, 0.25], shape="roundrect")
        for i in range(8)
    ]
    # Easier: just give 4 left-side pads with explicit X / Y spans.
    pads = [
        Pad(number=str(i + 1), position_mm=[-1.85, (i - 1.5) * 0.5],
            size_mm=[0.8, 0.25], shape="roundrect")
        for i in range(2)  # representative L-row pads
    ] + [
        Pad(number=str(i + 3), position_mm=[(i - 0.5) * 1.0, 1.2],
            size_mm=[0.25, 0.8], shape="roundrect")
        for i in range(2)  # representative bottom-row pads
    ]
    ext = FootprintExtraction(
        part_number="SYN_DFN8_RECT", package_family="QFN-8", pin_count=8,
        body_mm=BodyDimensions(width=3.0, length=4.0),  # length(X)=4, width(Y)=3
        pitch_mm=0.5, pads=pads, pins=[],
    )
    out = tmp_path / "rect.pretty" / "SYN_DFN8_RECT.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok, res.error
    mod = res.path.read_text()
    pads_out = _parse_pads(mod)
    assert len(pads_out) == 8
    # Body length (X) ≠ body width (Y) → fab outline must be rectangular.
    # The F.Fab outline spans 4 × 3 (its pin-1 corner is chamfered since
    # SR-2658, so read the extents rather than one corner's start point).
    xs, ys = [], []
    for line in re.findall(r"\(fp_line[^\n]*F\.Fab[^\n]*", mod):
        for m in re.finditer(r"\((?:start|end) (-?[\d.]+) (-?[\d.]+)\)", line):
            xs.append(float(m.group(1)))
            ys.append(float(m.group(2)))
    assert (min(xs), min(ys), max(xs), max(ys)) == pytest.approx((-2, -1.5, 2, 1.5))


def test_dispatch_qfn_with_exposed_pad(tmp_path: Path):
    """Synthetic QFN-20-1EP extraction → footprint has 21 pads (20 perim + EP)."""
    ext = FootprintExtraction(
        part_number="SYNTHETIC_QFN20",
        package_family="QFN-20-1EP", pin_count=20,
        body_mm=BodyDimensions(width=4.0, length=4.0),
        pitch_mm=0.5,
        pads=[
            # 5 pads per side; positions consistent with pad_span=3.7.
            # Only one side is needed — the dispatcher uses |position|max for span.
            Pad(
                number=str(i + 1), position_mm=[-1.85, i * 0.5 - 1.0],
                size_mm=[0.7, 0.25], shape="roundrect",
            )
            for i in range(5)
        ],
        exposed_pad=ExposedPad(size_mm=[2.5, 2.5], position_mm=[0.0, 0.0]),
        pins=[],
    )
    out = tmp_path / "qfn.pretty" / "Q.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)

    assert res.ok, res.error
    assert res.family_canonical == "QFN-20-1EP"
    pads = _copper(res.path.read_text())
    # Generator regenerates all 20 perimeter pads on 4 sides + the EP = 21.
    assert len(pads) == 21
    ep = next(p for p in pads if p["number"] == "21")
    assert ep["x"] == 0.0 and ep["y"] == 0.0
    assert ep["w"] == ep["h"] == 2.5


# --- dispatch: unsupported families ----------------------------------------


def test_unsupported_family_returns_structured_error(tmp_path: Path):
    """Any family whose canonicalized prefix isn't in the dispatch table
    falls into the generic "unsupported family" bucket. All standard silicon
    families have landed; this guards the generic refusal path with a
    deliberately-fabricated nonsense family."""
    ext = FootprintExtraction(
        part_number="NOPE", package_family="XYZZY-42", pin_count=42,
        body_mm=BodyDimensions(width=3.0, length=3.0),
        pads=[], pins=[],
    )
    out = tmp_path / "x.pretty" / "xyzzy.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)

    assert isinstance(res, BuildResult)
    assert res.ok is False
    assert res.path is None
    assert "unsupported" in (res.error or "").lower()
    assert "XYZZY-42" in (res.error or "")


def test_dispatch_bga_fully_populated_wlcsp(tmp_path: Path):
    """5×5 WLCSP at 0.4 mm pitch (e.g. an accelerometer or sensor) — fully
    populated, 25 pads, JEDEC names A1..E5. No depopulation."""
    from kicad_mcp.extraction import BallGrid
    ext = FootprintExtraction(
        part_number="LIS3DH_WLCSP", package_family="WLCSP-25", pin_count=25,
        body_mm=BodyDimensions(width=2.2, length=2.2, height=0.5),
        ball_grid=BallGrid(
            rows="A-E", cols="1-5",
            pitch_mm=0.4, ball_diameter_mm=0.25,
            depopulated_balls=[],
        ),
        pads=[], pins=[],
    )
    out = tmp_path / "wlcsp.pretty" / "LIS3DH.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok, res.error
    assert res.family_canonical == "WLCSP-25"
    assert res.family_matched == "WLCSP"

    mod = res.path.read_text()
    pads = _parse_pads(mod)
    assert len(pads) == 25
    # All circular SMT pads.
    assert all(p["type"] == "smd" for p in pads)
    assert all(p["shape"] == "circle" for p in pads)
    # JEDEC designators present.
    numbers = {p["number"] for p in pads}
    assert "A1" in numbers and "E5" in numbers
    assert "C3" in numbers  # center pad
    # Pad diameter defaults to 0.75 × ball = 0.1875.
    assert abs(pads[0]["w"] - 0.1875) < 1e-6


def test_dispatch_bga_with_corner_depopulation(tmp_path: Path):
    """16×16 BGA-256 at 0.8 mm pitch with 4-corner depopulation (common pattern
    for Artix-7-class parts). Expected: 256 grid positions - 4 corners = 252 pads."""
    from kicad_mcp.extraction import BallGrid
    ext = FootprintExtraction(
        part_number="XC7A35T_FBG484_PARTIAL", package_family="FBGA-252",
        pin_count=252,
        body_mm=BodyDimensions(width=17.0, length=17.0, height=1.8),
        ball_grid=BallGrid(
            rows="A-T",  # 16 rows: A B C D E F G H J K L M N P R T (skip I, O, Q, S)
            cols="1-16",
            pitch_mm=0.8, ball_diameter_mm=0.4,
            depopulated_balls=["A1", "A16", "T1", "T16"],
        ),
        pads=[], pins=[],
    )
    out = tmp_path / "fbga.pretty" / "XC7A_PARTIAL.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok, res.error
    assert res.family_canonical == "FBGA-252"
    assert res.family_matched == "FBGA"

    mod = res.path.read_text()
    pads = _parse_pads(mod)
    # 16 × 16 = 256 grid positions; 4 corners depopulated; 252 pads emitted.
    assert len(pads) == 252
    numbers = {p["number"] for p in pads}
    assert "A1" not in numbers
    assert "A16" not in numbers
    assert "T1" not in numbers
    assert "T16" not in numbers
    # Adjacent corner positions ARE present.
    assert "A2" in numbers
    assert "B1" in numbers
    assert "T2" in numbers
    # JEDEC skip letters: row 9 is "J" (not "I"); row 13 is "N", row 14 is "P" (not "O").
    assert any(n.startswith("J") for n in numbers)
    assert not any(n.startswith("I") for n in numbers)
    assert not any(n.startswith("O") for n in numbers)
    assert not any(n.startswith("Q") for n in numbers)
    assert not any(n.startswith("S") for n in numbers)


def test_dispatch_bga_refuses_when_ball_grid_missing(tmp_path: Path):
    """BGA family without a populated ball_grid → structured refusal. The
    pads[] list alone isn't enough — we need pitch + grid extent."""
    ext = FootprintExtraction(
        part_number="MYSTERY_BGA", package_family="BGA-100", pin_count=100,
        body_mm=BodyDimensions(width=10.0, length=10.0),
        pads=[], pins=[],
        # ball_grid is None (default).
    )
    out = tmp_path / "bga.pretty" / "MYSTERY.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok is False
    assert "BGA" in (res.family_matched or "")
    assert "ball_grid" in (res.error or "").lower()


def test_parse_jedec_row_range():
    """JEDEC row letters A-Y skip I, O, Q, S, X, Z. 'A-P' → 14 rows."""
    from kicad_mcp.footprints import parse_jedec_row_range
    assert parse_jedec_row_range("A") == 1
    assert parse_jedec_row_range("A-H") == 8  # straight A..H, no skips
    assert parse_jedec_row_range("A-K") == 10  # skips I → A,B,C,D,E,F,G,H,J,K
    assert parse_jedec_row_range("A-P") == 14  # skips I and O
    assert parse_jedec_row_range("A-T") == 16  # skips I, O, Q, S
    assert parse_jedec_row_range("A-Y") == 20  # all skips applied

    with pytest.raises(ValueError, match="non-JEDEC letter"):
        parse_jedec_row_range("A-I")  # I is skipped
    with pytest.raises(ValueError, match="non-JEDEC letter"):
        parse_jedec_row_range("A-O")


# --- Part 2: JEDEC row lettering past 20 rows (issue SR-255) ------------------


_JEDEC_EXCLUDED = set("IOQSXZ")


def test_jedec_bga_rows_single_letters():
    """First 20 rows are the JEDEC single letters, skipping I/O/Q/S/X/Z."""
    from kicad_mcp.footprints.generators import _jedec_bga_rows
    assert _jedec_bga_rows(20) == list("ABCDEFGHJKLMNPRTUVWY")
    # No excluded letter appears.
    assert not (set("".join(_jedec_bga_rows(20))) & _JEDEC_EXCLUDED)


def test_jedec_bga_rows_doubles_past_twenty():
    """Row 21+ doubles up: ...W, Y, AA, AB, AC, AD, AE for n=25."""
    from kicad_mcp.footprints.generators import _jedec_bga_rows
    rows = _jedec_bga_rows(25)
    assert rows[-7:] == ["W", "Y", "AA", "AB", "AC", "AD", "AE"]
    # Neither position of any double letter uses an excluded letter.
    for r in rows:
        assert not (set(r) & _JEDEC_EXCLUDED), r


def test_jedec_bga_rows_double_letter_wrap():
    """After AY the second letter wraps and the first advances: ...AY, BA, BB."""
    from kicad_mcp.footprints.generators import _jedec_bga_rows
    rows = _jedec_bga_rows(42)
    # 20 singles + AA..AY (20) = 40, so index 39 == "AY", 40 == "BA", 41 == "BB".
    assert rows[39] == "AY"
    assert rows[40] == "BA"
    assert rows[41] == "BB"
    assert not (set("".join(rows)) & _JEDEC_EXCLUDED)


def test_parse_jedec_row_range_double_letters():
    """Row ranges spanning into double letters count correctly."""
    from kicad_mcp.footprints import parse_jedec_row_range
    assert parse_jedec_row_range("AA") == 21   # 20 singles + AA
    assert parse_jedec_row_range("A-AA") == 21
    assert parse_jedec_row_range("A-AC") == 23  # AA, AB, AC
    with pytest.raises(ValueError, match="non-JEDEC letter"):
        parse_jedec_row_range("A-AI")  # I excluded in second position


def test_bga_generator_emits_double_letter_rows():
    """A 24-row BGA emits AA..AD designators with no excluded letters."""
    from kicad_mcp.footprints import bga
    fp = bga(
        name="BGA_24x2",
        rows=24, cols=2,
        pitch_mm=0.8, ball_diameter_mm=0.4,
    )
    from KicadModTree import Pad as _KPad
    numbers = {p.number for p in fp.getNormalChilds() if isinstance(p, _KPad)}
    assert "AA1" in numbers
    assert "AD2" in numbers  # row 24 == "AD"
    assert "Y1" in numbers   # row 20
    # No emitted designator carries an excluded row letter.
    for n in numbers:
        row_part = re.match(r"([A-Z]+)\d+", n).group(1)
        assert not (set(row_part) & _JEDEC_EXCLUDED), n


# --- Part 1: extraction ball → signal map lands on emitted pads (SR-255) ------


def test_bga_generator_signal_map_attaches_pin_functions():
    """The bga generator attaches signal names from signal_map onto pads as
    pinfunction, keeping pad number == ball designator."""
    from kicad_mcp.footprints import bga
    from KicadModTree import Pad as _KPad
    sig_map = {"A1": "VDD", "A2": "GND", "B1": "IO0", "b2": "IO1"}  # mixed case
    fp = bga(
        name="BGA_signal",
        rows=2, cols=2,
        pitch_mm=0.5, ball_diameter_mm=0.3,
        signal_map=sig_map,
    )
    pads = {p.number: p for p in fp.getNormalChilds() if isinstance(p, _KPad)}
    assert pads["A1"].pinfunction == "VDD"
    assert pads["A2"].pinfunction == "GND"
    assert pads["B1"].pinfunction == "IO0"
    assert pads["B2"].pinfunction == "IO1"  # lower-case key matched
    # Pad numbers stay the ball designators (symbol↔footprint binding key).
    assert set(pads) == {"A1", "A2", "B1", "B2"}


def test_dispatch_bga_threads_pinout_signal_names(tmp_path: Path):
    """A BGA extraction whose pins[] carries ball→signal names (as the pinout
    second pass produces) threads those onto the emitted footprint pads."""
    from kicad_mcp.extraction import BallGrid, Pin
    from kicad_mcp.extraction.generate import _dispatch_bga
    from KicadModTree import Pad as _KPad

    ext = FootprintExtraction(
        part_number="SYNTH_BGA4", package_family="FBGA-4", pin_count=4,
        body_mm=BodyDimensions(width=2.0, length=2.0, height=0.5),
        ball_grid=BallGrid(
            rows="A-B", cols="1-2",
            pitch_mm=0.5, ball_diameter_mm=0.3,
            depopulated_balls=[],
        ),
        pads=[],
        pins=[
            Pin(number="A1", name="VCCIO_3", function="power_in"),
            Pin(number="A2", name="GND", function="ground"),
            Pin(number="B1", name="SPI_CLK", function="clock"),
            # B2 intentionally has no signal name — should stay unmapped.
            Pin(number="B2", name=None, function="unclassified"),
        ],
    )
    fp = _dispatch_bga(ext, "FBGA-4")
    pads = {p.number: p for p in fp.getNormalChilds() if isinstance(p, _KPad)}
    assert pads["A1"].pinfunction == "VCCIO_3"
    assert pads["A2"].pinfunction == "GND"
    assert pads["B1"].pinfunction == "SPI_CLK"
    # Unmapped ball: no pinfunction attribute set.
    assert not getattr(pads["B2"], "pinfunction", None)


@pytest.mark.parametrize(
    "fixture_key",
    ["NE555N", "SN7400N", "2N3904", "SN74LVC245APWR", "LM358"],
)
def test_full_dispatch_table_builds_kicad_mod(tmp_path: Path, fixture_key):
    """All SAMPLE_FIXTURES corpus parts now dispatch to a real generator
    after the TO-92 + SOT-23 additions. Smoke-tests every family path."""
    ext = SAMPLE_FIXTURES[fixture_key]
    out = tmp_path / "f.pretty" / f"{fixture_key}.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok is True, res.error
    assert res.path is not None and res.path.is_file()
    mod = res.path.read_text()
    assert ext.pin_count == mod.count("(pad ")


@pytest.mark.parametrize("fixture_key", ["NE555N", "SN7400N"])
def test_dip_dispatch_builds_kicad_mod(tmp_path: Path, fixture_key):
    """DIP-8 and DIP-14 fixtures build cleanly via the new dip generator."""
    ext = SAMPLE_FIXTURES[fixture_key]
    out = tmp_path / "dip.pretty" / f"{fixture_key}.kicad_mod"
    res = build_footprint_from_extraction(ext, out, run_kicad_drc=False)
    assert res.ok is True, res.error
    assert res.path is not None and res.path.is_file()
    mod = res.path.read_text()
    # THT pads with drill, *.Cu / *.Mask layers
    assert "thru_hole" in mod
    assert "drill 0.8" in mod
    assert ext.pin_count == mod.count("(pad ")


def test_unsupported_bga_returns_structured_error(tmp_path: Path):
    """Synthetic BGA fixture: no dispatch target, clean refusal."""
    ext = FootprintExtraction(
        part_number="XC7A35T-1CPG236I", package_family="BGA-236", pin_count=236,
        body_mm=BodyDimensions(width=10.0, length=10.0),
        pads=[], pins=[],
    )
    res = build_footprint_from_extraction(ext, tmp_path / "bga" / "f.kicad_mod", run_kicad_drc=False)
    assert res.ok is False
    assert "BGA" in (res.error or "")


def test_refuses_when_pad_size_missing(tmp_path: Path):
    """When pads[] is empty, we refuse rather than guess IPC defaults —
    preserving the extractor's contract that silence ≠ fabrication."""
    ext = FootprintExtraction(
        part_number="X", package_family="SOIC-8", pin_count=8,
        body_mm=BodyDimensions(width=3.9, length=4.9), pitch_mm=1.27,
        pads=[], pins=[],
    )
    res = build_footprint_from_extraction(ext, tmp_path / "x" / "f.kicad_mod", run_kicad_drc=False)
    assert res.ok is False
    assert "pads" in (res.error or "").lower()


# --- structural validation via kicad-cli -----------------------------------


@need_kicad_cli
def test_generated_mod_validates_via_kicad_cli(tmp_path: Path):
    """Pipe the emitted .kicad_mod through ``kicad-cli fp export svg`` as a
    structural validator (same pattern as ``test_footprints.py``).
    """
    ext = SAMPLE_FIXTURES["LM358"]
    mod = tmp_path / "lm.pretty" / "LM358_SOIC-8.kicad_mod"
    res = build_footprint_from_extraction(ext, mod, run_kicad_drc=False)
    assert res.ok

    svg_out = tmp_path / "out.svg"
    render_footprint_to_svg(res.path, svg_out)
    assert svg_out.exists() and svg_out.stat().st_size > 1000
    content = svg_out.read_text()
    assert content.lstrip().startswith("<?xml") or "<svg" in content


# --- review sheet ----------------------------------------------------------


@need_kicad_cli
@need_pdftoppm
def test_render_review_sheet_produces_html_with_both_images(tmp_path: Path):
    """End-to-end: for LM358 + its committed PDF, the review sheet has
    both an SVG reference and a PNG reference in the HTML."""
    pdf = _corpus_pdf("tier2_smt_jellybean", "LM358_SOIC8")
    if not pdf.is_file():
        pytest.skip(f"corpus PDF missing: {pdf}")

    out = tmp_path / "review"
    result = render_review_sheet(SAMPLE_FIXTURES["LM358"], pdf, out)

    assert result["ok"], result.get("error")
    assert Path(result["html"]).exists()
    assert Path(result["svg"]).exists()
    assert Path(result["png"]).exists()

    html_text = Path(result["html"]).read_text()
    # Both images present in HTML
    assert "extraction.svg" in html_text
    assert "datasheet_page.png" in html_text
    # Dims table renders
    assert "SOIC-8" in html_text
    assert "pitch_mm" in html_text
    assert "pad_size_mm" in html_text
    # 1.55×0.6 literal from the fixture appears
    assert "1.55" in html_text


def test_review_sheet_surfaces_build_failure_for_unsupported(tmp_path: Path):
    """Unsupported family: review sheet bubbles the build error rather
    than attempting to render an unmade .kicad_mod. Uses a synthetic
    LM7805 TO-220 fixture (still unsupported, unlike the corpus parts)."""
    synthetic = FootprintExtraction(
        part_number="LM7805", package_family="TO-220", pin_count=3,
        body_mm=BodyDimensions(width=10.2, length=15.9, height=4.6),
        pads=[], pins=[],
    )
    result = render_review_sheet(synthetic, tmp_path / "x.pdf", tmp_path / "review")
    assert result["ok"] is False
    assert "TO-220" in (result.get("error") or "") or "TO220" in (result.get("error") or "")


# --- CLI -------------------------------------------------------------------


def test_cli_generate_subcommand(tmp_path: Path, monkeypatch):
    """`python -m kicad_mcp.extraction generate <pdf>` wires extract →
    build → review together. We monkeypatch the extractor so we never call
    the real API, and gate the render step with --no-render so the test
    passes even when kicad-cli / pdftoppm are absent.
    """
    from kicad_mcp.extraction import __main__ as main_mod
    from kicad_mcp.extraction.extractor import ExtractionResult

    pdf = tmp_path / "fake.pdf"
    pdf.write_bytes(b"%PDF-1.4\n" + b"x" * 1024)

    def fake_extract(path, *, part_number_hint=None, **_kwargs):
        return ExtractionResult(
            ok=True, pdf_path=str(path),
            extraction=SAMPLE_FIXTURES["LM358"],
        )

    monkeypatch.setattr(main_mod, "extract_footprint_dims", fake_extract)

    out_dir = tmp_path / "LM358"
    rc = main_mod.main([
        "generate", str(pdf), "--out", str(out_dir), "--no-render",
    ])
    assert rc == 0

    # .kicad_mod landed at the expected path.
    mods = list(out_dir.rglob("*.kicad_mod"))
    assert mods, f"no .kicad_mod in {out_dir}"
    assert mods[0].stat().st_size > 0
