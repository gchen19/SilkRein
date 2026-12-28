"""#1011 — ``"decouples": "U3"`` means U3's supply pin: seated and measured there, never at
a ground pad, and a guessed capacitor-to-chip pairing is said out loud."""
from __future__ import annotations

import copy
import math

import pytest
from silkrein.layout.authoring.pcb.board_emit import far_warnings
from silkrein.layout.authoring.pcb.board_placer import place_board
from silkrein.layout.authoring.pcb.decap_distance import board_decouplers, decoupler_distance_rows
from silkrein.layout.authoring.pcb.decap_supply import name_supply_pins, supply_pads
from silkrein.layout.authoring.pcb.footprint_geom import pad_world_positions
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

C0603 = {"symbol": "Device:C", "footprint": "Capacitor_SMD:C_0603_1608Metric"}
R0603 = {"symbol": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric"}
OPAMP = {"symbol": "Amplifier_Operational:MCP6001-OT", "footprint": "Package_TO_SOT_SMD:SOT-23-5"}
SPEC = {
    "parts": [
        {"ref": "U1", "value": "MCP1700", "symbol": "Regulator_Linear:MCP1700x-250xxTT",
         "footprint": "Package_TO_SOT_SMD:SOT-23"},
        {"ref": "C2", "value": "1uF", **C0603, "decouples": "U1"},
        {"ref": "C3", "value": "1uF", **C0603, "decouples": "U1"},
        {"ref": "U2", "value": "LMC555", "symbol": "Timer:LMC555xM",
         "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"},
        {"ref": "C4", "value": "100nF", **C0603, "decouples": "U2"},
        {"ref": "U3", "value": "TLV9001", **OPAMP},
        {"ref": "C7", "value": "100nF", **C0603, "decouples": "U3"},
        {"ref": "R3", "value": "10k", **R0603}, {"ref": "R4", "value": "10k", **R0603}],
    "nets": [
        {"name": "+5V", "nodes": [["U1", "3"], ["C2", "1"], ["U3", "5"], ["C7", "1"]]},
        {"name": "+2V5",
         "nodes": [["U1", "2"], ["C3", "1"], ["U2", "8"], ["U2", "4"], ["C4", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["C2", "2"], ["C3", "2"], ["U2", "1"], ["C4", "2"],
                                  ["U3", "2"], ["C7", "2"], ["R4", "2"]]},
        {"name": "SQ", "nodes": [["U2", "3"], ["U3", "3"]]},
        {"name": "FB", "nodes": [["U3", "4"], ["R3", "2"], ["R4", "1"]]},
        {"name": "OUT", "nodes": [["U3", "1"], ["R3", "1"]]}],
    "board": {"size_mm": [42, 26]}}
WANT = {"C2": "U1.3", "C3": "U1.2", "C4": "U2.8", "C7": "U3.5"}


def _circuit(spec):
    return parse_spec(spec)


def test_the_supply_pin_is_named():
    c = _circuit(SPEC)
    assert name_supply_pins(c.parts, c.nets) == WANT


def test_ground_and_control_pins_are_no_target():
    pads = {"1": "GND", "2": "TRIG", "4": "+2V5", "8": "+2V5"}
    assert supply_pads("Timer:LMC555xM", pads, ["+2V5", "GND"]) == ["8"]
    assert supply_pads("Timer:LMC555xM", pads, ["GND"]) == []
    # a symbol nobody can read: every pad of the rail, still not ground
    assert supply_pads("", pads, ["+2V5", "GND"]) == ["4", "8"]


def test_seated_and_measured_at_the_supply_pin():
    circuit = _circuit(SPEC)
    placed = place_board(circuit)
    rows = placed.report["decoupler_distances"]
    assert {r: rows[r]["to"] for r in WANT} == WANT
    assert placed.report["decouples_resolved"] == WANT
    by_ref = {p.ref: p for p in circuit.parts}
    for ref, row in rows.items():
        chip, pin = row["to"].split(".")
        at = [pad_world_positions(by_ref[r], at=placed.positions[r], rot_deg=placed.rotations[r])[p]
              for r, p in ((ref, "1"), (chip, pin))]
        assert row["distance_mm"] == pytest.approx(math.dist(*at), abs=2e-3)
        assert row["distance_mm"] <= 3.0 or ref in placed.report["decouplers_far"]


def test_a_capacitor_on_the_ground_side_is_far():
    """The issue's picture: 2 mm from ground, on the other side from the supply pin."""
    circuit = _circuit(SPEC)
    u3 = next(p for p in circuit.parts if p.ref == "U3")
    pads = pad_world_positions(u3, at=(20.0, 13.0), rot_deg=0.0)
    away = 1 if pads["2"][0] > pads["5"][0] else -1
    at = {"U3": (20.0, 13.0), "C7": (pads["2"][0] + 2.5 * away, pads["2"][1])}
    for inferred in ((), ("C7",)):
        row = decoupler_distance_rows(circuit.parts, at, {"U3": 0.0, "C7": 0.0}, circuit.nets,
                                      inferred=inferred)["C7"]
        assert row["to"] == "U3.5" and row["distance_mm"] > 3.0


def test_a_saved_board_reads_the_same(tmp_path):
    from kicad_mcp.authoring.project_builder import build_project
    got = build_project(SPEC, tmp_path, project_name="t", schematic=False, place_board=True)
    decaps = board_decouplers(read_placed_board(got["files"]["pcb"]), SPEC)
    assert {r["ref"]: r["to"] for r in decaps["rows"]} == WANT
    placed = got["placement"]["decoupler_distances"]
    for row in decaps["rows"]:
        assert row["distance_mm"] == pytest.approx(placed[row["ref"]]["distance_mm"], abs=0.01)


def test_several_capacitors_take_a_pin_each():
    spec = copy.deepcopy(SPEC)
    spec["parts"].append({"ref": "C9", "value": "10uF", **C0603, "decouples": "U3"})
    spec["nets"][0]["nodes"].append(["C9", "1"])
    spec["nets"][2]["nodes"].append(["C9", "2"])
    c = _circuit(spec)
    named = name_supply_pins(c.parts, c.nets)
    assert named["C7"] == named["C9"] == "U3.5"        # one supply pin: both go to it


def test_a_guessed_pairing_is_said():
    spec = copy.deepcopy(SPEC)
    for part in spec["parts"]:
        part.pop("decouples", None)
    placed = place_board(_circuit(spec))
    assert set(placed.report["decouples_guessed"]["+5V"]) == {"C2", "C7"}
    said = [w for w in far_warnings(placed.report) if w.startswith("decouples_guessed")]
    assert len(said) == 1 and "+5V" in said[0] and "C7->" in said[0]
    assert not place_board(_circuit(SPEC)).report["decouples_guessed"]
