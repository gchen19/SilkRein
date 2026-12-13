"""Phase 7b SI-followup — per-via DC resistance from real barrel geometry.

The PDN solver used a flat 0.5 mΩ per via regardless of size. It now computes
``R = ρ·L / A_annulus`` from the via's drill + plating + spanned board thickness
(parsed via ``size_mm``/``drill_mm`` + ``(general (thickness))``), falling back to
the flat default only when the board omits the drill. All pure numpy — CI-safe.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn import (
    DEFAULT_VIA_RESISTANCE_OHM, _Via, _build_graph, _parse_pcb, _qkey,
    _via_barrel_resistance_ohm,
)

LAYERS = ["F.Cu", "B.Cu"]


# --- the barrel-resistance formula -----------------------------------------


def test_barrel_resistance_ballpark_and_monotonic():
    # 0.3 mm drill / 25 µm plating / 1.6 mm board → ~1 mΩ (physically sensible).
    r = _via_barrel_resistance_ohm(0.3, 1.6, 25.0)
    assert 0.7e-3 < r < 1.4e-3
    # wider drill → more copper → lower R; longer barrel → higher R; thicker
    # plating → lower R.
    assert _via_barrel_resistance_ohm(0.5, 1.6, 25.0) < r
    assert _via_barrel_resistance_ohm(0.3, 3.2, 25.0) > r
    assert _via_barrel_resistance_ohm(0.3, 1.6, 50.0) < r
    # degenerate input → 0.0 (caller falls back to the flat default)
    assert _via_barrel_resistance_ohm(0.0, 1.6, 25.0) == 0.0
    assert _via_barrel_resistance_ohm(0.3, 0.0, 25.0) == 0.0


# --- the graph uses geometry when present, default otherwise ---------------


def _via_edge_resistance(via, board_thickness_mm=1.6):
    g = _build_graph([], [via], net_id=1, copper_layers=LAYERS,
                     copper_thickness_m=35e-6,
                     via_resistance_ohm=DEFAULT_VIA_RESISTANCE_OHM,
                     board_thickness_mm=board_thickness_mm)
    a = _qkey(via.at[0], via.at[1], "F.Cu")
    b = _qkey(via.at[0], via.at[1], "B.Cu")
    return g.get_edge_data(a, b)["resistance"]


def test_graph_via_uses_real_geometry():
    via = _Via(at=(5.0, 5.0), layers=LAYERS, net_id=1, size_mm=0.6, drill_mm=0.3)
    r = _via_edge_resistance(via, board_thickness_mm=1.6)
    assert r == pytest.approx(_via_barrel_resistance_ohm(0.3, 1.6, 25.0))
    assert r != pytest.approx(DEFAULT_VIA_RESISTANCE_OHM)   # not the flat default
    # thicker board → longer barrel → higher resistance
    assert _via_edge_resistance(via, board_thickness_mm=3.2) > r


def test_graph_via_without_drill_falls_back_to_default():
    via = _Via(at=(5.0, 5.0), layers=LAYERS, net_id=1)   # no size/drill
    assert _via_edge_resistance(via) == pytest.approx(DEFAULT_VIA_RESISTANCE_OHM)


# --- board thickness is parsed ---------------------------------------------


def _board(thickness_line: str) -> str:
    return (
        f'(kicad_pcb (version 20241229) (generator "t") {thickness_line}\n'
        '\t(paper "A4")\n'
        '\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))\n'
        '\t(net 0 "") (net 1 "SIG")\n'
        '\t(segment (start 1 1) (end 11 1) (width 0.3) (layer "F.Cu") (net 1) '
        '(uuid "00000000-0000-0000-0000-000000000001"))\n)\n'
    )


def test_parse_captures_board_thickness(tmp_path):
    p1 = tmp_path / "thick.kicad_pcb"
    p1.write_text(_board("(general (thickness 0.8))"))
    assert _parse_pcb(p1)["board_thickness_mm"] == pytest.approx(0.8)

    p2 = tmp_path / "nothick.kicad_pcb"
    p2.write_text(_board("(general)"))
    assert _parse_pcb(p2)["board_thickness_mm"] == pytest.approx(1.6)   # fallback
