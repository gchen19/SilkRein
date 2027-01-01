"""#1284: a converter's output capacitor sits where its rail is made."""

from __future__ import annotations

import pytest
from silkrein.layout.authoring.pcb.floorplan.intents import Netlist, switch_nodes

from tests.test_filtered_supply_1278 import links
from tests.test_floorplan_tune_1192 import board, chip, two

LDO = chip("U3", "5V:power_in:VIN", "GND:power_in:GND", "3V3:power_out:VOUT")
MCU = chip("U1", "3V3:power_in:VDD", "GND:power_in:VSS", "SDA", "SCL")
COIL = two("L1", "SW", "VOUT", "1uH")
SECOND = chip("U4", "3V3:power_in:VIN", "GND:power_in:GND", "1V8:power_out:VOUT")
CORE = chip("U6", "1V8:power_in:VDD", "GND:power_in:VSS", "A", "B")


def at(got, ref):
    return {pin for part, pin, _ in got if part == ref}


def cap(ref, rail, value):
    return two(ref, rail, "GND", value)


def buck(sense, supply="VIN"):
    """A converter whose symbol is a header strip: no pin of it has a name or a type."""
    return chip("U2", supply, "GND", "SW", sense, footprint="QFN-32")


@pytest.mark.parametrize("out", ["VOUT", "/VOUT", "5V"])
@pytest.mark.parametrize("name", ["", ":passive:Pin_4", "::~"])
def test_the_output_capacitor_is_at_the_coil_and_not_at_a_sense_pin_without_a_name(out, name):
    coil = two("L1", "SW", out, "1uH")
    got = links(buck(out + name), coil, cap("C1", "VIN", "10uF"), cap("C2", out, "22uF"))
    assert at(got, "C2") == {"L1.2"}
    assert at(got, "C1") == {"U2.1"}


def test_each_coil_of_one_converter_has_the_capacitor_of_its_own_rail():
    both = chip("U2", "VIN", "GND", "SW1", "VOUT1", "SW2", "VOUT2", footprint="QFN-32")
    coils = two("L1", "SW1", "VOUT1", "4.7uH"), two("L2", "SW2", "VOUT2", "4.7uH")
    got = links(both, *coils, cap("C1", "VOUT1", "22uF"), cap("C2", "VOUT2", "22uF"))
    assert (at(got, "C1"), at(got, "C2")) == ({"L1.2"}, {"L2.2"})


def test_a_boost_converters_input_is_still_its_input():
    """The coil starts at the chip's own supply."""
    boost = chip("U2", "VBAT", "GND", "SW", "FB", footprint="SOT-23-5")
    coil = two("L1", "SW", "VBAT", "4.7uH")
    got = links(boost, coil, cap("C1", "VBAT", "10uF"))
    assert at(got, "C1") == {"U2.1"}


def test_a_supply_pin_that_is_typed_as_one_measures_nothing():
    got = links(buck("VOUT:power_in"), COIL, cap("C2", "VOUT", "22uF"))
    assert at(got, "C2") == {"U2.4"}


def test_a_chip_with_no_other_supply_does_not_sense_its_output():
    """A boost converter run from a net another one calls its output."""
    boost = chip("U2", "VOUT", "GND", "SW", "FB", footprint="SOT-23-5")
    got = links(boost, two("L1", "SW", "VOUT", "4.7uH"), cap("C1", "VOUT", "10uF"))
    assert at(got, "C1") == {"U2.1"}


def test_the_input_of_a_second_converter_is_no_sense_pin_whatever_its_rail_is_called():
    """Its own coil ends on another rail. Its enable pin is at the input of the first one."""
    first = chip("U1", "VIN:power_in:VIN", "GND", "SW1:output:SW", "FB", footprint="SOT-23-5")
    second = chip("U2", "VOUT", "GND", "SW2", "3V3", "VIN", footprint="QFN-32")
    coils = two("L1", "SW1", "VOUT", "4.7uH"), two("L2", "SW2", "3V3", "4.7uH")
    got = links(first, second, *coils, cap("C2", "VOUT", "10uF"), cap("C3", "VOUT", "22uF"))
    assert (at(got, "C2"), at(got, "C3")) == ({"U2.1"}, {"L1.2"})


def test_a_boost_converter_run_from_a_net_called_an_output_keeps_the_bulk_at_its_pin():
    plug = chip("J1", "VOUT_5V", "GND", footprint="Screw")
    boost = chip("U1", "VOUT_5V", "GND", "SW", "12V", footprint="SOT-23-5")
    caps = cap("C1", "VOUT_5V", "22uF"), cap("C2", "VOUT_5V", "10uF")
    got = links(plug, boost, two("L1", "SW", "VOUT_5V", "4.7uH"), *caps)
    assert (at(got, "C1"), at(got, "C2")) == ({"J1.1"}, {"U1.1"})


@pytest.mark.parametrize("ref", ["FB9", "F9", "D9"])
def test_the_output_pin_of_a_synchronous_boost_keeps_its_capacitor(ref):
    """What is behind it, or a diode from another supply, does not make its rail."""
    boost = chip("U1", "VBAT", "GND", "SW", "VOUT", "FB", footprint="QFN-32")
    beside = two(ref, "VOUT", "5V")
    got = links(boost, two("L1", "VBAT", "SW", "2.2uH"), beside, cap("C2", "VOUT", "22uF"))
    assert at(got, "C2") == {"U1.4"}


def test_a_switch_node_on_many_pins_of_one_chip_is_one():
    wide = chip("U2", "VIN", "GND", *["SW"] * 14, footprint="CFP-44")
    parts = wide, COIL, cap("C2", "VOUT", "47uF")
    assert switch_nodes(Netlist(board(*parts))) == ["SW"]
    assert at(links(*parts), "C2") == {"L1.2"}


@pytest.mark.parametrize("net", ["CORE", "DC_IN"])
def test_another_net_on_many_pins_is_no_switch_node(net):
    """The core supply of a large processor, or an input with a filter coil."""
    big = chip("U1", *[net] * 14, "GND", footprint="BGA")
    assert switch_nodes(Netlist(board(big, two("L1", "SW", net, "1uH")))) == []


def test_the_only_bulk_is_at_the_regulator_that_makes_the_rail():
    got = links(LDO, MCU, cap("C1", "3V3", "10uF"), cap("C2", "3V3", "100nF"))
    assert at(got, "C1") == {"U3.3"} and at(got, "C2") == {"U1.1"}


def test_the_largest_is_at_the_regulator_and_the_smaller_one_at_the_chip_it_feeds():
    got = links(LDO, MCU, cap("C1", "3V3", "4.7uF"), cap("C2", "3V3", "22uF"))
    assert at(got, "C2") == {"U3.3"} and at(got, "C1") == {"U1.1"}


def test_a_regulator_behind_another_has_the_largest_of_the_small_ones():
    """10 uF at the first one's output; 1 uF and not 100 nF at the second one's input."""
    caps = cap("C1", "3V3", "10uF"), cap("C2", "3V3", "100nF"), cap("C3", "3V3", "1uF")
    got = links(LDO, SECOND, MCU, CORE, *caps)
    assert [at(got, c) for c in ("C1", "C2", "C3")] == [{"U3.3"}, {"U1.1"}, {"U4.1"}]


def test_a_regulator_served_that_way_gets_no_second_one_before_a_processors_next_pin():
    big = chip("U1", "3V3:power_in:VDD", "3V3:power_in:VDDA", "GND:power_in:VSS", "SDA")
    small = [cap(f"C{n}", "3V3", "100nF") for n in (2, 3)]
    got = links(LDO, SECOND, big, CORE, cap("C1", "3V3", "10uF"), *small, cap("C4", "3V3", "1uF"))
    assert at(got, "C4") == {"U4.1"} and at(got, "C2") | at(got, "C3") == {"U1.1", "U1.2"}


def test_with_too_few_small_ones_a_regulator_has_the_one_that_is_made_for_it():
    """A linear regulator asks for 1 uF at its input; 100 nF is a logic chip's."""
    other = chip("U5", "3V3:power_in:VDD", "GND:power_in:VSS", "A", "B")
    caps = cap("C2", "3V3", "100nF"), cap("C3", "3V3", "1uF")
    got = links(LDO, MCU, other, SECOND, CORE, cap("C1", "3V3", "10uF"), *caps)
    assert at(got, "C3") == {"U4.1"} and at(got, "C2") == {"U1.1"}


EFUSE = chip("U1", "12V:power_in:IN", "GND:power_in:GND", "VM:power_out:OUT", "EN")


def test_the_large_capacitors_are_at_the_modem_and_not_all_at_the_switch_before_it():
    modem = chip("U2", "VM:power_in:VBAT", "GND:power_in:GND", "TX", "RX")
    caps = [cap("C1", "VM", "10uF"), cap("C2", "VM", "100uF"), cap("C3", "VM", "100uF")]
    got = links(EFUSE, modem, *caps)
    assert at(got, "C2") | at(got, "C3") == {"U1.3", "U2.1"}


@pytest.mark.parametrize(
    ("before", "after"), [("12V", "VM"), ("VIN", "12V"), ("DC_IN", "24V"), ("5V", "VBAT")]
)
def test_the_only_large_one_is_at_the_motor_driver_and_not_at_the_efuse_before_it(before, after):
    """An eFuse makes no voltage and needs no capacitor to be stable; nor does a charger with a
    cell behind it. An input of no known voltage does not make it a regulator."""
    fuse = chip("U1", f"{before}:power_in:IN", "GND:power_in:GND", f"{after}:power_out:OUT", "EN")
    driver = chip("U2", f"{after}:power_in:VS", "GND:power_in:GND", "5VO:power_out:5VOUT", "STEP")
    got = links(fuse, driver, cap("C1", after, "100uF"), cap("C2", after, "100nF"))
    assert at(got, "C1") == {"U2.1"}


def test_a_load_switch_on_a_rail_named_by_its_voltage_regulates_nothing():
    switch = chip("U1", "5V:power_in:IN", "GND:power_in:GND", "5V_SW2:power_out:OUT", "EN")
    driver = chip("U2", "5V_SW2:power_in:VS", "GND:power_in:GND", "A1:power_out", "STEP")
    got = links(switch, driver, cap("C1", "5V_SW2", "100uF"), cap("C2", "5V_SW2", "100nF"))
    assert at(got, "C1") == {"U2.1"}


def test_a_linear_regulator_leaves_the_larger_of_the_rest_to_the_load():
    caps = cap("C1", "3V3", "10uF"), cap("C2", "3V3", "22uF"), cap("C3", "3V3", "47uF")
    got = links(LDO, MCU, *caps)
    assert (at(got, "C3"), at(got, "C2")) == ({"U3.3"}, {"U1.1"})


def test_a_buck_boost_converter_keeps_its_two_large_ones():
    converter = chip(
        "U2",
        "VBAT:power_in:VIN",
        "GND:power_in:GND",
        "LX1::L1",
        "LX2::L2",
        "3V3:power_out:VOUT",
        footprint="QFN-32",
    )
    coil = two("L1", "LX1", "LX2", "2.2uH")
    caps = [cap("C5", "3V3", "22uF"), cap("C6", "3V3", "22uF"), cap("C8", "3V3", "4.7uF")]
    got = links(converter, coil, MCU, *caps)
    assert at(got, "C5") == at(got, "C6") == {"U2.5"} and at(got, "C8") == {"U1.1"}


def test_an_output_that_the_spec_gave_its_capacitor_takes_no_second():
    caps = cap("C2", "3V3", "22uF"), cap("C3", "3V3", "10uF")
    got = links(LDO, SECOND, MCU, *caps, declared={"C2": "U3.3"})
    assert at(got, "C2") == {"U3.3"} and at(got, "C3") == {"U4.1"}


def test_the_only_small_one_is_the_processors_and_not_a_second_regulators():
    got = links(LDO, SECOND, MCU, CORE, cap("C1", "3V3", "10uF"), cap("C2", "3V3", "100nF"))
    assert at(got, "C1") == {"U3.3"} and at(got, "C2") == {"U1.1"}


def test_a_chip_with_its_regulator_pin_tied_to_the_rail_does_not_make_it():
    """A CH340 run from 3.3 V: its V3 pin is typed as an output."""
    usb = chip("U0", "3V3:power_in:VCC", "GND:power_in:GND", "3V3:power_out:V3", "DP", "DM")
    caps = cap("C1", "3V3", "10uF"), cap("C2", "3V3", "100nF"), cap("C3", "3V3", "100nF")
    got = links(usb, LDO, MCU, *caps)
    assert at(got, "C1") == {"U3.3"} and at(got, "C2") | at(got, "C3") == {"U0.1", "U1.1"}


def test_a_transceiver_with_an_output_for_itself_is_no_regulator():
    can = chip("U0", "5V:power_in:VCC", "GND:power_in:GND", "SPLIT:power_out:SPLIT", "TXD")
    user = chip("U5", "3V3:power_in:VDD", "GND:power_in:VSS", "A", "B")
    got = links(can, LDO, user, cap("C1", "5V", "1uF"), cap("C2", "5V", "100nF"))
    assert at(got, "C1") == {"U3.1"} and at(got, "C2") == {"U0.1"}


def test_a_switching_converter_has_the_larger_of_two_small_ones_before_a_linear_one():
    boost = chip("U4", "5V:power_in:VIN", "GND:power_in:GND", "SW:output:SW", "FB")
    coil = two("L1", "SW", "5V", "4.7uH")
    user = chip("U5", "3V3:power_in:VDD", "GND:power_in:VSS", "A", "B")
    got = links(LDO, boost, coil, user, cap("C1", "5V", "1uF"), cap("C2", "5V", "100nF"))
    assert at(got, "C1") == {"U4.1"} and at(got, "C2") == {"U3.1"}


def test_a_hub_that_makes_its_own_supply_has_the_bulk_at_the_output_pin():
    """FE1.1s: 5 V in, 3.3 V out at one pin, and in again at another."""
    hub = chip(
        "U1", "3V3:power_in:VD33", "VBUS_F:power_in:VDD5", "GND:power_in", "3V3:power_out:VD33_O"
    )
    assert at(links(hub, cap("C6", "3V3", "10uF")), "C6") == {"U1.4"}


BARE = chip("U1", "3V3", "GND", "SDA", "SCL")
OUT_CAPS = cap("C1", "3V3", "22uF"), cap("C2", "3V3", "100nF")


def test_a_sense_pin_takes_no_small_capacitor_from_a_processor():
    got = links(buck("3V3"), two("L1", "SW", "3V3", "4.7uH"), BARE, *OUT_CAPS)
    assert at(got, "C1") == {"L1.2"} and at(got, "C2") == {"U1.1"}


@pytest.mark.parametrize("second", ["3V3:input:SENSE", "3V3:passive:VOUT"])
def test_nor_does_the_sense_pin_or_second_output_of_a_linear_regulator(second):
    ldo = chip("U3", "5V:power_in:VIN", "GND:power_in:GND", "3V3:power_out:VOUT", second)
    got = links(ldo, BARE, *OUT_CAPS)
    assert at(got, "C1") == {"U3.3"} and at(got, "C2") == {"U1.1"}


def test_the_output_capacitor_is_at_the_coil_when_the_sense_pin_says_what_it_is():
    pins = "VIN:power_in:VIN", "GND:power_in:GND", "SW:output:SW", "3V3:input:VOS"
    plug = chip("J2", "3V3", "GND", footprint="Screw")
    got = links(chip("U2", *pins), two("L1", "SW", "3V3", "4.7uH"), plug, *OUT_CAPS)
    assert at(got, "C1") == {"L1.2"}


def test_the_only_output_capacitor_of_a_buck_is_at_its_coil_and_not_at_a_regulator_behind_it():
    pins = "12V:power_in:VIN", "GND:power_in:GND", "SW:output:SW", "FB:input:FB"
    coil = two("L1", "SW", "5V", "10uH")
    got = links(chip("U2", *pins), coil, LDO, MCU, cap("C1", "5V", "220uF"))
    assert at(got, "C1") == {"L1.2"}


@pytest.mark.parametrize(("value", "where"), [("100nF", "U3.3"), ("10uF", "U1.1")])
def test_an_output_is_served_by_a_declared_capacitor_only_if_it_is_a_large_one(value, where):
    caps = cap("C1", "3V3", "22uF"), cap("C2", "3V3", value)
    assert at(links(LDO, MCU, *caps, declared={"C2": "U3.3"}), "C1") == {where}


def test_a_boost_converter_that_makes_vbus_is_told_by_its_divider():
    boost = chip("U2", "3V3", "GND", "SW", "FB", "VBUS", footprint="QFN-32")
    divider = two("R1", "VBUS", "FB", "100k"), two("R2", "FB", "GND", "30k")
    plug = chip("J1", "3V3", "GND", footprint="Screw")
    caps = cap("C1", "3V3", "22uF"), cap("C2", "3V3", "10uF")
    got = links(plug, boost, two("L1", "SW", "3V3", "4.7uH"), *divider, *caps)
    assert at(got, "C2") == {"U2.1"} and at(got, "C1") == {"J1.1"}


def test_the_rest_of_the_small_ones_come_round_to_the_converter_again():
    boost = chip("U4", "5V:power_in:VIN", "GND:power_in:GND", "SW:output:SW", "FB")
    user = chip("U5", "5V:power_in:VDD", "GND:power_in:VSS", "A", "B")
    caps = [cap("C1", "5V", "1uF"), cap("C2", "5V", "100nF"), cap("C3", "5V", "100nF")]
    got = links(boost, two("L1", "SW", "5V", "4.7uH"), user, *caps)
    assert at(got, "C1") == {"U4.1"} and at(got, "C2") | at(got, "C3") == {"U4.1", "U5.1"}


def test_a_regulator_is_one_whatever_its_reference_is():
    ps = chip("PS1", "VIN:power_in:VI", "GND", "3V3:power_out:VO", symbol="Regulator_Linear:X")
    mcu = chip("U1", "3V3:power_in:VDD", "GND:power_in:VSS", "VCAP:power_out:VCAP", "SDA")
    assert at(links(ps, mcu, cap("C1", "3V3", "22uF")), "C1") == {"PS1.3"}


@pytest.mark.parametrize("pin", ["3V3", "3V3::VIN", "VBAT"])
def test_a_boost_converter_enabled_from_the_input_keeps_its_own_supply_pin(pin):
    """Its enable pin is at VIN, and behind a regulator its rail is made by that."""
    rail = pin.split(":")[0]
    boost = chip("U2", pin, "GND", "SW", "FB", "VIN", footprint="SOT-23-5")
    makes = chip("U3", "VIN:power_in:VIN", "GND:power_in:GND", "3V3:power_out:VOUT")
    caps = cap("C1", rail, "22uF"), cap("C2", rail, "10uF")
    got = links(boost, makes, two("L1", "SW", rail, "4.7uH"), *caps)
    both = at(got, "C1") | at(got, "C2")
    assert "U2.1" in both and "L1.2" not in both


@pytest.mark.parametrize("pin", ["3V3:power_in", "3V3::VIN"])
def test_a_pin_typed_or_named_as_a_supply_is_one(pin):
    boost = chip("U2", pin, "GND", "SW", "FB", "VIN", footprint="SOT-23-5")
    caps = cap("C1", "3V3", "22uF"), cap("C2", "3V3", "10uF")
    got = links(boost, two("L1", "SW", "3V3", "4.7uH"), *caps)
    assert at(got, "C1") == at(got, "C2") == {"U2.1"}


def test_the_only_output_capacitor_of_a_boost_converter_is_at_its_diode():
    boost = chip("U2", "5V:power_in:VIN", "GND:power_in:GND", "SW:output:SW", "FB:input:FB")
    around = two("L1", "5V", "SW", "22uH"), two("D1", "12V", "SW")
    driver = chip("U4", "12V:power_in:VS", "GND:power_in:GND", "5VO:power_out:5VOUT", "STEP")
    assert at(links(boost, *around, driver, cap("C1", "12V", "22uF")), "C1") == {"D1.1"}


def test_a_processors_own_core_supply_does_not_make_it_a_regulator_for_others():
    """RP2040: VREG_VOUT to its own DVDD pins."""
    core = "1V1:power_out:VREG_VOUT", "1V1:power_in:DVDD"
    big = chip("U0", "3V3:power_in:IOVDD", "GND:power_in:GND", *core)
    plug = chip("J1", "3V3", "GND", footprint="PinHeader")
    got = links(big, SECOND, CORE, plug, cap("C1", "3V3", "1uF"), cap("C2", "3V3", "100nF"))
    assert at(got, "C1") == {"U4.1"} and at(got, "C2") == {"U0.1"}


def test_nor_does_an_output_on_the_rail_it_takes_in():
    usb = chip("U0", "3V3:power_in:VCC", "GND:power_in:GND", "3V3:power_out:V3", "DP", "DM")
    got = links(usb, SECOND, CORE, cap("C1", "3V3", "1uF"), cap("C2", "3V3", "100nF"))
    assert at(got, "C1") == {"U4.1"} and at(got, "C2") == {"U0.1"}


def test_a_switching_converter_with_bulk_leaves_the_larger_small_one_to_a_linear_one():
    boost = chip("U4", "5V:power_in:VIN", "GND:power_in:GND", "SW:output:SW", "FB")
    coil = two("L1", "SW", "5V", "4.7uH")
    caps = [cap("C1", "5V", "10uF"), cap("C2", "5V", "1uF"), cap("C3", "5V", "100nF")]
    got = links(LDO, boost, coil, MCU, *caps)
    assert at(got, "C1") == {"U4.1"} and at(got, "C2") == {"U3.1"}


def test_a_small_output_capacitor_from_the_spec_is_not_doubled():
    caps = cap("C1", "3V3", "1uF"), cap("C2", "3V3", "100nF")
    got = links(LDO, MCU, *caps, declared={"C1": "U3.3"})
    assert at(got, "C2") == {"U1.1"}


def test_a_second_converter_and_a_processor_on_the_rail_do_not_make_it():
    """VCORE is no name of a supply, so without pin types it looks like a switch node."""
    first = chip("U1", "5V::VIN", "GND", "SW1::SW", "3V3::FB", footprint="SOT-23-5")
    second = chip("U2", "3V3::VIN", "GND", "SW2::SW", "VCORE::FB", footprint="SOT-23-5")
    soc = chip("U3", "3V3::VDDIO", "VCORE::CORE", "GND", "SDA")
    coils = two("L1", "SW1", "3V3", "4.7uH"), two("L2", "SW2", "VCORE", "1uH")
    caps = [cap("C1", "3V3", "22uF"), cap("C2", "3V3", "10uF"), cap("C3", "3V3", "100nF")]
    got = links(first, second, soc, *coils, *caps)
    where = [at(got, c) for c in ("C1", "C2", "C3")]
    assert {"U2.1"} in where and {"U3.1"} in where


def test_the_output_pin_of_a_boost_converter_keeps_its_capacitor_beside_a_fuse():
    boost = chip("U1", "VBAT::VIN", "GND", "SW::SW", "5V::VOUT", "FB::FB", footprint="QFN-32")
    fuse, plug = two("F1", "5V", "5V_USB"), chip("J1", "5V_USB", "GND", footprint="USB_C")
    got = links(boost, two("L1", "VBAT", "SW", "2.2uH"), fuse, plug, cap("C1", "5V", "22uF"))
    assert at(got, "C1") == {"U1.4"}


def test_the_coil_of_an_input_filter_makes_nothing():
    plug, clamp = chip("J1", "DC_IN", "GND", footprint="Screw"), two("D1", "DC_IN", "GND")
    ldo = chip("U3", "VIN_F:power_in:VIN", "GND:power_in:GND", "3V3:power_out:VOUT")
    coil = two("L1", "DC_IN", "VIN_F", "10uH")
    got = links(plug, clamp, coil, ldo, MCU, cap("C1", "VIN_F", "10uF"))
    assert at(got, "C1") == {"U3.1"}


def test_a_chip_that_makes_the_rail_it_uses_waits_for_the_next_with_its_second():
    usb = chip("U0", "3V3:power_in:VCC", "GND:power_in:GND", "3V3:power_out:V3", "DP", "DM")
    got = links(usb, MCU, cap("C1", "3V3", "10uF"), cap("C2", "3V3", "100nF"))
    assert at(got, "C1") == {"U0.3"} and at(got, "C2") == {"U1.1"}


def test_a_boost_converter_behind_a_buck_does_not_make_the_rail_it_runs_from():
    """Both their coils end on it, and the enable pin of the boost converter is at VIN."""
    buck_pins = "VIN:power_in:VIN", "GND:power_in:GND", "SW1:output:SW", "FB:input:FB"
    boost = chip("U2", "5V", "GND", "SW2", "FB2", "VIN", footprint="SOT-23-5")
    coils = two("L2", "SW2", "5V", "4.7uH"), two("L1", "SW1", "5V", "10uH")
    got = links(chip("U1", *buck_pins), boost, *coils, cap("C1", "5V", "22uF"))
    assert at(got, "C1") == {"U2.1"}
    got = links(
        chip("U1", *buck_pins), boost, *coils, cap("C1", "5V", "22uF"), cap("C2", "5V", "10uF")
    )
    assert at(got, "C1") == {"L1.2"} and at(got, "C2") == {"U2.1"}


def test_the_only_one_on_the_rail_is_the_regulators_if_it_is_1_uf():
    can = chip("U0", "5V:power_in:VCC", "GND:power_in:GND", "TXD", "RXD")
    assert at(links(can, LDO, MCU, cap("C1", "5V", "1uF")), "C1") == {"U3.1"}
    assert at(links(can, LDO, MCU, cap("C1", "5V", "100nF")), "C1") == {"U0.1"}


def test_a_regulator_inside_a_chip_that_feeds_its_own_capacitor_is_no_regulator_for_others():
    phy = chip("U0", "3V3:power_in:VDD", "GND:power_in:GND", "1V2:power_out:VDDCR", "TXP")
    caps = cap("C1", "3V3", "1uF"), cap("C2", "3V3", "100nF"), cap("C3", "1V2", "1uF")
    got = links(phy, SECOND, CORE, *caps)
    assert at(got, "C1") == {"U4.1"} and at(got, "C2") == {"U0.1"}


@pytest.mark.parametrize("value", ["22uF", "100nF"])
def test_a_resistor_declared_at_the_output_is_not_its_capacitor(value):
    bleeder = two("R1", "3V3", "GND", "10k")
    got = links(LDO, MCU, bleeder, cap("C1", "3V3", value), declared={"R1": "U3.3"})
    assert at(got, "C1") == at(links(LDO, MCU, cap("C1", "3V3", value)), "C1")
    assert value != "22uF" or at(got, "C1") == {"U3.3"}
