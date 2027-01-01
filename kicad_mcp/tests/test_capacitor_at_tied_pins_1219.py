"""#1219: a capacitor that stands alone is hung on supply pins that a wire ties to one another."""
from __future__ import annotations

import collections

import pytest
from silkrein.schematic.authoring.block_sheets.at_pins import at_their_pin
from silkrein.schematic.authoring.block_sheets.verdict import faults_of

from tests._loose_capacitors import missing, switch, with_pin_2


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    if lacks := missing():
        pytest.skip(lacks)


@pytest.mark.parametrize("capacitors", [["C1"], ["C1", "C2"]])
def test_a_capacitor_is_wired_to_supply_pins_that_are_tied_together(
        monkeypatch, tmp_path, capacitors):
    d, done = switch(monkeypatch, tmp_path, capacitors), collections.Counter()
    at_their_pin(d, done)
    assert with_pin_2(d) == {("U1", "2"), ("U1", "3"), *((c, "1") for c in capacitors)}
    assert done["parts hung at their pin"] == len(capacitors)
    assert not any(faults_of(d).values()), faults_of(d)
