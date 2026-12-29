"""#121 — a fitted Edge.Cuts holds every courtyard, not only every pad.

Without ``board.size_mm`` / ``outline_polygon`` the cut was the pad bbox plus the margin.
A module whose courtyard reaches further past its pads (an antenna end, a battery
holder) then crossed the cut when it sat at the edge: ``check_placement`` said
``courtyard_over_edge`` while ``placement.legal``, judged on the placer's own outline
round the courtyards, said True.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from silkrein.core.authoring.board_spec import BoardSpec
from silkrein.layout.authoring.pcb.placement_check import check_placement

from kicad_mcp.authoring.pcb.outline import _compute_pad_bbox, _fitted_bbox
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec

STOCK = Path("/usr/share/kicad/footprints")
MODULE = """(footprint "Module" (version 20241229) (generator "test") (layer "F.Cu") (attr smd)
  (property "Reference" "REF**" (at 0 6 0) (layer "F.SilkS")
    (effects (font (size 1 1) (thickness 0.15))))
  (property "Value" "Module" (at 0 8 0) (layer "F.Fab")
    (effects (font (size 1 1) (thickness 0.15))))
  (fp_rect (start -6 -14) (end 6 4)
    (stroke (width 0.05) (type solid)) (fill no) (layer "F.CrtYd"))
  (pad "1" smd rect (at -4 0) (size 1.5 1) (layers "F.Cu" "F.Mask" "F.Paste"))
  (pad "2" smd rect (at 4 0) (size 1.5 1) (layers "F.Cu" "F.Mask" "F.Paste"))
)
"""


@pytest.fixture
def _module(tmp_path, monkeypatch):
    """A module whose courtyard ends 13.5 mm above its pads."""
    lib = tmp_path / "lib" / "Fit121.pretty"
    lib.mkdir(parents=True)
    (lib / "Module.kicad_mod").write_text(MODULE)
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(lib.parent))
    return "Fit121:Module"


def _circuit(module: str | None, n: int = 8, **part):
    parts = [{"ref": f"R{i}", "value": "10k", "footprint": "0603",
              "at_mm": [100 + 4 * i, 100]} for i in range(1, n + 1)]
    if module:
        parts.append({"ref": "U1", "value": "M", "footprint": module, "at_mm": [110, 95],
                      **part})
    return parse_spec({"parts": parts, "nets": [
        {"name": "A", "nodes": [[p["ref"], "1"] for p in parts]}]}, strict=False)


def _over_edge(pcb) -> list[str]:
    return [r["ref"] for r in check_placement(str(pcb)).get("outside_outline", [])]


@pytest.mark.parametrize("rotation", [0.0, 90.0, 180.0, 270.0])
@pytest.mark.parametrize("placed", [True, False])
def test_the_cut_holds_a_courtyard_that_reaches_past_the_margin(
        placed, rotation, _module, tmp_path):
    circuit = _circuit(_module, 2, rotation_deg=rotation)
    pcb = tmp_path / "b.kicad_pcb"
    result = build_pcb(circuit, pcb, place_board=placed)
    assert _over_edge(pcb) == []
    assert result["part_count"] == 3
    if placed:
        assert result["placement"]["legal"] is True
    else:                                   # the case that crossed the old cut
        pads, box = _compute_pad_bbox(circuit.parts), _fitted_bbox(circuit.parts, 5.0)
        assert box != pads


def test_a_courtyard_inside_the_margin_leaves_the_cut_where_it_was():
    parts = _circuit(None).parts
    assert _fitted_bbox(parts, 5.0) == _compute_pad_bbox(parts)
    assert _fitted_bbox([], 5.0) is None


def test_only_the_side_the_courtyard_crosses_moves(_module):
    parts = _circuit(_module).parts
    pads, box = _compute_pad_bbox(parts), _fitted_bbox(parts, 5.0)
    assert box[1] < pads[1] and (box[0], *box[2:]) == (pads[0], *pads[2:])
    assert box[1] - 5.0 == pytest.approx(95 - 14, abs=0.05)         # the cut touches it


def test_a_requested_outline_is_emitted_as_asked(_module, tmp_path):
    board = BoardSpec(size_mm=(60.0, 20.0), origin_mm=(90.0, 90.0))
    result = build_pcb(replace(_circuit(_module), board=board), tmp_path / "b.kicad_pcb",
                       place_board=False)
    assert result["outline_bbox_mm"] == {
        "min_x": 90.0, "min_y": 90.0, "max_x": 150.0, "max_y": 110.0}


@pytest.mark.skipif(not STOCK.is_dir(), reason="needs KiCad's footprint library")
@pytest.mark.parametrize(("module", "n"), [
    ("RF_Module:ESP32-C3-WROOM-02", 8), ("RF_Module:ST_SPBTLE", 8), ("RF_Module:ESP-07", 24),
    ("Battery:BatteryHolder_Multicomp_BC-2001_1x2032", 8),
    ("Battery:BatteryHolder_Multicomp_BC-2001_1x2032", 24)])
def test_the_stock_parts_of_the_issue(module, n, tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(STOCK))
    pcb = tmp_path / "b.kicad_pcb"
    result = build_pcb(_circuit(module, n), pcb, place_board=True)
    assert result["placement"]["legal"] is True
    assert _over_edge(pcb) == []
