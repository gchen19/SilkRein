"""#376 — a crystal that reaches its IC pin through a series resistor is seated.

SR-2848 seated a ``Y*`` part only when both signal pads share a net with a pin
of one IC. On ``rp2040_min`` and ``daq_node`` XOUT goes Y1 -> R1 (damping) ->
U1.21, so no anchor was inferred: Y1's longer pad-to-pin leg was 16.7 / 15.6 mm,
and R1 was left 33 / 40 mm from the pin. The seat now follows one two-pin series
part (R / FB / L) to the pin behind it, and the series part gets the soft
relative anchor SR-2829 gives the load caps (next to that IC pin). Measured on
the default build (``build_pcb(place_board=True)``): Y1 longer leg 3.9 / 6.9 mm,
R1 2.9 / 3.5 mm from U1.21 and 4.3 / 6.6 mm from Y1.3, outline unchanged.

A leg wired straight to a pin is never followed further, so a directly wired
crystal (``rs485_node``) is placed byte for byte as before.
"""
from __future__ import annotations

import json
import math
import re
import warnings
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb import crystal_seat as cs
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.companion_infer import infer_companion_anchors
from kicad_mcp.authoring.pcb.crystal_seat import infer_crystal_anchors, infer_crystal_series
from kicad_mcp.authoring.pcb.placement_board import read_placed_board
from kicad_mcp.authoring.pcb.placement_check import check_placement
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

SPECS = Path(__file__).resolve().parents[2] / "experiments" / "authoring_ab_1792" / "specs"
LEG_MM = 12.0          # the issue's bound; measured 3.9 (rp2040_min) / 6.9 (daq_node)
SERIES_PIN_MM = 5.0    # R1's pad to U1.21; measured 2.9 / 3.5
SERIES_Y_MM = 8.0      # R1's pad to Y1.3; measured 4.3 / 6.6


def _toy(nets, extra=()):
    parts = [
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
        {"ref": "Y1", "value": "12MHz",
         "footprint": "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm"},
        {"ref": "R1", "value": "1k", "footprint": "Resistor_SMD:R_0402_1005Metric"},
        *extra,
    ]
    return parse_spec({"board": {"layers": 2}, "parts": parts, "nets": nets})


_SERIES = [
    {"name": "XIN", "nodes": [["U1", "2"], ["Y1", "1"]]},
    {"name": "XOUT", "nodes": [["U1", "3"], ["R1", "1"]]},
    {"name": "XTAL_R", "nodes": [["R1", "2"], ["Y1", "3"]]},
    {"name": "GND", "nodes": [["U1", "4"], ["Y1", "2"], ["Y1", "4"]]},
]


def test_a_crystal_behind_a_series_resistor_is_anchored_at_the_pin_pair():
    c = _toy(_SERIES)
    assert infer_crystal_anchors(c.parts, c.nets, None) == {
        "Y1": ("U1", (("1", "2"), ("3", "3")))}
    assert infer_crystal_series(c.parts, c.nets, None) == {"R1": ("Y1", "U1", "3")}
    assert infer_companion_anchors(c.parts, c.nets, None)["R1"] == ("series", "U1", "3")


def test_a_directly_wired_crystal_has_no_series_part():
    nets = [
        {"name": "XIN", "nodes": [["U1", "2"], ["Y1", "1"]]},
        # R1 hangs off XOUT to another net: the leg already has its pin.
        {"name": "XOUT", "nodes": [["U1", "3"], ["Y1", "3"], ["R1", "1"]]},
        {"name": "OTHER", "nodes": [["R1", "2"], ["U1", "5"]]},
        {"name": "GND", "nodes": [["U1", "4"], ["Y1", "2"], ["Y1", "4"]]},
    ]
    c = _toy(nets)
    assert infer_crystal_anchors(c.parts, c.nets, None) == {
        "Y1": ("U1", (("1", "2"), ("3", "3")))}
    assert infer_crystal_series(c.parts, c.nets, None) == {}
    assert "R1" not in infer_companion_anchors(c.parts, c.nets, None)


def test_a_feedback_resistor_across_the_crystal_is_not_a_series_part():
    nets = [
        {"name": "XIN", "nodes": [["U1", "2"], ["Y1", "1"], ["R1", "1"]]},
        {"name": "XTAL_R", "nodes": [["R1", "2"], ["Y1", "3"]]},
        {"name": "GND", "nodes": [["U1", "4"], ["Y1", "2"], ["Y1", "4"]]},
    ]
    c = _toy(nets)
    assert infer_crystal_anchors(c.parts, c.nets, None) == {}
    assert infer_crystal_series(c.parts, c.nets, None) == {}


def test_a_series_part_to_ground_or_with_three_pins_is_not_followed():
    nets = [dict(n) for n in _SERIES]
    nets[1] = {"name": "XOUT", "nodes": [["U1", "3"], ["R1", "1"], ["R1", "3"]]}
    c = _toy(nets)
    assert infer_crystal_series(c.parts, c.nets, None) == {}
    nets = [dict(n) for n in _SERIES]
    nets[1] = {"name": "XOUT", "nodes": [["U1", "3"]]}
    nets[3] = {"name": "GND", "nodes": [["U1", "4"], ["Y1", "2"], ["Y1", "4"], ["R1", "1"]]}
    c = _toy(nets)
    assert infer_crystal_anchors(c.parts, c.nets, None) == {}


def _build(name, out: Path) -> tuple[dict, Path]:
    spec = json.loads((SPECS / f"{name}.spec.json").read_text())
    out.mkdir(parents=True, exist_ok=True)
    pcb = out / f"{name}.kicad_pcb"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        build_pcb(spec, pcb, place_board=True)
    return spec, pcb


def _pads(pcb: Path) -> dict:
    return {(p.ref, p.num): p.at for p in read_placed_board(pcb).pads}


@pytest.mark.parametrize("name", ["rp2040_min", "daq_node"])
def test_the_crystal_and_its_series_resistor_land_at_the_mcu(name, tmp_path):
    spec, pcb = _build(name, tmp_path)
    pads = _pads(pcb)
    legs = [math.dist(pads[("Y1", "1")], pads[("U1", "20")]),
            math.dist(pads[("Y1", "3")], pads[("U1", "21")])]
    assert max(legs) < LEG_MM, legs
    # R1.1 is on XOUT (U1.21), R1.2 on XTAL_R (Y1.3)
    assert math.dist(pads[("R1", "1")], pads[("U1", "21")]) < SERIES_PIN_MM
    assert math.dist(pads[("R1", "2")], pads[("Y1", "3")]) < SERIES_Y_MM
    assert check_placement(pcb, spec=spec, run_drc=False)["errors"] == 0


def test_without_the_series_follow_the_crystal_stays_far(tmp_path, monkeypatch):
    """The control: the same build with the follow switched off is the old board."""
    monkeypatch.setattr(cs, "_SERIES_RE", re.compile(r"(?!)"))
    _spec, pcb = _build("rp2040_min", tmp_path)
    pads = _pads(pcb)
    assert math.dist(pads[("Y1", "1")], pads[("U1", "20")]) > LEG_MM


def test_a_directly_wired_crystal_board_is_unchanged(tmp_path, monkeypatch):
    """rs485_node (Y1 wired straight to U1.7 / U1.8) is byte-identical with the
    follow switched off."""
    _spec, head = _build("rs485_node", tmp_path / "head")
    monkeypatch.setattr(cs, "_SERIES_RE", re.compile(r"(?!)"))
    _spec, base = _build("rs485_node", tmp_path / "base")
    assert head.read_bytes() == base.read_bytes()
