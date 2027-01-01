"""#933 — a chip fed by a pin named ``IN``: the capacitor there says whose it is, and a signal
input of that name is no supply pin. A capacitor on a supply nobody is known to use is listed."""
from __future__ import annotations

import copy
import functools
import json
from pathlib import Path

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.part_identity.identify import PinIdentity
from silkrein.schematic.authoring.rule_layout import draw
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.supply_in import feeds_the_chip

from tests._circuits_366 import written

pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")
BUCK = (Path(__file__).resolve().parents[2] / "experiments/sealed_large_1777/fixtures"
        / "solar_charger_charge_and_usb_pd_blk2/spec.json")


@functools.cache
def _buck() -> dict:
    return json.loads(BUCK.read_text())


def _o4(result):
    return next(r for r in result.report.rules if r.id == "O4")


# --- the pin ---------------------------------------------------------------------

class _Part:
    """A chip of ``(name, role, type, net)`` pins."""

    def __init__(self, *pins, symbol="Power_Management:X"):
        self.symbol = symbol
        self.pins = {str(i): PinIdentity(str(i), name, role, 1.0, "", net, kind)
                     for i, (name, role, kind, net) in enumerate(pins, 1)}

    def fed_by(self, pad="1"):
        return feeds_the_chip(self, self.pins[pad], lambda net: net.startswith("+"))


GND = ("GND", "ground", "power_in", "GND")
OUT = ("OUT", "output", "output", "+3V3")


@pytest.mark.parametrize(("pins", "fed"), [
    ([("IN", "input", "input", "+5V"), GND, OUT], True),
    ([("VI", "input", "passive", "+5V"), GND, OUT], True),
    ([("IN1", "input", "input", "+5V"), GND, ("IN2", "input", "input", "+12V")], True),
    # the symbol calls it a power input: a second supply does not matter
    ([("IN", "input", "power_in", "+5V"), GND, ("VCC", "supply", "power_in", "+3V3")], True),
    # a gate driver with its input tied high
    ([("IN", "input", "input", "+5V"), GND, ("VCC", "supply", "power_in", "+5V")], False),
    # its supply pin has a name nobody knows, on a net that does not say either
    ([("IN", "input", "input", "+5V"), GND, ("VDRV", "unknown", "passive", "DRIVE")], False),
    ([("IN", "input", "input", "+5V"), GND, ("VDRV", "unknown", "power_in", None)], False),
    # the like input beside it carries a signal
    ([("IN1", "input", "input", "+5V"), GND, ("IN2", "input", "input", "PWM")], False),
    ([("IN", "input", "input", "SIG"), GND, OUT], False),
    ([("IN", "input", "input", "+5V"), OUT], False),
    ([("A0", "input", "input", "+5V"), GND, OUT], False),
    ([("DIN", "input", "input", "+5V"), GND, OUT], False),
])
def test_which_input_feeds_a_chip(pins, fed):
    assert _Part(*pins).fed_by() is fed


@pytest.mark.parametrize("symbol", ["RF_Filter:LFCN-400", "Power_Protection:IP4251CZ8-4-TTL"])
def test_a_filter_is_not_fed_by_its_input(symbol):
    assert not _Part(("IN", "input", "passive", "+5V"), GND, OUT, symbol=symbol).fed_by()


def test_the_input_of_a_buck_nobody_recognised_is_its_supply():
    reading = Reading(_buck())
    assert reading.kind("U4") == "ic"
    assert reading.role("U4", "1") == "supply"
    assert reading.role("U4", "6") == "enable"


def test_an_input_tied_high_stays_an_input():
    """The ``IN`` of an amplifier, on the net of its own supply pin."""
    spec = written("""
U1 | PAM8301 | Amplifier_Audio:PAM8301 | Package_TO_SOT_SMD:TSOT-23-6
C1 | 100nF
J1 | OUT | x4
""", """
+5V: J1.1 U1.5 U1.3 C1.1
GND: J1.2 U1.2 C1.2
A: U1.6 J1.3
B: U1.1 J1.4
""")
    reading = Reading(spec)
    roles = {q.name: reading.role("U1", q.pad) for q in reading.parts["U1"].pins.values()
             if q.net == "+5V"}
    assert roles == {"IN": "input", "VDD": "supply"}


# --- the sheet -------------------------------------------------------------------

def test_the_note_names_the_buck():
    d = draw(_buck()).drawing
    said = {" ".join(t.split()) for t, _at in d.notes}  # a note may stand on two lines
    assert "C20: bypass, U4 pin 1" in said


@pytest.mark.parametrize("value", ["22uF", "100nF"])
def test_a_capacitor_nobody_is_known_to_use_is_listed(value):
    """The same circuit with an input whose name says nothing, for a bulk and a small one."""
    spec = copy.deepcopy(_buck())
    lib = spec["_lib_symbols"]["MAX38641AELT-:MAX38641AELT+"]
    spec["_lib_symbols"]["MAX38641AELT-:MAX38641AELT+"] = lib.replace('(name "IN"', '(name "DIN"')
    assert '(name "DIN"' in str(spec["_lib_symbols"])
    next(p for p in spec["parts"] if p["ref"] == "C20")["value"] = value
    result = draw(spec)
    assert not any("C20" in t for t, _at in result.drawing.notes)
    rule = _o4(result)
    assert rule.met is None
    assert any(t == "C20 on +BATT" for t in rule.undecided), rule.undecided


def test_a_capacitor_wired_to_its_chip_is_not_listed():
    """Nobody reads the negative supply of an amplifier as fed, but the wire shows it."""
    spec = json.loads((Path(__file__).parent / "datasets/hand_authored_references"
                       / "opamp_buffer/spec.json").read_text())
    assert _o4(draw(spec)).undecided == ()
