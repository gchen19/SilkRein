"""#781, #782 — supply and ground symbols keep off the parts and off one another, and two chips
of one part look the same."""
from __future__ import annotations

import itertools

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw
from silkrein.schematic.authoring.rule_layout.box import BoxPlan
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.emission import FLAG, _hang_drivers
from silkrein.schematic.authoring.rule_layout.flags import flag_box
from silkrein.schematic.authoring.rule_layout.grid import G, boxes_overlap
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.scene import Scene
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

from tests._circuits_366 import written


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Device:R" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _symbol(name, box, **pins):
    """A project symbol: a rectangle ``(x0, y0, x1, y1)`` and pins, ``name=(number, type, x, y,
    angle)``, as KiCad counts them (y up)."""
    x0, y0, x1, y1 = box
    drawn = "".join(f'(pin {t} line (at {x} {y} {a}) (length 2.54) (name "{n}") (number "{k}"))'
                    for n, (k, t, x, y, a) in pins.items())
    return (f'(symbol "Test:{name}" (symbol "{name}_1_1" (rectangle (start {x0} {y0}) '
            f"(end {x1} {y1}) (stroke (width 0)) (fill (type none))) {drawn}))")


def _drawn(spec, **symbols):
    spec["_lib_symbols"] = {f"Test:{k}": v for k, v in symbols.items()}
    result = draw(spec)
    assert result.drawing is not None, result.report.declined
    assert netcheck(result.drawing) == set()
    return result.drawing


# --- symbols and parts ----------------------------------------------------------
def test_the_ground_over_a_negative_supply_stands_clear_of_a_wide_capacitor():
    """The body of the capacitor begins right under its lead; the symbol beside the lead once
    stood on its corner."""
    cap = _symbol("CP", (-2.286, 2.794, 2.286, -1.016), P=(1, "passive", 0, 3.81, 270),
                  N=(2, "passive", 0, -3.81, 90))
    d = _drawn(written("""
U1 | ICL7660 | Regulator_SwitchedCapacitor:ICL7660
C1 | 10uF | Test:CP
C2 | 10uF
J1 | POWER | x3
""", """
+5V: J1.1 U1.8
GND: J1.2 U1.3 C1.1
-5V: J1.3 U1.5 C1.2
CP: U1.2 C2.1
CN: U1.4 C2.2
"""), CP=cap)
    assert "glyph_on_body" not in metrics(d)["counts"]


def test_a_long_supply_name_stands_beside_the_body_of_its_chip():
    """The body goes on above the pin, and half of the name once lay over its edge."""
    chip = _symbol("CHIP", (-7.62, 15.24, 7.62, -10.16), VDD=(1, "power_in", -10.16, 5.08, 0),
                   A=(2, "input", -10.16, -5.08, 0), GND=(3, "power_in", 0, -12.7, 90),
                   B=(4, "output", 10.16, 0, 180))
    d = _drawn(written("""
U1 | CHIP | Test:CHIP
U2 | CHIP | Test:CHIP
U3 | CHIP | Test:CHIP
J1 | POWER | x2
J2 | SIGNAL | x2
C1 | 1uF
""", """
sockets/VCC_CHIP: J1.1 U1.1 U2.1 U3.1 C1.1
GND: J1.2 U1.3 U2.3 U3.3 C1.2
A: J2.1 U1.2 U2.2 U3.2
B: U1.4 U2.4 U3.4 J2.2
"""), CHIP=chip)
    assert sum(n == "sockets/VCC_CHIP" for n, *_ in d.powers) > 1
    assert "glyph_on_body" not in metrics(d)["counts"]


def test_a_capacitor_over_a_chip_leaves_room_for_the_next_supply_symbol():
    chip = _symbol("CHIP", (-7.62, 7.62, 7.62, -7.62), VCC=(1, "power_in", -2.54, 10.16, 270),
                   VCCA=(2, "power_in", 2.54, 10.16, 270), GND=(3, "power_in", 0, -10.16, 90),
                   A=(4, "input", -10.16, 0, 0), B=(5, "output", 10.16, 0, 180))
    d = _drawn(written("""
U1 | CHIP | Test:CHIP
J1 | POWER | x3
J2 | SIGNAL | x3
C1 | 100nF
""", """
+5V: J1.1 U1.1 C1.1
+3V3: J1.2 U1.2
GND: J1.3 U1.3 J2.3 C1.2
A: J2.1 U1.4
B: U1.5 J2.2
"""), CHIP=chip)
    assert not {"glyph_on_glyph", "name_on_glyph", "glyph_on_body"} & set(metrics(d)["counts"])


def test_the_symbol_of_a_rail_does_not_touch_a_part():
    d = Drawing(written("R1 | 10k", "GND: R1.1\nB: R1.2"))
    d.place("R1", (40 * G, 40 * G), 90)
    d.text["R1"] = ((90, 90, "left"), (90, 95, "left"))
    top = d.body("R1")[1]
    assert not Scene(d).glyph_ok(("GND", (40 * G, top - 2 * G), 0))  # its tip on the outline
    assert Scene(d).glyph_ok(("GND", (40 * G, top - 3 * G), 0))


def test_two_flags_never_lie_on_one_another():
    """The first points left, for want of room above; the second would point up into it."""
    d = Drawing(written("R1 | 10k\nR2 | 10k", "A: R1.1\nB: R2.1\nX: R1.2 R2.2"))
    d.place("R1", (60 * G, 20 * G), 90)
    d.place("R2", (60 * G, 60 * G), 90)
    d.wire("X", (10 * G, 38 * G), (30 * G, 38 * G))
    d.wire("A", (30 * G, 40 * G), (20 * G, 40 * G), (20 * G, 46 * G))
    d.wire("B", (30 * G, 42 * G), (18 * G, 42 * G), (18 * G, 48 * G))
    _out, extra, _left = _hang_drivers(d, ["A", "B"])
    flags = [flag_box(at, rot) for symbol, _n, at, rot, _seed in extra if symbol == FLAG]
    assert len(flags) == 2
    assert not boxes_overlap(*flags)


# --- equal chips ----------------------------------------------------------------
PLAIN = _symbol("X", (-7.62, 5.08, 7.62, -5.08), VCC=(1, "power_in", -10.16, 2.54, 0),
                GND=(2, "power_in", -10.16, -2.54, 0), A=(3, "input", 10.16, 2.54, 180),
                EN=(4, "input", 10.16, -2.54, 180))
TWO = ("U1 | X | Test:X\nU2 | {} | Test:X\nJ1 | IN | x4\nR1 | 10k", """
VCC: U1.1 U2.1 J1.1 U1.4 R1.1
GND: U1.2 U2.2 J1.2
A1: U1.3 J1.3
A2: U2.3 J1.4
EN2: U2.4 R1.2
""")


def _pins(d, ref):
    """What a reader sees of the symbol: each pin with its place on it."""
    x, y = d.parts[ref].at_mm
    return {q.num: (round(q.at[0] - x, 2), round(q.at[1] - y, 2), q.out) for q in d.pins(ref)}


def test_two_chips_of_one_part_have_one_look():
    """U1 has EN on the supply, which made a box of it; U2 kept the symbol."""
    d = _drawn(written(TWO[0].format("X"), TWO[1]), X=PLAIN)
    assert _pins(d, "U1") == _pins(d, "U2")
    assert d.parts["U1"].symbol.startswith("rule_layout:")


def test_another_value_is_another_part():
    spec = written(TWO[0].format("Y"), TWO[1])
    spec["_lib_symbols"] = {"Test:X": PLAIN}
    assert set(Reading(spec).boxes) == {"U1"}


def test_the_pins_of_equal_boxes_count_by_name():
    """The address nets of two memories count from another number at each."""
    pins = {f"A{k}": (k + 1, "input", -10.16, 20.32 - 2.54 * k, 0) for k in range(11)}
    pins |= {"VCC": (12, "power_in", 10.16, 20.32, 180), "GND": (13, "power_in", 10.16, 0, 180)}
    spec = written("U1 | ROM | Test:ROM\nU2 | ROM | Test:ROM\nJ1 | BUS | x11\nJ2 | POWER | x2",
                   "\n".join(["VCC: U1.12 U2.12 J2.1", "GND: U1.13 U2.13 J2.2",
                              *(f"D{k}: U1.{k + 1} U2.{11 - k} J1.{k + 1}" for k in range(11))]))
    spec["_lib_symbols"] = {"Test:ROM": _symbol("ROM", (-7.62, 22.86, 7.62, -7.62), **pins)}
    m = Model(spec, Reading(spec))
    assert m.settled == {"U1", "U2"}
    for s in "LR":
        rows = [[p for p, _n in m.plan[r].side[s]] for r in ("U1", "U2")]
        assert rows[0] == rows[1]
        address = [int(p) for p in rows[0] if int(p) < 12]
        assert all(a < b for a, b in itertools.pairwise(address))
    assert isinstance(m.plan["U2"], BoxPlan)
    assert m.plan["U2"].ref == "U2"
