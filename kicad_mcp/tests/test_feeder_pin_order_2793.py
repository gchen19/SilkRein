"""SR-2793 — two-terminal parts feeding pins of one host stand in pin order.

The reproducer is the J8 corner of solar_charger_full, cut from the real spec and
seated at the positions the placement solve gave it on main 299ba0f3: the four
22 R series resistors into J8 pins 5..8 stood in the order 6, 5, 8, 7 along x, so
R36's drop crossed the rows of pins 5 and 6 (two ``inter_net_wire_crossing``
LETHALs on the shipped sheet). ``order_feeders_by_pin`` hands the same four slots
out again in pin order.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.geometry import pin_outward_unit, pin_world_position
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.layer1_geometry import feeder_order
from kicad_mcp.authoring.sch_gd.layer1_geometry.feeder_order import (
    _conflicts,
    _path,
    order_feeders_by_pin,
)

_SPEC = (Path(__file__).parent / "datasets" / "hand_authored_references"
         / "solar_charger_full" / "spec.json")
_REFS = ("J8", "R34", "R35", "R36", "R37", "U1")

#: What ``_stage_place_solve`` wrote for these parts on the full sheet (main 299ba0f3).
_SOLVED = {
    "J8": (309.27, 47.57),
    "R35": (258.77, 37.48),     # feeds pin 6
    "R34": (268.35, 40.99),     # feeds pin 5
    "R37": (277.95, 40.99),     # feeds pin 8
    "R36": (288.53, 37.26),     # feeds pin 7
    "U1": (309.27, 117.0),
}
_PIN_OF = {"R34": "5", "R35": "6", "R36": "7", "R37": "8"}
_HALF = dict.fromkeys(_REFS, (5.0, 6.0))


def _cut(refs=_REFS):
    full = json.loads(_SPEC.read_text())
    parts = [p for p in full["parts"] if p["ref"] in refs]
    nets = []
    for n in full["nets"]:
        nodes = [x for x in n["nodes"] if x[0] in refs]
        if nodes:
            nets.append({**n, "nodes": nodes})
    syms = {p["symbol"] for p in parts}
    return {"parts": parts, "nets": nets,
            "_lib_symbols": {k: v for k, v in full["_lib_symbols"].items() if k in syms}}


@pytest.fixture()
def j8():
    spec = _cut()
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec["_lib_symbols"])
    parts = {p.ref: replace(p, at_mm=_SOLVED[p.ref]) for p in circuit.parts}
    return parts, circuit, catalog


def _host_conflicts(parts, catalog) -> int:
    paths = []
    for r, pin in _PIN_OF.items():
        paths.append(_path(
            pin_world_position(parts[r], "2", catalog),
            pin_outward_unit(parts[r], "2", catalog),
            pin_world_position(parts["J8"], pin, catalog),
            pin_outward_unit(parts["J8"], pin, catalog)))
    return _conflicts(paths)


def _pins_left_to_right(parts) -> list:
    return [_PIN_OF[r] for r in sorted(_PIN_OF, key=lambda r: parts[r].at_mm[0])]


def test_the_solved_row_on_main_crosses(j8):
    """The reproducer: as solved, the row is out of pin order and its connections
    to J8 conflict."""
    parts, _circuit, catalog = j8
    assert _pins_left_to_right(parts) == ["6", "5", "8", "7"]
    assert _host_conflicts(parts, catalog) > 0


def test_the_row_is_handed_out_in_pin_order(j8):
    parts, circuit, catalog = j8
    slots = sorted(parts[r].at_mm for r in _PIN_OF)
    moved = order_feeders_by_pin(parts, circuit, catalog, _HALF)
    # J8's pins leave to the left and the resistors stand left of it, feeding
    # downwards: the resistor nearest the connector takes the top row.
    assert _pins_left_to_right(parts) == ["8", "7", "6", "5"]
    assert _host_conflicts(parts, catalog) == 0
    # Only who stands where changed: the occupied slots are the solver's own.
    assert sorted(parts[r].at_mm for r in _PIN_OF) == slots
    assert set(moved) == set(_PIN_OF)
    assert parts["J8"].at_mm == _SOLVED["J8"] and parts["U1"].at_mm == _SOLVED["U1"]


def test_a_row_already_in_pin_order_is_left_alone(j8):
    parts, circuit, catalog = j8
    order_feeders_by_pin(parts, circuit, catalog, _HALF)
    before = {r: p.at_mm for r, p in parts.items()}
    assert order_feeders_by_pin(parts, circuit, catalog, _HALF) == {}
    assert {r: p.at_mm for r, p in parts.items()} == before


def test_it_records_what_it_did(j8):
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    parts, circuit, catalog = j8
    diag = Diagnostics()
    order_feeders_by_pin(parts, circuit, catalog, _HALF, diag=diag)
    recs = [d for d in diag.records if d.rule == "feeder_pin_order"]
    assert len(recs) == 1 and recs[0].subject == "J8"
    assert "R34" in recs[0].rationale and "-> 0" in recs[0].rationale


def test_switch_off_changes_nothing(j8, monkeypatch):
    parts, circuit, catalog = j8
    monkeypatch.setattr(feeder_order, "FEEDER_PIN_ORDER", False)
    assert order_feeders_by_pin(parts, circuit, catalog, _HALF) == {}
    assert _pins_left_to_right(parts) == ["6", "5", "8", "7"]


def test_a_locked_member_stays_and_the_rest_reorder_around_it(j8):
    """A locked part keeps its slot; the other three still stop crossing where
    they can."""
    parts, circuit, catalog = j8
    order_feeders_by_pin(parts, circuit, catalog, _HALF, locked=frozenset({"R36"}))
    assert parts["R36"].at_mm == _SOLVED["R36"]


def test_a_locked_host_is_left_alone(j8):
    parts, circuit, catalog = j8
    assert order_feeders_by_pin(parts, circuit, catalog, _HALF,
                                locked=frozenset({"J8"})) == {}


def test_parts_that_are_not_interchangeable_do_not_swap(j8):
    """Slots are only exchanged between parts that fill them alike: with every
    resistor a different keepout size there is no group to order."""
    parts, circuit, catalog = j8
    halves = dict(_HALF)
    for i, r in enumerate(sorted(_PIN_OF)):
        halves[r] = (5.0 + i, 6.0)
    assert order_feeders_by_pin(parts, circuit, catalog, halves) == {}


def test_a_row_too_far_to_be_wired_is_left_alone(j8):
    """The classifier labels a net that spans more than ``max_wire_span_mm``;
    ordering parts whose connections will be labels buys nothing."""
    parts, circuit, catalog = j8
    for r in _PIN_OF:
        x, y = parts[r].at_mm
        parts[r] = replace(parts[r], at_mm=(x - 150.0, y))
    assert order_feeders_by_pin(parts, circuit, catalog, _HALF) == {}


def test_a_row_in_another_subsystem_is_left_alone(j8):
    """A net that leaves its subsystem is labelled, not wired."""
    parts, circuit, catalog = j8
    parts["J8"] = replace(parts["J8"], subsystem="connectors")
    for r in _PIN_OF:
        parts[r] = replace(parts[r], subsystem="mcu")
    assert order_feeders_by_pin(parts, circuit, catalog, _HALF) == {}


def test_a_part_hanging_off_a_supply_rail_is_not_a_feeder():
    """A pull-up or a cap to ground is not a series part: it keeps its slot and the
    series parts order themselves among the slots that are left."""
    spec = _cut()
    for n in spec["nets"]:
        if n["name"] == "MCU_UART_TX":      # R34's far pin: now a pull-up to +3V3
            n["name"] = "+3V3"
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec["_lib_symbols"])
    parts = {p.ref: replace(p, at_mm=_SOLVED[p.ref]) for p in circuit.parts}
    moved = order_feeders_by_pin(parts, circuit, catalog, _HALF)
    assert parts["R34"].at_mm == _SOLVED["R34"]
    assert moved and "R34" not in moved


def test_touching_paths_count_once_per_pair():
    a = [((0.0, 0.0), (0.0, 10.0)), ((0.0, 10.0), (20.0, 10.0))]
    b = [((5.0, 0.0), (5.0, 12.0)), ((5.0, 12.0), (20.0, 12.0))]   # drops through a's run
    c = [((30.0, 0.0), (30.0, 5.0))]
    assert _conflicts([a, b]) == 1
    assert _conflicts([a, c]) == 0 and _conflicts([a, b, c]) == 1
