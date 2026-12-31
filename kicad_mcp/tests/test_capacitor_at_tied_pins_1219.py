"""#1219: a capacitor that stands alone is hung on supply pins that a wire ties to one another."""
from __future__ import annotations

import collections

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.block_sheets import block
from silkrein.schematic.authoring.block_sheets.at_pins import at_their_pin
from silkrein.schematic.authoring.block_sheets.moving import stand_up
from silkrein.schematic.authoring.block_sheets.verdict import faults_of
from silkrein.schematic.authoring.block_sheets.wiring import free_end, piece_at
from silkrein.schematic.authoring.rule_layout.outside import Outside

from tests._circuits_366 import written

_SIGNALS = {"USB1_EN": "U1.4", "USB2_EN": "U1.5", "FAULT2": "U1.6", "VBUS2": "U1.8",
            "VBUS1": "U1.9", "FAULT1": "U1.10"}


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Interface_USB:TPS2561" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _switch(monkeypatch, tmp_path, capacitors):
    """The finished drawing of a USB power switch, whose two supply pins stand one below the
    other, with its capacitors taken off them: each alone, far to the left, on symbols of its
    own."""
    spec = written(
        "U1 | TPS2561 | Interface_USB:TPS2561 | "
        "Package_SON:VSON-10-1EP_3x3mm_P0.5mm_EP1.65x2.4mm\nR1 | 47k\n"
        + "\n".join(f"{c} | 100nF" for c in capacitors),
        "+5V: U1.2 U1.3 " + " ".join(f"{c}.1" for c in capacitors)
        + "\nGND: U1.1 U1.11 R1.2 " + " ".join(f"{c}.2" for c in capacitors)
        + "\nILIM: U1.7 R1.1\n" + "\n".join(f"{n}: {q}" for n, q in _SIGNALS.items()))
    rails, seen = frozenset({"+5V", "GND"}), []
    whole = block.finished

    def finished(d, facts):
        seen.append(whole(d, facts))
        return seen[-1]

    monkeypatch.setattr(block, "finished", finished)
    row = block.draw_block(
        block.Block("main", "Switch", spec,
                    Outside(dict.fromkeys(_SIGNALS, "input"), rails | set(_SIGNALS), rails),
                    max_evals=40),
        tmp_path / "block.kicad_sch")
    assert row["result"] == "drawn", row
    d = seen[-1][0]
    left = min(q.at[0] for r in d.parts for q in d.pins(r)) - 101.6
    for i, ref in enumerate(capacitors):
        for q in d.pins(ref):
            d.powers = [g for g in d.powers if g[0] != q.net or g[1] != q.at]
            free_end(d, q, {ref})
        assert stand_up(d, ref, "1", (round(left - 25.4 * i, 2), 101.6))
        d.powers += [(q.net, q.at, 0) for q in d.pins(ref)]
    pin = next(q for q in d.pins("U1") if q.num == "2")
    reach, on = piece_at(d, "+5V", pin.at)
    assert {q.num for q in on} == {"2", "3"}  # the wire between the two pins
    if not any(g[0] == "+5V" and g[1] in reach for g in d.powers):
        d.powers.append(("+5V", min(reach), 0))
    assert not any(faults_of(d).values()), faults_of(d)
    return d


@pytest.mark.parametrize("capacitors", [["C1"], ["C1", "C2"]])
def test_a_capacitor_is_wired_to_supply_pins_that_are_tied_together(
        monkeypatch, tmp_path, capacitors):
    d, done = _switch(monkeypatch, tmp_path, capacitors), collections.Counter()
    at_their_pin(d, done)
    pin = next(q for q in d.pins("U1") if q.num == "2")
    on = {(q.ref, q.num) for q in piece_at(d, "+5V", pin.at)[1]}
    assert on == {("U1", "2"), ("U1", "3"), *((c, "1") for c in capacitors)}
    assert done["parts hung at their pin"] == len(capacitors)
    assert not any(faults_of(d).values()), faults_of(d)
