"""#1283: a surge clamp sits where the surge comes in, and a signal's clamp with that signal."""

from __future__ import annotations

from silkrein.layout.authoring.pcb.floorplan.channels import find_channels
from silkrein.layout.authoring.pcb.floorplan.intents import Netlist, all_links

from tests.test_filtered_supply_1278 import coil, links
from tests.test_floorplan_tune_1192 import board, chip, two


def dual(ref, signal, rail="3V3"):
    """BAT54S: ground, the rail, and the signal between its two diodes."""
    return chip(ref, "GND", rail, signal, footprint="SOT-23")


def at(got, ref):
    return {(pin, kind) for part, pin, kind in got if part == ref}


HEADER = chip("J3", "3V3", "GND", "SDA", "SCL", footprint="PinHeader")
AMP = chip("U6", "OUT1", "IN1-", "IN1", "GND:power_in", "IN2", "IN2-", "OUT2", "3V3:power_in")
INPUTS = chip("J6", "RAW1", "RAW2", "GND", footprint="Screw")


def test_a_signals_clamp_is_by_its_resistor_and_pin_and_not_at_a_header_with_its_rail():
    got = links(HEADER, AMP, INPUTS, two("R1", "RAW1", "IN1", "1k"), dual("D1", "IN1"))
    assert at(got, "D1") == {("R1.2", "local"), ("U6.3", "local")}


def test_a_clamp_on_a_plugs_own_signal_is_at_that_plug():
    got = links(HEADER, AMP, INPUTS, two("R1", "RAW1", "IN1", "1k"), dual("D1", "RAW1"))
    assert at(got, "D1") == {("J6.1", "protection")}


def test_two_channels_with_their_clamps_stay_copies_of_one_another():
    parts = [HEADER, AMP, INPUTS]
    for n in (1, 2):
        parts += [
            two(f"R{n}", f"RAW{n}", f"IN{n}", "1k"),
            dual(f"D{n}", f"IN{n}"),
            two(f"C{n}", f"IN{n}", "GND", "10nF"),
        ]
    nl = Netlist(board(*parts))
    groups = find_channels(nl, all_links(nl))
    assert [sorted(ch) for ch in groups[0]] == [["C1", "D1", "R1"], ["C2", "D2", "R2"]]


def test_a_dual_clamp_between_two_rails_has_no_signal_and_keeps_its_plug():
    got = links(HEADER, chip("D1", "GND", "3V3", "5V", footprint="SOT-23"), AMP)
    assert at(got, "D1") == {("J3.1", "protection")}


def test_a_led_with_four_pins_is_no_clamp_of_its_signal():
    led = chip("D1", "3V3", "DOUT", "GND", "DIN", footprint="LED_WS2812B")
    got = links(HEADER, led, chip("U1", "3V3:power_in", "GND:power_in", "DIN", "SDA", "SCL"))
    assert at(got, "D1") == {("J3.1", "protection")}


POWER = chip("J2", "VIN", "GND", footprint="Screw")
LOADS = [chip(f"J{n}", "VLOAD", f"OUT{n}", "GND", footprint="Screw") for n in (3, 4)]
FUSE = two("F1", "VIN", "VLOAD")


def test_a_clamp_past_the_fuse_is_at_the_fuse_and_not_where_the_rail_goes_out():
    assert at(links(POWER, FUSE, *LOADS, two("D9", "VLOAD", "GND")), "D9") == {
        ("F1.2", "protection")
    }


def test_a_second_clamp_on_that_rail_is_for_a_plug_it_goes_out_by():
    got = links(POWER, FUSE, *LOADS, two("D9", "VLOAD", "GND"), two("D10", "VLOAD", "GND"))
    assert at(got, "D9") == {("F1.2", "protection")}
    assert at(got, "D10") == {("J3.1", "protection")}


def test_a_clamp_on_the_supply_is_not_at_the_fuse_of_a_port_it_feeds():
    """The plug the rail comes in by is on the rail itself: the fuse is another port's."""
    parts = chip("J1", "5V", "GND"), chip("J2", "VBUS_OUT", "GND"), two("F1", "5V", "VBUS_OUT")
    assert at(links(*parts, two("D1", "5V", "GND")), "D1") == {("J1.1", "protection")}


def transistor(gate, one, other):
    return chip("Q1", gate, one, other, footprint="SOT-23")


SUPPLIED = chip("U1", "12V:power_in:VIN", "GND:power_in", "EN", "SDA", "SCL")


def test_a_clamp_behind_the_reverse_polarity_transistor_is_at_the_plug():
    got = links(
        chip("J1", "VIN", "GND"),
        two("F1", "VIN", "FUSED"),
        transistor("GATE", "12V", "FUSED"),
        two("R1", "GATE", "GND", "100k"),
        two("D1", "12V", "GATE"),
        two("D2", "12V", "GND"),
        SUPPLIED,
    )
    assert at(got, "D2") == {("J1.1", "protection")}


def test_a_clamp_behind_a_switch_is_not_pulled_to_the_supply_plug():
    """It is there for the load: a motor, a solenoid."""
    got = links(
        chip("J1", "VIN", "GND"),
        transistor("GATE", "12V", "VIN"),
        two("R1", "GATE", "VIN", "100k"),
        chip("U2", "VIN:power_in", "GND:power_in", "GATE:output", "SDA"),
        two("D2", "12V", "GND"),
        SUPPLIED,
    )
    assert not at(got, "D2")


def test_a_chip_that_only_senses_the_plugs_supply_does_not_use_it():
    """Found in review of #1278: the plug's bead stays free of the regulator behind it."""
    usb = chip("J1", "VBUS", "GND", "D+", "D-", footprint="USB_C")
    ldo = chip("U3", "5V:power_in:VIN", "GND:power_in:GND", "3V3:power_out:VOUT", "EN")
    serial = chip(
        "U2", "D+", "D-", "TX", "RX", "VBUS:input:VBUS", "GND:power_in", "3V3:power_in", "RTS"
    )
    got = links(usb, ldo, serial, two("FB1", "VBUS", "5V"), two("C1", "5V", "GND", "10uF"))
    assert not coil(got, "FB1")
