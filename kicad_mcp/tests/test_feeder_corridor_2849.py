"""SR-2849 — a small free part standing on a feeder's way to its host steps off it.

The reproducer is the J8 corner of solar_charger_full, cut from the real spec and
seated where the placement passes had left it when the hops were routed (main
842765db): R34..R37 in pin order (SR-2793), the pull-ups R7 and R33 under the row
with R7's top pin on J8 pin 7's row and both bodies on pin 8's row, and U1's
decoupling cap C35 pushed onto J8's pin 8 and pin 9 tips by the decap spread. The
router refused the one-corner wires to pins 7 and 8 and both nets shipped as
label pairs.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.geometry import body_world_bbox, pin_world_position
from kicad_mcp.authoring.sch_gd._util import _catalog_for, _emitted_pads, _lib_id
from kicad_mcp.authoring.sch_gd.layer1_geometry import feeder_corridor
from kicad_mcp.authoring.sch_gd.layer1_geometry.feeder_corridor import clear_feeder_corridors
from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import BendMinRouter

_SPEC = (Path(__file__).parent / "datasets" / "hand_authored_references"
         / "solar_charger_full" / "spec.json")

#: ``(at_mm, rotation)`` as the router read them on the full sheet (main 842765db).
_SEATED = {
    "J8": ((257.81, -30.48), 0.0),
    "R34": ((236.22, -40.64), 0.0),     # feeds pin 5
    "R35": ((226.06, -36.83), 0.0),     # feeds pin 6
    "R36": ((215.9, -36.83), 0.0),      # feeds pin 7
    "R37": ((207.01, -40.64), 0.0),     # feeds pin 8
    "R7": ((223.52, -21.59), 0.0),
    "R33": ((208.28, -21.59), 0.0),
    "C35": ((252.73, -21.59), 90.0),
    "U1": ((257.81, 60.96), 0.0),
}
_PIN_OF = {"R34": "5", "R35": "6", "R36": "7", "R37": "8"}
_HALF = dict.fromkeys(_SEATED, (5.0, 6.0))
_KEEPOUT = 1.0


@pytest.fixture()
def j8():
    full = json.loads(_SPEC.read_text())
    parts = [p for p in full["parts"] if p["ref"] in _SEATED]
    nets = []
    for n in full["nets"]:
        nodes = [x for x in n["nodes"] if x[0] in _SEATED]
        if nodes:
            nets.append({**n, "nodes": nodes})
    syms = {p["symbol"] for p in parts}
    spec = {"parts": parts, "nets": nets,
            "_lib_symbols": {k: v for k, v in full["_lib_symbols"].items() if k in syms}}
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec["_lib_symbols"])
    seated = {p.ref: replace(p, at_mm=_SEATED[p.ref][0], rotation_deg=_SEATED[p.ref][1])
              for p in circuit.parts}
    return seated, circuit, catalog


def _routes_clear(parts, catalog) -> dict:
    """``{host pin: clear}`` for the four feeder hops, routed the way
    ``_stage_route_hops`` routes them: every other body, and a 1 mm keepout on
    every pin that is not on the hop's net."""
    out = {}
    for ref, pin in _PIN_OF.items():
        a = pin_world_position(parts["J8"], pin, catalog)
        b = pin_world_position(parts[ref], "2", catalog)
        obstacles = [body_world_bbox(p, _lib_id(p), catalog)
                     for r, p in parts.items() if r != "J8"]
        for r, p in parts.items():
            for pad in _emitted_pads(p, catalog):
                if (r, str(pad)) in {("J8", pin), (ref, "2")}:
                    continue
                x, y = pin_world_position(p, str(pad), catalog)
                obstacles.append((x - _KEEPOUT, y - _KEEPOUT, x + _KEEPOUT, y + _KEEPOUT))
        out[pin] = BendMinRouter().route(a, b, obstacles).clear
    return out


def test_as_seated_on_main_pins_7_and_8_cannot_be_wired(j8):
    parts, _circuit, catalog = j8
    assert _routes_clear(parts, catalog) == {"5": True, "6": True, "7": False, "8": False}


def test_the_parts_in_the_way_step_off_and_all_four_pins_route(j8):
    parts, circuit, catalog = j8
    before = {r: p.at_mm for r, p in parts.items()}
    moved = clear_feeder_corridors(parts, circuit, catalog, _HALF)
    assert set(moved) == {"R7", "R33", "C35"}
    # Nothing else moved, and nothing turned.
    assert {r: p.at_mm for r, p in parts.items() if r not in moved} == {
        r: xy for r, xy in before.items() if r not in moved}
    assert all(parts[r].rotation_deg == _SEATED[r][1] for r in parts)
    # Each stepped down the page, the way the feeders' pins point, and stayed on grid.
    for r, (old, new) in moved.items():
        assert new[0] == old[0] and old[1] < new[1] <= old[1] + 10.16, (r, old, new)
        assert abs(new[1] / 1.27 - round(new[1] / 1.27)) < 1e-6
    assert _routes_clear(parts, catalog) == dict.fromkeys("5678", True)


def test_a_second_run_moves_nothing(j8):
    parts, circuit, catalog = j8
    clear_feeder_corridors(parts, circuit, catalog, _HALF)
    assert clear_feeder_corridors(parts, circuit, catalog, _HALF) == {}


def test_a_frozen_part_is_not_moved_and_neither_is_its_neighbour_on_that_row(j8):
    """R7 frozen: pin 7's row and pin 8's row both stay blocked by it, so R33 and
    C35 (which only block pin 8's row) are not moved for nothing."""
    parts, circuit, catalog = j8
    assert clear_feeder_corridors(parts, circuit, catalog, _HALF,
                                  frozen=frozenset({"R7"})) == {}


def test_a_locked_host_is_not_a_group(j8):
    parts, circuit, catalog = j8
    assert clear_feeder_corridors(parts, circuit, catalog, _HALF,
                                  locked=frozenset({"J8"})) == {}


def test_a_template_wire_on_the_landing_spot_sends_the_part_further(j8):
    parts, circuit, catalog = j8
    free = dict(clear_feeder_corridors(dict(parts), circuit, catalog, _HALF))
    x, y = free["R7"][1]
    wire = ((x - 5.08, y), (x + 5.08, y))     # through R7's body where it would land
    moved = clear_feeder_corridors(parts, circuit, catalog, _HALF, wires=[wire])
    assert "R7" not in moved or moved["R7"][1] != free["R7"][1]


def test_the_switch_turns_it_off(j8, monkeypatch):
    parts, circuit, catalog = j8
    monkeypatch.setattr(feeder_corridor, "FEEDER_CORRIDOR", False)
    assert clear_feeder_corridors(parts, circuit, catalog, _HALF) == {}


def test_a_row_out_of_pin_order_is_left_alone(j8):
    """Connections that touch each other are not wired whatever stands on them."""
    parts, circuit, catalog = j8
    a, b = parts["R34"].at_mm, parts["R37"].at_mm
    parts["R34"] = replace(parts["R34"], at_mm=b)
    parts["R37"] = replace(parts["R37"], at_mm=a)
    assert clear_feeder_corridors(parts, circuit, catalog, _HALF) == {}
