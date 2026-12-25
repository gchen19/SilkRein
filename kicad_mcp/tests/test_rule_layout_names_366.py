"""#366 — a name joins pins only where a wire costs too much.

The search names a net where it sees no cheap way between two columns. On the finished sheet such
a net gets a wire after all when there is room for one, a bundle that is wired but for one net
gets that one too, and eight or more names between two parts stay names, whichever way their
pins point.
"""

from __future__ import annotations

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, layout, rewire
from silkrein.schematic.authoring.rule_layout.buses import loose_bundles
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.held import joined_to_a_bus
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.rewire import joined_by_name
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

from tests.test_rule_layout_symbols_366 import _own
from tests.test_rule_layout_wires_366 import (
    WORDS,
    _header,
    _module,
    _moved,
    _nets,
    _part,
    _source,
)

pytestmark = pytest.mark.skipif("74xx:74HC595" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")


def _motors(n):
    """A driver and stepping motors whose upper winding has its pins on the top."""
    parts = [_part(f"M{i}", "Motor", "Motor:Stepper_Motor_bipolar") for i in range(1, n + 1)]
    coils = {"1A": "U1.4", "1B": "U1.3", "2A": "U1.5", "2B": "U1.6"}
    nets = {net: " ".join([pin, *(f"{p['ref']}.{k}" for p in parts)])
            for k, (net, pin) in enumerate(coils.items(), 1)}
    return {"parts": [_part("U1", "A4988", "Driver_Motor:Pololu_Breakout_A4988"), *parts],
            "nets": _nets({**nets, "GND": "U1.1 U1.7", "VDD": "U1.2 U1.13 U1.14",
                           "VMOT": "U1.8"})}


def _loop():
    """A chip and an antenna whose two pins point down."""
    return {"parts": [_part("U1", "NE555D", "Timer:NE555D"), _part("AE1", "13.56MHz",
                                                                   "Device:Antenna_Loop"),
                      _part("C1", "100n", "Device:C"), _part("R1", "47", "Device:R"),
                      _part("D1", "LED", "Device:LED")],
            "nets": _nets({"ANT": "AE1.1 U1.2", "BEL": "AE1.2 U1.6", "VCC": "U1.8 C1.1 R1.1",
                           "GND": "U1.1 C1.2 D1.1", "CUP": "R1.2 D1.2"})}


@pytest.mark.parametrize("spec", [_motors(1), _motors(2), _loop()])
def test_a_net_of_a_small_sheet_is_wired_where_there_is_room(spec):
    """Two nets of each sheet were names only, with free ground between the parts."""
    result = draw(spec)
    assert result.report.joined_by_name == ()
    assert not joined_by_name(result.drawing, Model(*_source(spec)))
    assert not netcheck(result.drawing)


@pytest.mark.parametrize(("crossed", "wired"), [(rewire.CROSSED, {"1A", "1B"}), (-1, set())])
def test_a_wire_that_crosses_many_others_stays_a_name(monkeypatch, crossed, wired):
    """The names of a sheet are judged one bundle at a time, and a bundle all or nothing."""
    monkeypatch.setattr(rewire, "CROSSED", crossed)
    spec = _motors(1)
    d = draw(spec).drawing
    d.wires = [w for w in d.wires if w[0] not in ("1A", "1B")]
    d.labels = [x for x in d.labels if x[0] not in ("1A", "1B")]
    for q in (q for r in ("U1", "M1") for q in d.pins(r) if q.net in ("1A", "1B")):
        d.label(q.net, q.at)
    model = Model(*_source(spec))
    assert joined_by_name(d, model) == {"1A", "1B"}
    assert rewire.wire_named(d, model) == wired
    assert joined_by_name(d, model) == {"1A", "1B"} - wired
    assert not netcheck(d)


def _display(n):
    """A module with ``n`` signals along its underside, grounds between them, and a header."""
    return _module(["GND", *WORDS[:n // 2], "GND", *WORDS[n // 2:n], "GND"])


@pytest.mark.parametrize("n", [10, 16])
def test_many_names_between_two_parts_stay_names_at_any_side(n):
    """They were a bus until the owner chose the names at the pins (#787)."""
    result = draw(_display(n))
    d = result.drawing
    assert not d.buses
    assert len(result.report.joined_by_name) >= n - 1
    assert next(r for r in result.report.rules if r.id == "O7").met is not False
    assert not netcheck(d)


@pytest.mark.parametrize("move", [("J1", -12.7, 5.08), ("K1", 12.7, -5.08)])
def test_a_part_with_names_at_its_pins_can_be_moved_by_hand(move):
    d = draw(_display(10)).drawing
    out = _moved(d, *move)
    assert not netcheck(out)
    assert not joined_to_a_bus(out)


@pytest.mark.parametrize(("signals", "bundles"), [(7, 0), (8, 1)])
def test_the_return_of_a_load_is_no_signal_of_a_bundle(signals, bundles):
    """Two nets that end on ground pins made a bundle of seven signals."""
    pins = [(i, f"IO{i}", "bidirectional", -10.16, 15.24 - 2.54 * i, 0) for i in range(1, 9)]
    pins += [(n, "GND", "power_in", 10.16, 2.54 * (n - 10), 180) for n in (11, 12)]
    nets = {w: f"U1.{i} J1.{i}" for i, w in enumerate(WORDS[:signals], 1)}
    spec = {"parts": [_part("U1", "MCU", "my:MCU"), _header("J1", 12)],
            "nets": _nets({**nets, "COM1": "U1.11 J1.11", "COM2": "U1.12 J1.12"}),
            "_lib_symbols": {"my:MCU": _own("MCU", pins, half=12.7).replace(
                "-12.7 12.7", "-7.62 12.7").replace("12.7 -12.7", "7.62 -12.7")}}
    model = Model(*_source(spec))
    found = loose_bundles(model)
    assert len(found) == bundles
    assert not {"COM1", "COM2"} & {n for b in found for n in b}


def test_the_two_pins_of_an_antenna_say_nothing_of_its_body():
    """Only the strip between its pins counted as its body, and a wire ran through the rest."""
    d = Drawing({"parts": [_part("AE1", "loop", "Device:Antenna_Loop")], "nets": []})
    d.place("AE1", (0, 0))
    x0, y0, _x1, y1 = d.body("AE1")
    assert all(q.at[0] > x0 + 1.5 for q in d.pins("AE1"))
    d.wire("ANT", (x0 + 1, y0 - 10), (x0 + 1, y1 + 10))
    assert layout.metrics(d)["wire_through_body"] == [("ANT", "AE1")]
