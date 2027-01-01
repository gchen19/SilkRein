"""The planted-fault table (#857): a clean design, one fault, and the check that has to say so.

**A row** names the check (``tool``) and the place in its result where the fault has to be named:
``at``, keys joined by dots, or ``*`` for anywhere. ``says`` holds regular expressions, joined
by " & "; one entry has to match all of them. Words elsewhere do not count: a check that
complains about something else has missed the fault. ``expect`` is

* ``findings``: that complaint is there, and is not there on the clean design;
* ``not_assessed``: no such entry, and at ``gap`` the check says that it could not judge this;
* ``refused``: the call is refused, for the reason in ``says``;
* ``false_alarm``: the complaint is there, and on the clean design too, so it says nothing;
* ``missed``: none of these. **The fault passes.**

``missed`` and ``false_alarm`` need an ``issue``. They are facts about today's code, held like
the others: whoever fixes the check changes the word here in the same pull request.

**Neutral names.** A row on a circuit runs twice, the second time with every net called N1,
N2, ... ``neutral`` is what it says then; where that is not ``expect``, the check reads names.

**Adding a check?** Add a row for each fault it is there to find, and one for a fault next to it
that it cannot judge. If no design here has the parts, add a clean one to
``_planted_circuits.py`` or ``_planted_boards.py``: the check must find nothing on it.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tests import _planted_boards as b
from tests._planted_circuits import Circuit

FINDINGS, NOT_ASSESSED, REFUSED, FALSE_ALARM, MISSED = (
    "findings", "not_assessed", "refused", "false_alarm", "missed")


#: PLACEHOLDERS (#1290). Both stand on the open epic #843 until each has an issue of its own:
#: put that number here.
#: check_pinmux takes the line an MCU pin carries from the net's name and looks at no other
#: part, so it misses an exchange at the far part, and any exchange when the names say nothing.
PINMUX_READS_NAMES = "#843"
#: design_review does not pass on a custom rule that matches no net of the board.
REVIEW_UNMATCHED_RULE = "#843"


@dataclass(frozen=True)
class Row:
    fault: str                          # the test's id: what is wrong, in words
    design: str                         # a clean circuit or board
    tool: str
    at: str
    says: str
    #: Changes the design; ``touches`` are the parts, items or files it may change.
    plant: Callable[[Any], None] | None = None
    touches: tuple[str, ...] = ()
    #: The arguments of the call, and those the fault is in when it is in the call.
    args: dict = field(default_factory=dict)
    spoil: dict = field(default_factory=dict)
    expect: str = FINDINGS
    neutral: str = ""
    gap: tuple[str, str] = ("", "")
    issue: str = ""
    review: str = ""                    # its finding in the review of 2026-12-25
    names: dict = field(default_factory=dict)      # nets of the design under other real names

    @property
    def id(self) -> str:
        return f"{self.fault} -> {self.tool}"


# --- circuits -------------------------------------------------------------------------------------

SCH = {"project_path": "$sch"}
SPEC = {"spec": "$spec"}
#: What the 3.3 V buck of ``supply`` is asked to do. Net names in it follow the neutral run.
BUDGET = {**SCH, "loads": {"+3V3": 0.5}, "rail_voltages": {"+12V": 12, "+3V3": 3.3},
          "regulators": {"U1": {"i_out_max_a": 2, "efficiency": 0.9, "theta_ja_c_per_w": 90,
                                "v_ref": 0.765}}}
ORDER = {**SCH, "proposed_sequence": [
    {"step": i, "nodes": [n]} for i, n in enumerate(("+12V", "U1", "SW", "+3V3", "U2"), 1)]}
WRONG_ORDER = {"proposed_sequence": [
    {"step": i, "nodes": [n]} for i, n in enumerate(("+3V3", "U2", "+12V", "U1", "SW"), 1)]}


def do(*steps: tuple) -> Callable[[Circuit], None]:
    """A plant from steps like ``("move", "R3.2", "GND")``; a last dict holds a new part's pins."""
    def plant(circuit: Circuit) -> None:
        for method, *args in steps:
            pins = args.pop() if isinstance(args[-1], dict) else {}
            getattr(circuit, method)(*args, **pins)
    return plant


def _on(tool: str, at: str, args: dict | None = None, **fixed: Any) -> Callable[..., Row]:
    def row(fault: str, design: str, says: str, *steps: tuple, **kw: Any) -> Row:
        plant = do(*steps) if steps else None
        return Row(fault, design, tool, at, says, plant, **{"args": args or SCH, **fixed, **kw})
    return row


_floating = _on("check_floating_pins", "violations")
_straps = _on("check_strap_conflicts_tool", "violations")
_cycles = _on("check_power_cycles_tool", "critical")
_volts = _on("check_voltage_mismatch_tool", "violations", gap=("not_assessed", '"ref": "U1"'))
_pin_volts = _on("check_pin_voltage_tolerance_tool", "violations")
_i2c = _on("enhanced_erc_report", "i2c_pullups.findings",
           gap=("i2c_pullups.reason", "no net or pin named SDA or SCL"))
_support = _on("enhanced_erc_report", "support_pins.violations")
_budget = _on("analyze_power_tree", "rail_budget.findings", BUDGET,
              gap=("rail_budget.not_assessed", '"check": "feedback", "ref": "U1"'))
_pinmux = _on("check_pinmux", "violations")
_bus = _on("enhanced_erc_report", "bus_lines.violations")
_clamp = _on("check_connector_protection", "clamp_returns")
_erc = _on("verify", "erc.report.sheets.violations")
_spec = _on("check_spec", "findings", SPEC)
#: For a fault no check looks for: any complaint in the report that names the part.
_anywhere = _on("enhanced_erc_report", "*")

_MCU = ("add", "U3", "MCU_ST_STM32F0:STM32F030F4Px", "STM32F030F4P6",
        "Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm",
        {"p16": "+3V3", "p5": "+3V3", "p15": "GND", "p6": "BUCK_EN", "p1": "GND"})
_TP = ("add", "TP1", "Connector:TestPoint", "TP", "", {"p1": "BUCK_EN"})
_UART_5V = (("move", "U4.16", "VBUS"), ("drop", "R8"))
_TWO_SENSORS = ("add", "U5", "Sensor:BME280", "=", "", {
    "p1": "GND", "p7": "GND", "p5": "GND", "p2": "+3V3", "p6": "+3V3", "p8": "+3V3",
    "p3": "I2C1_SDA", "p4": "I2C1_SCL"})

CIRCUIT_ROWS = [
    # enables and resets
    _floating("buck enable driven by nothing", "supply", '"floating" & "U1" & "5"',
              ("drop", "R3"), _TP, touches=("R3", "TP1"), review="SCH-05",
              neutral=FALSE_ALARM, issue="#853"),
    _floating("buck enable driven by nothing, net named 3V3_EN", "supply",
              '"floating" & "U1" & "5"', ("drop", "R3"), _TP, touches=("R3", "TP1"),
              names={"BUCK_EN": "3V3_EN"}, review="SCH-05", neutral=FALSE_ALARM, issue="#853"),
    _floating("buck enable held off by a resistor to ground", "supply",
              '"U1" & "5" & "held_inactive"', ("move", "R3.1", "GND"), touches=("R3",),
              review="SCH-05", neutral=MISSED, issue="#853"),
    _floating("buck enable held off, ground named VSS", "supply", '"U1" & "5" & "held_inactive"',
              ("move", "R3.1", "GND"), touches=("R3",), names={"GND": "VSS"}, review="SCH-05",
              neutral=MISSED, issue="#853"),
    _floating("enable pull-up not fitted", "supply", '"floating" & "U1" & "not_fitted": ."R3"',
              ("unfit", "R3"), touches=("R3",), review="SCH-11"),
    _floating("LDO enable tied to ground", "node", '"U2" & "3" & "held_inactive"',
              ("move", "U2.3", "GND"), touches=("U2",), neutral=MISSED, issue="#853"),
    _floating("reset tied to ground", "node", '"U1" & "4" & "held_inactive"',
              ("move", "U1.4", "GND"), touches=("U1",), neutral=MISSED, issue="#853"),
    # power that cannot start
    _cycles("LDO enable tied to its own output", "node", "U2 cannot start",
            ("move", "U2.3", "+3V3"), touches=("U2",), review="SCH-04"),
    _cycles("buck enable pulled up to its own output", "supply", "U1 cannot start",
            ("move", "R3.1", "+3V3"), touches=("R3",), review="SCH-03",
            neutral=MISSED, issue="#853"),
    _cycles("MCU enables the buck that powers it", "supply", "U1 cannot start",
            ("drop", "R3"), _MCU, touches=("R3", "U3"), review="SCH-03"),
    Row("boot order starts a rail before its buck", "supply", "verify_boot_sequence_tool",
        "violations", r"\+3V3", args=ORDER, spoil=WRONG_ORDER, review="SCH-03"),
    # boot straps
    _straps("BOOT0 driven by nothing", "node", '"U1" & "strap_floating"', ("drop", "R3"),
            touches=("R3",), review="SCH-07"),
    _straps("BOOT0 pulled high", "node", '"U1" & "strap_wrong_level"', ("move", "R3.2", "+3V3"),
            touches=("R3",), review="SCH-07"),
    _straps("BOOT0 pull-down not fitted", "node", '"U1" & "strap_floating"', ("unfit", "R3"),
            touches=("R3",), review="SCH-11"),
    _straps("ESP32 GPIO0 tied to ground", "esp", '"25" & "strap_wrong_level"',
            ("move", "U1.25", "GND"), touches=("U1",), review="SCH-07"),
    _straps("ESP32 GPIO0 pulled down", "esp", '"25" & "strap_wrong_level"',
            ("move", "R2.1", "GND"), touches=("R2",), review="SCH-07"),
    _straps("ESP32 GPIO12 tied to 3.3 V", "esp", '"14" & "strap_wrong_level"',
            ("move", "U1.14", "+3V3"), touches=("U1",), review="SCH-07"),
    # voltages
    _volts("5 V UART into a 3.3 V MCU", "node", "USART1_RX", *_UART_5V, touches=("R8", "U4"),
           review="SCH-05", neutral=NOT_ASSESSED),
    _volts("5 V UART into a 3.3 V MCU, nets named VCP_RX / VCP_TX", "node", "VCP_RX", *_UART_5V,
           touches=("R8", "U4"), names={"USART1_RX": "VCP_RX", "USART1_TX": "VCP_TX"},
           review="SCH-05", neutral=NOT_ASSESSED),
    _volts("5 V UART into a 3.3 V MCU, rail named VDD33", "node", "USART1_RX", *_UART_5V,
           touches=("R8", "U4"), names={"+3V3": "VDD33"}, review="SCH-06", neutral=NOT_ASSESSED),
    _volts("5 V UART into a 3.3 V MCU, rail named VDD", "node", "USART1_RX", *_UART_5V,
           touches=("R8", "U4"), names={"+3V3": "VDD"}, review="SCH-06", expect=NOT_ASSESSED),
    _pin_volts("MCU supply on 5 V", "node", '"U1" & "16"', ("move", "U1.16", "VBUS"),
               ("move", "U1.5", "VBUS"), touches=("U1",),
               gap=("not_assessed", '"ref": "U1", "pin": "16"'), neutral=NOT_ASSESSED),
    _pin_volts("5.5 V op-amp on 12 V", "supply", '"U2" & "5"', ("move", "U2.5", "+12V"),
               ("move", "C5.1", "+12V"), touches=("C5", "U2"),
               gap=("not_assessed", '"ref": "U2", "pin": "5"'), expect=NOT_ASSESSED),
    # the regulator
    _budget("feedback divider for 4.8 V on the 3.3 V rail", "supply", "gives 4.77 V",
            ("value", "R1", "52.3k"), touches=("R1",), review="SCH-09", neutral=NOT_ASSESSED),
    _budget("feedback divider upside down", "supply", "gives 0.995 V", ("value", "R1", "10.0k"),
            ("value", "R2", "33.2k"), touches=("R1", "R2"), review="SCH-09", neutral=NOT_ASSESSED),
    _budget("feedback taken from the input", "supply", "R1 leads from VFB to",
            ("move", "R1.1", "+12V"), touches=("R1",), review="SCH-09", neutral=NOT_ASSESSED),
    _budget("feedback pin open", "supply", "VFB is not connected", ("move", "U1.4", None),
            touches=("U1",), review="SCH-09"),
    _budget("10 A from a 2 A buck", "supply", '"output_current" & "U1"',
            spoil={"loads": {"+3V3": 10.0}}, review="SCH-08"),
    _support("no bootstrap capacitor", "supply", '"U1" & "bootstrap_open"', ("drop", "C2"),
             touches=("C2",)),
    # buses and connectors
    _i2c("no I2C pull-ups", "node", "I2C1_SDA: no pull-up", ("drop", "R4", "R5"),
         touches=("R4", "R5"), neutral=NOT_ASSESSED),
    _i2c("I2C pull-ups not fitted", "node", "I2C1_SDA: no pull-up", ("unfit", "R4", "R5"),
         touches=("R4", "R5"), review="SCH-11", neutral=NOT_ASSESSED),
    _i2c("I2C pull-ups to ground", "node", "I2C1_SDA: no pull-up", ("move", "R4.1", "GND"),
         ("move", "R5.1", "GND"), touches=("R4", "R5"), neutral=NOT_ASSESSED),
    _pinmux("UART TX and RX exchanged", "node", '"8" & "function_unavailable"',
            ("swap", "U4.2", "U4.3"), touches=("U4",), review="SCH-12",
            neutral=MISSED, issue=PINMUX_READS_NAMES),
    _pinmux("SDA and SCL exchanged at the MCU", "node", '"17" & "function_unavailable"',
            ("swap", "U1.17", "U1.18"), touches=("U1",), review="SCH-12",
            neutral=MISSED, issue=PINMUX_READS_NAMES),
    _pinmux("SDA and SCL exchanged at the sensor", "node", '"U3', ("swap", "U3.3", "U3.4"),
            touches=("U3",), review="SCH-13", expect=MISSED, issue=PINMUX_READS_NAMES),
    _pinmux("D+ and D- exchanged at the USB bridge", "node", '"U4', ("swap", "U4.5", "U4.6"),
            touches=("U4",), review="SCH-13", expect=MISSED, issue=PINMUX_READS_NAMES),
    _bus("SDA and SCL exchanged at the MCU", "node", '"U3" & "i2c_lines_exchanged"',
         ("swap", "U1.17", "U1.18"), touches=("U1",), review="SCH-12"),
    _bus("SDA and SCL exchanged at the sensor", "node", '"U3" & "i2c_lines_exchanged"',
         ("swap", "U3.3", "U3.4"), touches=("U3",), review="SCH-13"),
    _bus("D+ and D- exchanged at the USB bridge", "node", '"U4" & "usb_lines_exchanged"',
         ("swap", "U4.5", "U4.6"), touches=("U4",), review="SCH-13"),
    _clamp("ESD array with its ground pin open", "node", '"D2" & "return": "open"',
           ("move", "D2.2", None), touches=("D2",), review="SCH-10"),
    _clamp("ESD array with its ground pin on 3.3 V", "node", '"D2" & "return": "not_ground"',
           ("move", "D2.2", "+3V3"), touches=("D2",), review="SCH-10"),
    # the spec check
    _spec("supply pin left out of the spec", "node", '"U3"', ("move", "U3.8", None),
          touches=("U3",), review="SCH-01"),
    _spec("both ground pins left out of the spec", "node", '"U3"', ("move", "U3.1", None),
          ("move", "U3.7", None), touches=("U3",), review="SCH-01"),
    _spec("sensor supply on a rail nothing feeds", "node", r'"error" & "\+3\.3V"',
          ("move", "U3.8", "+3.3V"), ("move", "U3.6", "+3.3V"), ("move", "C8.1", "+3.3V"),
          touches=("C8", "U3"), review="SCH-02"),
    _spec("a pin the symbol does not have", "node", '"U3" & 99',
          ("move", "U3.99", "GND"), touches=("U3",), review="SCH-14"),
    _erc("sensor supply on a rail nothing feeds", "node", '"power_pin_not_driven" & U3',
         ("move", "U3.8", "+3.3V"), ("move", "U3.6", "+3.3V"), ("move", "C8.1", "+3.3V"),
         touches=("C8", "U3"), review="SCH-02"),
    _spec("LED the wrong way round", "node", '"D1" & reversed', ("swap", "D1.1", "D1.2"),
          touches=("D1",), neutral=MISSED, issue="#853"),
    _spec("electrolytic capacitor the wrong way round", "supply", '"C6" & polari',
          ("swap", "C6.1", "C6.2"), touches=("C6",), neutral=MISSED, issue="#853"),
    _spec("LED with no resistor", "node", '"D1"', ("drop", "R6"), ("move", "D1.2", "LED_DRV"),
          touches=("D1", "R6"), review="SCH-16", neutral=NOT_ASSESSED,
          gap=("wiring.not_assessed", '"ref": "D1"')),
    _spec("flyback diode the wrong way round", "supply", '"D1"', ("swap", "D1.1", "D1.2"),
          touches=("D1",), review="SCH-16", neutral=NOT_ASSESSED,
          gap=("wiring.not_assessed", '"ref": "D1"')),
    # one part's own wiring, and what no check looks for
    # the finding is on the connector's CC pin and names the resistor in its message
    _anywhere("USB-C CC resistors of 56k", "node", '"J1" & R1 pulls', ("value", "R1", "56k"),
          ("value", "R2", "56k"), touches=("R1", "R2")),
    _anywhere("crystal with no load capacitors", "node", '"Y1"', ("drop", "C6", "C7"),
          touches=("C6", "C7")),
    _anywhere("two sensors at one I2C address", "node", '"U5"', _TWO_SENSORS, touches=("U5",)),
    _anywhere("op-amp inputs exchanged", "supply", '"U2"', ("swap", "U2.3", "U2.4"),
          touches=("U2",)),
    _anywhere("no capacitor at the regulator's input", "node", '"U2" & no capacitor to ground',
              ("drop", "C1"), touches=("C1",)),
    _anywhere("one chip of five without a capacitor of its own", "node",
              '"U3" & no capacitor to ground', ("drop", "C8"), touches=("C8",),
              expect=MISSED, issue="#701"),
    _anywhere("inductor of 22 mH for 2.2 uH", "supply", '"L1"', ("value", "L1", "22mH"),
          touches=("L1",), expect=MISSED, issue="#876"),
]


# --- boards ---------------------------------------------------------------------------------------

PCB, DIR = {"pcb_path": "$pcb"}, {"project_path": "$dir"}
FAB = {"project": "$dir", "out_dir": "$out", "strict_drc": True, "include_3d": False}
VOUT = {**PCB, "currents": {"VOUT": [{"ref": "J2", "pad": "1", "current_a": 2}]},
        "rail_voltages": {"VOUT": 5}, "max_drop_pct": 3}
NECK_LOAD = {**PCB, "loads": {"VCC": {"source": {"ref": "J1", "pad": "1"},
                                     "sinks": [{"ref": "U1", "pad": "1", "current_a": 3}]}}}
HEAT = {**PCB, "dissipation": {"U1": {"power_w": 1, "theta_jc_k_w": 10}}, "max_junction_c": 125}
FILTER = {"kind": "lowpass", "family": "butterworth", "topology": "sallen_key", "order": 2,
          "cutoff_hz": 1000}
THROUGH = b.seg(5, 20, 55, 20)
DETOUR = [b.seg(*ends, 0.2, "USB_DP") for ends in (
    (5, 19.8, 20, 19.8), (20, 19.8, 20, 10), (20, 10, 30, 10), (30, 10, 30, 19.8),
    (30, 19.8, 55, 19.8))]


def barrier(mm: float) -> dict:
    """Mains to a touchable circuit over one optocoupler that states ``mm`` of creepage."""
    rating = {"type": "optocoupler", "insulation": "2xMOPP", "working_voltage_v": 250,
              "working_voltage_basis": "rms", "creepage_mm": mm, "clearance_mm": mm,
              "sides": [["1", "2"], ["3", "4"]]}
    return {"spec": {
        "parts": [{"ref": "R1", "value": "10k", "footprint": "0603", "isolation_domain": "MAINS"},
                  {"ref": "R2", "value": "10k", "footprint": "0603", "isolation_domain": "SELV"},
                  {"ref": "U1", "value": "OPTO", "footprint": "SOIC-8",
                   "isolation_rating": rating}],
        "nets": [{"name": "ML", "nodes": [["R1", "1"], ["U1", "1"]]},
                 {"name": "MN", "nodes": [["R1", "2"], ["U1", "2"]]},
                 {"name": "SO", "nodes": [["U1", "3"], ["R2", "1"]]},
                 {"name": "SG", "nodes": [["U1", "4"], ["R2", "2"]]}],
        "isolation": {"pairs": [{
            "domain_a": "MAINS", "domain_b": "SELV", "working_voltage_v": 250,
            "working_voltage_basis": "rms", "insulation": "2xMOPP"}]}}}


def no_fill(item: str) -> str:
    return re.sub(r"(?ms)^\t\t\(filled_polygon.*?^\t\t\)\n", "", item)


def rule(text: str) -> Callable[[Path], None]:
    """One more rule at the end of the project's .kicad_dru."""
    def plant(folder: Path) -> None:
        path = folder / "mcu_blink.kicad_dru"
        path.write_text(f"{path.read_text()}\n(rule \"planted\" {text})\n")
    return plant


def gerber(layer: str, change: Callable[[str], str]) -> Callable[[Path], None]:
    def plant(folder: Path) -> None:
        path = next((folder / "fab/gerbers").glob(f"*-{layer}.*"))
        path.write_text(change(path.read_text()))
    return plant


def gerbers_exchanged(folder: Path) -> None:
    a, c = (next((folder / "fab/gerbers").glob(f"*-{n}.*")) for n in ("F_Cu", "B_Cu"))
    front, back = a.read_text(), c.read_text()
    a.write_text(back)
    c.write_text(front)


def no_drawing(text: str) -> str:
    """The gerber with its header and apertures, and nothing drawn."""
    return "".join(x for x in text.splitlines(True) if not re.match(r"D\d\d+\*|X|G0|G3", x))


def part_not_ordered(folder: Path) -> None:
    """R1 out of the BOM and out of the placement file, so that the two agree."""
    for path in (folder / "fab").glob("*.csv"):
        path.write_text(re.sub(r'(?m)^"?R1"?,.*\n', "", path.read_text()))


def _swap(fault: str, tool: str, at: str, says: str, args: dict, **kw: Any) -> Row:
    return Row(fault, "mcu", tool, at, says, b.swap_nets("SWDIO", "SWCLK"), (
        "footprint J2", "footprint U1", "segment SWCLK", "segment SWDIO", "via SWCLK",
        "via SWDIO"), args, **{"review": "BF-01", **kw})


def _package(fault: str, at: str, says: str, plant: Callable, *touches: str, **kw: Any) -> Row:
    args = {"directory": "$fab", "pcb": "$pcb"}
    return Row(fault, "package", "diff_gerbers_vs_pcb", at, says, plant, touches, args,
               **{"review": "BF-02", **kw})


THIN = (b.on_item("segment VOUT", lambda i: i.replace("(width 0.8)", "(width 0.2)")),
        ("segment VOUT",))
GAP = (b.put(b._GND, b.pour("GND", *b.box(1, 1, 30.1, 39)), b.pour("GND", *b.box(30.4, 1, 59, 39))),
       ("zone GND",))
HALF_VCC = (b.put(b._GND, b.pour("GND", *b.box(1, 1, 29, 39)),
                  b.pour("VCC", *b.box(29.3, 1, 59, 39))), ("zone GND", "zone VCC"))
NO_PLANE = (b.put(b._GND), ("zone GND",))
MISSPELT = (rule('(constraint clearence (min 3mm)) (condition "A.NetName == \'SWDIO\'")'),
            ("mcu_blink.kicad_dru",))
NO_SUCH_NET = (rule('(constraint clearance (min 3mm)) (condition "A.NetName == \'SWDI0\'")'),
               ("mcu_blink.kicad_dru",))

BOARD_ROWS = [
    # the board and its schematic
    _swap("two nets exchanged on the whole board", "verify", "drc.report.schematic_parity",
          "SWCLK & SWDIO", {"project_path": "$pcb"}),
    _swap("two nets exchanged on the whole board", "design_review", "checks.drc", "parity", DIR,
          expect=MISSED, issue="#847"),
    _swap("two nets exchanged on the whole board", "export_fab_package", "errors",
          "parity|schematic", FAB, expect=MISSED, issue="#847"),
    Row("a part is missing on the board", "mcu", "verify", "drc.report.schematic_parity", "C5",
        b.on_item("footprint C5", lambda _: ""), ("footprint C5",), {"project_path": "$pcb"},
        review="BF-01"),
    Row("a part is missing on the board", "mcu", "design_review", "checks.drc", "parity",
        b.on_item("footprint C5", lambda _: ""), ("footprint C5",), DIR, expect=MISSED,
        issue="#847", review="BF-01"),
    # custom rules
    Row("custom rule with a misspelt word", "mcu", "verify", "drc.report.violations", "planted",
        *MISSPELT, {"project_path": "$pcb"}, expect=NOT_ASSESSED,
        gap=("drc.reason", "NOT applied & clearence"), review="BF-03"),
    Row("custom rule with a misspelt word", "mcu", "design_review", "checks.drc", "planted",
        *MISSPELT, DIR, expect=NOT_ASSESSED, gap=("checks.drc.error", "NOT applied & clearence"),
        review="BF-03"),
    Row("custom rule for a net that is not on the board", "mcu", "verify",
        "drc.design_rules.dru_unmatched", "SWDI0", *NO_SUCH_NET, {"project_path": "$pcb"},
        review="BF-03"),
    Row("custom rule for a net that is not on the board", "mcu", "design_review", "checks.drc",
        "SWDI0", *NO_SUCH_NET, DIR, expect=MISSED, issue=REVIEW_UNMATCHED_RULE, review="BF-03"),
    # what is made of the board
    Row("ground pour never filled, plotted as stored", "mcu", "export_fab_package", "errors",
        r"6 unconnected item\(s\) on 1 net\(s\) \[GND\]", b.on_item("zone GND", no_fill),
        ("zone GND",), {**FAB, "refill_zones": False}, review="BF-04"),
    *[Row(f"IC with no {what} openings", "mcu", tool, at, says,
          b.on_item("footprint U1", lambda i, layer=layer: i.replace(f' "{layer}"', "")),
          ("footprint U1",), args, review=review)
      for what, layer, kind, review in (
          ("mask", "F.Mask", "pad_without_mask_opening", "BF-10"),
          ("paste", "F.Paste", "paste_layer_missing", "BF-05"))
      for tool, at, says, args in (
          ("validate_against_fab", "violations", f'"{kind}" & "U1"',
           {"routed_pcb": "$pcb", "fab_profile": "jlcpcb_2layer", "stencil_review": True}),
          ("design_review", "checks.solder_openings", f'"U1", "check": "{kind}"', DIR))],
    Row("pin 1 mark at the far corner", "mcu", "audit_assembly_marks", "findings",
        '"U1" & "mark_at_wrong_end"', b.on_item("footprint U1", b.turn_silk(y=True)),
        ("footprint U1",), {"pcb": "$pcb"}, review="BF-07"),
    Row("cathode mark at the anode", "mcu", "audit_assembly_marks", "findings",
        '"D1" & "mark_at_wrong_end"', b.on_item("footprint D1", b.turn_silk(y=False)),
        ("footprint D1",), {"pcb": "$pcb"}, review="BF-07"),
    _package("front copper gerber is empty", "checks", '"layer_content" & F.Cu',
             gerber("F_Cu", no_drawing), "mcu_blink-F_Cu.gtl"),
    _package("front copper gerber is cut in half", "checks", '"layer_content" & F.Cu',
             gerber("F_Cu", lambda t: t[:len(t) // 2]), "mcu_blink-F_Cu.gtl"),
    _package("front and back copper gerbers exchanged", "checks", '"layer_content" & F.Cu',
             gerbers_exchanged, "mcu_blink-F_Cu.gtl", "mcu_blink-B_Cu.gbl"),
    _package("board changed after the export", "checks", '"layer_content" & F.Cu',
             b.on_item("segment SWDIO", lambda _: ""), "segment SWDIO"),
    Row("a part in neither the BOM nor the placement file", "package", "design_review",
        "checks.fab_package", "R1", part_not_ordered,
        ("bom.csv", "bom.jlcpcb.csv", "pick_and_place.csv", "pick_and_place.jlcpcb.csv"),
        {**DIR, "fab_dir": "$fab"}, review="BF-06"),
    # current and heat
    Row("output tracks of 0.2 mm at 2 A, source not given", "buck",
        "analyze_all_power_rails_tool", "rails.paths", '"J2" & "within_budget": false', *THIN,
        VOUT, review="AN-01"),
    Row("output tracks of 0.2 mm at 2 A", "buck", "check_ampacity_tool", "worst",
        '"VOUT" & "width_mm": 0.2,', *THIN, {**PCB, "net_currents": {"VOUT": 2}}),
    Row("a load current below zero", "buck", "analyze_all_power_rails_tool", "", "-20",
        args=VOUT, spoil={"currents": {"VOUT": [{"ref": "J2", "pad": "1", "current_a": -20}]}},
        expect=REFUSED, review="AN-02"),
    Row("9 W given as power_mw", "buck", "analyze_thermal_tool", "", "power_mw", args=HEAT,
        spoil={"dissipation": {"U1": {"power_mw": 9000, "theta_jc_k_w": 10}}}, expect=REFUSED,
        review="AN-03"),
    Row("9 W on 10 K/W", "buck", "analyze_thermal_tool", "parts",
        '"U1" & "within_budget": false', args=HEAT,
        spoil={"dissipation": {"U1": {"power_w": 9, "theta_jc_k_w": 10}}}),
    Row("copper thickness in millimetres", "buck", "check_ampacity_tool", "",
        "copper_thickness_m = 0.035", args={**PCB, "net_currents": {"VOUT": 2}},
        spoil={"copper_thickness_m": 0.035}, expect=REFUSED, review="AN-05"),
    Row("0.3 mm neck in a pour at 3 A", "rail", "check_ampacity_tool", "pour.hot_necks",
        '"width_mm": 0.3', b.put(b._neck(9), b._neck(0.15)), ("zone VCC",), NECK_LOAD,
        review="AN-06"),
    # impedance and the reference plane
    Row("half of a 50 ohm track at 0.1 mm", "line", "analyze_impedance_tool", "nets.sections",
        '"width_mm": 0.1, & "within_tolerance": false',
        b.put(THROUGH, b.seg(5, 20, 31, 20), b.seg(31, 20, 55, 20, 0.1)), ("segment SIG",),
        {**PCB, "targets": {"SIG": 50}}, review="AN-08"),
    Row("50 ohm track with no plane under it", "line", "analyze_impedance_tool", "nets.sections",
        '"within_tolerance": false', *NO_PLANE, {**PCB, "targets": {"SIG": 50}},
        expect=NOT_ASSESSED, gap=("not_checked", "SIG & no pour on B.Cu"), review="AN-09"),
    *[Row(fault, "line", tool, at, says, *plant, args, review=review)
      for fault, plant, review in (("ground plane cut by a 0.3 mm gap", GAP, "AN-10"),
                                   ("half of the plane is VCC", HALF_VCC, "AN-11"))
      for tool, at, says, args in (
          ("analyze_reference_plane_continuity_tool", "nets", '"SIG" & "continuous": false',
           {**PCB, "signal_nets": ["SIG"]}),
          ("analyze_reference_plane_crossings_tool", "crossings", '"SIG" & "severity"', PCB))],
    Row("one leg of USB_DP / USB_DN 20 mm longer", "pair", "analyze_length_match_tool", "groups",
        'USB_DP/USB_DN & "matched": false', b.put(b._DP, *DETOUR), ("segment USB_DP",),
        {**PCB, "tolerance_mm": 1}, review="B-09"),
    # calls with no design file
    Row("gain of 10 from a unity-gain filter", "line", "synthesize_filter", "",
        "gain = 10 is not available", args={"request": FILTER},
        spoil={"request": {**FILTER, "gain": 10}}, expect=REFUSED, review="AN-12"),
    Row("1 mm of creepage where 8 mm is needed", "line", "check_isolation_topology_tool",
        "violations", '"barrier_under_rated" & "U1"', args=barrier(8.0), spoil=barrier(1.0),
        review="AN-14"),
    Row("a schematic given as the board", "mcu", "check_placement", "", "is a KiCad schematic",
        args=PCB, spoil={"pcb_path": "$sch"}, expect=REFUSED, review="B-02"),
    Row("a schematic given as the board", "mcu", "audit_assembly_marks", "",
        "is a KiCad schematic", args={"pcb": "$pcb"}, spoil={"pcb": "$sch"}, expect=REFUSED,
        review="B-02"),
]

ROWS = [*CIRCUIT_ROWS, *BOARD_ROWS]

#: What a check complains about on a clean design: ``(design, tool, at, neutral names)`` ->
#: ``(what it says, why it is accepted here)``. Anything not listed has to be silent there.
_ENABLE = "a false alarm: with no rail name to read, a pull-up to the supply is not seen (#853)"
_MARK = "true, and part of the seed board: C5 sits on the pin 1 mark of U1"
ON_CLEAN: dict[tuple[str, str, str, bool], tuple[str, str]] = {
    ("supply", "check_floating_pins", "violations", True): ('"floating" & "U1" & "5"', _ENABLE),
    ("node", "check_floating_pins", "violations", True): ('"floating" & "U2" & "3"', _ENABLE),
    ("supply", "verify_boot_sequence_tool", "violations", True): (
        '"U2" & unknown to the causality graph',
        "a false alarm: the op-amp's supply is not seen without a rail name (#853)"),
    ("node", "check_spec", "findings", False): (
        "power_name_no_symbol & VBUS", "true: VBUS is drawn as a label, not as a power symbol"),
    ("mcu", "audit_assembly_marks", "findings", False): ('"U1" & "obscured"', _MARK),
}

#: Checks that call a design with nothing in it clean, though they judged nothing. The count of
#: what was judged is #846.
CLEAN_WITH_NOTHING = {"check_spec": "#846", "score_schematic": "#846"}


def main() -> None:
    """The table as Markdown, from kicad_mcp/::

        .venv/bin/python -c "import kicad_mcp; from tests._planted_table import main; main()"
    """
    print("| fault | check | verdict | neutral names | issue |\n|---|---|---|---|---|")
    for r in ROWS:
        neutral = (r.neutral or r.expect) if r in CIRCUIT_ROWS else ""
        print(f"| {r.fault} | {r.tool} | {r.expect} | {neutral} | {r.issue} |")
