"""#366 — what the owner answered on 2026-12-24: "1 symbol at each group is fine. 2 probably
separate wires in that case".

1 is about a ground or a supply in several pieces (O2): each group of parts may have its own
symbol, one group may not have several. 2 is about signals that only KiCad gave a name (O7): they
are separate wires, and no bus carries them.
"""

from __future__ import annotations

import itertools

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import buses, draw, layout, search
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.net_use import is_auto_name
from silkrein.schematic.authoring.rule_layout.rewire import named_bundles
from silkrein.schematic.authoring.rule_layout.rules import check_rules
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

from tests._circuits_366 import written
from tests.test_rule_layout_366 import _spec
from tests.test_rule_layout_wires_366 import (
    WORDS,
    _crossed_headers,
    _header,
    _module,
    _moved,
    _nets,
    _part,
    _source,
)

pytestmark = pytest.mark.skipif("74xx:74HC595" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")

REGULATOR = """
U1 | AMS1117-3.3 | Regulator_Linear:AMS1117-3.3 | Package_TO_SOT_SMD:SOT-223-3_TabPin2
C1 | 10uF
C2 | 22uF
C3 | 100nF
J1 | 5V | x2
J2 | 3V3 | x2
""", """
+5V: J1.1 U1.3 C1.1
GND: J1.2 U1.1 C1.2 C2.2 C3.2 J2.2
+3V3: U1.2 C2.1 C3.1 J2.1
"""


def _rule(report, rule):
    return next(r for r in report.rules if r.id == rule)


# --- O2: one symbol at each group ---------------------------------------------------------------


def _symbol_at_every_pin(d, net):
    d.wires[:] = [w for w in d.wires if w[0] != net]
    d.powers[:] = [g for g in d.powers if g[0] != net]
    for r in d.parts:
        for q in d.pins(r):
            if q.net == net:
                d.power(net, q.at)


def test_the_capacitors_of_a_regulator_hang_from_one_rail():
    """The layout still draws it so, and the rule still asks for it."""
    result = draw(written(*REGULATOR))
    d = result.drawing
    assert _rule(result.report, "O2").met is True
    assert sum(g[0] == "+3V3" for g in d.powers) == 1
    grounded = {q.ref for r in ("U1", "C1", "C2", "C3") for q in d.pins(r) if q.net == "GND"}
    _symbol_at_every_pin(d, "GND")
    told = _rule(result.check(d), "O2")
    assert told.met is False
    text = " ".join(told.findings)
    assert "symbols where one straight rail fits" in text
    assert all(r in text for r in grounded)


def test_two_circuits_may_have_a_symbol_each():
    """The sheet was told to miss O2: its ground is in two pieces with a symbol each."""
    result = draw(_spec("back_to_back_fet"))
    assert sum(n == "GND" for n, *_ in result.drawing.powers) == 2
    assert _rule(result.report, "O2").met is True


def _by_hand(parts, nets, places, powers=(), wires=(), labels=(), turn=0):
    """What O2 says of a sheet put down by hand, its parts turned by ``turn``. A symbol or a text
    stands at a pin, a wire runs from pin to pin."""
    spec = {"parts": parts, "nets": _nets(nets)}
    d = Drawing(spec, kinds=(model := Model(*_source(spec))).reading.kinds)
    for ref, at in places.items():
        d.place(ref, at, turn)
    at = {f"{q.ref}.{q.num}": q for r in d.parts for q in d.pins(r)}
    for pin in powers:
        d.power(at[pin].net, at[pin].at, 0)
    for one, *more in wires:
        for two in more:
            d.wire(at[one].net, at[one].at, (at[two].at[0], at[one].at[1]), at[two].at)
    for pin in labels:
        d.label(at[pin].net, at[pin].at)
    return next(r for r in check_rules(d, model) if r.id == "O2")


CAPS = [_part(f"C{i}", "100nF", "Device:C") for i in (1, 2, 3)]
BANK = {"+3V3": "C1.1 C2.1 C3.1", "GND": "C1.2 C2.2 C3.2"}
ROW = {"C1": (50.8, 50.8), "C2": (63.5, 50.8), "C3": (76.2, 50.8)}


def test_capacitors_in_a_row_want_one_rail_on_both_sides():
    """No wire joins them; that they stand side by side is what a reader sees."""
    every = [f"C{i}.{p}" for i in (1, 2, 3) for p in (1, 2)]
    told = _by_hand(CAPS, BANK, ROW, powers=every)
    assert told.met is False
    assert len(told.findings) == 2
    assert all("3 symbols" in text for text in told.findings)
    hung = _by_hand(CAPS, BANK, ROW, powers=["C1.1", "C1.2"],
                    wires=[("C1.1", "C2.1", "C3.1"), ("C1.2", "C2.2", "C3.2")])
    assert hung.met is True


def test_leds_in_a_row_want_one_rail():
    """The arrows of an LED reach past its pins, and no lead that starts at a pin runs over them."""
    leds = [_part(f"D{i}", "LED", "Device:LED") for i in (1, 2, 3)]
    nets = {"GND": "D1.1 D2.1 D3.1", "A": "D1.2", "B": "D2.2", "C": "D3.2"}
    row = {f"D{i}": (50.8 + 10.16 * i, 50.8) for i in (1, 2, 3)}
    told = _by_hand(leds, nets, row, powers=["D1.1", "D2.1", "D3.1"], turn=90)
    assert told.findings == (
        "GND has 3 symbols where one straight rail fits: D1 pin 1, D2 pin 1, D3 pin 1",)
    hung = _by_hand(leds, nets, row, powers=["D1.1"], wires=[("D1.1", "D2.1", "D3.1")], turn=90)
    assert hung.met is True


def _beside_the_chip(ref, away):
    """A part ``away`` from the supply pin of an EEPROM, 5.08 mm lower, each with its own symbol."""
    parts = [_part("U1", "24LC02", "Memory_EEPROM:24LC02"),
             _part(ref, "100nF", "Device:C" if ref == "C1" else "Device:R")]
    nets = {"+3V3": f"U1.8 {ref}.1", "GND": f"U1.4 {ref}.2"}
    return _by_hand(parts, nets, {"U1": (101.6, 101.6), ref: (101.6 + away, 101.6)},
                    powers=["U1.8", f"{ref}.1", "U1.4", f"{ref}.2"])


def test_a_capacitor_right_beside_its_chip_wants_the_same_rail():
    """No drawn wire joins them and their pins are at two heights, yet a reader sees one group."""
    told = _beside_the_chip("C1", 12.7)
    assert told.met is False
    assert "+3V3 has 2 symbols where one straight rail fits: U1 pin 8, C1 pin 1" in told.findings


@pytest.mark.parametrize(("ref", "away"), [("C1", 25.4), ("R1", 12.7)])
def test_other_parts_beside_a_chip_may_have_their_own_symbol(ref, away):
    """A capacitor further away, and a part that is no capacitor."""
    assert _beside_the_chip(ref, away).met is True


def test_capacitors_far_apart_are_two_groups():
    far = {**ROW, "C2": (152.4, 50.8), "C3": (254.0, 101.6)}
    told = _by_hand(CAPS, BANK, far, powers=[f"C{i}.{p}" for i in (1, 2, 3) for p in (1, 2)])
    assert told.met is True


def test_a_piece_of_a_rail_that_a_text_joins_is_a_miss():
    far = {**ROW, "C2": (152.4, 50.8), "C3": (254.0, 101.6)}
    tops, feet = ["C1.1", "C2.1", "C3.1"], ["C1.2", "C2.2"]
    told = _by_hand(CAPS, BANK, far, powers=tops + feet, labels=["C3.2"])
    assert told.findings == ("GND is joined to C3 pin 2 by a text, not by its symbol",)


def test_chips_that_signals_join_are_two_groups():
    """Each with its supply and its ground, however close they stand."""
    parts = [_part(r, "24LC02", "Memory_EEPROM:24LC02") for r in ("U1", "U2")]
    nets = {"+3V3": "U1.8 U2.8", "GND": "U1.4 U2.4", "SDA": "U1.5 U2.5", "SCL": "U1.6 U2.6"}
    told = _by_hand(parts, nets, {"U1": (63.5, 63.5), "U2": (101.6, 63.5)},
                    powers=["U1.8", "U2.8", "U1.4", "U2.4"], wires=[("U1.5", "U2.5")])
    assert told.met is True


def test_neighbouring_pins_of_one_part_want_one_symbol():
    head, chip = _header("J1", 4), _part("R1", "1k", "Device:R")
    nets = {"GND": "J1.2 J1.3", "SIG": "J1.1 R1.1", "OUT": "J1.4 R1.2"}
    told = _by_hand([head, chip], nets, {"J1": (50.8, 50.8), "R1": (101.6, 50.8)},
                    powers=["J1.2", "J1.3"])
    assert told.findings == ("GND has 2 symbols where one straight rail fits: J1 pin 2, J1 pin 3",)
    apart = {"GND": "J1.1 J1.3", "SIG": "J1.2 R1.1", "OUT": "J1.4 R1.2"}
    told = _by_hand([head, chip], apart, {"J1": (50.8, 50.8), "R1": (101.6, 50.8)},
                    powers=["J1.1", "J1.3"])
    assert told.met is True


# --- O7: a signal that only KiCad named -----------------------------------------------------------


def _made_up(i):
    return f"Net-(J1-Pin_{i})"


def _two_headers(names, order=None):
    order = order or range(len(names))
    nets = {n: f"J1.{i + 3} J2.{k + 3}" for (i, n), k in zip(enumerate(names), order, strict=True)}
    size = len(names) + 2
    return {"parts": [_header("J1", size), _header("J2", size)],
            "nets": _nets({"GND": "J1.1 J2.1", "+5V": "J1.2 J2.2", **nets})}


def _underside():
    """Ten signals at pins that point down."""
    spec = _module(WORDS[:10])
    for i, net in enumerate(spec["nets"], 1):
        net["name"] = _made_up(i)
    return spec


MIXED = [6, 11, 0, 9, 4, 13, 2, 7, 12, 1, 10, 5, 3, 8, 18, 15, 19, 17, 14, 16]


@pytest.mark.parametrize("spec", [
    _two_headers([_made_up(i) for i in range(3, 13)]),                 # a family by name
    _two_headers([_made_up(i) for i in range(3, 23)], MIXED),          # a tangle
    _underside(),
], ids=["in_order", "tangled", "underside"])
def test_signals_nobody_named_are_separate_wires(spec):
    result = draw(spec)
    d = result.drawing
    assert not d.buses
    assert not d.bus_entries
    assert not [n for n, *_ in d.labels if is_auto_name(n)]
    assert not netcheck(d)
    assert _rule(result.report, "O7").met is not False


def _passed_on(count, headers):
    """Headers that all carry the same ``count`` signals, none of them named, and a ground."""
    refs = [f"J{i + 1}" for i in range(headers)]
    nets = {"GND": " ".join(f"{r}.1" for r in refs)}
    nets |= {f"Net-(J1-Pin_{k})": " ".join(f"{r}.{k}" for r in refs) for k in range(2, count + 2)}
    return {"parts": [_header(r, count + 1) for r in refs], "nets": _nets(nets)}


@pytest.mark.parametrize(("count", "headers", "wanted"),
                         [(16, 4, 1), (5, 3, 1), (4, 3, 0), (16, 2, 0)])
def test_unnamed_signals_on_more_than_two_connectors_are_a_bus(count, headers, wanted):
    """"Sure go for bus" (owner, 2026-12-24), for five or more. A board that passes its headers on
    had 224 crossings as separate wires, and one with bundles of five and six had 200."""
    result = draw(_passed_on(count, headers))
    d = result.drawing
    assert len(d.buses) == wanted
    assert {len(members) for members, *_ in d.buses} <= {count}
    assert not wanted or not result.report.faults.get("crossing")
    assert not netcheck(d)
    assert _rule(result.report, "O7").met is not False


@pytest.mark.parametrize(("named", "made_up"), [(8, 4), (7, 6)])
def test_only_the_named_signals_of_a_mixed_bundle_may_have_names(named, made_up):
    """And no bus carries either of them."""
    signals = [*WORDS[:named], *map(_made_up, range(20, 20 + made_up))]
    order = [i for i in MIXED if i < len(signals)]  # crossed: the search looks for a bus
    result = draw(_two_headers(signals, order))
    d = result.drawing
    assert not d.buses
    assert not [n for n, *_ in d.labels if is_auto_name(n)]
    assert not netcheck(d)
    assert _rule(result.report, "O7").met is not False


def _three_headers(monkeypatch):
    """Ten unnamed signals on three headers in mixed order, and a bus from eleven on: with one, none
    of them would be left to join."""
    monkeypatch.setattr(buses, "BUS_MIN", 11)
    monkeypatch.setattr(buses, "SHARED_MIN", 11)
    spec = _crossed_headers()
    for i, net in enumerate(spec["nets"]):
        if net["name"] not in ("GND", "+3V3"):
            net["name"] = _made_up(i)
    return spec


def test_a_tangle_of_three_headers_keeps_its_wires(monkeypatch):
    """Three nets had their made-up names at every pin, for a name cost less than its crossings."""
    result = draw(_three_headers(monkeypatch))
    assert not result.report.joined_by_name
    assert not result.drawing.buses
    assert not [n for n, *_ in result.drawing.labels if is_auto_name(n)]


def test_a_search_that_is_stopped_leaves_no_made_up_name(monkeypatch):
    """It may pass by such a name; the sheet that a caller asks for on the way has wires."""
    monkeypatch.setattr(search, "ASK_EVERY", 0.0)
    asked = itertools.count()
    result = draw(_three_headers(monkeypatch), max_evals=3000, max_seconds=None,
                  asked=lambda: next(asked) > 2600)
    assert result.report.cut_short == search.REQUESTED
    assert not netcheck(result.drawing)
    assert not [n for n, *_ in result.drawing.labels if is_auto_name(n)]


def _gauge():
    """A symbol without pin names: two pins on the left, two on the right."""
    text = "(effects (font (size 1.27 1.27)))"
    pins = " ".join(
        f'(pin bidirectional line (at {x} {y} {turn}) (length 2.54) (name "" {text}) '
        f'(number "{k}" {text}))'
        for k, x, y, turn in ((1, -5.08, 3.81, 0), (2, -5.08, 1.27, 0),
                              (3, 5.08, 1.27, 180), (4, 5.08, 3.81, 180)))
    said = " ".join(
        f'(property "{k}" "{v}" (at 0 0 0) {text})'
        for k, v in (("Reference", "M"), ("Value", "GAUGE"), ("Footprint", ""), ("Datasheet", "")))
    return (f'(symbol "x:GAUGE" (exclude_from_sim no) (in_bom yes) (on_board yes) {said} '
            '(symbol "GAUGE_0_1" (rectangle (start -2.54 5.08) (end 2.54 0) '
            '(stroke (width 0.254) (type default)) (fill (type background)))) '
            f'(symbol "GAUGE_1_1" {pins}))')


def test_four_pull_ups_hang_from_one_rail(monkeypatch):
    """A high price on made-up names from the start kept the search from the sheet with one rail,
    though no sheet of this circuit has such a name in the end."""
    spec = written("""
J1 | S | x4
J2 | 5V | x2
M1 | GAUGE | x:GAUGE
C1 | 10nF
R1 | 10 K
R2 | 10 K
R3 | 10 K
R4 | 10 K
""", """
+5V: C1.1 J2.1 R1.1 R2.1 R3.1 R4.1
GND: C1.2 J2.2
Net-(J1-Pin_1): J1.1 M1.1 R1.2
Net-(J1-Pin_2): J1.2 M1.2 R4.2
Net-(J1-Pin_3): J1.3 M1.3 R3.2
Net-(J1-Pin_4): J1.4 M1.4 R2.2
""")
    spec["_lib_symbols"] = {"x:GAUGE": _gauge()}
    whole = draw(spec, max_evals=3000)  # as it is given out: the long part of the rail is symbols
    assert sorted(net for net, *_ in whole.drawing.powers) == ["+5V", "+5V", "GND"]
    assert not [r.id for r in whole.report.rules if r.met is False]
    monkeypatch.setattr(layout, "split_long_rails", lambda *_a: False)  # what the search found
    d = draw(spec, max_evals=3000).drawing
    assert sorted(net for net, *_ in d.powers) == ["+5V", "GND"]
    assert not d.labels


def test_no_bus_comes_back_when_a_part_is_moved_by_hand():
    d = draw(_two_headers([_made_up(i) for i in range(3, 13)])).drawing
    for ref in ("J1", "J2"):
        out = _moved(d, ref, 5.08, 7.62)
        assert not netcheck(out)
        assert not out.buses


@pytest.mark.parametrize(("names", "bundles"), [([_made_up(i) for i in range(10)], 0),
                                                (WORDS[:10], 1)])
def test_names_on_the_sheet_make_a_bundle_only_when_somebody_gave_them(names, bundles):
    """Such a bundle keeps its names, whoever drew the sheet."""
    spec = _two_headers(names)
    d = Drawing(spec, kinds=(model := Model(*_source(spec))).reading.kinds)
    d.place("J1", (50.8, 50.8), 180)
    d.place("J2", (127.0, 50.8))
    for r in ("J1", "J2"):
        for q in d.pins(r):
            if q.net in names:
                d.label(q.net, q.at)
    assert len(named_bundles(d, model)) == bundles


def test_a_tangle_of_unlike_names_has_the_names_at_its_pins():
    """It was a bus until the owner chose the names at the pins (#787)."""
    result = draw(_two_headers(WORDS[:14], MIXED[:14]))
    assert not result.drawing.buses
    assert set(result.report.joined_by_name) == set(WORDS[:14])
