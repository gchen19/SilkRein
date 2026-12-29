"""#952 — a wire that goes round its own header, when the part it leads to could stand in front.

The pins of the header and those of the LED run in opposite orders, with a resistor in each line.
The search cannot get from the wire round the header to the straight drawing in single steps: the
resistor changes its column and the header turns its pins over at once.
"""
from __future__ import annotations

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import search
from silkrein.schematic.authoring.rule_layout.arrange import Task, first
from silkrein.schematic.authoring.rule_layout.facing import goes_round, ways_to_unwind, wound
from silkrein.schematic.authoring.rule_layout.reading import Reading

from tests._circuits_366 import written

pytestmark = pytest.mark.skipif("Connector:Conn_01x02_Pin" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")

FOOT = "Connector_PinHeader_2.54mm:PinHeader_1x{}_P2.54mm_Vertical"
EFFORT = 600                                      # a longer search finds another way by itself


def _spec():
    return written(f"J1 | PANEL | Connector:Conn_01x03_Pin | {FOOT.format('03')}\n"
                   f"J2 | OUT | Connector:Conn_01x04_Pin | {FOOT.format('04')}\n"
                   "D1 | RGB | Device:LED_ARGB | LED_SMD:LED_RGB_1210\n"
                   "R1 | 330\nR2 | 330\nR3 | 330",
                   "B: J1.1 R1.1\nG: J1.2 R2.1\nR: J1.3 R3.1\nKB: R1.2 D1.4\nKG: R2.2 D1.3\n"
                   "KR: R3.2 D1.2\nVCC: D1.1 J2.3\nGND: J2.2")


def _solved():
    reading = Reading(_spec())
    best = first(Task(reading, reading.source, EFFORT))
    return next((sv, s) for sv, s in zip(best.svs, best.sols, strict=True) if "J1" in sv.names)


def _beside_the_header(sv, s):
    """The found arrangement with R1 in the column of the header."""
    lay = {n: float(v) for n, v in s.at.items()}
    lay["R1"] = lay["J1"]
    opt = {**s.opt, "J1": {**s.opt["J1"], "mir": None}}
    return sv.solve(lay, opt), lay, opt


def test_the_search_brings_the_part_in_front_of_the_header():
    sv, s = _solved()
    assert wound(sv, s, s.opt) == 0
    assert s.cross == 0


def test_without_the_step_the_wire_goes_round(monkeypatch):
    """Else the circuit above shows nothing."""
    monkeypatch.setattr(search._Search, "_unwind", lambda self: None)
    sv, s = _solved()
    assert wound(sv, s, s.opt) == 1


def test_the_ways_put_the_part_in_front_in_both_pin_orders():
    sv, s = _solved()
    around, lay, opt = _beside_the_header(sv, s)
    assert [nodes for _face, nodes in goes_round(sv, around, opt, "J1")] == [["R1"]]
    ways = ways_to_unwind(sv, around, lay, opt, "J1")
    assert {o["J1"]["mir"] for _lay, o in ways} == {None, "x"}
    for new, o in ways:
        assert {n for n in new if new[n] != lay[n]} == {"R1"}
        assert wound(sv, sv.solve(new, o), o) == 0


def test_a_header_whose_wires_run_straight_is_left_alone():
    sv, s = _solved()
    assert ways_to_unwind(sv, s, s.at, s.opt, "J1") == []


def test_an_arrangement_that_unwinds_nothing_is_not_taken():
    """A climb from there may end in another arrangement that is cheaper and has the same wire."""
    sv, s = _solved()
    around, lay, opt = _beside_the_header(sv, s)
    climb = search._Search(sv, EFFORT, search.Stop())
    old = climb.top = (around, lay, opt)
    sv.fronts, sv.labs, sv.most = True, set(), around.cross
    cheaper = search.copy(around)
    cheaper.cost -= 50
    climb._turn_to = lambda *_way: setattr(climb, "top", (cheaper, lay, opt))
    climb._unwind()
    assert climb.top is old
