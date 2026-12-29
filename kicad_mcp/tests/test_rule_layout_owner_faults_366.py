"""#366, #673: the drafting faults the owner named, O16 to O20, on sheets of whole builds.

The checks read the sheet file (``experiments/rule_layout/owner_rules_support.py``); they know
nothing of how it was made.
"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, kinks, sheet_text
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.grid import G
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.net_names import name_author_nets
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.sheet import Drawing
from silkrein.schematic.authoring.rule_layout.values import CHIPS
from silkrein.schematic.authoring.sch_gd.verification.netlist import KICAD_CLI

from tests._circuits_366 import written
from tests._owner_circuits_366 import NAMES, owner_circuit
from tests.test_rule_layout_symbols_366 import _erc
from tests.test_sheet_layout_366 import _build

pytestmark = pytest.mark.skipif("MCU_ST_STM32F0:STM32F030F4Px" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")
_CHECKS = Path(__file__).resolve().parents[2] / "experiments" / "rule_layout"
#: What each circuit was written for: a check that did not apply would prove nothing.
_ABOUT = {"usb_array": {"O16"}, "usb_c_array": {"O16"}, "usb_tvs": {"O16"},
          "adc_filters": {"O19", "O20"}, "crystal_series": {"O17"}, "reset_button": {"O20"},
          "reset_button_plain": {"O20"}, "sensor_node": {"O16", "O17", "O19", "O20"}}


@pytest.fixture(scope="module")
def owner_rules():
    sys.path.insert(0, str(_CHECKS))
    yield importlib.import_module("owner_rules")
    sys.path.remove(str(_CHECKS))


@pytest.mark.skipif(not KICAD_CLI, reason="kicad-cli is not installed")
@pytest.mark.parametrize("name", NAMES)
def test_a_built_sheet_has_none_of_the_faults(name, tmp_path, owner_rules):
    spec = owner_circuit(name)
    r = _build(spec, tmp_path, strict_footprints=False)
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]["reason"]
    assert r["netlist_partition"]["ok"]
    assert r["schematic_erc"]["errors_by_type"] == {}
    said = owner_rules.check(tmp_path / "p.kicad_sch", spec)
    small = {k: said[k] for k in owner_rules.SUPPORT}
    assert all(v["checked"] for v in small.values()), small
    assert {k: v["findings"] for k, v in small.items() if v["findings"]} == {}
    assert {k for k, v in small.items() if v["applicable"]} >= _ABOUT[name] | {"O18"}


# --- a supply is a symbol, not a text ----------------------------------------------

_STRAPS = """
U1 | L293D | Driver_Motor:L293D | Package_DIP:DIP-16_W7.62mm
RV1 | 10k | Device:R_Potentiometer | Potentiometer_THT:Potentiometer_Bourns_3296W_Vertical
J1 | IO | x4
"""


def _shown(parts, nets):
    d = draw(written(parts, nets)).drawing
    return {n for n, *_ in d.powers}, {n for n, *_ in d.labels}, d


def test_a_supply_that_only_inputs_or_one_pin_read_has_its_symbol(tmp_path):
    powers, texts, d = _shown(_STRAPS, """
+5V: U1.16 U1.8 J1.1
GND: U1.4 U1.5 U1.12 U1.13 J1.2
+3V3: U1.1 U1.9
+12V: RV1.3
-12V: RV1.1
SET: RV1.2 U1.2
Y: U1.3 J1.3
Z: U1.6 J1.4
""")
    assert powers >= {"+5V", "GND", "+3V3", "+12V", "-12V"}
    assert not texts & powers
    if KICAD_CLI:
        assert set(_erc(tmp_path, sheet_text(d))) <= {"pin_not_connected", "pin_not_driven"}


def test_a_supply_wired_like_a_signal_has_its_symbol(tmp_path):
    """``VSSA`` at the reference pin of a converter: no supply pin reads it, so it is drawn as a
    signal, and only the last step gives it the symbol."""
    parts, nets = """
U1 | MCP3201 | Analog_ADC:MCP3201 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
C1 | 100nF
J1 | IO | x6
""", """
+5V: U1.8 J1.1
GND: U1.4 U1.3 J1.2 C1.2
VSSA: U1.1 C1.1 J1.3
AIN: U1.2 J1.4
SCK: U1.7 J1.5
SDO: U1.6 J1.6
"""
    spec = written(parts, nets)
    reading = Reading(spec)
    assert Model(reading.source, reading).c("VSSA") == "S"
    powers, texts, d = _shown(parts, nets)
    assert "VSSA" in powers
    assert "VSSA" not in texts
    if KICAD_CLI:
        assert set(_erc(tmp_path, sheet_text(d))) <= {"pin_not_connected", "pin_not_driven"}


def test_each_piece_of_a_supply_in_pieces_has_the_symbol():
    """The names joined them, so a symbol for only one piece would have cut the net."""
    spec = written("U1 | MCP3201 | Analog_ADC:MCP3201 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm\n"
                   "C1 | 100nF\nJ1 | IO | x3", "+5V: U1.8 J1.1\nGND: U1.4 U1.3 J1.2 C1.2\n"
                   "VSSA: U1.1 C1.1 J1.3")
    reading = Reading(spec)
    m = Model(reading.source, reading)
    d = Drawing(spec)
    for ref, x in (("J1", 20), ("C1", 50), ("U1", 80)):
        d.place(ref, (x * G, 40 * G))
    at = {r: next(q for q in d.pins(r) if q.net == "VSSA") for r in ("J1", "C1", "U1")}
    for r, way in (("J1", at["J1"].out[0]), ("U1", at["U1"].out[0])):
        x, y = at[r].at
        end = (round(x + 3 * way * G, 4), y)
        d.wire("VSSA", (x, y), end)
        d.label("VSSA", end, "left" if way > 0 else "right")
    (x, y), (x1, y1) = at["C1"].at, at["U1"].at
    d.wire("VSSA", (x, y), (x, y1), (round(x1 + 3 * at["U1"].out[0] * G, 4), y1))
    before = netcheck(d) - {"GND", "+5V"}
    assert not before
    name_author_nets(d, m)
    assert not [lb for lb in d.labels if lb[0] == "VSSA"]
    assert len([p for p in d.powers if p[0] == "VSSA"]) == 2
    assert "VSSA" not in netcheck(d)


@pytest.mark.parametrize(("ref", "unnamed", "drawn_as"), [
    ("PS1", False, "P"), ("U9", False, "S"), ("U9", True, "P")])
def test_what_a_chip_gives_by_a_plain_output_stays_a_wire(ref, unnamed, drawn_as):
    """A supply pin reads the net of a converter module; the owner's exception is for chips."""
    spec = written(f"""
{ref} | MODULE | Amplifier_Operational:TLV2371DBV | Package_TO_SOT_SMD:SOT-23-5
U1 | L293D | Driver_Motor:L293D | Package_DIP:DIP-16_W7.62mm
C1 | 100nF
""", f"""
+5V: {ref}.1 U1.16 C1.1
GND: {ref}.2 U1.4 C1.2
""")
    reading = Reading(spec)
    m = Model(reading.source, reading)
    if unnamed:
        m.kind[ref] = "unknown"         # nobody can name it
    else:
        assert m.kind[ref] in CHIPS     # by its symbol a module looks like one
    assert m._class("+5V", m.nodes_of["+5V"]) == drawn_as


# --- a small step in a wire --------------------------------------------------------

def _stepped(length=1.27):
    """R1 - R2 lying, with a step in the wire between them, and C1 standing on the left run."""
    d = Drawing(written("""
R1 | 1k
R2 | 1k
C1 | 1nF
""", "A: R1.2 R2.1 C1.1\nIN: R1.1\nOUT: R2.2\nGND: C1.2"),
                kinds={"R1": "resistor", "R2": "resistor", "C1": "capacitor"})
    d.place("R1", (50.8, 50.8), 90)
    d.place("R2", (88.9, 50.8 + length), 90)
    d.place("C1", (63.5, 58.42))
    at = {(r, q.num): q.at for r in d.parts for q in d.pins(r)}
    left, right, top = (at[k] for k in (("R1", "2"), ("R2", "1"), ("C1", "1")))
    x = 76.2
    d.wires = [("A", left, (x, left[1])), ("A", (x, left[1]), (x, right[1])),
               ("A", (x, right[1]), right), ("A", (top[0], left[1]), top)]
    return d


def test_a_step_of_one_grid_step_is_taken_out_and_a_real_turn_stays():
    d = _stepped()
    assert len(kinks._steps(d)) == 1
    assert kinks.straighten(d)
    at = {(r, q.num): q.at for r in d.parts for q in d.pins(r)}
    assert at["R1", "2"][1] == at["R2", "1"][1]
    assert kinks._steps(d) == []
    turned = _stepped(7.62)
    before = json.dumps([list(map(list, w[1:])) for w in turned.wires])
    assert not kinks.straighten(turned)
    assert json.dumps([list(map(list, w[1:])) for w in turned.wires]) == before


def test_the_pair_of_a_usb_socket_has_no_step():
    assert kinks._steps(draw(owner_circuit("usb_c_array")).drawing) == []


def test_a_step_with_a_branch_at_its_corner_is_a_step_too():
    """C1 hangs from the lower corner, in line with the step: one wire goes on there, one ends."""
    d = _stepped()
    d.place("C1", (76.2, 63.5))
    top = next(q.at for q in d.pins("C1") if q.num == "1")
    d.wires[-1] = ("A", d.wires[1][2], top)
    assert top[0] == d.wires[1][2][0]
    assert len(kinks._steps(d)) == 1
    assert kinks.straighten(d)
    assert kinks._steps(d) == []


def test_a_wire_along_the_outline_of_a_part_is_too_close():
    d = Drawing(written("J1 | IO | x4", "A: J1.1"), kinds={"J1": "connector"})
    d.place("J1", (50.8, 50.8))
    x0, y0, x1, _y1 = d.body("J1")
    for up, seen in ((0.3, 1), (1.27, 0)):
        d.wires = [("A", (x0, y0 - up), (x1, y0 - up))]
        assert kinks._close(d) == seen
