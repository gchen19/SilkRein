"""#1283: a surge clamp sits where the surge comes in, and a signal's clamp with that signal."""

from __future__ import annotations

from dataclasses import replace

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


def test_the_resistor_and_its_clamp_are_nearer_to_the_plug_than_to_the_chip():
    """What is before them is not protected (found by blind judges: 30 mm of bare input)."""
    nl = Netlist(board(HEADER, AMP, INPUTS, two("R1", "RAW1", "IN1", "1k"), dual("D1", "IN1")))
    pull = {(ln.a[0], ln.b[0]): ln.weight for ln in all_links(nl) if ln.kind == "local"}
    assert set(pull) == {("D1", "R1"), ("R1", "J6"), ("D1", "U6")}
    assert pull["D1", "R1"] > pull["R1", "J6"] > pull["D1", "U6"] > 0


def test_a_clamp_with_no_resistor_is_at_the_chip():
    nl = Netlist(board(HEADER, AMP, dual("D1", "IN1")))
    assert [(ln.b[0], ln.weight) for ln in all_links(nl) if ln.a[0] == "D1"] == [("U6", 1.0)]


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
LOADS = [
    *(chip(f"J{n}", "VLOAD", f"OUT{n}", "GND", footprint="Screw") for n in (3, 4)),
    chip("U2", "IN3", "IN4", "GND:power_in", "OUT3:output", "OUT4:output", "EN"),
]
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
    """The plug the rail comes in by is on the rail itself: the fuse is another port's, also when
    that port is numbered first."""
    parts = chip("J2", "5V", "GND"), chip("J1", "VBUS_OUT", "GND"), two("F1", "5V", "VBUS_OUT")
    assert at(links(*parts, two("D1", "5V", "GND")), "D1") == {("J2.1", "protection")}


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


def test_a_clamp_to_a_rail_that_is_not_known_as_a_supply_is_not_tied_by_that_rail():
    """Every channel's clamp would go to the one resistor that makes the rail."""
    got = links(
        HEADER,
        AMP,
        INPUTS,
        two("R1", "RAW1", "IN1", "1k"),
        two("R50", "3V3", "VCLAMP", "100"),
        dual("D1", "IN1", rail="VCLAMP"),
    )
    assert not at(got, "D1")


def test_an_indicator_with_two_colours_is_no_clamp():
    got = links(HEADER, AMP, dual("D1", "IN1", rail="IN2"))
    assert not at(got, "D1")


def test_the_resistor_that_limits_the_current_and_not_the_pull_down():
    got = links(
        HEADER, AMP, INPUTS, two("R1", "IN1", "GND"), two("R2", "RAW1", "IN1"), dual("D1", "IN1")
    )
    assert at(got, "D1") == {("R2.2", "local"), ("U6.3", "local")}


def test_channels_with_their_clamps_on_one_terminal_block_stay_copies_of_one_another():
    parts = [HEADER, AMP, INPUTS]
    for n in (1, 2):
        parts += [
            two(f"R{n}", f"RAW{n}", f"IN{n}", "1k"),
            dual(f"D{n}", f"RAW{n}"),
            two(f"C{n}", f"IN{n}", "GND", "10nF"),
        ]
    nl = Netlist(board(*parts))
    groups = find_channels(nl, all_links(nl))
    assert [sorted(ch) for ch in groups[0]] == [["C1", "D1", "R1"], ["C2", "D2", "R2"]]


def test_of_two_plugs_with_the_signal_the_one_that_also_has_its_supply():
    """J6 is the sensor's cable, J10 a header to measure at."""
    sensor = chip("J6", "3V3", "GND", "DATA", footprint="JST")
    probe = chip("J10", "DATA", "TX", "RX", "GND", footprint="PinHeader")
    assert at(links(sensor, probe, AMP, dual("D1", "DATA")), "D1") == {("J6.3", "protection")}


#: What the signals of a plug lead to: without it they are not in use.
USES = chip("U9", "CANH", "CANL", "D+", "D-", "12V", "SDA", "GND:power_in", "TX", "RX")


def port(*pins):
    """A supply that comes in by a plug with signals and goes out by a fuse to a power-only one."""
    return (
        chip("J1", *pins),
        two("F1", "5V", "5V_OUT"),
        chip("J2", "5V_OUT", "GND", footprint="Screw"),
        two("D1", "5V", "GND"),
        USES,
    )


def test_the_clamp_of_an_input_with_signals_is_not_at_the_fuse_of_an_output():
    for pins in (("5V", "GND", "D+", "D-"), ("5V", "GND", "CANH", "CANL"), ("5V", "12V", "GND")):
        assert at(links(*port(*pins)), "D1") == {("J1.1", "protection")}


def test_the_clamp_of_a_rail_made_on_the_board_is_not_at_the_fuse_of_an_output():
    ldo = chip("U2", "12V:power_in", "GND:power_in", "5V:power_out", "EN")
    fused = two("F1", "5V", "5V_OUT"), chip("J1", "5V_OUT", "GND", footprint="Screw")
    parts = ldo, USES, *fused, two("D1", "5V", "GND")
    assert at(links(*parts), "D1") == {("U2.3", "protection")}
    header = chip("J2", "5V", "GND", "SDA", footprint="PinHeader")
    assert at(links(*parts, header), "D1") == {("J2.1", "protection")}


def test_a_gate_resistor_to_something_that_drives_it_makes_a_switch():
    got = links(
        chip("J1", "VIN", "GND"),
        transistor("GATE", "12V", "VIN"),
        two("R1", "GATE", "VIN", "100k"),
        two("R2", "GATE", "GDRV", "1k"),
        chip("Q2", "MOT_EN", "GND", "GDRV", footprint="SOT-23"),
        two("D2", "12V", "GND"),
        SUPPLIED,
    )
    assert not at(got, "D2")


def test_the_way_in_is_not_by_the_fuse_of_a_fan_in_any_order_of_the_parts():
    fan = two("F1", "12V", "FAN"), chip("J2", "FAN", "GND", "TACH", "PWM", footprint="PinHeader")
    gate = transistor("GATE", "12V", "VIN"), two("R1", "GATE", "GND", "100k")
    for parts in ((*fan, *gate), (*gate, *fan)):
        got = links(chip("J1", "VIN", "GND"), *parts, two("D1", "12V", "GND"), SUPPLIED)
        assert at(got, "D1") == {("J1.1", "protection")}


def test_fused_outputs_behind_the_reverse_polarity_transistor_do_not_get_the_inputs_clamp():
    outs = [
        p
        for n in (1, 2, 3)
        for p in (two(f"F{n}", "12V", f"OUT{n}"), chip(f"J{n + 1}", f"OUT{n}", "GND"))
    ]
    got = links(
        chip("J1", "VIN", "GND"),
        *outs,
        transistor("GATE", "12V", "VIN"),
        two("R1", "GATE", "GND", "100k"),
        two("D1", "12V", "GND"),
        SUPPLIED,
    )
    assert at(got, "D1") == {("J1.1", "protection")}


def test_an_unused_pin_is_no_signal():
    """A zener in SOT-23 on a board that KiCad has saved, and a jack with a contact not used."""
    zener = chip("D1", "GND", "unconnected-(D1-NC-Pad2)", "5V", footprint="SOT-23")
    plug = chip("J1", "5V", "GND")
    assert at(links(plug, zener, HEADER, AMP), "D1") == {("J1.1", "protection")}
    jack = chip("J2", "VIN", "GND", "unconnected-(J2-Pad3)", footprint="BarrelJack")
    got = links(jack, FUSE, *LOADS, two("D9", "VLOAD", "GND"))
    assert at(got, "D9") == {("F1.2", "protection")}


def test_with_a_clamp_before_the_fuse_the_one_past_it_is_for_the_plug_there():
    got = links(POWER, FUSE, *LOADS, two("D1", "VIN", "GND"), two("D9", "VLOAD", "GND"))
    assert at(got, "D1") == {("J2.1", "protection")}
    assert at(got, "D9") == {("J3.1", "protection")}


def test_a_battery_or_a_plug_of_another_kind_is_not_taken_for_the_way_in():
    field = chip("J1", "VBAT", "GND", "CANH", "CANL")
    for ref in ("BT1", "CN2"):
        plug = chip(ref, "CELL", "GND", footprint="Holder")
        got = links(plug, two("F1", "CELL", "VBAT"), field, two("D1", "VBAT", "GND"), USES)
        assert at(got, "D1") == {("J1.1", "protection")}


def test_a_dual_diode_or_a_led_on_the_rail_is_not_its_first_clamp():
    led = chip("D1", "VLOAD", "OUT3", "GND", "X", footprint="LED_WS2812B")
    got = links(POWER, FUSE, *LOADS, led, two("D9", "VLOAD", "GND"))
    assert at(got, "D9") == {("F1.2", "protection")}


def test_the_first_clamp_is_found_among_all_kinds_of_them():
    got = links(POWER, FUSE, *LOADS, two("D9", "VLOAD", "GND"), two("TVS1", "VLOAD", "GND"))
    assert at(got, "D9") == {("F1.2", "protection")}
    assert at(got, "TVS1") == {("J3.1", "protection")}


def behind(*gate, pins=("GATE", "12V", "VIN")):
    got = links(
        chip("J1", "VIN", "GND"),
        transistor(*pins),
        *gate,
        two("D2", "12V", "GND"),
        SUPPLIED,
    )
    return at(got, "D2")


def test_what_else_is_on_the_gate_of_a_transistor_that_is_always_on():
    down = two("R1", "GATE", "GND", "100k")
    assert behind(down, two("D1", "12V", "GATE"), two("C9", "GATE", "12V")) == {
        ("J1.1", "protection")
    }
    for drives in (two("D5", "MOT_EN", "GATE"), two("C9", "PUMP", "GATE"), two("SW1", "GATE", "X")):
        assert not behind(down, drives)


def test_a_follower_makes_a_rail_of_its_own():
    """Its base is held by a resistor from the input and a zener or a capacitor to ground."""
    up = two("R1", "VIN", "GATE", "4k7")
    for low in (two("D3", "GATE", "GND"), two("C4", "GATE", "GND")):
        assert not behind(up, low)
    assert not behind(up, two("R2", "GATE", "GND", "10k"), two("D3", "GATE", "GND"))


def test_by_a_bead_and_to_the_first_pin_of_the_plug():
    got = links(
        chip("J1", "VIN", "GND", "A", "B", "GND", "VIN", footprint="Screw"),
        two("FB1", "VIN", "VF"),
        transistor("GATE", "12V", "VF"),
        two("R1", "GATE", "GND", "100k"),
        two("D2", "12V", "GND"),
        SUPPLIED,
    )
    assert at(got, "D2") == {("J1.1", "protection")}


def test_two_plugs_that_could_be_the_way_in_are_none():
    got = links(
        chip("J1", "VA", "GND"),
        chip("J2", "VB", "GND"),
        chip("Q1", "GA", "12V", "VA", footprint="SOT-23"),
        chip("Q2", "GB", "12V", "VB", footprint="SOT-23"),
        two("R1", "GA", "GND", "100k"),
        two("R2", "GB", "GND", "100k"),
        two("D2", "12V", "GND"),
        SUPPLIED,
    )
    assert not at(got, "D2")


def test_a_pull_up_is_not_the_resistor_either():
    got = links(
        HEADER, AMP, INPUTS, two("R1", "3V3", "IN1"), two("R2", "RAW1", "IN1"), dual("D1", "IN1")
    )
    assert at(got, "D1") == {("R2.2", "local"), ("U6.3", "local")}


def test_a_diode_with_one_pad_number_on_two_nets_stops_nothing():
    """A board edited by hand. KiCad gives equal numbers one net."""
    odd = chip("D1", "5V", "S", "GND", footprint="SOT-23")
    odd.pads[2] = replace(odd.pads[2], num=odd.pads[1].num)
    links(chip("U1", "5V", "GND", "S", "T"), odd)


def test_a_clamp_with_three_pins_before_the_fuse_is_one_too():
    field = chip("J3", "VLOAD", "GND", "CANH", "CANL")
    for pins in (("GND", "unconnected-(D1-NC-Pad2)", "VIN"), ("VIN", "VIN", "GND")):
        first = chip("D1", *pins, footprint="SOT-23")
        got = links(POWER, FUSE, field, USES, first, two("D2", "VLOAD", "GND"))
        assert {pin.split(".")[0] for pin, _ in at(got, "D1")} == {"J2"}
        assert at(got, "D2") == {("J3.1", "protection")}


def test_the_way_in_is_first_by_number_and_not_by_letters():
    got = links(
        chip("J9", "VIN", "GND"),
        FUSE,
        chip("J10", "VLOAD", "GND", "CANH", "CANL"),
        USES,
        two("TVS1", "VLOAD", "GND"),
    )
    assert at(got, "TVS1") == {("F1.2", "protection")}


def test_plugs_of_two_kinds_on_the_rail_have_no_order():
    plugs = chip("J2", "VLOAD", "GND", "CANH"), chip("P1", "VLOAD", "GND", "CANL")
    got = links(chip("J1", "VIN", "GND"), FUSE, *plugs, USES, two("D9", "VLOAD", "GND"))
    assert at(got, "D9") == {("J2.1", "protection")}


def test_a_plug_with_signals_before_the_fuse_is_not_taken_for_the_way_in():
    """USB, fused, to a string of pixels: main's link stays."""
    usb = chip("J1", "VIN", "GND", "D+", "D-")
    pixels = chip("J3", "VLOAD", "GND", "SDA")
    got = links(usb, FUSE, pixels, USES, two("D9", "VLOAD", "GND"))
    assert at(got, "D9") == {("J3.1", "protection")}


def test_a_transistor_is_no_dual_diode():
    gate = transistor("GATE", "3V3", "GND")
    assert not {k for _, k in at(links(HEADER, AMP, gate, two("R1", "GATE", "IN1")), "Q1")} & {
        "local"
    }


def test_the_gate_may_have_a_zener_to_the_source_and_not_a_test_point():
    down = two("R1", "GATE", "GND", "100k")
    assert behind(down, two("Z1", "GATE", "12V"))
    assert not behind(down, two("TP1", "GATE", "GND"))


def test_the_resistor_is_the_one_from_the_plug_and_not_a_comparators_feedback():
    amp = chip("U3", "VP", "REF", "CMP_OUT:output", "GND:power_in", "3V3:power_in", "NC")
    got = links(
        HEADER,
        chip("J1", "VS", "GND"),
        chip("J2", "CMP_OUT", "GND"),
        amp,
        two("R1", "VP", "CMP_OUT", "1M"),
        two("R2", "VS", "VP", "10k"),
        dual("D1", "VP"),
    )
    assert at(got, "D1") == {("R2.2", "local"), ("U3.1", "local")}
    assert at(got, "R2") == {("J1.1", "local")}
    assert not at(got, "R1")


def test_two_clamps_on_one_signal_pull_its_resistor_once():
    parts = HEADER, AMP, INPUTS, two("R1", "RAW1", "IN1", "1k"), dual("D1", "IN1")
    nl = Netlist(board(*parts, dual("D2", "IN1"), two("D0", "IN1", "GND")))
    assert len([ln for ln in all_links(nl) if (ln.a[0], ln.b[0]) == ("R1", "J6")]) == 1
