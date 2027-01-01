"""#1278: a chip's own supply, behind a bead or coil. Its capacitor and the bead are at the pin."""

from __future__ import annotations

import pytest
from silkrein.layout.authoring.pcb.floorplan.intents import Netlist, all_links
from test_floorplan_tune_1192 import BUCK, board, chip, served, two

MCU = chip("U1", "5V:power_in:VCC", "GND:power_in:GND", "AVCC:power_in:AVCC", "SDA")
PLUG = chip("J1", "5V", "GND", footprint="PinHeader")
BYPASS = two("C1", "5V", "GND", "100nF")


def links(*parts, declared=None, layers=2):
    """``{(part, pin it belongs to, kind)}``, the ground legs left out."""
    nl = Netlist(board(*parts, layers=layers))
    return {
        (ln.a[0], f"{ln.b[0]}.{nl.pad(ln.b).num}", ln.kind)
        for ln in all_links(nl, declared)
        if not ln.kind.endswith("return")
    }


@pytest.mark.parametrize("ref", ["L1", "FB1"])
@pytest.mark.parametrize("layers", [2, 4])
def test_the_capacitor_and_the_series_part_are_at_the_pin_whatever_it_is_called(ref, layers):
    parts = MCU, PLUG, BYPASS, two(ref, "5V", "AVCC", "10uH"), two("C2", "AVCC", "GND", "100nF")
    assert links(*parts, layers=layers) >= {
        ("C2", "U1.3", "decoupling"),
        (ref, "U1.3", "filter"),
        ("C1", "U1.1", "decoupling"),
    }


def test_the_capacitor_has_its_way_back_to_the_chip():
    parts = MCU, PLUG, two("L1", "5V", "AVCC", "10uH"), two("C2", "AVCC", "GND", "100nF")
    legs = [ln for ln in all_links(Netlist(board(*parts))) if ln.kind == "decoupling return"]
    assert [(ln.a[0], ln.b[0]) for ln in legs] == [("C2", "U1")]


def test_each_of_two_chips_behind_a_coil_has_its_capacitor_and_neither_has_the_coil():
    got = links(
        MCU,
        chip("U2", "AVCC:power_in:VDD", "GND:power_in:GND", "SDA"),
        PLUG,
        two("L1", "5V", "AVCC", "10uH"),
        two("C2", "AVCC", "GND", "100nF"),
        two("C3", "AVCC", "GND", "100nF"),
    )
    assert {at for ref, at, _ in got if ref in ("C2", "C3")} == {"U1.3", "U2.1"}
    assert not [at for ref, at, _ in got if ref == "L1"]


@pytest.mark.parametrize("value", ["1uF", "22uF"])
def test_a_converters_output_capacitor_stays_at_its_coil(value):
    load = chip("U2", "3V3:power_in:VDD", "GND:power_in:GND", "SDA")
    got = served(*BUCK, load, two("C2", "3V3", "GND", value), two("C4", "3V3", "GND", "100nF"))
    assert {ref for ref, _ in got["C2"]} == {"L1"}
    assert got["L1"] == {("U1", "switching")}


def test_with_no_way_in_on_the_board_the_smaller_rail_is_the_filtered_one():
    parts = MCU, BYPASS, two("FB1", "5V", "AVCC"), two("C2", "AVCC", "GND", "100nF")
    bulk = two("C3", "5V", "GND", "10uF")
    assert [at for ref, at, _ in links(*parts, bulk) if ref == "FB1"] == ["U1.3"]
    # two rails that look the same: no guess
    assert not [at for ref, at, _ in links(*parts) if ref == "FB1"]


def test_a_rail_that_leaves_by_a_plug_keeps_its_bead_free():
    out = chip("J2", "AVCC", "GND", footprint="PinHeader")
    parts = MCU, PLUG, out, two("FB1", "5V", "AVCC"), two("C2", "AVCC", "GND", "100nF")
    assert not [at for ref, at, _ in links(*parts) if ref == "FB1"]


def test_what_the_spec_says_of_the_bead_goes_first():
    parts = MCU, PLUG, two("FB1", "5V", "AVCC"), two("C2", "AVCC", "GND", "100nF")
    got = links(*parts, declared={"FB1": "U1.1"})
    assert {(at, kind) for ref, at, kind in got if ref == "FB1"} == {("U1.1", "decoupling")}
