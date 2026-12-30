"""#366 — the rule layout keeps wires apart before it gives any of them a name.

A header stands beside the part it shares most signals with and faces it, a bundle of nets that
nobody named may be a bus, and a name at both ends is the last means:
only where a wire is in the way of many others. A ground hangs down, a supply stands up.
"""
from __future__ import annotations

import collections
import functools
import itertools
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import (
    draw,
    entry,
    hold,
    layout,
    search,
    sheet_text,
    signal_names,
    tangles,
)
from silkrein.schematic.authoring.rule_layout.align import over_wire
from silkrein.schematic.authoring.rule_layout.builder import Builder
from silkrein.schematic.authoring.rule_layout.bus_names import name_buses
from silkrein.schematic.authoring.rule_layout.buses import loose_bundles
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck, pieces
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.emission import FLAG, _hang_drivers
from silkrein.schematic.authoring.rule_layout.flags import _TAG, _numbers, _tip_box, _touching
from silkrein.schematic.authoring.rule_layout.grid import on_segment, segment_in_box
from silkrein.schematic.authoring.rule_layout.header_names import join_facing
from silkrein.schematic.authoring.rule_layout.held import joined_to_a_bus
from silkrein.schematic.authoring.rule_layout.layout import _outer
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.paint import drop_loose, tidy
from silkrein.schematic.authoring.rule_layout.rails import _join_two
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.scene import Scene
from silkrein.schematic.authoring.rule_layout.search import DEADLINE, REQUESTED, _Search
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

from tests._circuits_366 import circuit, nobody_named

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


def test_a_bundle_is_one_whatever_its_nets_are_called():
    spec = _pin_to_pin(10)
    reading = Reading(spec)
    plain = Model(reading.source, reading)
    assert not plain.buses
    assert not plain.at_pins, "no like names: they stay wires while the wires can be followed"
    free = sorted(WORDS[2:10])  # the first two go to a resistor as well
    assert [sorted(b) for b in loose_bundles(plain)] == [free]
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
    piece, _find, _names = pieces(d)
    for n in named:
        ends = collections.defaultdict(list)
        for q in (q for r in d.parts for q in d.pins(r) if q.net == n):
            ends[piece[q.ref, q.num]].append(q)
        assert labels[n] == len(ends), "a name at each of its ends"
        for wired in (qs for qs in ends.values() if len(qs) > 1):
            assert len({q.at[1] for q in wired}) == 1, "only pins face to face are wired"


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
    long, half = _TAG  # between two rows it is the small source symbol, a flag needs more room

    def tip(symbol, at, rot):
        if symbol == FLAG:
            return _tip_box(at, *turns[rot])
        x = at[0] if rot else at[0] - long
        return x, at[1] - half, x + long, at[1] + half

    tips = [tip(symbol, at, rot) for symbol, _net, at, rot, _seed in extra]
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
    sv = SimpleNamespace(m=SimpleNamespace(buses={}), wide=0)
    s = SimpleNamespace(L=2, box=(0, 0, 40, 30), y=[4],
                        tracks={0: ("A", "B", "C"), 1: ("D",), 2: ()},
                        chan={0: {n: ([], [(0, k)]) for k, n in enumerate("ABC")}})
    (x0, y0, x1, y1), = _outer([(sv, s, 10)])
    assert x0 <= -5
    assert x1 == 0
    assert (y0, y1) == (14, 16)


def _two_rows(n):
    """Two headers of two rows, joined pin to pin: half of the nets leave on each side."""
    nets = {w: f"J1.{i + 3} J2.{i + 3}" for i, w in enumerate(WORDS[:2 * n - 2])}
    symbol = f"Connector_Generic:Conn_02x{n:02d}_Odd_Even"
    return {"parts": [_part("J1", "J1", symbol), _part("J2", "J2", symbol)],
            "nets": _nets({"GND": "J1.1 J2.1", "+5V": "J1.2 J2.2", **nets})}


def _parallel(headers, n):
    """The same pins of several headers joined."""
    refs = [f"J{k + 1}" for k in range(headers)]

    def ends(pin):
        return " ".join(f"{r}.{pin}" for r in refs)

    nets = {w: ends(i + 2) for i, w in enumerate(WORDS[:n])}
    return {"parts": [_header(r, n + 2) for r in refs],
            "nets": _nets({"+5V": ends(1), **nets, "GND": ends(n + 2)})}


def _board_with_headers():
    """A module with its pins on both sides and four headers."""
    signals = {"SCL": "A1.24 J1.3", "SDA": "A1.23 J1.4", "S1": "A1.5 J2.1", "S2": "A1.13 J2.2",
               "S3": "A1.8 J2.3", "S4": "A1.10 J2.4", "AIN0": "A1.19 J3.2", "AIN1": "A1.20 J3.3",
               "MOSI": "A1.14 J4.1", "MISO": "A1.15 J4.2", "SCK": "A1.16 J4.3", "CS": "A1.9 J4.4",
               "DC": "A1.11 J4.5", "RESET": "A1.6 J4.6"}
    return {"parts": [_part("A1", "Arduino_Nano_v3.x", "MCU_Module:Arduino_Nano_v3.x"),
                      _header("J1", 4), _header("J2", 6), _header("J3", 4), _header("J4", 8)],
            "nets": _nets({"GND": "A1.4 A1.29 J1.1 J2.6 J3.4 J4.8",
                           "+5V": "A1.27 J1.2 J2.5 J3.1 J4.7", **signals})}


def _entered(d):
    """How many wires of each net run into a bus."""
    at = {p for p, _way in d.bus_entries}
    return collections.Counter(n for n, *ends in d.wires for p in ends if p in at)


def test_a_bus_takes_the_pins_of_both_sides_of_a_part():
    result = draw(nobody_named(_two_rows(5), WORDS, "J3"), max_evals=1000, max_seconds=600)
    d = result.drawing
    assert not result.report.joined_by_name, "the first drawing has every net right"
    (members, *_rest), = d.buses
    assert len(members) == 8
    assert _entered(d) == dict.fromkeys(members, 3)


def test_every_net_of_a_bus_runs_in_it_at_every_part():
    d = draw(nobody_named(_parallel(5, 8), WORDS), max_evals=1000, max_seconds=600).drawing
    (members, *_rest), = d.buses
    assert len(members) == 8
    assert _entered(d) == dict.fromkeys(members, 5)


def _no_digital_names(monkeypatch):
    """Without the names that digital signals get on a sheet that is hard to follow (#1006): what
    the search does with its wires, and names as the last means."""
    monkeypatch.setattr(layout, "at_once", lambda *_a: (frozenset(), {}))
    monkeypatch.setattr(tangles, "by_name", lambda _task, best: best)


def test_turning_headers_adds_no_name_and_no_tangle(monkeypatch):
    _no_digital_names(monkeypatch)
    seen, face = [], _Search._face

    def watched(self):
        was = self.top
        face(self)
        seen.append((was, self.top))

    monkeypatch.setattr(_Search, "_face", watched)
    d = draw(_board_with_headers(), max_evals=4000, max_seconds=600).drawing
    assert not {n for n, many in collections.Counter(n for n, *_ in d.labels).items() if many > 1}

    def names(top):
        return {(node, n) for node, o in top[2].items() for n in o.get("lab", ())}

    for was, now in seen:
        assert names(now) == names(was)
        assert now[0].cross <= was[0].cross * 6 // 5


def _face_to_face(*between):
    """Two headers opposite each other, a name at each pin, and a third one that needs it too."""
    d = Drawing({"parts": [_header(r, 4) for r in ("J1", "J2", "J3")],
                 "nets": _nets({"ANT": "J1.1 J2.1 J3.1", "BEL": "J1.2 J2.2", "CUP": "J1.3",
                                "DOG": "J3.3"})})
    d.place("J1", (0, 0), 0, "y")
    d.place("J2", (50.8, 0))
    d.place("J3", (50.8, 50.8))
    for r in ("J1", "J2", "J3"):
        for q in d.pins(r):
            if q.net in ("ANT", "BEL"):
                d.label(q.net, q.at, "right" if q.out[0] > 0 else "left")
    for net, *points in between:
        d.wire(net, *points)
    return d


def test_pins_that_face_each_other_are_wired_though_their_net_has_a_name():
    d = _face_to_face()
    join_facing(d, {"ANT", "BEL"}, Scene)
    assert len(d.wires) == 2
    assert collections.Counter(n for n, *_ in d.labels) == {"ANT": 2}, "one more at the third"
    assert not netcheck(d)


def test_a_name_stays_where_something_stands_between_the_pins():
    d = _face_to_face(("CUP", (25.4, -25.4), (25.4, 25.4)))
    join_facing(d, {"ANT", "BEL"}, Scene)
    assert len(d.wires) == 1
    assert len(d.labels) == 5


def test_a_ground_that_turns_takes_no_name_its_place():
    path = Path(__file__).parents[2] / "experiments/sealed_large_1777/fixtures"
    spec = json.loads((path / "one_air_max_root_blk1/spec.json").read_text())
    result = draw(spec, max_evals=500, max_seconds=600)
    assert 180 not in {g[2] % 360 for g in result.drawing.powers}
    assert not [k for k in result.report.faults if "text" in k]


def _crowded_bus():
    """An upright bus with a wire of another net close over it and one across its lower end."""
    d = Drawing({"parts": [_header("J1", 8), _header("J2", 8)],
                 "nets": _nets({w: f"J1.{i + 1} J2.{i + 1}" for i, w in enumerate(WORDS[:8])})})
    d.place("J1", (-50.8, 0))
    d.place("J2", (50.8, 0))
    d.buses.append((tuple(WORDS[:8]), ((0, 0), (0, 5.08)), None, "right"))
    for y in (-1.27, 6.35):
        d.wire("X", (-12.7, y), (-1.27, y))
        d.wire("X", (1.27, y), (12.7, y))
    return d


def test_the_name_of_a_bus_stands_clear():
    d = _crowded_bus()
    name_buses(d)
    (_members, points, at, _side), = d.buses
    (_name, box), = d.bus_labels()
    assert at in points
    assert not any(segment_in_box(a, b, box) for _n, a, b in d.wires)
    assert not metrics(d).get("wire_on_text")


def test_a_name_of_a_bus_under_a_wire_is_a_fault():
    d = _crowded_bus()
    members, points, *_ = d.buses[0]
    d.buses[0] = (members, points, (0, 0), "right")
    assert metrics(d)["wire_on_text"] == [("bus {J1_J2}", "X")]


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


# --- the time ---------------------------------------------------------------------------------


def _asked_in_round(monkeypatch, number):
    """``asked`` for a draw that is told to stop once the search for buses and names has begun its
    round of this ``number``."""
    _no_digital_names(monkeypatch)
    rounds, real = [], tangles.again

    def counted(*args):
        rounds.append(1)
        return real(*args)

    monkeypatch.setattr(tangles, "again", counted)
    monkeypatch.setattr(search, "ASK_EVERY", 0.0)
    return lambda: len(rounds) >= number


def test_a_stop_while_names_are_tried_gives_the_best_whole_sheet(monkeypatch):
    """What the round before gave is drawn, with its names, not a half of the one that runs."""
    asked = _asked_in_round(monkeypatch, 1)
    result = draw(CIRCUITS["nine"](), max_evals=1500, max_seconds=600, asked=asked)
    assert result.report.cut_short == REQUESTED
    assert _named(result.drawing)
    assert not netcheck(result.drawing)


def test_a_refused_sheet_lets_the_names_be_tried_to_the_end(monkeypatch):
    _no_digital_names(monkeypatch)
    whole, shown = draw(CIRCUITS["nine"](), max_evals=1500, max_seconds=600).drawing, []
    asked = _asked_in_round(monkeypatch, 1)
    result = draw(CIRCUITS["nine"](), max_evals=1500, max_seconds=600, asked=asked,
                  accept=shown.append)
    assert [r.report.cut_short for r in shown] == [REQUESTED]
    assert shown[0].drawing is not None
    assert result.report.cut_short == ""
    assert sheet_text(result.drawing) == sheet_text(whole)


def test_no_further_search_starts_when_the_time_is_up(monkeypatch):
    monkeypatch.setattr(tangles, "again", lambda *_a: pytest.fail("it searched on"))
    monkeypatch.setattr(layout, "TANGLE", 1000)  # without a search it is one, and else declined
    result = draw(CIRCUITS["nine"](), max_evals=1500, max_seconds=0)
    assert result.drawing is not None, result.report.declined
    assert result.report.cut_short == DEADLINE


def test_a_second_try_after_the_stop_keeps_the_names(monkeypatch):
    seen, real = [], layout.netcheck

    def once_wrong(d):
        seen.append(d)
        return {"ANT"} if len(seen) == 1 else real(d)

    monkeypatch.setattr(layout, "netcheck", once_wrong)
    asked = _asked_in_round(monkeypatch, 1)
    result = draw(CIRCUITS["nine"](), max_evals=1500, max_seconds=600, asked=asked)
    assert result.report.cut_short == REQUESTED
    assert _named(seen[0])
    assert _named(result.drawing) >= _named(seen[0])


# --- names at the pins on the underside of a part ---------------------------------------------


def _module(pins, pitch=2.54):
    """A symbol with these nets, or ``None``, on its underside, and one header for its signals."""
    def pin(i):
        return (f'(pin passive line (at {i * pitch:.2f} -10.16 90) (length 2.54) '
                f'(name "P{i}") (number "{i}"))')
    wide = pitch * (len(pins) + 1)
    drawn = " ".join(pin(i) for i in range(1, len(pins) + 1))
    symbol = f"""(symbol "Own:MODULE"
  (pin_names (offset 0.5)) (in_bom yes) (on_board yes)
  (property "Reference" "K" (at 0 12 0)) (property "Value" "MODULE" (at 0 14 0))
  (symbol "MODULE_0_1" (rectangle (start 0 7.62) (end {wide:.2f} -7.62)
    (stroke (width 0.254) (type default)) (fill (type background))))
  (symbol "MODULE_1_1" {drawn}))"""
    ends = collections.defaultdict(list)
    for i, n in enumerate(pins, 1):
        ends[n].append(f"K1.{i}")
    signals = [n for n in ends if n in WORDS]
    for i, n in enumerate(signals, 1):
        ends[n].append(f"J1.{i}")
    return {"parts": [_part("K1", "MODULE", "Own:MODULE"), _header("J1", len(signals) + 1)],
            "nets": _nets({n: " ".join(e) for n, e in ends.items() if n}),
            "_lib_symbols": {"Own:MODULE": symbol}}


@pytest.mark.parametrize(("pitch", "close"), [(1.27, {"ANT", "BEL", "CUP"}), (2.54, set())])
def test_pins_closer_than_a_name_get_no_names(pitch, close):
    model = Model(*_source(_module(["ANT", "BEL", "CUP", "GND"], pitch)))
    assert signal_names.close_pins(model) == close


def test_a_name_at_a_pin_starts_beyond_the_bar_that_runs_past_it():
    """Three signals between two grounds that share a bar: only the outer ones stand beside a
    ground pin."""
    spec = _module(["GND", "ANT", "BEL", "CUP", "GND", "GND"])
    model = Model(*_source(spec))
    chip = Builder(model, {"ANT", "BEL", "CUP"}).build(model.nodes["K1"], {"mir": None})
    d = Drawing(spec)
    chip.el[chip.body].draw(d, 0, 0)
    pin = max(q.at[1] for q in d.pins("K1"))
    bar = max(b[1] for n, _a, b in d.wires if n == "GND")
    assert bar > pin
    names = {n: at[1] for n, at, _side in d.labels}
    assert set(names) == {"ANT", "BEL", "CUP"}
    assert all(y > bar for y in names.values()), names


def test_a_wire_leaves_a_pin_below_the_names_beside_it():
    """Four pins on the underside, two with a name and two with a wire."""
    spec = _module(["ANT", "BEL", "CUP", "DOG"])
    model = Model(*_source(spec))
    chip = Builder(model, {"BEL", "CUP"})
    got = chip.build(model.nodes["K1"], {"mir": None})
    d = Drawing(spec)
    got.el[got.body].draw(d, 0, 0)
    ends = max(d.label_box(*lb)[3] for lb in d.labels) / 1.27
    low = [least for a, _c, _x, _da, _dc, _n, least in got.links if a == got.body]
    assert low
    assert all(least >= ends for least in low)


def test_a_wire_keeps_clear_of_the_name_of_a_ground():
    spec = _pin_to_pin(7)
    for n in spec["nets"]:
        n["name"] = "GND2" if n["name"] == "GND" else n["name"]
    drawn = 5.1  # millimetres: KiCad draws these four characters wider than the average
    assert Model(*_source(spec)).half_ground("GND2") * 1.27 > drawn / 2


@pytest.mark.parametrize("grounds", [("DGND", "AGND"), ("GND_DIGITAL", "GND_ANALOG")])
def test_capacitors_over_a_chip_stand_on_the_grid_whatever_their_ground_is_called(grounds):
    """The lead of the row was a fraction of a step once the name of a ground was wide, and no
    wire met the parts: the sheet was refused."""
    names = dict(zip(("DGND", "AGND"), grounds, strict=True))
    spec = circuit("two_grounds")
    for n in spec["nets"]:
        n["name"] = names.get(n["name"], n["name"])
    result = draw(spec)
    assert result.drawing is not None, result.report.declined
    assert not netcheck(result.drawing)


# --- what stays on a wire though its net is joined by name ------------------------------------


def _pulled(pins, pulls=6):
    """Parts that share ten signals, each in an order of its own; some of them have a pull-up.
    ``pins``: for each part the pins the signals are on."""
    nets = {w: " ".join(p[i] for p in pins) + (f" R{i + 1}.2" if i < pulls else "")
            for i, w in enumerate(WORDS[:10])}
    return nets, [_r(f"R{i + 1}") for i in range(pulls)], " ".join(f"R{i + 1}.1"
                                                                  for i in range(pulls))


def _pulled_headers():
    """Three headers and no chip."""
    orders = ([5, 9, 2, 7, 0, 3, 8, 1, 6, 4], [1, 4, 8, 0, 6, 9, 3, 7, 2, 5],
              [7, 2, 5, 9, 1, 8, 4, 0, 3, 6])
    nets, parts, up = _pulled([[f"J{k}.{i + 3}" for i in o] for k, o in enumerate(orders, 1)])
    heads = [_part(r, r, "Connector_Generic:Conn_02x06_Odd_Even", "x") for r in ("J1", "J3")]
    return {"parts": [*heads, _header("J2", 12), *parts],
            "nets": _nets({"GND": "J1.1 J2.1 J3.1", "+3V3": f"J1.2 J2.2 J3.2 {up}", **nets})}


def _pulled_chip():
    """A chip and two headers."""
    orders = ([7, 19, 4, 1, 6, 9, 2, 8, 5, 3], [11, 4, 7, 10, 9, 8, 6, 5, 3, 12],
              [8, 12, 4, 6, 5, 10, 9, 3, 7, 11])
    nets, parts, up = _pulled([[f"{r}.{p}" for p in o]
                               for r, o in zip(("U1", "J1", "J2"), orders, strict=True)])
    return {"parts": [_part("U1", "74HC245", "74xx:74HC245",
                            "Package_SO:SOIC-20W_7.5x12.8mm_P1.27mm"),
                      _part("J1", "J1", "Connector_Generic:Conn_02x06_Odd_Even", "x"),
                      _header("J2", 12), *parts],
            "nets": _nets({"GND": "U1.10 J1.1 J2.1", "+3V3": f"U1.20 J1.2 J2.2 {up}", **nets})}


@pytest.mark.parametrize("spec", [_pulled_headers, _pulled_chip])
def test_a_pull_up_is_wired_to_a_pin_of_a_net_that_is_joined_by_name(spec):
    """The owner's rule O6. Each resistor stood alone with a name at its end."""
    result = draw(spec(), max_seconds=600)
    named = set(result.report.joined_by_name)
    assert named & set(WORDS[:6]), "no net with a pull-up is named: the test shows nothing"
    assert not netcheck(result.drawing)
    assert next(r for r in result.report.rules if r.id == "O6").met is True
    assert "\u200b" not in sheet_text(result.drawing) + "".join(named)
    piece, _find, _names = pieces(result.drawing)
    for i, w in enumerate(WORDS[:6]):  # by our own reading, not the rule's
        ends = [q for r in result.drawing.parts for q in result.drawing.pins(r) if q.net == w]
        own = piece[f"R{i + 1}", "2"]
        assert any(piece[q.ref, q.num] == own for q in ends if q.ref[0] != "R"), w


def test_a_pull_up_that_only_a_name_joins_to_a_connector_is_told():
    """O6 looked at nets with a chip alone."""
    result = draw({"parts": [_header("J1", 3), _header("J2", 3), _r("R1")],
                   "nets": _nets({"+5V": "J1.1 J2.1 R1.1", "GND": "J1.3 J2.3",
                                  "ANT": "J1.2 J2.2 R1.2"})})
    d = result.drawing
    assert next(r for r in result.report.rules if r.id == "O6").met is True
    end = next(q for q in d.pins("R1") if q.net == "ANT")
    d.wires = [w for w in d.wires if w[0] != "ANT"]
    for r in ("J1", "J2", "R1"):
        d.label("ANT", next(q.at for q in d.pins(r) if q.net == "ANT"))
    assert end.at in [at for _n, at, _s in d.labels]
    told = next(r for r in result.check(d).rules if r.id == "O6")
    assert told.findings == ("R1 is joined to ANT by name",)


def test_a_pull_up_that_cannot_be_wired_is_joined_by_name_in_the_next_try(monkeypatch):
    """The nets that came out wrong first keep their resistors wired, and lose that wire only
    when they are wrong again."""
    seen, real = [], layout.netcheck

    def wrong_at_first(d):
        seen.append(d)
        return {"ANT"} if len(seen) < 4 else real(d)

    monkeypatch.setattr(layout, "netcheck", wrong_at_first)
    # what the tries leave, before a wire takes the place of a name on the finished sheet
    monkeypatch.setattr(layout, "wire_named", lambda _d, _m, _short: set())
    result = draw({"parts": [_header("J1", 3), _header("J2", 3), _r("R1")],
                   "nets": _nets({"+5V": "J1.1 J2.1 R1.1", "GND": "J1.3 J2.3",
                                  "ANT": "J1.2 J2.2 R1.2"})})
    assert result.drawing is not None, result.report.declined
    ends = [sum(n == "ANT" for n, *_ in d.labels) for d in seen]
    assert ends[2:4] == [2, 3]


def test_a_feedback_gets_no_name():
    """The owner's rule O5: a sheet that breaks it is dropped as a whole."""
    spec = {"parts": [_part("U1", "LM2596T-ADJ", "Regulator_Switching:LM2596T-ADJ"),
                      _header("J1", 4), _r("R1"), _r("R2")],
            "nets": _nets({"+12V": "U1.1 J1.1", "GND": "U1.3 U1.5 J1.4 R2.2", "SW": "U1.2 J1.2",
                           "OUT_ADJ": "R1.1 J1.3", "FB": "U1.4 R1.2 R2.1 J1.2"})}
    spec["nets"][2]["nodes"] = [["U1", "2"]]
    model = Model(*_source(spec))
    load = dict.fromkeys(("FB", "OUT_ADJ"), 1e6)
    assert "FB" in model.cls
    assert all("FB" not in ns for ns in tangles._bundles(SimpleNamespace(m=model), load).values())


# --- a net that runs through a part ------------------------------------------------------------


def _arrays(ground="GND"):
    """Eight lines from a header through an array of diodes to a chip."""
    def pin(num, name, x, y, turn):
        return (f'(pin passive line (at {x} {y} {turn}) (length 2.54) (name "{name}") '
                f'(number "{num}"))')
    rows = [round(10.16 - 2.54 * i, 2) for i in range(9)]
    drawn = [pin(i + 1, f"IO{i + 1}", -10.16, y, 0) for i, y in enumerate(rows[:8])]
    drawn += [pin(16 - i, f"IO{i + 1}", 10.16, y, 180) for i, y in enumerate(rows[:8])]
    drawn.append(pin(17, "GND", -10.16, rows[8], 0).replace("passive", "power_in"))
    symbol = f"""(symbol "Own:ARRAY" (pin_names (offset 0.5)) (in_bom yes) (on_board yes)
  (property "Reference" "U" (at 0 16 0)) (property "Value" "ARRAY" (at 0 14 0))
  (symbol "ARRAY_0_1" (rectangle (start -7.62 12.7) (end 7.62 -12.7)
    (stroke (width 0.254) (type default)) (fill (type background)))
    (circle (center 0 0) (radius 1) (stroke (width 0.254) (type default)) (fill (type none))))
  (symbol "ARRAY_1_1" {" ".join(drawn)}))"""
    lines = {f"LINE{i}": f"J1.{i + 2} U1.{i + 1} U1.{16 - i} U2.{i + 2}" for i in range(8)}
    return {"parts": [{**_part("U1", "ARRAY", "Own:ARRAY", "x"), "kind": "ic"}, _header("J1", 10),
                      _part("U2", "74HC245", "74xx:74HC245",
                            "Package_SO:SOIC-20W_7.5x12.8mm_P1.27mm")],
            "nets": _nets({ground: "J1.1 U1.17 U2.10", "+5V": "J1.10 U2.20", **lines}),
            "_lib_symbols": {"Own:ARRAY": symbol}}


def test_a_net_that_runs_through_a_part_has_one_name_also_at_the_pins():
    """Both sides carry the names of the spec; one had a hidden mark behind each of them."""
    result = draw(_arrays())
    assert result.drawing is not None, result.report.declined
    assert not result.drawing.buses
    said = collections.Counter(n for n, *_ in result.drawing.labels)
    assert all(said[f"LINE{i}"] >= 3 for i in range(8)), said
    assert "\u200b" not in sheet_text(result.drawing)
    assert next(r for r in result.report.rules if r.id == "O7").met is True


@pytest.mark.parametrize("ground", ["GND_D", "GND_DIG", "GND_ANALOG", "RETURN"])
def test_a_supply_pin_keeps_its_net_in_one_piece(ground):
    """A ground on both sides of a part whose name nobody knows as one: its symbols carried
    another name on one side, and the sheet was refused."""
    pins = [("1", "X1", "input", -10.16, 2.54, 0), ("2", "X2", "input", -10.16, 0, 0),
            ("3", "Y2", "input", 10.16, 0, 180), ("4", "Y1", "input", 10.16, 2.54, 180)]
    drawn = " ".join(f'(pin {t} line (at {x} {y} {turn}) (length 2.54) (name "{n}") '
                     f'(number "{num}"))' for num, n, t, x, y, turn in pins)
    symbol = f"""(symbol "Own:CHIP" (pin_names (offset 0.5)) (in_bom yes) (on_board yes)
  (property "Reference" "U" (at 0 10 0)) (property "Value" "CHIP" (at 0 8 0))
  (symbol "CHIP_0_1" (rectangle (start -7.62 5.08) (end 7.62 -2.54)
    (stroke (width 0.254) (type default)) (fill (type background)))
    (circle (center 0 0) (radius 1) (stroke (width 0.254) (type default)) (fill (type none))))
  (symbol "CHIP_1_1" {drawn}))"""
    spec = {"parts": [{**_part("U1", "CHIP", "Own:CHIP", "x"), "kind": "ic"}, _header("J1", 4),
                      _part("U2", "ATtiny202", "MCU_Microchip_ATtiny:ATtiny202-SS",
                            "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"),
                      _part("C1", "100nF", "Device:C", "Capacitor_SMD:C_0402_1005Metric")],
            "nets": _nets({"+5V": "U1.1 U1.4 J1.1 U2.1 C1.1", "SIG": "U2.4 J1.2",
                           ground: "U1.2 U1.3 J1.3 U2.8 C1.2"}),
            "_lib_symbols": {"Own:CHIP": symbol}}
    result = draw(spec)
    assert result.drawing is not None, result.report.declined
    assert not netcheck(result.drawing)
    assert not any(n.endswith("\u200b") for n, *_ in result.drawing.powers)


# --- a part on a bus that is moved by hand -----------------------------------------------------


def _shuffled():
    """Two headers joined by fourteen nets in mixed order."""
    order = [6, 11, 0, 9, 4, 13, 2, 7, 12, 1, 10, 5, 3, 8]
    nets = {w: f"J1.{i + 3} J2.{order[i] + 3}" for i, w in enumerate(WORDS[:14])}
    return {"parts": [_header("J1", 16), _header("J2", 16)],
            "nets": _nets({"GND": "J1.1 J2.1", "+5V": "J1.2 J2.2", **nets})}


def _three_rows():
    """Three headers of two rows on one bus."""
    pins = [f"{{}}.{i}" for i in range(3, 17)]
    nets = {w: " ".join(p.format(r) for r in ("J1", "J2", "J3"))
            for w, p in zip(WORDS, pins, strict=False)}
    heads = [_part(r, r, "Connector_Generic:Conn_02x08_Odd_Even", "x") for r in ("J1", "J2", "J3")]
    return {"parts": heads, "nets": _nets({"GND": "J1.1 J2.1 J3.1", "+3V3": "J1.2 J2.2 J3.2",
                                           **nets})}


@functools.cache
def _with_bus(spec):
    more = ["J3"] if spec is _shuffled else []
    result = draw(nobody_named(spec(), WORDS, *more), max_seconds=600)
    assert len(result.drawing.buses) == 1
    return result


def _moved(d, ref, dx=0.0, dy=0.0, turn=0, mirror=None):
    p = d.parts[ref]
    at = p.at_mm[0] + dx, p.at_mm[1] + dy
    return hold(d, {ref: (at, (p.rotation_deg + turn) % 360, mirror or p.mirror)})


# what is off the bus where it finds no way: a header of two rows on its side, and one that somebody
# put down in front of the two others
_NO_ROOM = {("_three_rows", "J1", (0, 0, 90)): 7, ("_three_rows", "J2", (0, 0, 90)): 14,
            ("_three_rows", "J3", (0, 0, 90)): 7, ("_shuffled", "J1", (76.2, 38.1)): 27}


@pytest.mark.parametrize("spec", [_shuffled, _three_rows])
@pytest.mark.parametrize("move", [(5.08, 2.54), (-5.08, -7.62), (1.27, 0), (0, -76.2),
                                  (76.2, 38.1), (-76.2, 38.1), (0, 0, 180), (0, 0, 90)])
def test_a_part_on_a_bus_can_be_moved_by_hand(spec, move):
    """Every pin leads to the bus again, a row of pins with no room for that has names, and nothing
    else has moved."""
    result = _with_bus(spec)
    d = result.drawing
    before = metrics(d)["counts"]
    for ref in d.parts:
        out = _moved(d, ref, *move)
        assert not netcheck(out)
        others = [r for r in d.parts if r != ref]
        assert [out.parts[r] for r in others] == [d.parts[r] for r in others]
        if metrics(out)["counts"].get("body_overlap"):
            continue
        assert len(out.buses) == 1
        no_room = _NO_ROOM.get((spec.__name__, ref, move), 0)
        assert next(r for r in result.check(out).rules if r.id == "O7").met is (not no_room)
        assert len(out.bus_entries) == len(d.bus_entries) - no_room
        feet = [(x + dx, y + dy) for (x, y), (dx, dy) in out.bus_entries]
        line = list(itertools.pairwise(out.buses[0][1]))
        assert all(any(on_segment(p, *s) for s in line) for p in feet)
        worse = {k for k, n in metrics(out)["counts"].items() if n > before.get(k, 0)}
        assert not worse & {"bus_through_body", "wire_through_body", "wire_on_foreign_pin"}
        assert not joined_to_a_bus(out)


def test_the_rule_names_the_connector_that_has_left_the_bus():
    """Two of three headers still on the bus were enough for the rule."""
    result = _with_bus(_three_rows)
    out = _moved(result.drawing, "J2", turn=90)
    said = next(r for r in result.check(out).rules if r.id == "O7").findings
    assert said
    assert all(f.endswith(" of J2 not on the bus") for f in said)


def test_the_bus_goes_where_a_moved_part_leaves_it_no_room():
    """Two headers so close that no wire to a bus fits between them: names join them, and no
    stump of the bus is left."""
    d = _with_bus(_shuffled).drawing
    gap = min(q.at[0] for q in d.pins("J1")) - max(q.at[0] for q in d.pins("J2"))
    ref, way = ("J1", -1) if gap > 0 else ("J2", 1)
    near = way * (abs(gap) - 6.35)
    out = _moved(d, ref, round(near / 1.27) * 1.27, 1.27)
    assert not netcheck(out)
    assert bool(out.buses) == bool(out.bus_entries)


# --- a stop while a further search runs ---------------------------------------------------------


def _crossed_headers():
    """Three headers on ten nets in mixed order."""
    orders = ([8, 2, 0, 7, 6, 9, 5, 1, 4, 3], [3, 5, 7, 2, 1, 9, 8, 4, 6, 0],
              [9, 7, 6, 8, 2, 5, 0, 3, 4, 1])
    nets, parts, up = _pulled([[f"J{k}.{i + 3}" for i in o] for k, o in enumerate(orders, 1)], 1)
    heads = [_header(f"J{k}", 12) for k in (1, 2, 3)]
    return {"parts": [*heads, *parts],
            "nets": _nets({"GND": "J1.1 J2.1 J3.1", "+3V3": f"J1.2 J2.2 J3.2 {up}", **nets})}


class _LookedAt(search.Stop):
    """Ends the search at one look at the clock, for one of the two reasons."""

    ends, why_then, looks = None, DEADLINE, 0

    def __call__(self):
        type(self).looks += 1
        if not self.why and self.ends is not None and type(self).looks > self.ends:
            self.why, self._since, type(self).ends = self.why_then, time.monotonic(), None
        return bool(self.why)


def _cost_at(monkeypatch, look, why):
    """The crossings and names of the sheet when the search ends at this ``look``, and the looks
    at which the further searches began."""
    began, real = [], tangles.again

    def counted(*args):
        began.append(_LookedAt.looks)
        return real(*args)

    monkeypatch.setattr(tangles, "again", counted)
    # only what the search found
    monkeypatch.setattr(layout, "wire_named", lambda _d, _m, _short: set())
    monkeypatch.setattr(entry, "Stop", _LookedAt)
    monkeypatch.setattr(_LookedAt, "ends", look)
    monkeypatch.setattr(_LookedAt, "looks", 0)
    monkeypatch.setattr(_LookedAt, "why_then", why)
    result = draw(_crossed_headers(), max_evals=1500, max_seconds=None,
                  accept=(lambda _r: True) if why == REQUESTED else None)
    monkeypatch.setattr(tangles, "again", real)
    assert not netcheck(result.drawing)
    return (result.report.faults.get("crossing", 0), result.report.joined_by_name), \
        began, _LookedAt.looks


def test_a_request_gives_as_good_a_sheet_as_the_clock(monkeypatch):
    """The search that runs counts for both. The request gave the sheet as it was before that
    search, however much better the new one was."""
    _whole, began, looks = _cost_at(monkeypatch, None, DEADLINE)
    late = began[0] + ([*began, looks][1] - began[0]) * 9 // 10
    by_clock, _began, _looks = _cost_at(monkeypatch, late, DEADLINE)
    asked, _began, _looks = _cost_at(monkeypatch, late, REQUESTED)
    before, _began, _looks = _cost_at(monkeypatch, began[0] - 1, DEADLINE)
    assert by_clock[0] < before[0], "the search has found nothing yet: the test shows nothing"
    assert asked == by_clock
