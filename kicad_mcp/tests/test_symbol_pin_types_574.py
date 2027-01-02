"""Pin types of generated symbols: what ERC can and cannot see depends on them (#574)."""

from __future__ import annotations

import json
import random
import re
import typing
from pathlib import Path

import pytest
from silkrein.parts.corpus import score
from silkrein.parts.extraction.models import Pin
from silkrein.parts.symbols import PinSpec, electrical_type, natural_pin_key, normalize_function
from silkrein.parts.symbols.banking import classify_bank, lay_out_banked
from silkrein.parts.symbols.layout import PinElectricalType, lay_out, lay_out_units, with_types
from silkrein.parts.symbols.pin_functions import (
    FUNCTION_ALIASES,
    FUNCTION_TO_ELECTRICAL,
    is_exposed_pad_name,
    is_known_function,
    is_open_collector_family,
    misread_rail,
    part_names,
    settle_vocabulary,
)

_SCHEMA = Path(__file__).parent / "datasets/phase_10b/schema/groundtruth.schema.json"


def _words(node: object) -> set[str]:
    """Every word of a schema enum that lists pin functions."""
    if isinstance(node, dict):
        enum = node.get("enum")
        own = set(enum) if isinstance(enum, list) and "power_in" in enum else set()
        return own.union(*(_words(v) for v in node.values()))
    if isinstance(node, list):
        return set().union(*(_words(v) for v in node))
    return set()


# --- vocabulary -----------------------------------------------------------------


def test_every_function_word_in_use_is_known():
    """The model's prompt text, the ground-truth schema and the scorer all name
    functions; one of them unknown here would silently become 'unclassified'."""
    schema = _words(json.loads(_SCHEMA.read_text(encoding="utf-8")))
    assert "digital_io" in schema
    scorer = {w for k, v in score._ACCEPTED_AS.items() for w in (k, *v)}
    described = Pin.model_fields["function"].description or ""
    model = set(re.findall(r"'([a-z_]+)'", described))
    assert {"digital_in", "open_drain", "unclassified"} <= model
    unknown = {w for w in schema | scorer | model if not is_known_function(w)}
    assert not unknown


def test_aliases_lead_to_canonical_words():
    assert set(FUNCTION_ALIASES.values()) <= set(FUNCTION_TO_ELECTRICAL)
    assert not set(FUNCTION_ALIASES) & set(FUNCTION_TO_ELECTRICAL)
    assert set(FUNCTION_TO_ELECTRICAL.values()) <= set(typing.get_args(PinElectricalType))
    assert normalize_function("Open-Drain") == "open_drain"
    assert normalize_function("digital_output") == "digital_out"
    assert normalize_function("nonsense") == normalize_function(None) == "unclassified"


def test_digital_io_means_both_ways_once_a_part_states_directions():
    assert settle_vocabulary(["digital_io", "analog_io"]) == ["digital_io", "analog_io"]
    assert settle_vocabulary(["digital_io", "digital_in"]) == ["bidirectional", "digital_in"]
    old = with_types([PinSpec("1", "MISO", "digital_io"), PinSpec("2", "MOSI", "digital_io")])
    assert [p.electrical_type for p in old] == ["output", "input"]
    new = with_types([PinSpec("1", "MISO", "digital_io"), PinSpec("2", "MOSI", "digital_in")])
    assert [p.electrical_type for p in new] == ["bidirectional", "input"]


def test_analog_io_on_both_ends_is_a_switch_once_a_part_states_directions():
    names = ["IN1", "OUT1", "CONTROL1", "FB"]
    words = ["analog_io", "analog_io", "digital_in", "analog_io"]
    assert settle_vocabulary(words, names) == ["passive", "passive", "digital_in", "analog_io"]
    # an old reading of an op-amp has no other word, and a driver has one end only
    old = ["analog_io", "analog_io", "power_in", "analog_io"]
    assert settle_vocabulary(old, names) == old
    bridge = ["digital_in", "analog_io", "digital_in", "analog_io"]
    assert settle_vocabulary(bridge, names) == bridge


# --- one pin --------------------------------------------------------------------


@pytest.mark.parametrize(
    "function, expected",
    [
        ("digital_in", "input"),
        ("digital_out", "output"),
        ("open_drain", "open_collector"),
        ("open_emitter", "open_emitter"),
        ("tri_state", "tri_state"),
        ("analog_in", "input"),
        ("analog_out", "output"),
        ("clock_out", "output"),
        ("reset_out", "output"),
        ("bidirectional", "bidirectional"),
        ("power_out", "power_out"),
        ("exposed_pad", "passive"),
    ],
)
def test_a_stated_direction_beats_the_name(function: str, expected: str):
    # Names that would say something else.
    for name in ("MISO", "VDD", "RESET", "SDA", "GND"):
        assert electrical_type(name, function, [name, "GND", "VDD"]) == expected


@pytest.mark.parametrize("name", [
    "SMB_ALRT", "SMB_ALERT", "SMBALERT", "SMBALERT#", "~{SMBALERT}", "nSMBALERT", "SMBALERT_N",
    "SMBALERTB", "SMBALERTA", "SMBALERT1", "SMB_ALERT_B",
    "PMB_ALERT", "PMBUS_ALERT", "ALERT/SMBALERT"])
def test_an_smbus_alert_only_pulls_down(name):
    """#805: the bus makes the line a wired AND, whatever the datasheet's "O" says."""
    for function in ("digital_out", "analog_out", "open_drain", "digital_io", "unclassified"):
        assert electrical_type(name, function, [name, "SDA", "GND"]) == "open_collector"
    # The host's side of the line, and a pin the datasheet says goes both ways.
    assert electrical_type(name, "digital_in", [name, "SDA", "GND"]) == "input"
    assert electrical_type(name, "bidirectional", [name, "SDA", "GND"]) == "bidirectional"


@pytest.mark.parametrize("name", ["ALERT", "ALERT/RDY", "GPIO3/SMBALERT", "INT", "PG", "SMB_DATA"])
def test_another_name_does_not_correct_a_stated_output(name):
    assert electrical_type(name, "digital_out", [name, "SDA", "GND"]) == "output"


@pytest.mark.parametrize("name, expected", [
    ("RESET#", "input"), ("CS#", "input"), ("OE#", "input"), ("WP#/HOLD#", "input"),
    ("RST #", "input"), ("INT#", "open_collector"), ("ALERT#", "open_collector"),
    ("PG#", "open_collector"), ("INT#/GPIO3", "open_collector"), ("Q#", "output"),
    ("DQS#", "bidirectional")])
def test_a_trailing_hash_marks_active_low_and_nothing_else(name, expected):
    """#809: ``RST#`` is the pin other datasheets draw as RST with a bar."""
    others = ("SDA", "SCL", "D0", "VDD", "GND")
    barred = "/".join(f"~{{{s.rstrip('# ')}}}" for s in name.split("/"))
    for function in ("unclassified", "digital_io"):
        assert electrical_type(name, function, (*others, name)) == expected
        assert electrical_type(barred, function, (*others, barred)) == expected
        banks = [classify_bank(PinSpec("1", n, function), others).bank for n in (name, barred)]
        assert banks[0] == banks[1]
    # The mark says nothing about who drives the pin: a stated direction still wins.
    assert electrical_type(name, "digital_in", (*others, name)) == "input"


@pytest.mark.parametrize("name, bank", [
    ("RESET#", "control"), ("V_{DD}", "power"), ("V_{SS}", "ground")])
def test_the_bank_reads_a_name_without_its_markup(name, bank):
    assert classify_bank(PinSpec("1", name, "unclassified")).bank == bank


def test_a_supervisor_with_a_hash_drives_its_reset():
    names = ("RESET#", "VDD", "GND")
    assert electrical_type("RESET#", "reset", names) == "output"


SWITCHER = ("VIN", "GND", "SW", "FB", "EN", "BST")
LDO = ("IN", "GND", "EN", "NR", "OUT")


@pytest.mark.parametrize(
    "name, function, others, expected",
    [
        # a rail's name plus what is done with it is no supply
        ("VBUS_DET", "digital_io", ("VDD", "GND", "CC1", "CC2"), "input"),
        ("VCCSEL", "unclassified", ("VCC", "GND"), "input"),
        ("VOUT_SNS", "unclassified", SWITCHER, "input"),
        ("VDD", "unclassified", ("VDD", "GND"), "power_in"),
        ("DVDD_IO", "unclassified", ("GND",), "power_in"),
        # the same name on two kinds of part
        ("OUT", "unclassified", LDO, "power_out"),
        ("OUT", "digital_io", ("IN", "GND", "VCC"), "output"),
        ("SW", "analog_io", SWITCHER, "power_out"),
        ("PH1", "digital_io", ("PH0", "PH1", "PA0", "PA1", "VDD", "VSS"), "bidirectional"),
        ("SS", "analog_io", SWITCHER, "passive"),
        ("SS", "digital_io", ("SCK", "MOSI", "MISO", "VDD", "GND"), "input"),
        ("B", "analog_io", ("B", "C", "E"), "input"),
        ("G", "unclassified", ("G", "D", "S"), "input"),
        ("K", "unclassified", ("A", "K"), "passive"),
        ("A", "digital_io", ("A", "B", "Y", "VCC", "GND"), "input"),
        # drivers
        ("RESET", "reset", ("RESET", "VDD", "GND"), "output"),
        ("RESET", "reset", ("RESET", "VDD", "GND", "PA0", "PA1"), "input"),
        ("CLK32K_OUT", "clock", ("VDD", "GND", "SDA"), "output"),
        ("INT", "digital_io", ("SDA", "SCL", "VDD", "GND"), "open_collector"),
        ("PG", "digital_io", SWITCHER, "open_collector"),
        ("FB", "analog_io", SWITCHER, "input"),
        # unused pins
        ("NC", "unclassified", ("VDD",), "no_connect"),
        ("DNC", "unclassified", ("VDD",), "no_connect"),
        ("RSVD", "nc", ("VDD",), "passive"),
        ("RSVD", "reserved", ("VDD",), "passive"),
        ("RSVD", "digital_io", ("VDD",), "passive"),
        ("NC", "power_in", ("VDD",), "power_in"),
        ("FROB", "unclassified", ("VDD",), "passive"),
    ],
)
def test_coarse_functions_take_the_type_from_name_and_neighbours(name, function, others, expected):
    assert electrical_type(name, function, (*others, name)) == expected


#: TPS61088, a boost with both MOSFETs inside; its datasheet labels SW an input (#811).
BOOST = ("VCC", "EN", "FSW", "SW", "BOOT", "VIN", "SS", "MODE", "VOUT", "FB", "COMP", "ILIM",
         "AGND", "PGND")


@pytest.mark.parametrize("function", [
    "digital_in", "analog_in", "power_in", "power_out", "digital_out", "analog_out",
    "bidirectional", "digital_io", "analog_io", "open_drain", "unclassified", None])
@pytest.mark.parametrize(("name", "others"), [
    ("SW", BOOST), ("SW", SWITCHER), ("PH", ("BOOT", "VIN", "EN", "SS", "VSENSE", "COMP", "GND")),
    ("LX2", ("VIN", "GND", "LX1", "FB", "EN")), ("SW1", ("BTST1", "VBUS", "GND", "SYS", "SW2")),
    ("SW", ("VIN", "GND", "NFB", "SHDN"))])
def test_the_switch_pin_of_a_converter_is_a_power_output(name, others, function):
    """#1361, the owner's decision of 2027-01-02: whatever the datasheet's column says."""
    assert electrical_type(name, function, (*others, name)) == "power_out"


@pytest.mark.parametrize(("name", "others"), [
    ("PH", ("EN", "GND", "OUT1", "OUT2", "SLEEP", "VCC", "VM")),            # DRV8838, a bridge
    ("PHASE", ("CP1", "CP2", "ENABLE", "GND", "OUT+", "OUT-", "VBB", "VCP", "VREG")),  # DRV8800
    ("SW1", ("IN", "OUT", "SW2", "SW3", "GND", "VCC")),                     # MC12080, a prescaler
    ("SW1", ("CS1", "CS2", "SCL", "SDA", "GND", "PVCC", "SW2")),            # an LED matrix
    ("SW", ("AVDD", "CE", "CPOUT", "LE", "MUXOUT", "RSET", "VCOM", "AGND")),        # ADF4351
    # controllers: the transistors, and so the driver of the net, are other parts
    ("SW", ("BOOT", "COMP", "EN", "FB", "HDRV", "LDRV", "PGND", "VCC", "VIN")),     # TPS43060
    ("PHASE", ("BOOT", "COMP", "FB", "GND", "LGATE", "UGATE", "VCC")),              # L6727
    # other pins of a converter that carry the word
    ("SW_EN", SWITCHER), ("FSW", BOOST)])
def test_a_pin_named_like_a_switch_node_elsewhere_keeps_what_was_read(name, others):
    assert electrical_type(name, "digital_in", (*others, name)) == "input"


@pytest.mark.parametrize("function", ["nc", "ground", "exposed_pad"])
def test_a_switch_pin_read_as_no_signal_at_all_is_left_to_the_reader(function):
    assert electrical_type("SW", function, BOOST) != "power_out"


@pytest.mark.parametrize(
    "part, only_pulls_down",
    [
        ("LM393DR", True),
        ("LM339", True),
        ("LM311D", True),
        ("LMV331IDBVR", True),
        ("SN74LS07N", True),
        ("74LVC1G07GW", True),
        ("LM358", False),
        ("TLV3501AID", False),
        ("SN74HC04D", False),
        ("SN74HC17D", False),
        ("SN74AHCV17A", False),
        ("74HC138", False),
        ("LM3914N", False),
        ("LM2596S-ADJ", False),
        ("", False),
    ],
)
def test_open_collector_families(part: str, only_pulls_down: bool):
    assert is_open_collector_family(part) is only_pulls_down


H_BRIDGE = ("GND", "IN1", "IN2", "VREF", "VM", "OUT1", "OUT2")
SWITCH_PARTS = {
    "CD4051": ("X0", "X1", "X2", "X3", "X", "INH", "A", "B", "VEE", "VSS", "VDD"),
    "74HC4051": ("Y0", "Y1", "Y2", "Y3", "Z", "S0", "S1", "VEE", "GND", "VCC"),
    "TS5A23157": ("IN1", "NO1", "GND", "NC1", "COM1", "COM2", "VCC"),
    "DG408": ("A0", "A1", "S1", "S2", "S8", "D", "V+", "V-", "GND"),
    "74HC4066": ("1Y", "1Z", "2Y", "2Z", "1E", "GND", "VCC"),
}


@pytest.mark.parametrize(
    "name, function, others, expected",
    [
        # a supply input that only sounds like a regulator's output
        ("PVCC", "unclassified", ("AVCC", "GND", "SDZ"), "power_in"),
        ("VREGIN", "unclassified", ("VDD", "GND", "D+", "D-"), "power_in"),
        ("VL", "unclassified", ("V+", "V-", "GND", "IN1"), "power_in"),
        ("VL", "unclassified", SWITCHER, "power_out"),
        ("INTVCC", "unclassified", SWITCHER, "power_out"),
        ("VREG", "unclassified", ("VM", "GND"), "power_out"),
        # an H-bridge is no dual regulator
        ("IN1", "unclassified", H_BRIDGE, "input"),
        ("OUT1", "unclassified", H_BRIDGE, "output"),
        ("IN1", "unclassified", ("IN1", "IN2", "GND", "OUT1", "OUT2", "EN"), "power_in"),
        # RT is a timing resistor, RTS is driven
        ("RTS", "digital_io", ("TXD", "RXD", "VCC", "GND"), "output"),
        ("RT/CLK", "analog_io", SWITCHER, "passive"),
        # the contacts of a multiplexer, whatever the vendor calls them
        *((n, "analog_io", SWITCH_PARTS["74HC4051"], "passive") for n in ("Y0", "Y3", "Z")),
        *((n, "analog_io", SWITCH_PARTS["TS5A23157"], "passive") for n in ("COM1", "NO1", "NC1")),
        *((n, "analog_io", SWITCH_PARTS["DG408"], "passive") for n in ("S1", "S8", "D")),
        *((n, "analog_io", SWITCH_PARTS["74HC4066"], "passive") for n in ("1Y", "1Z")),
        ("COM1", "unclassified", SWITCH_PARTS["TS5A23157"], "passive"),
        *((n, f, SWITCH_PARTS["CD4051"], "passive")
          for n in ("X0", "X2", "X") for f in ("analog_io", "digital_io", "unclassified")),
        ("X2", "analog_io", ("X1", "SCL", "SDA", "VBAT", "GND", "VCC"), "output"),
        ("X2", "analog_io", ("X1", "Y1", "Y2", "Z", "+VS", "-VS", "W"), "passive"),
        ("CH 0 IN/OUT", "analog_io", ("COM OUT/IN", "A", "VDD", "VSS"), "passive"),
        ("COM OUT/IN", "unclassified", ("CH 0 IN/OUT", "A", "VDD", "VSS"), "passive"),
        ("IN1/OUT8", "digital_io", ("VDD", "GND"), "bidirectional"),
        ("Y0", "digital_io", SWITCH_PARTS["74HC4051"], "passive"),
        ("S0", "digital_io", SWITCH_PARTS["74HC4051"], "input"),
        ("Y0", "digital_io", ("A0", "A1", "Y1", "GND", "VCC"), "output"),
        ("COM1", "digital_io", ("SEG1", "SEG2", "VLCD", "VSS"), "output"),
        ("IN+", "analog_io", ("IN-", "OUT", "V+", "V-"), "input"),
    ],
)
def test_a_name_is_read_among_its_neighbours(name, function, others, expected):
    assert electrical_type(name, function, (*others, name)) == expected


@pytest.mark.parametrize(
    "pins, inputs",
    [
        ("G D S", "G"),
        ("G S D TAB", "G"),
        ("GATE DRAIN SOURCE EP", "GATE"),
        ("Gate Collector Emitter", "Gate"),
        ("G C E", "G"),
        ("Gate(G) Collector(C) Emitter(E)", "Gate(G)"),
        ("B C E", "B"),
        ("E1 B1 C2 E2 B2 C1", "B1 B2"),
        ("S1 G1 S2 G2 D2 D2 D1 D1", "G1 G2"),
        ("1S 1G 2S 2G 2D 1D", "1G 2G"),
        ("SN GN SP GP DP DN", "GN GP"),
        ("K A G", "G"),
        ("MT1 MT2 G", "G"),
        ("A1 A2 G", "G"),
        ("T1 T2 G", "G"),
        ("S S S G D D 7 8", "G"),
        # nothing here is a gate or a base
        ("A K", ""),
        ("A1 A2 C", ""),
        ("Anode Cathode Collector Emitter", ""),
        ("A K NC C E B", "B"),
        ("A K MT1 SUB MT2", ""),
        ("A C B", ""),
        ("A C B D E", ""),
    ],
)
@pytest.mark.parametrize("function", ["passive", "unclassified", "analog_io"])
def test_only_a_gate_or_a_base_is_an_input(pins: str, inputs: str, function: str):
    names = pins.split()
    got = {n for n in names if electrical_type(n, function, names) == "input"}
    assert got == set(inputs.split())


def test_an_unused_pin_of_a_transistor_is_not_connected():
    names = ["G", "D", "S", "NC"]
    assert electrical_type("NC", "unclassified", names) == "no_connect"
    assert electrical_type("NC", "passive", names) == "passive"


@pytest.mark.parametrize(
    "names",
    [
        ("A", "B", "Y", "VCC", "GND"),
        ("G", "S", "D", "FAULT"),
        ("A", "G", *(f"P{i}" for i in range(4))),
        ("EN", "CP", "BP", "A", "K"),
    ],
)
def test_one_pin_that_is_no_terminal_makes_the_part_no_transistor(names):
    assert not part_names(names).discrete


# --- a whole part ---------------------------------------------------------------


def _types(layout) -> dict[str, str]:
    return {p.number: p.electrical_type for p in layout.pins}


def _regulator(*outputs: tuple[str, str, str]) -> list[PinSpec]:
    return [
        PinSpec("1", "VIN", "power_in"),
        PinSpec("2", "GND", "ground"),
        *(PinSpec(*o) for o in outputs),
    ]


@pytest.mark.parametrize(
    "lay",
    [lay_out, lambda p: lay_out(p, directed=True), lambda p: lay_out_banked(p)[0]],
    ids=["plain", "directed", "banked"],
)
def test_pins_of_one_name_have_one_driver_in_every_layout(lay):
    got = _types(
        lay(
            _regulator(
                ("10", "VOUT", "power_out"),
                ("9", "VOUT", "power_out"),
                ("4", "SW", "digital_out"),
                ("5", "SW", "digital_out"),
                ("6", "SW", "digital_out"),
            )
        )
    )
    assert (got["9"], got["10"]) == ("power_out", "passive")
    assert (got["4"], got["5"], got["6"]) == ("power_out", "passive", "passive")


@pytest.mark.parametrize(("names", "kind"), [
    (["+", "-"], "passive"), (["+", "~", "-", "~"], "passive"),
    (["+", "AC1", "-", "AC2"], "passive"),
    (["~", "+", "-", "V+", "V-"], "input"), (["OUT", "+", "-", "VCC", "GND"], "input")])
@pytest.mark.parametrize("function", ["analog_io", "unclassified"])
def test_plus_and_minus_are_inputs_of_an_amplifier_only(names, kind, function):
    """A bridge's and an LED's are its ends: as inputs they wait for a driver."""
    pins = [PinSpec(str(i), name, function) for i, name in enumerate(names)]
    typed = {p.name: p.electrical_type for p in with_types(pins)}
    assert typed["+"] == typed["-"] == kind


@pytest.mark.parametrize(("name", "function", "said"), [
    ("VCC", "nc", "supply"), ("VDD", "passive", "supply"), ("GND", "digital_in", "ground"),
    ("GND", "passive", "ground"), ("VCC", "power_in", None), ("GND", "ground", None),
    ("SDA", "nc", None), ("VOUT", "power_out", None)])
def test_a_rail_that_was_read_as_something_else(name, function, said):
    assert misread_rail(name, function, [name, "SDA", "SCL"]) == said


@pytest.mark.parametrize(("name", "is_one"), [
    ("MB", True), ("mb", True), ("Mounting base", True), ("mounting_base", True),
    ("EP", True), ("MBR", False), ("COMB", False)])
def test_the_mounting_base_is_an_exposed_pad(name, is_one):
    assert is_exposed_pad_name(name) is is_one


def test_two_rails_are_two_drivers():
    """VOUT1 and VOUT2 used to be one group, so shorting them was not reported."""
    pins = _regulator(("3", "VOUT1", "power_out"), ("4", "VOUT2", "power_out"))
    for layout in (lay_out(pins), lay_out_banked(pins)[0]):
        got = _types(layout)
        assert (got["3"], got["4"]) == ("power_out", "power_out")


def test_one_driver_across_units():
    units = lay_out_units(
        [
            [PinSpec("1", "OUT", "power_out"), PinSpec("2", "IN", "power_in")],
            [PinSpec("3", "OUT", "power_out"), PinSpec("4", "GND", "ground")],
        ]
    )
    got = _types(units[0]) | _types(units[1])
    assert (got["1"], got["3"]) == ("power_out", "passive")


def test_natural_pin_key_orders_any_mix():
    """'EP' beside '1' raised TypeError: int against str."""
    mixed = ["EP", "10", "A2", "2", "A10", "1", "0", "TAB", "3A", "", "A1"]
    ordered = ["", "0", "1", "2", "3A", "10", "A1", "A2", "A10", "EP", "TAB"]
    for seed in range(5):
        shuffled = random.Random(seed).sample(mixed, len(mixed))
        assert sorted(shuffled, key=natural_pin_key) == ordered
