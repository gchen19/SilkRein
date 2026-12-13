"""Tests for PourStyle — parameterized zone fill (SR-310 lane 3).

The historical hardcoded thermal gap/bridge (0.5/0.5) and solid fill become
per-call knobs. Three guards:

* **Byte-identity**: the default style reproduces the historical emission
  exactly (the Phase-16 default-off contract; the existing pour/stitching
  suites pin the same bytes end-to-end).
* **Token pins**: custom thermal geometry and the hatched-fill grammar
  (pinned against a real KiCad demo board's save format).
* **KiCad round-trip**: a hatched-pour board survives ``kicad-cli`` zone
  refill — KiCad itself parses the grammar, computes a fill, and keeps
  ``(mode hatch)`` — the empirical proof the tokens are right.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import (
    PourStyle, _emit_zone, build_pcb)

_PTS = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]

_SPEC = {
    "parts": [
        {"ref": "R1", "value": "1k", "footprint": "0603"},
        {"ref": "R2", "value": "1k", "footprint": "0603"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]},
    ],
}


# --- byte-identity + token pins ---------------------------------------------

def test_default_style_is_byte_identical_to_historical_block():
    baseline = _emit_zone(2, "GND", "B.Cu", _PTS)
    styled = _emit_zone(2, "GND", "B.Cu", _PTS, style=PourStyle())
    assert styled == baseline
    # The historical hardcoded tokens, verbatim.
    assert "(thermal_gap 0.5)" in baseline
    assert "(thermal_bridge_width 0.5)" in baseline
    assert "(min_thickness 0.25)" in baseline
    assert "(mode hatch)" not in baseline


def test_default_build_pcb_pour_is_byte_identical(tmp_path):
    a = tmp_path / "a.kicad_pcb"
    b = tmp_path / "b.kicad_pcb"
    build_pcb(_SPEC, a, generate_pours=True)
    build_pcb(_SPEC, b, generate_pours=True, pour_style=PourStyle())
    assert a.read_bytes() == b.read_bytes()


def test_custom_thermal_geometry_tokens():
    z = _emit_zone(2, "GND", "B.Cu", _PTS,
                   style=PourStyle(thermal_gap_mm=0.3, thermal_bridge_mm=0.4,
                                   min_thickness_mm=0.2))
    assert "(thermal_gap 0.3)" in z
    assert "(thermal_bridge_width 0.4)" in z
    assert "(min_thickness 0.2)" in z


def test_solid_tie_ignores_thermal_geometry():
    # thermal=False (solid pad tie) has no thermal tokens regardless of style.
    z = _emit_zone(2, "GND", "B.Cu", _PTS, thermal=False,
                   style=PourStyle(thermal_gap_mm=0.3))
    assert "thermal_gap" not in z
    assert "(connect_pads yes" in z


def test_hatched_fill_grammar_matches_kicad_save_format():
    z = _emit_zone(2, "GND", "B.Cu", _PTS,
                   style=PourStyle(fill_mode="hatched", hatch_thickness_mm=1.0,
                                   hatch_gap_mm=1.5))
    # Token order pinned against a real KiCad demo board's saved zone:
    # mode → thermal → hatch_* → island_removal.
    body = z[z.index("(fill yes"):]
    order = [m for m in re.findall(
        r"\((mode hatch|thermal_gap|thermal_bridge_width|hatch_thickness"
        r"|hatch_gap|hatch_orientation|hatch_border_algorithm"
        r"|hatch_min_hole_area|island_removal_mode)", body)]
    assert order == ["mode hatch", "thermal_gap", "thermal_bridge_width",
                     "hatch_thickness", "hatch_gap", "hatch_orientation",
                     "hatch_border_algorithm", "hatch_min_hole_area",
                     "island_removal_mode"]
    assert "(hatch_thickness 1)" in z
    assert "(hatch_gap 1.5)" in z


def test_invalid_fill_mode_rejected():
    with pytest.raises(ValueError, match="fill_mode"):
        PourStyle(fill_mode="sparse")


def test_invalid_hatch_border_algorithm_rejected():
    with pytest.raises(ValueError, match="hatch_border_algorithm"):
        PourStyle(hatch_border_algorithm="bogus")


def test_hatch_border_and_hole_area_are_style_fields():
    # Once-hardcoded literals are proper PourStyle fields (no second regime).
    z = _emit_zone(2, "GND", "B.Cu", _PTS,
                   style=PourStyle(fill_mode="hatched",
                                   hatch_border_algorithm="min_thickness",
                                   hatch_min_hole_area_mm2=0.5))
    assert "(hatch_border_algorithm min_thickness)" in z
    assert "(hatch_min_hole_area 0.5)" in z


# --- KiCad round-trip: the grammar is real ----------------------------------

def test_hatched_pour_survives_kicad_refill(tmp_path):
    from kicad_mcp.cli import KiCadCli
    try:
        cli = KiCadCli()
    except Exception as exc:  # no kicad-cli on this box
        pytest.skip(f"kicad-cli not available: {exc}")
    if not (shutil.which(cli.binary) or Path(cli.binary).exists()):
        pytest.skip("kicad-cli not available")
    pcb = tmp_path / "hatched.kicad_pcb"
    out = build_pcb(_SPEC, pcb, generate_pours=True,
                    pour_style=PourStyle(fill_mode="hatched"))
    assert out["ok"]
    assert "(mode hatch)" in pcb.read_text()
    cli.refill_zones(pcb)  # KiCad parses + fills; raises/garbles on bad grammar
    txt = pcb.read_text()
    assert "(mode hatch)" in txt          # style survives KiCad's own save
    assert "(filled_polygon" in txt       # and a fill was actually computed
