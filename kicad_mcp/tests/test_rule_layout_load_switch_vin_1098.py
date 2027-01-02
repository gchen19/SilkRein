"""#1098 — a load switch whose input pin is named ``VIN`` gives its rail like one that calls it
``IN``, and a chip that only brings out an inner supply does not."""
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
FIXTURES = Path(__file__).resolve().parents[2] / "experiments/sealed_large_1777/fixtures"
SWITCH = "antmicroPMICPowerDistributionSwitchesLoadDrivers:AP22615A_TSOT26"


@functools.cache
def _spec(name) -> dict:
    return json.loads((FIXTURES / name / "spec.json").read_text())


def _hub(**names):
    """The USB hub sheet, with pins of its load switch U18 under other names."""
    spec = copy.deepcopy(_spec("jetson_agx_thor_baseboard_usb_hub_blk6"))
    lib = spec["_lib_symbols"][SWITCH]
    for old, new in names.items():
        assert lib.count(f'(name "{old}"') == 1
        lib = lib.replace(f'(name "{old}"', f'(name "{new}"')
    spec["_lib_symbols"][SWITCH] = lib
    return spec


def _roles(spec):
    reading = Reading(spec)
    return [reading.capacitor_role(c) for c in ("C78", "C80")]


def test_the_name_of_the_net_does_not_matter():
    """U7 is a TPS22917, ``VIN`` and ``VOUT``."""
    spec = copy.deepcopy(_spec("solar_charger_mcu_touch_display_gdey0213b74_t11_blk0"))
    next(n for n in spec["nets"] if n["name"] == "+3V0_Display")["name"] = "PANEL_PWR"
    reading = Reading(spec)
    assert [q for q in reading.parts["U7"].pins if reading.gives("U7", q)] == ["6"]
    assert reading.capacitor_role("C27") == "bulk"


def test_an_input_named_vin_is_wired_like_one_named_in():
    spec = _hub(IN="VIN", OUT="VOUT")
    assert Reading(spec).role("U18", "6") == "supply"
    assert _roles(spec) == ["bypass", "bypass"]
    piece, _find, _names = pieces(draw(spec).drawing)
    assert piece["U18", "1"] == piece["C78", "1"] == piece["C80", "1"]


@pytest.mark.parametrize(("names", "role"), [
    ({"IN": "VDD"}, None),
    ({"IN": "VIN", "OUT": "VCAP"}, "pin_bypass"),
])  # fmt: skip
def test_a_chip_that_brings_out_an_inner_supply_gives_no_rail(names, role):
    spec = _hub(**names)
    assert not Reading(spec).gives("U18", "1")
    assert _roles(spec) == [role, role]


def test_a_supply_that_only_goes_through_is_not_made_by_the_chip():
    spec = _hub(IN="VIN", OUT="VOUT")
    nets = {n["name"]: n for n in spec["nets"]}
    nets["+5V"]["nodes"] += nets["USBC3_VBUS"]["nodes"]
    spec["nets"].remove(nets["USBC3_VBUS"])
    assert not Reading(spec).gives("U18", "1")


@pytest.mark.parametrize("signal", ["CTS", "IN"])
def test_a_signal_tied_to_a_supply_makes_no_switch(signal):
    """A chip on ``VDD`` with an inner supply brought out: its input is a signal, tied high."""
    spec = _hub(IN="VDD", OUT="3V3OUT", EN=signal)
    for net in spec["nets"]:
        net["nodes"] = [n for n in net["nodes"] if n != ["U18", "4"]]
    next(n for n in spec["nets"] if n["name"] == "+5V")["nodes"].append(["U18", "4"])
    reading = Reading(spec)
    assert reading.role("U18", "4") == "input"
    assert not reading.gives("U18", "1")
    assert _roles(spec) == [None, None]
