"""#1090 — the output of a load switch gives the rail it is on, whatever the net is called, so its
capacitors belong to it and are wired to it."""
from __future__ import annotations

import copy
import functools
import json
from pathlib import Path

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw
from silkrein.schematic.authoring.rule_layout.connectivity import pieces
from silkrein.schematic.authoring.rule_layout.reading import Reading

pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")
HUB = (Path(__file__).resolve().parents[2] / "experiments/sealed_large_1777/fixtures"
       / "jetson_agx_thor_baseboard_usb_hub_blk6/spec.json")
SWITCH = "antmicroPMICPowerDistributionSwitchesLoadDrivers:AP22615A_TSOT26"


@functools.cache
def _hub() -> dict:
    return json.loads(HUB.read_text())


def _roles(spec):
    reading = Reading(spec)
    return {c: reading.capacitor_role(c) for c in ("C77", "C78", "C80")}


def test_the_output_of_a_load_switch_gives_its_rail():
    reading = Reading(_hub())
    assert reading.kind("U18") == "ic"
    pins = {q.name: q.pad for q in reading.parts["U18"].pins.values()}
    assert {name for name, pad in pins.items() if reading.gives("U18", pad)} == {"OUT"}


def test_its_capacitors_are_supply_capacitors():
    assert _roles(_hub()) == {"C77": "bypass", "C78": "bypass", "C80": "bypass"}


def test_a_large_one_is_a_bulk_capacitor():
    spec = copy.deepcopy(_hub())  # nobody reads a value out of "C_22u_25V_0805"
    next(p for p in spec["parts"] if p["ref"] == "C78")["value"] = "22uF"
    assert _roles(spec) == {"C77": "bypass", "C78": "bulk", "C80": "bypass"}


def test_a_plain_output_of_that_name_gives_no_rail():
    """The name of the net says nothing, so the type of the pin has to."""
    spec = copy.deepcopy(_hub())
    lib = spec["_lib_symbols"][SWITCH]
    assert lib.count("(pin power_out") == 1
    spec["_lib_symbols"][SWITCH] = lib.replace("(pin power_out", "(pin output")
    assert not Reading(spec).gives("U18", "1")
    assert _roles(spec) == {"C77": "bypass", "C78": None, "C80": None}


def test_a_chip_that_no_supply_goes_into_gives_none():
    spec = copy.deepcopy(_hub())
    next(n for n in spec["nets"] if n["name"] == "+5V")["name"] = "SENSE"
    assert not Reading(spec).gives("U18", "1")


def test_the_output_is_wired_to_its_capacitors():
    piece, _find, _names = pieces(draw(_hub()).drawing)
    assert piece["U18", "1"] == piece["C78", "1"] == piece["C80", "1"]
