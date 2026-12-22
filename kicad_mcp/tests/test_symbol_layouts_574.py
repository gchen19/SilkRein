"""How generated symbols are drawn: converters by role, op-amps as KiCad's (#574)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from silkroute.parts.extraction.symbol_build import build_symbol_from_extraction
from silkroute.parts.symbols import (
    PinSpec,
    infer_unit_partition,
    is_converter,
    plan_units,
    read_symbol_pins,
)
from silkroute.parts.symbols.layout import SymbolLayout, lay_out
from silkroute.parts.symbols.role_layout import lay_out_by_role

from tests.test_symbol_pads_574 import BUCK, DUAL_OPAMP, MCU, part

GRID = 2.54


def specs(pins) -> list[PinSpec]:
    return [PinSpec(str(i), n, f) for i, (n, f) in enumerate(pins, 1)]


def sides(layout: SymbolLayout) -> dict[str, list[str]]:
    """Pin names per side, top to bottom or left to right."""
    out = {}
    for s in "LRTB":
        pins = [p for p in layout.pins if p.side == s]
        out[s] = [p.name for p in sorted(pins, key=lambda p: -p.y if s in "LR" else p.x)]
    return out


def name_overlaps(layout: SymbolLayout) -> list[tuple[str, str]]:
    """Pairs of pin names drawn across one another inside the body."""
    w, h, off = layout.body_half_width, layout.body_half_height, 0.508
    boxes = []
    for p in layout.pins:
        n, half = float(len(p.name)), 0.635
        boxes.append(
            (
                p.name,
                {
                    "L": (-w + off, p.y - half, -w + off + n, p.y + half),
                    "R": (w - off - n, p.y - half, w - off, p.y + half),
                    "T": (p.x - half, h - off - n, p.x + half, h - off),
                    "B": (p.x - half, -h + off, p.x + half, -h + off + n),
                }[p.side],
            )
        )
    return [
        (a, b)
        for i, (a, x) in enumerate(boxes)
        for b, y in boxes[:i]
        if min(x[2], y[2]) - max(x[0], y[0]) > 0.15 and min(x[3], y[3]) - max(x[1], y[1]) > 0.15
    ]


def assert_drawable(layout: SymbolLayout) -> None:
    for p in layout.pins:
        for v in (p.x / GRID, p.y / GRID):
            assert abs(v - round(v)) < 1e-6, f"{p.name} is off the 2.54 mm grid"
    assert name_overlaps(layout) == []
    assert len({(p.x, p.y) for p in layout.pins}) == len(layout.pins)


# --- converters -----------------------------------------------------------------


def test_a_buck_reads_left_to_right():
    layout, report = lay_out_by_role([*specs(BUCK), PinSpec("9", "EP", "exposed_pad")])
    assert sides(layout) == {
        "L": ["VIN", "EN", "SS", "COMP"],
        "R": ["BOOT", "PH", "VSENSE"],
        "T": [],
        "B": ["GND", "EP"],
    }
    assert_drawable(layout)
    assert report.counts == {
        "bst": 1,
        "comp": 1,
        "en": 1,
        "ep": 1,
        "fb": 1,
        "gnd": 1,
        "ss": 1,
        "sw": 1,
        "vin": 1,
    }
    y = {p.name: p.y for p in layout.pins}
    assert y["VIN"] - y["EN"] == pytest.approx(2 * GRID), "a gap between groups"
    assert y["BOOT"] - y["PH"] == pytest.approx(GRID), "none inside one"
    assert y["VIN"] == y["BOOT"], "both sides start level"


def test_two_outputs_stay_apart():
    pins = specs(
        [
            ("VIN", "power_in"),
            ("GND", "ground"),
            ("EN", "enable"),
            ("SW1", "power_out"),
            ("SW2", "power_out"),
            ("FB1", "analog_io"),
            ("FB2", "analog_io"),
            ("BST1", "analog_io"),
            ("BST2", "analog_io"),
            ("FROB", "unclassified"),
        ]
    )
    layout, report = lay_out_by_role(pins)
    assert sides(layout)["R"][:6] == ["BST1", "SW1", "FB1", "BST2", "SW2", "FB2"]
    assert report.other_pins == ["10:FROB"]
    assert sum(report.counts.values()) == len(pins)
    assert_drawable(layout)


@pytest.mark.parametrize(
    "pins, expected",
    [
        (BUCK, True),
        ([("IN", "power_in"), ("GND", "ground"), ("EN", "enable"), ("OUT", "power_out")], True),
        ([("VI", "power_in"), ("VO", "power_out"), ("ADJ", "analog_io")], True),
        ([("VCC", "power_in"), ("GND", "ground"), ("LX", "analog_io"), ("FB", "analog_io")], True),
        (
            [("VCC", "power_in"), ("GND", "ground"), ("IN", "digital_io"), ("OUT", "digital_io")],
            False,
        ),
        ([("VDD", "power_in"), ("GND", "ground"), ("VOUT", "analog_out")], False),
        (MCU, False),
        (DUAL_OPAMP, False),
    ],
    ids=["buck", "ldo", "lm317", "vcc-fed", "gate-driver", "hall-sensor", "mcu", "opamp"],
)
def test_which_parts_are_converters(pins, expected):
    assert is_converter(specs(pins)) is expected


def test_the_build_draws_converters_by_role(tmp_path: Path):
    out = tmp_path / "s.kicad_sym"
    res = build_symbol_from_extraction(part(BUCK, ep={}), out)
    assert [b["bank"] for b in res.banks["banks"] if b["side"] == "R"] == ["bst", "sw", "fb"]
    legacy = build_symbol_from_extraction(part(BUCK, ep={}), out, banking="off")
    assert legacy.ok and legacy.banks is None
    banked = build_symbol_from_extraction(part(BUCK, ep={}), out, banking="on")
    assert "vin" not in banked.banks["counts"]


@pytest.mark.parametrize("directed", [False, True])
@pytest.mark.parametrize(
    "pins",
    [
        BUCK,
        [
            ("VOUT_SENSE", "power_out"),
            ("VIN", "power_in"),
            ("ADJUST", "analog_io"),
            ("GND", "ground"),
        ],
        [
            ("ENABLE_A", "digital_io"),
            ("ENABLE_B", "digital_io"),
            ("VSS", "ground"),
            ("VDD_IO", "power_in"),
            ("VDDA", "power_in"),
            ("STATUS", "digital_io"),
            ("READY", "digital_io"),
        ],
        [("A", "analog_io"), ("K", "analog_io")],
    ],
)
def test_small_parts_are_on_grid_with_no_name_across_another(pins, directed):
    assert_drawable(lay_out(specs(pins), directed=directed))


# --- op-amps --------------------------------------------------------------------


def _gates(res) -> list[dict[str, tuple[float, float, str]]]:
    """Per unit: pin name -> (x, y, type)."""
    text = res.path.read_text(encoding="utf-8")
    units = re.split(r'\(symbol "[^"]+_\d+_1"', text)[1:]
    pin = re.compile(r'\(pin (\w+) line\s*\(at (\S+) (\S+) \d+\).*?\(name "([^"]*)"', re.DOTALL)
    return [{m[4]: (float(m[2]), float(m[3]), m[1]) for m in pin.finditer(u)} for u in units]


OPAMP_NAMES = {
    "LM358": ("OUT1", "IN1-", "IN1+", "IN2+", "IN2-", "OUT2"),
    "letters": ("OUTA", "INA-", "INA+", "INB+", "INB-", "OUTB"),
    "channel-first": ("1OUT", "1IN\u2212", "1IN+", "2IN+", "2IN\u2212", "2OUT"),
    "spaced": ("OUT A", "-IN A", "+IN A", "+IN B", "-IN B", "OUT B"),
    "words": (
        "Output 1",
        "Inverting input 1",
        "Non-inverting input 1",
        "Non-inverting input 2",
        "Inverting input 2",
        "Output 2",
    ),
}


@pytest.mark.parametrize("names", OPAMP_NAMES.values(), ids=OPAMP_NAMES)
@pytest.mark.parametrize("function", ["analog_io", "unclassified"])
def test_a_dual_opamp_is_drawn_as_kicads(names, function, tmp_path: Path):
    """The schematic writer finds an op-amp stage by inputs named + and - and a pin
    of type output; IN1- of type passive was never one."""
    o1, n1, p1, p2, n2, o2 = names
    pins = [
        (o1, function),
        (n1, function),
        (p1, function),
        ("GND", "ground"),
        (p2, function),
        (n2, function),
        (o2, function),
        ("VCC", "power_in"),
    ]
    res = build_symbol_from_extraction(part(pins, name="LM358"), tmp_path / "s.kicad_sym")
    gate = {"": (7.62, 0, "output"), "+": (-7.62, 2.54, "input"), "-": (-7.62, -2.54, "input")}
    assert _gates(res) == [
        gate,
        gate,
        {"V+": (-2.54, 7.62, "power_in"), "V-": (-2.54, -7.62, "power_in")},
    ]
    assert {n: name for n, name, _ in read_symbol_pins(res.path)} == {
        "1": "",
        "2": "-",
        "3": "+",
        "4": "V-",
        "5": "+",
        "6": "-",
        "7": "",
        "8": "V+",
    }
    assert res.pin_renames["2"] == n1 and res.pin_renames["4"] == "GND"
    assert any(f"2 ({n1})" in w and "by number" in w for w in res.warnings)
    assert res.path.read_text(encoding="utf-8").count("(polyline") == 2


def test_a_single_opamp_with_unused_pins(tmp_path: Path):
    pins = [
        ("NC", "nc"),
        ("IN-", "analog_in"),
        ("IN+", "analog_in"),
        ("V-", "power_in"),
        ("NC", "nc"),
        ("OUT", "analog_out"),
        ("V+", "power_in"),
        ("NC", "nc"),
    ]
    res = build_symbol_from_extraction(part(pins), tmp_path / "s.kicad_sym")
    assert res.unit_count == 1 and res.pin_count == 8
    (gate,) = _gates(res)
    assert gate["+"][2] == gate["-"][2] == "input" and gate[""][2] == "output"
    assert gate["NC"][2] == "no_connect"


def test_comparator_outputs_pull_down_only_in_the_families_that_do(tmp_path: Path):
    for name, expected in (("LM393", "open_collector"), ("TLV3502", "output")):
        res = build_symbol_from_extraction(part(DUAL_OPAMP, name=name), tmp_path / "s.kicad_sym")
        assert [g[""][2] for g in _gates(res)[:2]] == [expected, expected]
    declared = [(n, "open_drain" if n.startswith("OUT") else f) for n, f in DUAL_OPAMP]
    res = build_symbol_from_extraction(part(declared), tmp_path / "s.kicad_sym")
    assert _gates(res)[0][""][2] == "open_collector"


def test_gate_pins_are_typed_and_sided(tmp_path: Path):
    pins = [
        *((f"{i}{x}", "digital_io") for i in range(1, 5) for x in "ABY"),
        ("GND", "ground"),
        ("VCC", "power_in"),
    ]
    res = build_symbol_from_extraction(part(pins, name="SN74HC00"), tmp_path / "s.kicad_sym")
    gates = _gates(res)
    assert len(gates) == 5
    for i, gate in enumerate(gates[:4], 1):
        assert gate[f"{i}A"][2] == gate[f"{i}B"][2] == "input" and gate[f"{i}Y"][2] == "output"
        assert gate[f"{i}A"][0] < 0 < gate[f"{i}Y"][0]
    res = build_symbol_from_extraction(part(pins, name="SN74LS03N"), tmp_path / "s.kicad_sym")
    assert _gates(res)[0]["1Y"][2] == "open_collector"


def test_channels_named_first_are_grouped_by_channel():
    """A Darlington array split into a unit of all bases and one of all collectors."""
    pins = part(
        [
            *((f"{i}B", "unclassified") for i in range(1, 8)),
            ("E", "ground"),
            ("COM", "power_in"),
            *((f"{i}C", "unclassified") for i in range(7, 0, -1)),
        ]
    ).pins
    units = infer_unit_partition(pins)
    assert units is not None and units[0] == ["1", "16"] and units[6] == ["7", "10"]


def test_unit_plan_is_the_same_whatever_the_pin_numbers_look_like():
    """Distances between ball designators came from hash(), salted per process."""
    names = [
        ("OUT", "analog_out"),
        ("X1", "analog_in"),
        ("X2", "analog_in"),
        ("V-", "ground"),
        ("OUT", "analog_out"),
        ("X3", "analog_in"),
        ("X4", "analog_in"),
        ("V+", "power_in"),
    ]
    balls = ["A1", "B1", "C1", "D1", "A3", "B3", "C3", "D3"]
    plan = plan_units([PinSpec(b, n, f) for b, (n, f) in zip(balls, names, strict=True)])
    assert plan is not None and plan.units[:2] == [["A1", "B1", "C1"], ["A3", "B3", "C3"]]


def test_the_names_pair_an_opamps_channels_and_not_the_pin_numbers():
    """LM339: OUT2 and OUT1 are pins 1 and 2, and the inputs of channel 1 are 6 and 7."""
    names = "OUT2 OUT1 VCC IN1- IN1+ IN2- IN2+ IN3- IN3+ IN4- IN4+ GND OUT4 OUT3"
    function = {"VCC": "power_in", "GND": "ground"}
    plan = plan_units(specs([(n, function.get(n, "analog_io")) for n in names.split()]))
    assert plan is not None
    assert [sorted(u, key=int) for u in plan.units] == [
        ["1", "6", "7"],
        ["2", "4", "5"],
        ["10", "11", "13"],
        ["8", "9", "14"],
        ["3", "12"],
    ]


# --- gates ----------------------------------------------------------------------

_IO = {"i": "digital_in", "o": "digital_out", "z": "tri_state", "+": "power_in", "-": "ground"}


def _signals(text: str) -> list[tuple[str, str]]:
    """``"i:1A o:1Y +:VCC"`` as (name, function)."""
    return [(n, _IO[f]) for f, n in (w.split(":", 1) for w in text.split())]


def _units(text: str) -> list[set[str]] | None:
    pins = specs(_signals(text))
    names = {p.number: p.name for p in pins}
    units = infer_unit_partition(pins)
    return units and [{names[n] for n in u} for u in units]


@pytest.mark.parametrize("enable", ["{}OE", "{}OE#", "~{{{}OE}}", "{}~{{OE}}", "/{}OE", "{}G"])
def test_a_bus_buffers_enable_stays_with_its_gate(enable: str):
    """74HC125. 1OE was no gate-index name, so its pins were paired by distance and
    gate 1 was drawn with the enable of gate 2."""
    oe = [enable.format(i) for i in range(1, 5)]
    got = _units(
        f"i:{oe[0]} i:1A z:1Y i:{oe[1]} i:2A z:2Y -:GND"
        f" z:3Y i:3A i:{oe[2]} z:4Y i:4A i:{oe[3]} +:VCC"
    )
    assert got == [*({oe[i], f"{i + 1}A", f"{i + 1}Y"} for i in range(4)), {"GND", "VCC"}]


@pytest.mark.parametrize(
    "pins, first",
    [
        ("i:A1 o:Y1 i:A2 o:Y2 -:GND o:Y3 i:A3 +:VCC", {"A1", "Y1"}),
        ("i:INA -:GND i:INB o:OUTB +:VDD o:OUTA", {"INA", "OUTA"}),
        ("i:1A1 i:1A2 o:1Y i:2A1 i:2A2 o:2Y -:GND +:VCC", {"1A1", "1A2", "1Y"}),
        ("i:1A i:1B i:2A i:2B i:2C o:2Y -:GND o:1Y i:1C +:VCC", {"1A", "1B", "1C", "1Y"}),
    ],
    ids=["index-last", "gate-driver", "two-indices", "gate-1-spread-over-the-package"],
)
def test_gates_follow_their_index(pins: str, first: set[str]):
    units = _units(pins)
    assert units is not None and units[0] == first


@pytest.mark.parametrize("words", [("digital_in", "digital_out"), ("digital_io", "digital_io")])
def test_a_hex_inverters_letters_run_past_d(words: tuple[str, str]):
    """INE and INF ended in no channel letter, so all six gates were one body."""
    pins = [*((f"{end}{c}", w) for c in "ABCDEF" for end, w in zip(("IN", "OUT"), words)),
            ("GND", "ground"), ("VCC", "power_in")]
    units = infer_unit_partition(specs(pins))
    assert units == [[str(n), str(n + 1)] for n in range(1, 13, 2)] + [["13", "14"]]


def test_a_word_that_ends_in_a_letter_is_no_channel():
    names = ["INA", "OUTA", "INC", "OUTC", "SENSE", "GATE", "GND", "VCC"]
    assert infer_unit_partition(specs([(n, "digital_io") for n in names])) is None
    # two channels and one shared pin are still two channels
    dual = ["INA", "OUTA", "INB", "OUTB", "SENSE", "GND", "VCC"]
    assert infer_unit_partition(specs([(n, "digital_io") for n in dual])) == [
        ["1", "2"], ["3", "4"], ["6", "7", "5"]]


@pytest.mark.parametrize(
    "pins, outputs",
    [
        ("i:IN o:OUT i:IN o:OUT -:GND +:VCC", "24"),
        ("i:D i:CP o:Q o:~{Q} -:GND o:~{Q} o:Q i:CP i:D +:VCC", "3467"),
        ("i:A o:Y i:EN -:GND o:Y i:XX +:VCC", "25"),
    ],
    ids=["two-gates", "two-flip-flops", "not-split"],
)
def test_outputs_that_share_a_name_are_separate_drivers(pins, outputs, tmp_path: Path):
    """As one node the second output was passive, and a short of the two was missed."""
    res = build_symbol_from_extraction(part(_signals(pins)), tmp_path / "s.kicad_sym")
    assert {n for n, _, t in read_symbol_pins(res.path) if t == "output"} == set(outputs)


@pytest.mark.parametrize(
    "pins, expected",
    [
        ("Anode Cathode Emitter Collector", ["12", "34"]),
        ("A K NC C E B", ["12", "456", "3"]),
        ("A1 K1 A2 K2 E2 C2 E1 C1", ["1278", "3456"]),
    ],
    ids=["PC817", "4N35", "dual"],
)
def test_an_optocoupler_is_split_at_its_isolation(pins: str, expected: list[str]):
    plan = plan_units(specs([(n, "passive") for n in pins.split()]))
    assert plan is not None and plan.kind == "optocoupler"
    assert ["".join(sorted(u)) for u in plan.units] == expected


def test_gates_with_the_same_names_are_paired_by_distance():
    pins = specs(_signals("i:A o:Y i:A o:Y -:GND +:VCC"))
    assert infer_unit_partition(pins) == [["2", "1"], ["4", "3"], ["6", "5"]]


@pytest.mark.parametrize(
    "pins",
    [
        "i:B i:C i:LT i:BL i:LE/STROBE i:D i:A -:VSS o:e o:d o:c o:b o:a o:g o:f +:VDD",
        "+:VCC o:RO i:DI -:GND o:Y o:Z i:B",
        "+:VCC o:RO i:DI -:GND o:Y o:Z i:B i:A i:DE",
        "i:1OE i:1A z:1Y i:XX i:2A z:2Y -:GND +:VCC",
        "i:A i:B i:A i:B i:C o:Y -:GND o:Y i:C +:VCC",
        "i:A0 i:A1 i:A2 i:E1 o:Y0 o:Y1 o:Y2 o:Y3 -:GND +:VCC",
    ],
    ids=["CD4511", "rs485", "rs485-enable", "one-name-unread", "triple-gate-unread", "decoder"],
)
def test_counts_that_divide_evenly_make_no_gates(pins: str):
    assert _units(pins) is None
