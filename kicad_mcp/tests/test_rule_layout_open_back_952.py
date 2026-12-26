"""#952 — a wire keeps clear of the open back of a header.

``Conn_01xNN_Pin`` and ``_Socket`` draw no box, only the ends of their pins. A wire close along
those ends looks as if it joined every pin it passes.
"""
from __future__ import annotations

import copy

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import layout, rewire
from silkrein.schematic.authoring.rule_layout.arrange import Task, first
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.grid import G
from silkrein.schematic.authoring.rule_layout.open_back import (
    NEAR,
    ROUND,
    behind_headers,
    open_backs,
    step_back,
)
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

from tests._circuits_366 import written

pytestmark = pytest.mark.skipif("Connector:Conn_01x02_Pin" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")

FOOT = "Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical"
OPEN = ("Connector:Conn_01x05_Pin", "Connector:Conn_01x05_Socket")
BOXED = ("Connector_Generic:Conn_01x05", "Connector:Screw_Terminal_01x05")


def _spec(symbol):
    return written(f"J1 | HOST | {symbol} | {FOOT}\nR1 | 10k",
                   "A: J1.1 R1.1\nB: J1.5 R1.2\nC: J1.2\nE: J1.3\nF: J1.4")


def _sheet(symbol):
    """The header at one place, and nothing wired."""
    reading = Reading(_spec(symbol))
    d = Drawing(reading.source, kinds=reading.kinds)
    d.place("J1", (60, 60))
    d.place("R1", (120, 60))
    return d


def _up_the_back(d, off, rows=5):
    """Put a wire ``off`` grid steps behind the ends of the pins, past so many of them."""
    pins = sorted(d.pins("J1"), key=lambda q: q.at[1])
    way = pins[0].out[0]
    x = d.lead(pins[0])[1][0] - way * off * G
    d.wire("A", (x, pins[0].at[1] - G), (x, pins[rows - 1].at[1] + G))


@pytest.mark.parametrize("symbol", OPEN)
def test_a_wire_close_behind_the_pins_is_a_fault(symbol):
    d = _sheet(symbol)
    _up_the_back(d, 3)
    assert metrics(d)["wire_behind_header"] == [("A", "J1")]
    d.wires.clear()
    _up_the_back(d, NEAR / G + 1)
    assert not metrics(d)["wire_behind_header"]


def test_past_one_pin_it_seems_to_join_nothing():
    d = _sheet(OPEN[0])
    _up_the_back(d, 3, rows=1)
    assert not behind_headers(d)


@pytest.mark.parametrize("symbol", BOXED)
def test_a_header_with_a_box_shows_that_the_wire_passes(symbol):
    d = _sheet(symbol)
    _up_the_back(d, 3)
    assert not open_backs(d, NEAR)
    assert not behind_headers(d)


def _between(symbol):
    """A header in the middle of its circuit: SEL goes past its back to the chip."""
    chip = "U1 | MCP6001 | Amplifier_Operational:MCP6001-OT | Package_TO_SOT_SMD:SOT-23-5"
    return written(f"J1 | HOST | {symbol} | {FOOT}\nJ2 | PANEL | {symbol} | {FOOT}\n{chip}\n"
                   "R1 | 10k\nR2 | 10k",
                   "VCC: J1.1 J2.1 U1.5\nVERT: J1.2 J2.2 R1.1\nHORZ: J1.3 J2.3 R2.1\n"
                   "SEL: J1.4 J2.4 U1.1\nGND: J1.5 J2.5 U1.2\nX: R1.2 U1.3\nY: R2.2 U1.4")


def test_the_columns_leave_such_a_wire_more_room_and_nothing_else_moves():
    reading = Reading(_between(OPEN[0]))
    best = first(Task(reading, reading.source, 60))
    sv, s = next((sv, s) for sv, s in zip(best.svs, best.sols, strict=True) if "J2" in sv.names)
    i = s.key.index(("J2", 0))
    ways = {way[0] for *_pin, way in sv.m.dev_pins("J2", s.opt["J2"].get("mir"))[0]}
    side = int(ways == {-1})
    c, net = s.layer_of[i] + side, "SEL"
    pin = {q[0]: q[3][1] for q in sv.m.dev_pins("J2", s.opt["J2"].get("mir"))[0]}
    port = [(i, pin["1"]), (i, pin["5"])]
    s.chan[c], s.tracks[c] = {net: (port, [])}, (net,)           # a wire up the whole back
    y, tracks, wide = list(s.y), dict(s.tracks), s.ext[s.layer_of[i]]
    step_back(sv, s)
    more = s.ext[s.layer_of[i]]
    assert more[side] == wide[side] + 3
    assert more[1 - side] == wide[1 - side]
    assert (s.y, s.tracks) == (y, tracks)
    once = list(s.x)
    step_back(sv, s)                                             # a later try takes it up again
    assert (s.x, s.ext[s.layer_of[i]]) == (once, more)


@pytest.mark.parametrize("symbol", [OPEN[0], BOXED[0]])
def test_no_wire_takes_the_place_of_names_round_an_open_back(symbol):
    d = _sheet(symbol)
    q = {p.num: p for p in d.pins("J1")}
    after = copy.copy(d)
    after.wires = list(d.wires)
    way = q["1"].out[0]
    x = round((d.lead(q["1"])[1][0] - way * 6 * G) / G) * G       # further off than NEAR
    after.wire("A", (x, q["1"].at[1] - G), (x, q["5"].at[1] + G))
    assert not behind_headers(after)
    assert bool(behind_headers(after, ROUND)) is (symbol in OPEN)
    assert rewire._worse(d, after) is (symbol in OPEN)


def test_the_layout_asks_for_the_room(monkeypatch):
    seen = []
    monkeypatch.setattr(layout, "step_back", lambda sv, s: seen.append(sv))
    reading = Reading(_between(OPEN[0]))
    layout.lay_out(reading, reading.source, 60)
    assert seen
