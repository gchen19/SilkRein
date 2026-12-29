"""#1006 — what the owner asked for on 2026-12-29 after rating 20 sheets of 17 to 33 parts: the
figure of a repeated stage, of a chain and of a ladder, names for digital signals once the wires are
hard to follow, and the parts between two pins of a chip right beside it."""
from __future__ import annotations

import functools
from collections import Counter

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck, pieces
from silkrein.schematic.authoring.rule_layout.copies import as_copies, blocks, chains, stages
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.pin_parts import between_pins
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.signal_names import names_for, signals

from tests._circuits_366 import written

pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")

_SOT = "Package_TO_SOT_SMD:SOT-23"
_SO8 = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"


def _drivers(count):
    """A controller that switches up to five loads, each by a transistor with its two resistors."""
    each, pins = range(1, count + 1), (5, 6, 7, 2, 3)
    parts = "\n".join(f"Q{k} | MMBT3904 | Transistor_BJT:MMBT3904 | {_SOT}\nR{k}1 | 1k\n"
                      f"R{k}2 | 10k\nJ{k} | LOAD{k} | x2" for k in each)
    nets = "\n".join(f"IO{k}: U1.{pins[k - 1]} R{k}1.1\nB{k}: R{k}1.2 R{k}2.1 Q{k}.1\n"
                     f"N{k}: Q{k}.3 J{k}.2" for k in each)
    return written(f"U1 | ATtiny85-20S | MCU_Microchip_ATtiny:ATtiny85-20S | {_SO8}\n{parts}",
                   f"+5V: U1.8 {' '.join(f'J{k}.1' for k in each)}\n"
                   f"GND: U1.4 {' '.join(f'Q{k}.2 R{k}2.2' for k in each)}\n{nets}")


def _model(spec):
    return Model(spec, Reading(spec))


def _ladder(bits):
    """An R-2R ladder on a header, the output on the last pin."""
    each = range(bits)
    parts = "\n".join(f"R{k}1 | 20k" + (f"\nR{k}2 | 10k" if k else "") for k in each)
    tap = [f"T{k}: R{k}1.2 " + (f"R{k}2.2 " if k else "R0.1 ")
           + (f"R{k + 1}2.1" if k + 1 < bits else f"J1.{bits + 1}") for k in each]
    return written(f"J1 | DAC | x{bits + 2}\nR0 | 20k\n{parts}",
                   "\n".join(f"D{k}: J1.{k + 1} R{k}1.1" for k in each)
                   + "\n" + "\n".join(tap) + f"\nGND: R0.2 J1.{bits + 2}")


def _leds(count):
    """A chain of LED chips from one connector."""
    each = range(1, count + 1)
    parts = "\n".join(f"D{k} | WS2812B | LED:WS2812B | LED_SMD:LED_WS2812B_PLCC4_5.0x5.0mm_P3.2mm"
                      for k in each)
    links = "\n".join(f"L{k}: D{k}.2 D{k + 1}.4" for k in each if k < count)
    return written(f"J1 | IN | x3\n{parts}",
                   f"+5V: J1.1 {' '.join(f'D{k}.1' for k in each)}\n"
                   f"GND: J1.3 {' '.join(f'D{k}.3' for k in each)}\nDIN: J1.2 D1.4\n{links}")


@functools.cache
def _drawn(what, count):
    got = draw(what(count), max_parts=None)
    assert got.drawing is not None, got.report.declined
    assert not netcheck(got.drawing)
    return got


def _middle(d, ref):
    x0, y0, x1, y1 = d.body(ref)
    return (x0 + x1) / 2, (y0 + y1) / 2


# --- a repeated stage ---------------------------------------------------------------
def test_three_equal_drivers_are_copies_and_two_are_not():
    m = _model(_drivers(3))
    (group,) = stages(m)
    assert len(group) == 3
    _names, told, bare = as_copies(m)
    assert told == {"IO1", "IO2", "IO3"}  # what the controller drives them with goes by name
    assert {("J1", "1"), ("J2", "1"), ("J3", "1")} <= bare  # each has a supply symbol of its own
    assert set(Counter(blocks(m).values()).values()) == {4}  # a transistor, two resistors, a load
    assert stages(_model(_drivers(2))) == []


def test_the_stages_look_alike_and_no_rail_runs_through_them():
    d = _drawn(_drivers, 3).drawing
    own = [[(round(x - _middle(d, f"Q{k}")[0], 2), round(y - _middle(d, f"Q{k}")[1], 2))
            for x, y in (_middle(d, r) for r in (f"R{k}1", f"R{k}2", f"J{k}"))] for k in (1, 2, 3)]
    assert own[0] == own[1] == own[2]
    wire, _find, _names = pieces(d)
    assert len({wire[f"J{k}", "1"] for k in (1, 2, 3)}) == 3
    assert wire["Q1", "3"] == wire["J1", "2"]  # the load stays on its wire


# --- a ladder ---------------------------------------------------------------------
def test_a_ladder_is_read_from_its_far_end_to_its_output():
    m = _model(_ladder(6))
    assert m.ladders == [[f"T{k}" for k in range(6)]]
    assert m.ladder_bits == {f"D{k}" for k in range(6)}
    assert as_copies(m)[1] == {f"D{k}" for k in range(6)}  # the foot of a rung has the bit's name


def test_three_taps_are_no_ladder():
    m = _model(_ladder(3))
    assert m.ladders == []
    assert m.ladder_bits == set()


def test_the_spine_of_a_ladder_lies_in_a_line_and_its_rungs_hang_alike():
    d = _drawn(_ladder, 6).drawing
    spine = [_middle(d, f"R{k}2") for k in range(1, 6)]
    assert len({y for _x, y in spine}) == 1
    assert spine == sorted(spine)
    # the last rung hangs right at the output, with no piece of the spine over it
    assert len({round(_middle(d, f"R{k}1")[1], 2) for k in range(5)}) == 1
    assert not metrics(d).get("crossing")


# --- a chain ------------------------------------------------------------------------
def test_the_chips_of_a_chain_stand_level_in_their_order():
    m = _model(_leds(5))
    assert chains(m) == [[f"D{k}" for k in range(1, 6)]]
    d = _drawn(_leds, 5).drawing
    at = [_middle(d, f"D{k}") for k in range(1, 6)]
    assert len({y for _x, y in at}) == 1
    assert at == sorted(at)


def test_two_chips_are_no_chain():
    assert chains(_model(_leds(2))) == []


# --- parts between two pins -----------------------------------------------------------
def _pump(extra=""):
    return written("""
U1 | MAX232 | Interface_UART:MAX232 | Package_SO:SOIC-16_3.9x9.9mm_P1.27mm
C1 | 1uF
C2 | 1uF
C3 | 100nF
J1 | TTL | x4
""", f"""
VCC: U1.16 C3.1 J1.1
GND: U1.15 C3.2 J1.2
C1P: U1.1 C1.1
C1M: U1.3 C1.2 {extra}
C2P: U1.4 C2.1
C2M: U1.5 C2.2
TX: U1.11 J1.3
RX: U1.12 J1.4
""")


def test_a_pump_capacitor_belongs_to_the_chip_whose_pins_it_joins():
    assert between_pins(_model(_pump())) == {"C1": "U1", "C2": "U1"}


# --- names for digital signals --------------------------------------------------------
def test_a_name_is_that_of_the_pin_and_no_name_is_given_twice():
    spec = _pump()
    m = _model(spec)
    names = names_for(m, {"TX", "RX"})
    assert set(names) == {"TX", "RX"}
    assert all(v.startswith("U1_") for v in names.values())
    assert len({v.upper() for v in names.values()}) == 2


def test_a_signal_between_a_chip_and_a_connector_is_digital_and_a_supply_is_not():
    found = signals(_model(_pump()))
    assert {"TX", "RX"} <= set(found)
    assert not {"VCC", "GND", "C1P"} & set(found)
