"""Tests for the RF stitching-fence generator (SR-310 lane 4).

The load-bearing property: the generator is the A3 ``stitching_fence``
checker's dual — a generated fence must make the checker PASS by
construction. So the closing test runs the real checker on the fenced board;
geometry/validation/collision behavior is pinned by unit tests.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import build_pcb
from kicad_mcp.authoring.rf_fence import _perimeter_ring, generate_rf_fence
from kicad_mcp.analysis.rf_rules import lambda_g_mm

_EPS = 4.4
_FMAX = 5e9
_REGION = (5.0, 5.0, 15.0, 15.0)

_SPEC = {
    "parts": [
        {"ref": "R1", "value": "1k", "footprint": "0603"},
        {"ref": "R2", "value": "1k", "footprint": "0603"},
    ],
    "nets": [
        {"name": "RFIN", "nodes": [["R1", "1"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]},
    ],
}


def _board(tmp_path: Path) -> Path:
    pcb = tmp_path / "rf.kicad_pcb"
    # A generous outline margin so an in-board region + fence ring fits
    # comfortably inside Edge.Cuts (the edge guard has its own test below).
    assert build_pcb(_SPEC, pcb, place_board=True,
                     outline_margin_mm=25.0)["ok"]
    return pcb


def _outline_bbox(pcb: Path) -> tuple:
    from silkroute.core.copper_geometry import read_board_copper
    pts = [p for loop in read_board_copper(pcb).outline_loops for p in loop]
    xs, ys = zip(*pts, strict=True)
    return (min(xs), min(ys), max(xs), max(ys))


def _inboard_region(pcb: Path, side: float = 10.0) -> tuple:
    """A region well inside the board outline — place_board centres parts on
    the A4 page, so absolute coords like (5,5) are nowhere near the board."""
    x0, y0, x1, y1 = _outline_bbox(pcb)
    return (x0 + 8.0, y0 + 8.0, x0 + 8.0 + side, y0 + 8.0 + side)


# --- geometry ---------------------------------------------------------------

def test_perimeter_ring_spacing_and_corners():
    ring = _perimeter_ring((0, 0, 10, 10), offset_mm=1.0, pitch_mm=3.0)
    # Expanded rect corners are all present.
    for corner in [(-1, -1), (11, -1), (11, 11), (-1, 11)]:
        assert tuple(map(float, corner)) in ring
    # Consecutive spacing never exceeds the pitch (cyclically).
    for i in range(len(ring)):
        ax, ay = ring[i]
        bx, by = ring[(i + 1) % len(ring)]
        assert math.hypot(bx - ax, by - ay) <= 3.0 + 1e-9


def test_auto_pitch_satisfies_fence_threshold():
    # Worst perimeter sample sits mid-span: sqrt(offset² + (pitch/2)²) must
    # stay ≤ λ_g/20 — the sizing formula's defining property.
    lam = lambda_g_mm(_FMAX, _EPS)
    thresh = lam / 20.0
    offset = 0.5
    auto = 2.0 * math.sqrt(thresh ** 2 - offset ** 2)
    assert math.hypot(offset, auto / 2.0) <= thresh + 1e-9


# --- validation -------------------------------------------------------------

def test_offset_beyond_threshold_rejected(tmp_path):
    out = generate_rf_fence(
        _board(tmp_path), f_max_hz=_FMAX, region=_REGION,
        offset_mm=50.0, dielectric_eps_r=_EPS, verify=False)
    assert not out["ok"]
    assert "cannot satisfy the fence check" in out["reason"]


def test_missing_reference_net_rejected(tmp_path):
    out = generate_rf_fence(
        _board(tmp_path), f_max_hz=_FMAX, region=_REGION,
        reference_net="AGND", dielectric_eps_r=_EPS, verify=False)
    assert not out["ok"]
    assert "AGND" in out["reason"]


def test_no_eps_and_no_stackup_rejected(tmp_path):
    out = generate_rf_fence(
        _board(tmp_path), f_max_hz=_FMAX, region=_REGION, verify=False)
    assert not out["ok"]
    assert "eps_r" in out["reason"]


# --- generation -------------------------------------------------------------

def test_fence_vias_appended_input_untouched(tmp_path):
    pcb = _board(tmp_path)
    region = _inboard_region(pcb)
    before = pcb.read_bytes()
    out = generate_rf_fence(pcb, f_max_hz=_FMAX, region=region,
                            dielectric_eps_r=_EPS, verify=False)
    assert out["ok"]
    assert pcb.read_bytes() == before          # input never modified
    fenced = Path(out["pcb_out"])
    assert fenced.name == "rf.fenced.kicad_pcb"
    assert fenced.read_text().count("(via") == len(out["vias_added"])
    assert len(out["vias_added"]) > 0
    assert out["pitch_mm"] <= out["lambda_g_mm"] / 10.0 + 1e-9


def test_collision_skips_reported(tmp_path):
    pcb = _board(tmp_path)
    region = _inboard_region(pcb)
    # Draw a foreign (RFIN) track along the ring's left flank so several
    # candidate vias collide with it.
    x = region[0] - 0.5                       # the ring x at offset 0.5
    seg = (f'\t(segment (start {x} {region[1] - 2}) '
           f'(end {x} {region[3] + 2}) (width 0.3) '
           f'(layer "F.Cu") (net 1))\n')
    txt = pcb.read_text()
    pcb.write_text(txt[:txt.rfind(")")] + seg + txt[txt.rfind(")"):])
    out = generate_rf_fence(pcb, f_max_hz=_FMAX, region=region,
                            dielectric_eps_r=_EPS, verify=False)
    assert out["ok"]
    assert out["vias_skipped"], "expected collisions with the planted track"
    assert all("track" in s["blocked_by"] for s in out["vias_skipped"])
    assert any("skipped" in w for w in out["warnings"])


def test_fence_vias_never_cross_the_board_edge(tmp_path):
    # A tight outline: the emitter's default margin puts Edge.Cuts close to
    # the parts, and a region pushed against it forces ring rows off-board —
    # those must be skipped for the edge, never emitted.
    pcb = tmp_path / "edge.kicad_pcb"
    assert build_pcb(_SPEC, pcb, place_board=True,
                     outline_margin_mm=1.0)["ok"]
    out = generate_rf_fence(pcb, f_max_hz=_FMAX, region=(0.0, 0.0, 60.0, 60.0),
                            dielectric_eps_r=_EPS, verify=False)
    assert out["ok"]
    edge_skips = [s for s in out["vias_skipped"]
                  if s["blocked_by"].startswith("edge:")]
    assert edge_skips, "expected off-board ring positions to be skipped"
    # Every EMITTED via sits inside the outline bbox (with the via margin).
    x0, y0, x1, y1 = _outline_bbox(pcb)
    for v in out["vias_added"]:
        assert x0 < v["at"][0] < x1 and y0 < v["at"][1] < y1


def test_no_outline_warns_but_generates(tmp_path):
    pcb = tmp_path / "bare.kicad_pcb"
    assert build_pcb(_SPEC, pcb, place_board=True, emit_outline=False)["ok"]
    out = generate_rf_fence(pcb, f_max_hz=_FMAX, region=_REGION,
                            dielectric_eps_r=_EPS, verify=False)
    assert out["ok"] and out["vias_added"]
    assert any("no Edge.Cuts outline" in w for w in out["warnings"])


# --- the closing gate: generator satisfies the checker ----------------------

def test_generated_fence_passes_the_checker(tmp_path):
    pcb = _board(tmp_path)
    region = _inboard_region(pcb)
    out = generate_rf_fence(pcb, f_max_hz=_FMAX, region=region,
                            dielectric_eps_r=_EPS, verify=True)
    assert out["ok"]
    # Bare board has no fence; the generated one must pass A3 outright.
    assert out["fence_check_before"]["status"] == "fail"
    after = out["fence_check_after"]
    assert after["status"] == "pass", after
    assert after["perimeter_coverage"] == 1.0
    assert "drc_delta" in out
