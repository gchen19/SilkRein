"""#1278: a chip's own supply, behind a bead or coil. Its capacitor and the bead are at the pin."""

from __future__ import annotations

import pytest
from silkrein.layout.authoring.pcb.floorplan.intents import Netlist, all_links

from tests.test_floorplan_tune_1192 import BUCK, board, chip, served, two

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


def coil(got, ref):
    return [at for part, at, kind in got if part == ref and kind == "filter"]


@pytest.mark.parametrize("ref", ["FB1", "L1"])
def test_a_plugs_bead_is_not_pulled_to_the_regulator_behind_it(ref):
    """Noise from the cable is stopped where the cable comes in."""
    usb = chip("J1", "VBUS", "GND", footprint="USB_C")
    ldo = chip("U3", "5V:power_in:VIN", "GND:power_in:GND", "3V3:power_out:VOUT", "EN")
    got = links(usb, ldo, two(ref, "VBUS", "5V"), two("C1", "5V", "GND", "10uF"))
    assert not coil(got, ref)


@pytest.mark.parametrize("kind", ["power_out", "output"])
def test_a_converters_coil_on_a_net_named_like_a_supply_is_not_pulled_to_the_load(kind):
    sw = chip("U1", "12V:power_in:VIN", f"5V_SW:{kind}:OUT", "5V:input:FB", "GND:power_in:GND")
    load = chip("U2", "5V:power_in:VDD", "GND:power_in:GND", "SDA", "SCL")
    snubber = two("R9", "5V_SW", "SNUB", "10"), two("C8", "5V_SW", "BST", "10nF")
    parts = chip("J1", "12V", "GND"), sw, load, two("L1", "5V_SW", "5V", "68uH")
    got = links(*parts, two("C2", "5V", "GND", "220uF"), two("D1", "5V_SW", "GND"), *snubber)
    assert set(coil(got, "L1")) <= {"U1.2"}  # its own switch pin, if any


def test_a_bead_between_two_chips_is_pulled_to_neither_when_no_source_is_known():
    one = chip("U1", "3V3:power_in:VDD", "GND:power_in:GND", "SDA", "SCL")
    other = chip("U2", "3V3A:power_in:VDD", "GND:power_in:GND", "SDA", "SCL")
    caps = [two(f"C{n}", "3V3A", "GND", "100nF") for n in (2, 3, 4)]
    got = links(one, other, two("FB1", "3V3", "3V3A"), two("C1", "3V3", "GND", "100nF"), *caps)
    assert not coil(got, "FB1")


def test_a_chip_behind_a_bead_on_a_shared_rail_has_the_bead():
    pll = chip("U2", "5VA:power_in:VDD", "GND:power_in:GND", "SDA", "SCL")
    got = links(MCU, PLUG, pll, two("FB1", "5V", "5VA"), two("C2", "5VA", "GND", "100nF"))
    assert coil(got, "FB1") == ["U2.1"]


@pytest.mark.parametrize("ref", ["U4", "D1"])
def test_an_esd_array_on_the_plugs_supply_is_no_chip_that_uses_it(ref):
    """A USBLC6 has a pin on VBUS, and only guards it."""
    usb = chip("J1", "VBUS", "GND", "D+", "D-", footprint="USB_C")
    esd = chip(ref, "D+", "GND", "D-", "D-", "VBUS:passive:VBUS", "D+", footprint="SOT-23-6")
    ldo = chip("U3", "5V:power_in:VIN", "GND:power_in:GND", "3V3:power_out:VOUT", "EN")
    got = links(usb, esd, ldo, two("FB1", "VBUS", "5V"), two("C1", "5V", "GND", "10uF"))
    assert not coil(got, "FB1")


def test_a_transceiver_at_the_plug_does_use_the_supply():
    """It has signals of its own, to the chip behind the bead."""
    bus = chip("J2", "5V", "GND", "CANH", "CANL", footprint="PinHeader")
    can = chip("U4", "TX", "GND", "5V:power_in:VCC", "RX", "CANL", "CANH")
    mcu = chip("U1", "5VA:power_in:VDD", "GND:power_in:GND", "TX", "RX")
    got = links(bus, can, mcu, two("FB1", "5V", "5VA"), two("C2", "5VA", "GND", "100nF"))
    assert coil(got, "FB1") == ["U1.1"]
