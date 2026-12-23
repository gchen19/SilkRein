"""#366 — the rule layout keeps wires apart before it gives any of them a name.

A header stands beside the part it shares most signals with and faces it, a bundle of eight or
more nets may be a bus whatever the nets are called, and a name at both ends is the last means:
only where a wire is in the way of many others. A ground hangs down, a supply stands up.
"""
from __future__ import annotations

import collections
import functools
from types import SimpleNamespace

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw
from silkrein.schematic.authoring.rule_layout.align import over_wire
from silkrein.schematic.authoring.rule_layout.buses import loose_bundles
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.emission import _hang_drivers
from silkrein.schematic.authoring.rule_layout.flags import _numbers, _tip_box, _touching
from silkrein.schematic.authoring.rule_layout.layout import _beside
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.paint import drop_loose, tidy
from silkrein.schematic.authoring.rule_layout.rails import _join_two
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

pytestmark = pytest.mark.skipif("74xx:74HC595" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")
# no two are alike: a family by name is not at work
WORDS = ["ANT", "BEL", "CUP", "DOG", "EEL", "FOX", "GNU", "HEN", "IBIS", "JAY", "KEA", "LYNX",
         "MOLE", "NEWT", "OWL", "PUMA", "RAT", "SEAL", "TOAD", "URIAL", "VOLE", "WREN", "YAK",
         "ZEBU"]


def _part(ref, value, symbol, footprint=""):
    return {"ref": ref, "value": value, "symbol": symbol, "footprint": footprint}


def _r(ref):
    return _part(ref, "10k", "Device:R", "Resistor_SMD:R_0402_1005Metric")


def _header(ref, n):
    return _part(ref, ref, f"Connector_Generic:Conn_01x{n:02d}",
                 f"Connector_PinHeader_2.54mm:PinHeader_1x{n:02d}_P2.54mm_Vertical")


def _nets(nets):
    return [{"name": n, "nodes": [q.split(".") for q in ends.split()]} for n, ends in nets.items()]


def _pin_to_pin(n):
    """Two headers joined pin to pin, the last pin of one to the first of the other."""
    more = {0: " R1.2", 1: " R2.1"}
    nets = {w: f"J1.{i + 2} J2.{n + 1 - i}" + more.get(i, "") for i, w in enumerate(WORDS[:n])}
    return {"parts": [_header("J1", n + 2), _header("J2", n + 2), _r("R1"), _r("R2")],
            "nets": _nets({"+5V": f"J1.1 J2.{n + 2} R1.1", "GND": f"J1.{n + 2} J2.1 R2.2",
                           **nets})}


def _shift_register():
    """Eight outputs to one header, and the inputs from another."""
    outputs = {w: f"U1.{p} J1.{i + 1}"
               for i, (w, p) in enumerate(zip(WORDS, (7, 6, 5, 4, 3, 2, 1, 15), strict=False))}
    return {"parts": [_part("U1", "74HC595", "74xx:74HC595",
                            "Package_SO:SOIC-16_3.9x9.9mm_P1.27mm"),
                      _header("J1", 10), _header("J2", 7)],
            "nets": _nets({"+5V": "U1.16 J1.10 J2.1 U1.10", "GND": "U1.8 J1.9 J2.7 U1.13",
                           **outputs, "DIN": "J2.2 U1.14", "CLK": "J2.3 U1.11",
                           "LAT": "J2.4 U1.12"})}


def _nine_headers():
    """Three headers on each third of one large connector, no two in the same order."""
    nets = {}
    for i, w in enumerate(WORDS):
        k, row = divmod(i, 8)
        ends = [f"J{k + 1}{j + 1}.{row + 1 if j else 8 - row}" for j in range(3)]
        nets[w] = " ".join([*ends, f"U1.{i * 7 % 24 + 1}"])
    return {"parts": [*(_header(f"J{k}{j}", 8) for k in "123" for j in "123"),
                      _part("U1", "X", "Connector_Generic:Conn_02x12_Odd_Even")],
            "nets": _nets(nets)}


CIRCUITS = {"seven": lambda: _pin_to_pin(7), "ten": lambda: _pin_to_pin(10),
            "register": _shift_register, "nine": _nine_headers}


@functools.cache
def _drawn(name):
    result = draw(CIRCUITS[name](), max_evals=1500 if name == "nine" else 6000, max_seconds=600)
    assert result.drawing is not None, result.report.declined
    assert not netcheck(result.drawing)
    return result.drawing


def _signal_pins(d, ref):
    return [q for q in d.pins(ref) if q.net in WORDS]


def _named(d):
    """The signals that are in pieces which only a name joins."""
    ends = collections.Counter(n for n, *_ in d.labels)
    return {n for n, many in ends.items() if n in WORDS and many > 1}


@pytest.mark.parametrize("name", ["seven", "ten"])
def test_two_headers_joined_pin_to_pin_stand_face_to_face(name):
    d = _drawn(name)
    ways = {ref: {q.out[0] for q in _signal_pins(d, ref)} for ref in ("J1", "J2")}
    left, right = sorted(ways, key=lambda r: d.pins(r)[0].at[0])
    assert (ways[left], ways[right]) == ({1}, {-1})
    rows = {ref: {q.net: q.at[1] for q in _signal_pins(d, ref)} for ref in ways}
    ahead = [rows["J1"][n] < rows["J1"][k] for n in rows["J1"] for k in rows["J1"] if n < k]
    same = [rows["J2"][n] < rows["J2"][k] for n in rows["J2"] for k in rows["J2"] if n < k]
    assert ahead == same, "the wires run in the order of the pins"
    assert len(metrics(d).get("crossing", ())) <= 2
    assert not _named(d)


def test_a_header_stands_on_the_side_of_the_chip_it_belongs_to():
    d = _drawn("register")
    chip = {q.net: q for q in d.pins("U1")}
    for ref in ("J1", "J2"):
        for q in d.pins(ref):
            if q.net and q.net in chip and q.net not in ("+5V", "GND"):
                p = chip[q.net]
                assert (p.at[0] - q.at[0]) * q.out[0] > 0, f"{ref} turns its back on U1"
                assert (q.at[0] - p.at[0]) * p.out[0] > 0, f"{ref} is behind U1"
    assert not metrics(d).get("crossing")


def test_a_bundle_is_a_bus_whatever_its_nets_are_called():
    spec = _pin_to_pin(10)
    reading = Reading(spec)
    plain = Model(reading.source, reading)
    assert not plain.buses
    free = sorted(WORDS[2:10])  # the first two go to a resistor as well
    assert [sorted(b) for b in loose_bundles(plain)] == [free]
    assert [sorted(b) for b in Model(reading.source, reading, loose=True).buses.values()] == [free]
    assert not loose_bundles(Model(*_source(_pin_to_pin(9)))), "seven wires stay wires"


def _source(spec):
    reading = Reading(spec)
    return reading.source, reading


def test_a_bus_without_a_common_word_is_named_after_its_parts():
    d = _drawn("ten")
    members = tuple(WORDS[2:10])
    d.bus(members, (0, 0), (0, 2.54))
    try:
        assert d.bus_name(members) == "{J1_J2}"
        assert d.bus_aliases() == {"J1_J2": members}
    finally:
        d.buses.pop()


def test_only_a_tangle_gets_names_and_every_end_of_the_net_has_one():
    d = _drawn("nine")
    named = _named(d)
    assert named, "nine headers on one connector are a tangle"
    labels = collections.Counter(n for n, *_ in d.labels)
    assert all(labels[n] == 4 for n in named), "one at each of its four pins"
    assert not any(n in named and abs(a[0] - b[0]) + abs(a[1] - b[1]) > 40 for n, a, b in d.wires)


@pytest.mark.parametrize("name", ["seven", "ten", "register"])
def test_an_ordinary_sheet_keeps_its_wires(name):
    assert not _named(_drawn(name))


def test_four_ends_of_a_net_that_meet_stay_joined():
    d = Drawing({"parts": [_r("R1"), _r("R2")],
                 "nets": _nets({"A": "R1.1 R2.1", "B": "R1.2 R2.2"})})
    for at in ((0, 0), (20, 0), (10, -10), (10, 10)):
        d.wire("A", at, (10, 0))
    tidy(d)
    first = list(d.wires)
    assert len(first) == 4, "KiCad joins no two wires that only cross"
    tidy(d)
    assert d.wires == first


def test_a_pot_stands_with_its_ground_end_down():
    spec = {"parts": [_part("RV1", "10k", "Device:R_Potentiometer"), _header("J1", 3)],
            "nets": _nets({"GND": "RV1.1 J1.3", "OUT": "RV1.2 J1.2", "+5V": "RV1.3 J1.1"})}
    d = draw(spec, max_evals=1000, max_seconds=600).drawing
    at = {q.net: q.at[1] for q in d.pins("RV1")}
    assert at["GND"] > at["+5V"]
    assert not netcheck(d)
    assert {g[2] % 360 for g in d.powers} == {0}


def test_a_supply_at_the_lower_end_of_a_part_still_points_up():
    spec = {"parts": [_part("H1", "H", "Mechanical:MountingHole_Pad"), _header("J1", 3), _r("R1")],
            "nets": _nets({"+5V": "H1.1 J1.1 R1.1", "GND": "J1.3", "OUT": "J1.2 R1.2"})}
    d = draw(spec, max_evals=1000, max_seconds=600).drawing
    assert not netcheck(d)
    assert 180 not in {g[2] % 360 for g in d.powers}


def test_a_flag_between_close_wires_covers_no_pin_number():
    out, extra, left = _hang_drivers(_drawn("ten"), WORDS[2:10])
    assert not left
    turns = {0: (0, -1), 90: (-1, 0), 180: (0, 1), 270: (1, 0)}
    tips = [_tip_box(at, *turns[rot]) for _symbol, _net, at, rot, _seed in extra]
    assert len(tips) == 8
    assert not any(_touching(t, n) for t in tips for n in _numbers(out))


def _pull_up_beside_its_wire():
    """A resistor whose upper lead runs aside to a wire that goes up; its lower end is on GND."""
    d = Drawing({"parts": [_r("R1")], "nets": _nets({"+5V": "R1.1", "GND": "R1.2"})})
    d.place("R1", (0, 0), 0)
    pin = {q.net: q.at for q in d.pins("R1")}
    x, y = pin["+5V"]
    d.wire("+5V", (x, y), (x + 5.08, y))
    d.wire("+5V", (x + 5.08, y), (x + 5.08, y - 5.08))
    d.power("GND", pin["GND"], 0)
    return d, (x, y)


def test_a_part_does_not_walk_away_from_a_symbol_at_its_pin():
    d, pin = _pull_up_beside_its_wire()
    assert over_wire(d), "without a symbol there it moves over its wire"
    d, pin = _pull_up_beside_its_wire()
    d.power("+5V", pin, 0)
    over_wire(d)
    held = [q.at for q in d.pins("R1")] + [p for _n, *ends in d.wires for p in ends]
    assert all(g[1] in held for g in d.powers)


def test_a_part_does_not_walk_away_from_a_name_at_its_pin():
    d, pin = _pull_up_beside_its_wire()
    d.label("+5V", pin, "left")
    assert not over_wire(d)


def test_a_part_does_not_walk_away_from_a_part_at_its_pin():
    d = Drawing({"parts": [_r("R1"), _r("R2")],
                 "nets": _nets({"+5V": "R1.1 R2.2", "GND": "R1.2", "OUT": "R2.1"})})
    d.place("R1", (0, 7.62), 0)
    d.place("R2", (0, 0), 0)
    (x, y), = {q.at for r in ("R1", "R2") for q in d.pins(r) if q.net == "+5V"}
    d.wire("+5V", (x, y), (x + 5.08, y))
    d.wire("+5V", (x + 5.08, y), (x + 5.08, y - 5.08))
    d.power("GND", next(q.at for q in d.pins("R1") if q.net == "GND"), 0)
    assert not over_wire(d)
    assert not netcheck(d)


def test_a_symbol_that_goes_leaves_its_wire_joined():
    """The upright wire between two symbols is further out than the short lead of one of them."""
    d = Drawing({"parts": [_header("J1", 3), _header("J2", 3)],
                 "nets": _nets({"+5V": "J1.1 J2.1", "GND": "J1.3 J2.3"})})
    d.place("J1", (0, 0), 0, "y")
    d.place("J2", (0, 25.4), 0, "y")
    for ref, lead in (("J1", 5.08), ("J2", 2.54)):
        x, y = next(q.at for q in d.pins(ref) if q.net == "+5V")
        d.wire("+5V", (x, y), (x + lead, y))
        d.power("+5V", (x + lead, y))
    assert _join_two(d, {"J1": "", "J2": ""}, {"GND"})
    assert "+5V" not in netcheck(d)


def test_a_symbol_that_stands_alone_goes_unless_it_is_the_only_one():
    d, pin = _pull_up_beside_its_wire()
    d.power("+5V", pin, 0)
    d.power("+5V", (50.8, 50.8), 0)
    d.power("GND2", (60.96, 50.8), 0)
    drop_loose(d)
    assert sorted(g[:2] for g in d.powers if g[0] != "GND") == [
        ("+5V", pin),
        ("GND2", (60.96, 50.8)),
    ]


def test_wires_around_the_outside_of_a_group_get_room():
    sv = SimpleNamespace(m=SimpleNamespace(buses={}))
    s = SimpleNamespace(L=2, tracks={0: ("A", "B", "C"), 1: ("D",), 2: ()})
    assert _beside(sv, s) == (5, 0)
