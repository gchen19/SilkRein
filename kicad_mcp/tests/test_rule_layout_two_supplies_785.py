"""O4, #785 — a chip with two supplies has the capacitors of the left one on the left and those of
the right one on the right, on one level.

One over the other, the lead of the left supply pin ran through the symbol of the right one. The
step that takes long rails apart then cut it, and a capacitor stood alone over the sheet.
"""
from __future__ import annotations

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.layout import marks_down
from silkrein.schematic.authoring.rule_layout.loops import way_between
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.reading import Reading

from tests._circuits_366 import written
from tests.test_rule_layout_symbols_366 import _own

pytestmark = pytest.mark.skipif("Device:C" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")


def _shifter(left, right, caps=1):
    """A level shifter with its two supply pins side by side on top."""
    many = [f"C{i}" for i in range(1, 2 * caps + 1)]
    spec = written("U1 | SHIFT | my:SHIFT\nJ1 | A | x4\nJ2 | B | x4\n"
                   + "\n".join(f"{c} | 100nF" for c in many),
                   f"{left}: J1.1 U1.1 " + " ".join(f"{c}.1" for c in many[:caps])
                   + f"\n{right}: J2.1 U1.2 " + " ".join(f"{c}.1" for c in many[caps:])
                   + "\nGND: J1.2 J2.2 U1.3 " + " ".join(f"{c}.2" for c in many)
                   + "\nA1: J1.3 U1.4\nA2: J1.4 U1.5\nB1: J2.3 U1.6\nB2: J2.4 U1.7")
    spec["_lib_symbols"] = {"my:SHIFT": _own("SHIFT", [
        (1, "VCCA", "power_in", -2.54, 10.16, 270), (2, "VCCB", "power_in", 0, 10.16, 270),
        (3, "GND", "power_in", 0, -10.16, 90), (4, "A1", "bidirectional", -10.16, 2.54, 0),
        (5, "A2", "bidirectional", -10.16, 0, 0), (6, "B1", "bidirectional", 10.16, 2.54, 180),
        (7, "B2", "bidirectional", 10.16, 0, 180)])}
    return spec


@pytest.mark.parametrize("names", [("+3V3", "+5V"), ("VDD_CORE", "VDD_MOTOR")])
@pytest.mark.parametrize("caps", [1, 2])
def test_each_supply_has_its_capacitors_on_its_own_side(names, caps):
    d = draw(_shifter(*names, caps)).drawing
    at = {(r, q.num): q.at for r in d.parts for q in d.pins(r)}
    mine = [f"C{i}" for i in range(1, caps + 1)]
    others = [f"C{i}" for i in range(caps + 1, 2 * caps + 1)]
    assert all(at[c, "1"][0] < at["U1", "1"][0] for c in mine)
    assert all(at[c, "1"][0] > at["U1", "2"][0] for c in others)
    assert len({at[c, "1"][1] for c in mine + others}) == 1
    for net, pin, some in ((names[0], "1", mine), (names[1], "2", others)):
        assert all(way_between(d, net, at["U1", pin], at[c, "1"]) for c in some)
    assert metrics(d)["counts"] == {}
    assert netcheck(d) == set()


def test_a_capacitor_cut_off_from_its_chip_speaks_against_the_drawing():
    """Two chips on one rail: only the wire says which of them the capacitor is there for."""
    spec = written("U1 | 74HC573 | 74xx:74LS573 | Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm\n"
                   "U2 | 74HC573 | 74xx:74LS573 | Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm\n"
                   "C1 | 100nF", "+5V: U1.20 U2.20 C1.1\nGND: U1.10 U2.10 C1.2\nA: U1.19 U2.2")
    d = draw(spec).drawing
    reading = Reading(spec)
    m = Model(reading.source, reading)
    m.d = d
    before = marks_down(d, m)
    here = next(q.at for q in d.pins("C1") if q.net == "+5V")
    d.wires = [w for w in d.wires if w[0] != "+5V"]
    d.powers = [g for g in d.powers if g[0] != "+5V"]
    for r in ("U1", "U2", "C1"):
        d.power("+5V", next(q.at for q in d.pins(r) if q.net == "+5V"))
    assert here in {g[1] for g in d.powers}
    after = marks_down(d, m)
    assert (before[1], after[1]) == (0, 1)
