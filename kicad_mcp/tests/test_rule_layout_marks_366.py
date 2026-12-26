"""#366 — the small marks of a sheet: the source symbols, the crosses on open pins, and the numbers
of the pins. None of them lies on another, and one that does is counted.
"""
from __future__ import annotations

import re

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, sheet_text
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.grid import boxes_overlap

from tests._circuits_366 import written
from tests.test_rule_layout_symbols_366 import _own
from tests.test_rule_layout_texts_366 import _collisions, _placed

pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")
STEP = 1.27
_HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"


OPEN = [(n, f"P{n}", "passive", -10.16, y, 0) for n, y in ((8, 5.08), (9, 2.54), (10, 0),
                                                          (11, -2.54))]


def _chip(nets, pins):
    """One chip with inputs on its left and 2.54 mm between them, and a header for its supply."""
    spec = written("U1 | CHIP | my:CHIP\nJ1 | POWER | x2\nC1 | 100nF",
                   f"VCC: J1.1 U1.20 C1.1\nGND: J1.2 U1.21 C1.2\n{nets}")
    spec["_lib_symbols"] = {"my:CHIP": _own("CHIP", [
        *pins, (20, "VCC", "power_in", 0, 10.16, 270), (21, "GND", "power_in", 0, -10.16, 90)])}
    return spec


def _tags(d):
    """The source symbols of the written sheet as KiCad draws them: ``[(x0, y0, x1, y1)]``."""
    text = sheet_text(d)
    found = re.findall(r'\(symbol\n\t\t\(lib_id "[^"\n]*"\)\n\t\t\(at ([\d.-]+) ([\d.-]+) (\d+)\)'
                       r'(?:(?!\n\t\)).)*?\(property "Reference" "(#[^"]*)"', text, re.DOTALL)
    at = [(float(x), float(y), int(rot)) for x, y, rot, _ref in found]
    ends = {p for _n, a, b in d.wires for p in (a, b)}
    glyphs = {p for _n, p, _r in d.powers}
    return [(min(x, x + 2.286 * (1 if rot else -1)), y - 0.762,
             max(x, x + 2.286 * (1 if rot else -1)), y + 0.762)
            for x, y, rot in at if (x, y) in ends - glyphs and rot in (0, 180)]


@pytest.mark.parametrize("names", [("EN", "CAN_STANDBY"), ("CAN_STANDBY", "EN", "CAN_STANDBY_2"),
                                   ("A", "BB_LONG", "C", "DD_LONGER")])
def test_no_source_symbol_touches_the_name_in_the_next_row(names):
    """The source at a short name stood over the start of the longer name below it."""
    pins = [(i, f"IN{i}", "input", -10.16, 5.08 - 2.54 * i, 0) for i in range(1, len(names) + 1)]
    nets = "\n".join(f"{n}: U1.{i}" for i, n in enumerate(names, 1))
    d = draw(_chip(nets, pins)).drawing
    assert not netcheck(d)
    tags = _tags(d)
    assert len(tags) >= len(names), "no source symbols: the test shows nothing"
    labels = [d.label_box(*x) for x in d.labels]
    assert len(labels) == len(names)
    assert not [(t, b) for t in tags for b in labels if boxes_overlap(t, b)]
    assert "glyph_on_text" not in metrics(d)["counts"]


def test_the_cross_of_a_short_pin_keeps_off_the_number_below_it():
    """Only a pin with a number of two digits got a wire to its cross. The cross of pin 9 stood on
    the ``10`` of the pin below."""
    d = draw(_chip("", OPEN)).drawing
    assert "cross_on_number" not in metrics(d)["counts"]
    text = sheet_text(d)
    crosses = {tuple(map(float, m)) for m in re.findall(
        r"\(no_connect\s*\(at ([\d.-]+) ([\d.-]+)\)", text)}
    tip = {q.num: q.at for q in d.pins("U1")}
    out = {n: (round(x - STEP, 4), y) for n, (x, y) in tip.items()}
    assert {out["9"], out["10"], out["11"]} <= crosses
    assert tip["8"] in crosses, "8 has a narrow number below it"


@pytest.mark.parametrize("first", [9, 21])
def test_no_wire_turns_where_a_cross_stands(first):
    """Wires from the pins above and below the open ones turned right beside the chip. The crosses
    had no room to step out and stood on the numbers."""
    pins = [(i, f"P{i}", "passive", -10.16, 7.62 - 2.54 * (i - first), 0)
            for i in range(first, first + 6)]
    pins = [(p[0] + 10, *p[1:]) if p[0] in (20, 21) else p for p in pins]
    nets = f"A: U1.{pins[0][0]} J2.1\nB: U1.{pins[1][0]} J2.2\nC: U1.{pins[-1][0]} J2.3"
    spec = _chip(nets, pins)
    spec["parts"].append({"ref": "J2", "value": "IN", "symbol": "Connector_Generic:Conn_01x03",
                          "footprint": _HEADER})
    d = draw(spec).drawing
    assert not netcheck(d)
    assert len({a[0] for n, a, b in d.wires if n in "ABC" and a[0] == b[0]}) > 0, "nothing turns"
    assert "cross_on_number" not in metrics(d)["counts"]


def test_a_cross_with_no_room_is_counted():
    d = draw(_chip("", OPEN)).drawing
    x = d.pins("U1")[0].at[0] - STEP
    ys = [q.at[1] for q in d.pins("U1")]
    d.wire("VCC", (x, min(ys) - 5), (x, max(ys) + 5))
    assert ("U1.9", "number at U1") in metrics(d)["cross_on_number"]


def test_a_value_that_touches_the_number_of_a_pin_is_counted():
    """0.3 mm of a value on a number did not count, and KiCad drew one letter over the other."""
    d = _placed("R1 | 10k\nJ1 | A | x3", "A: R1.1 J1.1\nB: R1.2 J1.2", R1=(60, 60, 0),
                J1=(20, 20, 0))
    x0, y0, _x1, _y1 = d.number_boxes("J1")[0]
    d.text["J1"] = ((x0, y0 - 40, "right"), (x0 + 0.25, y0 + 0.1, "right"))
    assert set(_collisions(d)) == {"text_on_number"}
    d.text["J1"] = ((x0, y0 - 40, "right"), (x0 + 0.05, y0 + 0.1, "right"))
    assert "text_on_number" not in _collisions(d)
