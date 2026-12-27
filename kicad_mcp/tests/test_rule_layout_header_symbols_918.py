"""O14, #918 — which way a header faces is read from its symbol, and a supply connector stands
beside the parts it feeds.

KiCad draws the pins of ``Conn_01x02`` and ``Conn_01x02_Socket`` on the left and those of
``Conn_01x02_Pin`` on the right. One mirror state stood for "faces right" in all of them.
"""
from __future__ import annotations

from copy import copy

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import cost, draw, search
from silkrein.schematic.authoring.rule_layout.arrange import Task, first
from silkrein.schematic.authoring.rule_layout.flow import backwards, face, power_flow
from silkrein.schematic.authoring.rule_layout.reading import Reading

from tests._circuits_366 import written

pytestmark = pytest.mark.skipif("Connector:Conn_01x02_Pin" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")

SYMBOLS = ("Connector_Generic:Conn_01x02", "Connector:Conn_01x02_Socket",
           "Connector:Conn_01x02_Pin")
_SIDE = {"J1": 1, "J2": -1}                       # power comes in at J1 and leaves through J2


def _supply(symbol):
    """12 V in through J1, 3.3 V made of it, out through J2."""
    foot = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
    ldo = "U1 | AMS1117-3.3 | Regulator_Linear:AMS1117-3.3 | Package_TO_SOT_SMD:SOT-223-3_TabPin2"
    return written(f"J1 | 5V in | {symbol} | {foot}\nJ2 | 3V3 out | {symbol} | {foot}\n{ldo}\n"
                   "C1 | 10uF\nC2 | 10uF",
                   "+5V: J1.1 U1.3 C1.1\n+3V3: U1.2 J2.1 C2.1\nGND: J1.2 J2.2 U1.1 C1.2 C2.2")


def _solved(symbol):
    reading = Reading(_supply(symbol))
    best = first(Task(reading, reading.source, 60))
    return next((sv, s) for sv, s in zip(best.svs, best.sols, strict=True) if "J1" in sv.names)


@pytest.mark.parametrize("symbol", SYMBOLS)
def test_a_supply_connector_faces_its_circuit_whichever_symbol_it_has(symbol):
    sv, _s = _solved(symbol)
    m = sv.m
    assert {r: power_flow(m, r) for r in _SIDE} == {"J1": "input", "J2": "output"}
    assert {r: face(m, r, m.mirror[r]) for r in _SIDE} == _SIDE
    rule = next(r for r in draw(_supply(symbol)).report.rules if r.id == "O14")
    assert rule.met is True, rule.findings


@pytest.mark.parametrize("symbol", SYMBOLS)
def test_the_search_pays_for_a_supply_connector_that_faces_the_wrong_way(symbol):
    sv, s = _solved(symbol)
    before = cost._supply_ends(sv.m, s)
    for ref in _SIDE:
        right = s.opt[ref].get("mir")
        assert not backwards(sv.m, ref, right)
        wrong = None if right else "y"
        assert backwards(sv.m, ref, wrong)
        s.opt = {**s.opt, ref: {**s.opt[ref], "mir": wrong}}
        assert cost._supply_ends(sv.m, s) == before + cost.COST["backwards"]
        s.opt = {**s.opt, ref: {**s.opt[ref], "mir": right}}


def test_over_or_under_the_part_it_feeds_is_not_beside_it():
    """O14 says left of the parts on its nets. A part on none of them may stand anywhere."""
    sv, s = _solved(SYMBOLS[0])
    before, chip = cost._supply_ends(sv.m, s), s.at["U1"]
    s.at = {**s.at, "J1": chip}
    level = [n for n, at in s.at.items() if at == chip and n != "J1"]
    fed = [n for n in level if cost._fed_by(sv.m, "J1", n)]
    assert "U1" in fed and "C2" not in fed
    assert cost._supply_ends(sv.m, s) >= before + cost.COST["level"] * len(fed)


def test_the_search_goes_on_from_the_best_it_saw_with_every_header_facing(monkeypatch):
    """The price of a header that turns its back comes last. An arrangement that was the best with
    that price all along must not lose to one that was the best without it."""
    pads = range(1, 6)
    parts = [f"T{i} | pad | Connector:TestPoint\nR{i} | 1M" for i in pads]
    spec = written("\n".join(["J1 | out | Connector:Conn_01x06_Pin", *parts]), "\n".join(
        ["GND: J1.1 R1.2 R2.2 R3.2 R4.2 R5.2", *(f"S{i}: J1.{i + 1} T{i}.1 R{i}.1" for i in pads)]))
    done, run = [], search._Search._run
    monkeypatch.setattr(search._Search, "_run", lambda s: done.append((run(s), s)) or done[-1][0])
    draw(spec)
    assert done
    for found, s in done:
        seen = search._with_backs(s.sv, s.sv.solve(*s.front[1:]))
        assert search._with_backs(s.sv, copy(found)).cost <= seen.cost + search.EPS
