"""#1269 — a ``decouples`` target given by a pin's name is its pad for the board: the capacitor is
seated at it, by either placer, and measured to it. A pin with no pad is said."""
from __future__ import annotations

import copy
import math

import pytest
from silkrein.layout.authoring.pcb.board_emit import far_warnings
from silkrein.layout.authoring.pcb.board_placer import place_board
from silkrein.layout.authoring.pcb.decap_distance import board_decouplers, decoupler_distance_rows
from silkrein.layout.authoring.pcb.decap_supply import (
    instead_of_no_pad,
    on_pads,
    without_pad,
)
from silkrein.layout.authoring.pcb.footprint_geom import pad_world_positions
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.parts.authoring.pcb.pin_pad_map import bind_pins, pad_of_pin
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

from kicad_mcp.authoring.project_builder import build_project

SOIC = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
SOT23 = "Package_TO_SOT_SMD:SOT-23"
C0603 = "Capacitor_SMD:C_0603_1608Metric"
#: A symbol with a pin 9 that an eight-pad footprint has no pad for.
CHIP = ('(symbol "Mine:CHIP" (symbol "CHIP_1_1" '
        + " ".join(f'(pin passive line (at {i} 0 0) (length 1) (name "P{i}") (number "{i}"))'
                   for i in range(1, 10)) + "))")


def _spec(chip: str, switch: str, placer: str) -> dict:
    """A chip and a transistor, each with a capacitor at the named pin. The floorplan places a
    board with a size, the cascade one without."""
    return {
        "parts": [
            {"ref": "U1", "value": "X", "footprint": SOIC, "symbol": "Mine:CHIP",
             "pin_map": {"VCC": "8"}},
            {"ref": "Q1", "value": "X", "footprint": SOT23, "symbol": "Device:Q_NMOS"},
            {"ref": "C1", "value": "100nF", "footprint": C0603, "decouples": f"U1.{chip}"},
            {"ref": "C2", "value": "1uF", "footprint": C0603, "decouples": f"Q1.{switch}"}],
        "nets": [{"name": "GND", "nodes": [["U1", "4"], ["Q1", "S"], ["C1", "2"], ["C2", "2"]]},
                 {"name": "+5V", "nodes": [["U1", "VCC"], ["C1", "1"]]},
                 {"name": "LOAD", "nodes": [["Q1", "D"], ["C2", "1"]]},
                 {"name": "GATE", "nodes": [["Q1", "G"], ["U1", "1"]]}],
        "board": {"size_mm": [24, 20]} if placer == "floorplan" else {"layers": 2},
        "_lib_symbols": {"Mine:CHIP": CHIP}}


PLACERS = pytest.mark.parametrize("placer", ["cascade", "floorplan"])


def _build(tmp_path, placer, chip="VCC", switch="D"):
    spec = _spec(chip, switch, placer)
    got = build_project(copy.deepcopy(spec), tmp_path, project_name="p", schematic=False,
                        place_board=True)
    assert got["placement"]["placer"]["used"] == placer
    return spec, got


@PLACERS
def test_a_pin_by_its_name_places_the_board_its_pad_places(tmp_path, placer):
    _, named = _build(tmp_path / "named", placer)
    _, padded = _build(tmp_path / "padded", placer, "8", "3")
    boards = [read_placed_board(g["files"]["pcb"]) for g in (named, padded)]
    poses = [{r: (p.at, p.rot) for r, p in b.parts.items()} for b in boards]
    assert poses[0] == poses[1]


@PLACERS
def test_it_is_measured_to_that_pad_in_the_report_and_on_the_saved_board(tmp_path, placer):
    spec, got = _build(tmp_path, placer)
    rows = got["placement"]["decoupler_distances"]
    assert {r: row["to"] for r, row in rows.items()} == {"C1": "U1.8", "C2": "Q1.3"}
    saved = board_decouplers(read_placed_board(got["files"]["pcb"]), spec)
    assert saved["unmeasured"] == []
    assert {r["ref"]: r["to"] for r in saved["rows"]} == {"C1": "U1.8", "C2": "Q1.3"}
    for row in saved["rows"]:
        assert row["distance_mm"] == pytest.approx(rows[row["ref"]]["distance_mm"], abs=0.01)


@PLACERS
def test_a_pin_with_no_pad_is_said_and_not_called_placed(tmp_path, placer):
    _, got = _build(tmp_path, placer, chip="9")
    placement = got["placement"]
    assert placement["decouples_without_pad"] == {"C1": "U1.9"}
    assert "C1" not in placement["decoupler_distances"]
    assert "C1" not in placement["decouplers_snapped"]
    said = [w for w in got["warnings"] if w.startswith("decouples_without_pad")]
    assert len(said) == 1 and "C1->U1.9" in said[0]


def test_the_floorplan_pulls_it_to_the_supply_pin_all_the_same(tmp_path):
    """#1323: it had no link at all, and stood wherever there was room."""
    _, got = _build(tmp_path, "floorplan", chip="9")
    links = [r for r in got["placement"]["links"] if r["kind"] == "decoupling"]
    (link,) = [r for r in links if r["part"] == "C1"]
    assert link["pin"] == "U1.8" and link["mm"] <= link["limit_mm"]


def test_one_that_shares_only_ground_with_the_chip_has_no_such_pin():
    spec = _spec("9", "D", "floorplan")
    circuit = parse_spec(spec)
    assert instead_of_no_pad(on_pads(circuit.parts), circuit.nets) == {"C1": "U1.VCC"}
    spec["nets"][1]["name"], spec["nets"][1]["nodes"] = "+9V", [["C1", "1"]]
    circuit = parse_spec(spec)
    assert instead_of_no_pad(on_pads(circuit.parts), circuit.nets) == {}


@PLACERS
def test_nothing_is_said_where_every_pin_has_a_pad(tmp_path, placer):
    _, got = _build(tmp_path, placer)
    assert "decouples_without_pad" not in got["placement"]
    assert far_warnings({"decouples_without_pad": {}}) == []


def test_a_placement_somebody_made_is_measured_to_the_pad():
    circuit = parse_spec(_spec("VCC", "D", "cascade"))
    at = {"U1": (10.0, 10.0), "Q1": (20.0, 10.0), "C1": (13.0, 7.0), "C2": (22.0, 10.0)}
    nets = [n if n.name != "+5V" else type(n)(name=n.name, nodes=[("U1", "8"), ("C1", "1")])
            for n in circuit.nets]
    rows = decoupler_distance_rows(circuit.parts, at, dict.fromkeys(at, 0.0), nets)
    assert rows["C1"]["to"] == "U1.8" and rows["C2"]["to"] == "Q1.3"
    parts = {p.ref: p for p in circuit.parts}
    for cap, chip, pad in (("C1", "U1", "8"), ("C2", "Q1", "3")):
        ends = [pad_world_positions(parts[r], at=at[r], rot_deg=0.0)[n]
                for r, n in ((cap, "1"), (chip, pad))]
        assert rows[cap]["distance_mm"] == pytest.approx(math.dist(*ends), abs=1e-3)


def test_the_rule_is_the_one_the_nodes_are_bound_by():
    parts = {p.ref: p for p in parse_spec(_spec("VCC", "D", "cascade")).parts}
    chip, fet = parts["U1"], parts["Q1"]
    eight = {str(i) for i in range(1, 9)}
    assert pad_of_pin(chip, "VCC") == bind_pins(SOIC, {"VCC"}, eight, chip.pin_map)["VCC"] == "8"
    assert [pad_of_pin(fet, p) for p in ("G", "D", "S", "3")] == ["1", "3", "2", "3"]
    assert pad_of_pin(chip, "9") is None and pad_of_pin(chip, "[9,2]") == "2"


def test_a_list_without_names_comes_back_as_it_was():
    plain = parse_spec(_spec("8", "3", "cascade")).parts
    assert on_pads(plain) == plain and without_pad(plain) == {}


def test_a_ball_by_its_name_goes_under_its_array():
    """A capacitor on the back under a BGA is planned before the cascade runs."""
    spec = {"parts": [
        {"ref": "U1", "value": "X", "footprint": "Package_BGA:BGA-16_1.92x1.92mm_Layout4x4_P0.5mm",
         "pin_map": {"VDD": "B2"}},
        {"ref": "C1", "value": "100nF", "footprint": "Capacitor_SMD:C_0201_0603Metric",
         "decouples": "U1.VDD", "layer": "B.Cu"}],
        "nets": [{"name": "+1V8", "nodes": [["U1", "VDD"], ["C1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "C3"], ["C1", "2"]]}],
        "board": {"layers": 4}}
    circuit = parse_spec(spec)
    under = place_board(circuit).report["decouplers_under"]
    assert under["placed_refs"]["C1"]["ball"] == "B2"
