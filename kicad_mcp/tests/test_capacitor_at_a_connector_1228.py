"""#1228: a capacitor that the layout wired to a connector, or that finds no room below the row of
its pin, is hung on the supply pin of its chip."""
from __future__ import annotations

import collections
from dataclasses import replace

import pytest
from silkrein.schematic.authoring.block_sheets import at_pins
from silkrein.schematic.authoring.block_sheets.verdict import faults_of
from silkrein.schematic.authoring.block_sheets.wiring import piece_at

from tests._loose_capacitors import missing, switch, with_pin_2

_TIED = {("U1", "2"), ("U1", "3")}


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    if lacks := missing():
        pytest.skip(lacks)


def _hang(d) -> set:
    """The capacitors that a wire joins to the chip after the step."""
    at_pins.at_their_pin(d, collections.Counter())
    assert not any(faults_of(d).values()), faults_of(d)
    on = with_pin_2(d)
    assert on >= _TIED and not any(r == "J1" for r, _n in on)
    return {r for r, _n in on - _TIED}


def _at_the_connector(d):
    pin = next(q for q in d.pins("J1") if q.num == "1")
    reach, on = piece_at(d, "+5V", pin.at)
    assert any(g[0] == "+5V" and g[1] in reach for g in d.powers)  # it keeps its supply
    return {q.ref for q in on} - {"J1"}, reach


def test_capacitors_at_a_connector_go_to_the_pins_of_the_chip(monkeypatch, tmp_path):
    d = switch(monkeypatch, tmp_path, ["C1", "C2"], connector="x3")
    assert _at_the_connector(d)[0] == {"C1", "C2"}
    assert _hang(d) == {"C1", "C2"}
    assert _at_the_connector(d)[0] == set()


@pytest.mark.parametrize("connector", ["x2", "x3"])
def test_the_bulk_capacitors_stay_at_the_connector(monkeypatch, tmp_path, connector):
    """Two supply pins take two capacitors, the smallest ones."""
    sizes = {"C1": "100uF", "C2": "100nF", "C3": "10uF", "C4": "1uF"}
    d = switch(monkeypatch, tmp_path, sizes, connector=connector)
    assert _hang(d) == {"C2", "C4"}
    assert _at_the_connector(d)[0] == {"C1", "C3"}


def test_a_capacitor_of_unknown_size_counts_as_a_large_one(monkeypatch, tmp_path):
    sizes = {"C1": "GRM32ER61E226K", "C2": "100nF", "C3": "1uF"}
    d = switch(monkeypatch, tmp_path, sizes, connector="x2")
    assert _hang(d) == {"C2", "C3"}


def test_the_output_of_a_regulator_takes_the_capacitor_of_a_connector(monkeypatch, tmp_path):
    """Some symbols have a plain output there, and no power pin on the row."""
    d = switch(monkeypatch, tmp_path, ["C1"], connector="x2")
    d.kinds = {**d.kinds, "U1": "regulator"}
    pins = type(d).pins
    monkeypatch.setattr(type(d), "pins", lambda self, ref: [
        replace(q, type="output") if (q.ref, q.num) in _TIED else q for q in pins(self, ref)])
    assert _hang(d) == {"C1"}


def test_a_connector_without_room_for_a_new_symbol_keeps_its_wire(monkeypatch, tmp_path):
    d = switch(monkeypatch, tmp_path, ["C1"], connector="x3")
    before = _at_the_connector(d)[1]
    monkeypatch.setattr(at_pins, "put_symbol", lambda *_a: False)
    assert _hang(d) == {"C1"}
    on, after = _at_the_connector(d)
    assert (on, after) == (set(), before)


def test_a_row_with_other_parts_takes_a_capacitor_above_it(monkeypatch, tmp_path):
    d = switch(monkeypatch, tmp_path, ["C1", "C2"])
    monkeypatch.setattr(at_pins, "_best_place", lambda *_a, **_k: None)  # no room below
    assert _hang(d) == {"C1", "C2"}
