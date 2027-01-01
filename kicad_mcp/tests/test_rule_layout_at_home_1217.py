"""#1217 — what belongs to a part is drawn at that part.

The owner on four sheets: "C7 should be the decap for U3", "if V_BATT is and output, the net label
should be placed outward of the voltage follower", "feedback of 5V is preferred", and "C59,C61,C71
could be a separate decap structure".
"""
from __future__ import annotations

import itertools
import json
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw
from silkrein.schematic.authoring.rule_layout.arrange import Task, first
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck, pieces
from silkrein.schematic.authoring.rule_layout.cost import COST
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.grid import G
from silkrein.schematic.authoring.rule_layout.long_rails import (
    LONG,
    _put,
    split_long_rails,
)
from silkrein.schematic.authoring.rule_layout.own_ground import Bypass, OwnGround, bypass
from silkrein.schematic.authoring.rule_layout.rails import _beside
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.rewire import _name_outputs
from silkrein.schematic.authoring.rule_layout.scene import Scene
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

from tests._circuits_366 import written

pytestmark = pytest.mark.skipif("Device:C" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")

_AMP = """
U1 | MCP1700-2502E | Regulator_Linear:MCP1700x-250xxTT
U3 | TLV9001 | Amplifier_Operational:MCP6001-OT
J1 | 5V IN | x2
J2 | OUT | x2
J3 | IN | x2
C1 | 10uF
C2 | 1uF
C3 | 1uF
C7 | 100nF
R3 | 10k
R4 | 10k
R5 | 100
"""
_AMP_NETS = """
+5V: J1.1 C1.1 C2.1 U1.3 U3.5 C7.1
+2V5: U1.2 C3.1 J3.2
GND: J1.2 C1.2 C2.2 C3.2 U1.1 U3.2 C7.2 R4.2 J2.2
SIG: J3.1 U3.3
FB: U3.4 R3.2 R4.1
AMP_OUT: U3.1 R3.1 R5.1
VOUT: R5.2 J2.1
"""
_FOLLOWER = """
U4 | LM321 | Amplifier_Operational:LM321
R9 | 100k
R10 | 33k
C15 | 100nF
C16 | 10nF
J1 | POWER | x3
"""
_FOLLOWER_NETS = """
+BATT: J1.1 R9.1
+3.3V: J1.2 U4.5 C15.1
GND: J1.3 U4.2 C15.2 C16.2 R10.2
HALF: R9.2 R10.1 C16.1 U4.1
V_BATT: U4.3 U4.4
"""
_BUCK = """
U5 | LM2596S-5 | Regulator_Switching:LM2596S-5
U2 | AMS1117-3.3 | Regulator_Linear:AMS1117-3.3
L1 | 68uH | Device:L
D2 | SS34 | Device:D_Schottky
C9 | 150uF
C4 | 100nF
C10 | 220uF
C5 | 100nF
J1 | IN | x2
"""
_BUCK_NETS = """
VCC: J1.1 C9.1 U5.1
GND: J1.2 C9.2 U5.3 U5.5 D2.2 C4.2 C10.2 U2.1 C5.2
SW: U5.2 D2.1 L1.1
+5V: L1.2 C4.1 C10.1 U5.4 U2.3
+3.3V: U2.2 C5.1
"""
_LOOSE = """
U1 | TLV9001 | Amplifier_Operational:MCP6001-OT
J1 | POWER | x2
J2 | SIGNALS | x3
C1 | 100uF
C2 | 100uF
C3 | 100uF
"""
_LOOSE_NETS = """
VDD: J1.1 U1.5
GND: J1.2 J2.3 U1.2 C1.2 C2.2 C3.2
IN: J2.1 U1.3
OUT: J2.2 U1.1 U1.4
+5V: C1.1 C2.1
+12V: C3.1
"""


def _drawn(parts, nets):
    got = draw(written(parts, nets), max_seconds=None)
    assert not got.report.declined
    assert netcheck(got.drawing) == set()
    return got


def _pin(d, ref, num):
    return next(q for q in d.pins(ref) if q.num == str(num))


def _joined(d, *pins):
    """Does one piece of drawn wire hold all these pins?"""
    piece = pieces(d)[0]
    return len({piece[ref, str(num)] for ref, num in pins}) == 1


# --- an amplifier ---------------------------------------------------------------
@pytest.fixture(scope="module")
def amp():
    return _drawn(_AMP, _AMP_NETS).drawing


def test_the_capacitor_of_an_amplifier_lies_at_its_supply_pin_where_the_supply_is_a_drawn_rail(amp):
    supply, cap = _pin(amp, "U3", 5), _pin(amp, "C7", 1)
    assert _joined(amp, ("U3", 5), ("C7", 1))
    assert abs(cap.at[0] - supply.at[0]) + abs(cap.at[1] - supply.at[1]) < 8 * G
    assert cap.out[1] == 0, "it lies"


def test_it_has_a_ground_of_its_own(amp):
    piece = pieces(amp)[0]
    assert [r for r in amp.parts for q in amp.pins(r)
            if q.net == "GND" and piece[r, q.num] == piece["C7", "2"]] == ["C7"]


def _lies_at(d, cap, pad, ref, num):
    """Does this capacitor lie at this pin, a few steps from it?"""
    end, pin = _pin(d, cap, pad), _pin(d, ref, num)
    return end.out[1] == 0 and _joined(d, (cap, pad), (ref, num)) \
        and abs(end.at[0] - pin.at[0]) + abs(end.at[1] - pin.at[1]) < 10 * G


def test_both_capacitors_of_an_amplifier_with_two_supplies_lie_at_its_pins():
    d = _drawn("""
U1 | L7805 | Regulator_Linear:L7805
U2 | L7905 | Regulator_Linear:L7905
U3 | OPA197 | Amplifier_Operational:OPA197xD
J1 | PWR | x3
J2 | SIG | x3
C1 | 330nF
C2 | 100nF
C3 | 330nF
C4 | 100nF
C5 | 100nF |  |  | U3 V+ decoupling
C6 | 100nF |  |  | U3 V- decoupling
""", """
+12V: J1.1 U1.1 C1.1
-12V: J1.3 U2.2 C3.2
+5V: U1.3 C2.1 U3.7 C5.1
-5V: U2.3 C4.2 U3.4 C6.2
GND: J1.2 U1.2 U2.1 C1.2 C2.2 C3.1 C4.1 C5.2 C6.1 J2.3
IN: J2.1 U3.3
OUT: U3.6 U3.2 J2.2
""").drawing
    assert _lies_at(d, "C5", 1, "U3", 7)
    assert _lies_at(d, "C6", 2, "U3", 4)


def test_the_small_capacitor_lies_at_the_supply_pin_and_not_at_the_one_that_switches_it_on():
    """The amplifier has the supply at its shutdown pin too, and a large capacitor beside."""
    d = _drawn("""
U1 | MCP1700-3302E | Regulator_Linear:MCP1700x-330xxTT
U3 | LMV601 | Amplifier_Operational:LMV601
J1 | 5V IN | x2
J2 | OUT | x2
C1 | 1uF
C2 | 1uF
C3 | 10uF |  |  | U3 bulk
C4 | 100nF |  |  | U3 decoupling
R3 | 10k
R4 | 10k
""", """
+5V: J1.1 C1.1 U1.3
+3V3: U1.2 C2.1 U3.6 U3.5 C3.1 C4.1 R4.1
GND: J1.2 C1.2 C2.2 U1.1 U3.2 C3.2 C4.2 R3.2 J2.2
MID: U3.1 R4.2 R3.1
VREF: U3.3 U3.4 J2.1
""").drawing
    assert _lies_at(d, "C4", 1, "U3", 6)


def test_a_chip_with_a_negative_supply_that_is_no_amplifier_has_its_capacitor_as_before():
    """On its other pins there is no room for one that lies."""
    d = _drawn("""
U1 | MCP1700-3302E | Regulator_Linear:MCP1700x-330xxTT
U3 | ADG5419 | Connector_Generic:Conn_01x08 |  | 1 D, 2 S1, 3 GND, 4 VDD, 5 VL, 6 IN, 7 VSS
J1 | PWR | x3
J2 | SIG | x4
C1 | 10uF
C5 | 100nF |  |  | U3 VDD decoupling
C6 | 100nF |  |  | U3 VSS decoupling
""", """
+5V: J1.1 U1.3 C1.1 U3.4 C5.1
-5V: J1.3 U3.7 C6.2
+3V3: U1.2 U3.5
GND: J1.2 U1.1 C1.2 U3.3 C5.2 C6.1
SW_IN: J2.1 U3.6
S1: J2.2 U3.2
S2: J2.3 U3.8
COM: J2.4 U3.1
""").drawing
    assert not any(metrics(d)["counts"].values()), metrics(d)["counts"]


def test_the_resistor_to_the_output_connector_lies_in_the_line(amp):
    assert {q.out[1] for q in amp.pins("R5")} == {0}
    assert _pin(amp, "U3", 1).at[0] < _pin(amp, "R5", 1).at[0] < _pin(amp, "R5", 2).at[0] \
        < _pin(amp, "J2", 1).at[0]


# --- the name of an output ------------------------------------------------------
def test_the_name_of_an_output_that_nobody_reads_stands_outward():
    d = _drawn(_FOLLOWER, _FOLLOWER_NETS).drawing
    (at, *_way), = [lb[1:] for lb in d.labels if lb[0] == "V_BATT"]
    assert at[0] > _pin(d, "U4", 4).at[0], "right of the output, not on the way back to the input"


def test_the_search_pays_for_a_name_beside_or_before_its_driver(monkeypatch):
    """It paid the same on either side of the amplifier."""
    reading = Reading(written(_FOLLOWER, _FOLLOWER_NETS))
    best = first(Task(reading, reading.source, 60))
    sv, s = next((sv, s) for sv, s in zip(best.svs, best.sols, strict=True) if "U4" in sv.names)
    chip = s.layf["U4"]
    price = COST["outward"]
    for column, extra in ((chip - 0.5, price), (chip, price), (chip + 0.5, 0)):
        lay = {**s.layf, "~V_BATT": column}
        monkeypatch.setitem(COST, "outward", price)
        with_it = sv.solve(lay, s.opt).cost
        monkeypatch.setitem(COST, "outward", 0)
        assert with_it - sv.solve(lay, s.opt).cost == pytest.approx(extra), column


# --- the feedback pin of a fixed regulator --------------------------------------
def test_the_feedback_pin_is_wired_to_the_supply_it_watches():
    d = _drawn(_BUCK, _BUCK_NETS).drawing
    assert _joined(d, ("U5", 4), ("L1", 2), ("C10", 1))


def _row(at, wires=(), powers=()):
    """Capacitors ``{ref: x}`` on one supply, as drawn, with a chip ``U1`` whose pin 1 is on it."""
    spec = written("\n".join([*(f"{r} | 100nF" for r in at if r != "U1"),
                              "U1 | X | Device:R"]),
                   f"+5V: {' '.join(f'{r}.1' for r in at)}\n"
                   f"GND: {' '.join(f'{r}.2' for r in at)}")
    d = Drawing(spec, kinds={"U1": "ic"})
    for r, x in at.items():
        d.place(r, (x * G, 100 * G))
    d.wires, d.powers = list(wires), list(powers)
    return d


@pytest.mark.parametrize("watching", [True, False])
def test_a_long_wire_to_a_pin_that_watches_a_supply_is_not_cut(watching):
    d = _row({"U1": 40, "C1": 40 + 2 * LONG})
    tops = [_pin(d, r, 1).at for r in ("U1", "C1")]
    row = min(y for _x, y in tops) - 4 * G
    ends = [(x, row) for x, _y in tops]
    d.wires = [("+5V", a, b) for a, b in [*zip(tops, ends, strict=True), tuple(ends)]]
    d.powers = [("+5V", ends[0], 0)]
    d.powers += [("GND", _pin(d, r, 2).at, 0) for r in ("U1", "C1")]
    m = SimpleNamespace(c=lambda n: "G" if n == "GND" else "P", below=lambda _n: False,
                        serves={}, bank=[], d=d, reading=SimpleNamespace(
                            alone=None, capacitor_role=lambda r: "bypass" if r == "C1" else None,
                            role=lambda r, p: "feedback" if watching and (r, p) == ("U1", "1")
                            else None))
    assert split_long_rails(d, m, Scene, lambda _d: (0,)) is not watching
    assert _joined(d, ("U1", 1), ("C1", 1)) is watching


def test_a_chip_that_only_watches_a_supply_is_not_fed_by_it():
    """Two chips on two wires of a supply: the capacitor of one has no wire to the other. A pin
    that watches does not make its chip one of them."""
    d = _row({"U1": 40, "C1": 60})
    ends = [_pin(d, r, 1).at for r in ("U1", "C1")]
    serves = Bypass({"C1": "U9"})
    assert not OwnGround(d, serves).one_group(ends)
    serves.watching = frozenset({("U1", "1")})
    assert OwnGround(d, serves).one_group(ends)


def _grounds(d):
    """The capacitors on each piece of ground wire."""
    piece, on = pieces(d)[0], defaultdict(set)
    for r in d.parts:
        for q in d.pins(r):
            if q.net == "GND" and r[0] == "C":
                on[piece[r, q.num]].add(r)
    return sorted(sorted(refs) for refs in on.values())


def test_a_fixed_regulator_keeps_one_ground_under_its_input_and_its_output_capacitor():
    """Its feedback pin is its only pin on the output: it still says whose capacitor that is."""
    parts = "\n".join(line for line in _BUCK.splitlines() if line[:2] not in ("U2", "C4", "C5"))
    d = _drawn(parts + "\nJ2 | OUT | x2", """
VCC: J1.1 C9.1 U5.1
GND: J1.2 C9.2 U5.3 U5.5 D2.2 C10.2 J2.2
SW: U5.2 D2.1 L1.1
+5V: L1.2 C10.1 U5.4 J2.1
""").drawing
    assert _grounds(d) == [["C10", "C9"]]
    assert _joined(d, ("U5", 4), ("L1", 2), ("C10", 1))


def test_the_wire_to_the_feedback_pin_stays_where_the_supply_has_another_symbol():
    """A few symbols name every part of a supply, and the rail was given up for them."""
    got = _drawn(_BUCK.replace("C5 | 100nF", "C5 | 1uF\nC3 | 100nF\nJ2 | SIG | x3\n"
                               "U1 | MCP6001 | Amplifier_Operational:MCP6001-OT"), """
VCC: J1.1 C9.1 U5.1
GND: J1.2 C9.2 U5.3 U5.5 D2.2 C10.2 C3.2 C4.2 C5.2 U1.2 U2.1 J2.3
SW: U5.2 D2.1 L1.1
+5V: L1.2 C10.1 U5.4 U1.5 U2.3 C3.1 C4.1
+3.3V: U2.2 C5.1
IN: J2.1 U1.3
OUT: U1.1 U1.4 J2.2
""")
    assert _joined(got.drawing, ("U5", 4), ("L1", 2))
    assert not got.report.missed


def test_the_capacitors_at_two_supply_connectors_are_no_group():
    d = _drawn("""
J1 | 12V | x2
J2 | 5V | x2
J3 | LOAD1 | x2
J4 | LOAD2 | x2
J5 | CTRL | x3
Q1 | AO3400A | Transistor_FET:AO3400A
Q2 | AO3400A | Transistor_FET:AO3400A
R1 | 100k
R2 | 100k
C1 | 100uF
C2 | 100uF
""", """
+12V: J1.1 C1.1 J3.1
+5V: J2.1 C2.1 J4.1
GND: J1.2 J2.2 J5.3 Q1.2 Q2.2 R1.2 R2.2 C1.2 C2.2
L1: J3.2 Q1.3
L2: J4.2 Q2.3
G1: J5.1 Q1.1 R1.1
G2: J5.2 Q2.1 R2.1
""").drawing
    assert _grounds(d) == [["C1"], ["C2"]]


# --- capacitors that no chip is known for ---------------------------------------
def _bank(caps, blocks=None):
    """The drawing of an amplifier with nets of its own, and capacitors that hang on nothing:
    ``[(upper net, lower net, value, symbol)]``."""
    nets = {"VDD": ["J1.1", "U1.5"], "GND": ["J1.2", "J2.3", "U1.2"], "IN": ["J2.1", "U1.3"],
            "OUT": ["J2.2", "U1.1", "U1.4"]}
    for k, (a, b, *_part) in enumerate(caps, 1):
        nets.setdefault(a, []).append(f"C{k}.1")
        nets.setdefault(b, []).append(f"C{k}.2")
    parts = [line for line in _LOOSE.splitlines() if line[:1] in ("U", "J")]
    parts += [f"C{k} | {c[2]} | {c[3] if len(c) > 3 else 'Device:C'}"
              for k, c in enumerate(caps, 1)]
    spec = written("\n".join(parts), "\n".join(f"{n}: {' '.join(p)}" for n, p in nets.items()))
    for p in spec["parts"]:
        if blocks:
            p["subsystem"] = blocks.get(p["ref"], "amp")
    got = draw(spec, max_seconds=None)
    assert not got.report.declined
    assert netcheck(got.drawing) == set()
    assert not any(metrics(got.drawing)["counts"].values()), metrics(got.drawing)["counts"]
    return got


@pytest.mark.parametrize("caps", [
    [("AGND", "GND", "100nF")] * 2,
    [("+5V_USB_VBUS_FUSED", "GND", "10uF"), ("+12V", "GND", "10uF")],
    [("GND", "-12V_ANALOG", "1uF"), ("GND", "-5V_ANALOG", "1uF")],
    [("+5V", "GND", "10uF"), ("+5V", "GND", "100nF", "Device:C_Small")],
    [("+12V", "GND", "100nF")] * 2 + [("GND", "-12V", "100nF")] * 2,
    [("+5V", "GND", "100nF")] * 4 + [("+3V3", "GND", "100nF")] * 3,
], ids=["two grounds", "a long name", "long names below", "two sizes", "pairs", "seven"])
def test_a_group_of_loose_capacitors_has_no_fault(caps):
    _bank(caps)


def test_loose_capacitors_of_two_blocks_are_two_groups():
    got = _bank([("+5V", "GND", "100nF")] * 4, {"C1": "A", "C2": "B", "C3": "A", "C4": "B"})
    assert _grounds(got.drawing) == [["C1", "C3"], ["C2", "C4"]]
    assert _joined(got.drawing, ("C1", 1), ("C3", 1))
    assert not _joined(got.drawing, ("C1", 1), ("C2", 1))
    assert not got.report.missed
    assert {title for title, *_ in got.drawing.regions} >= {"A", "B"}


def test_a_capacitor_between_two_supplies_does_not_break_the_wire_of_the_others():
    """Its upper pin is in the row of the grounds."""
    d = _bank([("GND", "-12V", "100uF")] * 2 + [("GND", "-15V", "1uF")] * 2
              + [("+12V", "-12V", "1uF")] + [("+12V", "GND", "1uF")] * 2).drawing
    foot = {"C1": 1, "C2": 1, "C3": 1, "C4": 1, "C6": 2, "C7": 2}
    assert _joined(d, *foot.items()), "one ground"
    assert [n for n, *_ in d.powers].count("-15V") == 1


def test_capacitors_that_no_chip_is_known_for_are_one_group_of_their_own():
    d = _drawn(_LOOSE, _LOOSE_NETS).drawing
    assert _joined(d, ("C1", 2), ("C2", 2), ("C3", 2)), "one ground"
    assert _joined(d, ("C1", 1), ("C2", 1)), "one symbol for the supply they share"
    assert not _joined(d, ("C1", 2), ("U1", 2)), "apart from the other circuits"
    xs = sorted(_pin(d, r, 1).at[0] for r in ("C1", "C2", "C3"))
    assert all(b - a <= 11 * G for a, b in itertools.pairwise(xs))
    assert not any(xs[0] < x < xs[-1] for r in ("U1", "J1", "J2") for x in d.body(r)[::2])


# --- the rail beside a capacitor at a supply pin -------------------------------------
@pytest.mark.parametrize("lies", [True, False])
def test_no_capacitor_hangs_far_down_from_the_raised_symbol_of_an_amplifier(lies):
    """The symbol at C1 stands high. That of C2 is right below the rail, that of C3 far down."""
    d = _row({"C1": 40, "C2": 50, "C3": 60})
    feet = [(x, ("+5V", (x, y * G), 0), [(x, y * G), (x, 20 * G)])
            for x, y in ((40, 22), (50, 30), (60, 40))]
    piece = {f[1][1]: k for k, f in enumerate(feet)} | {_pin(d, "C1", 1).at: 0}
    serves = Bypass({"C1": "U1", "C2": "U1", "C3": "U1"})
    serves.at_pin = {"C1"} if lies else frozenset()
    assert _beside(d, "+5V", 20 * G, feet, piece.get, serves) == (feet[:2] if lies else feet)


# --- the name of an output -----------------------------------------------------------
def test_an_output_that_nobody_reads_keeps_its_name_where_a_wire_joined_its_pins():
    d = _drawn(_FOLLOWER, _FOLLOWER_NETS).drawing
    d.labels = []
    _name_outputs(d, SimpleNamespace(nodes={"~V_BATT": None}), ["V_BATT", "HALF"])
    assert [n for n, *_ in d.labels] == ["V_BATT"]
    assert netcheck(d) == set()


# --- the bar that a cut leaves ---------------------------------------------------
def _low_ground(at, lower=()):
    """These capacitors over one ground wire, as low as something further left would want it; and
    the sheet after the long wires are cut. Those of ``lower`` stand a little lower."""
    d = _row(at)
    for r in lower:
        d.place(r, (at[r] * G, 103 * G))
    feet = [_pin(d, r, 2).at for r in at]
    row = feet[0][1] + 12 * G
    ends = [(x, row) for x, _y in feet]
    d.wires = [("GND", a, b) for a, b in [*zip(feet, ends, strict=True), *itertools.pairwise(ends)]]
    d.powers = [("GND", ends[0], 0)] + [("+5V", _pin(d, r, 1).at, 0) for r in at]
    m = SimpleNamespace(c=lambda n: "G" if n == "GND" else "P", below=lambda _n: False, serves={},
                        bank=[], d=d,
                        reading=SimpleNamespace(alone=None, capacitor_role=lambda _r: "bypass",
                                                role=lambda _r, _p: None))
    assert split_long_rails(d, m, Scene, lambda _d: (0,))
    assert netcheck(d) == set()
    assert all(y <= feet[-1][1] + 3 * G for n, *ends in d.wires if n == "GND" for _x, y in ends)
    return d


def test_the_bar_of_a_cut_off_piece_comes_up_to_its_parts():
    assert _joined(_low_ground({"C1": 40, "C2": 50, "C3": 60 + 2 * LONG}), ("C1", 2), ("C2", 2))


def test_what_is_long_is_measured_before_a_bar_comes_up():
    """The wire down to the low bar and along it is long, the one along the raised bar is not."""
    d = _low_ground({"C1": 40, "C2": 40 + 2 * LONG, "C3": 40 + 3 * LONG - 4}, lower=["C3"])
    assert not _joined(d, ("C1", 2), ("C2", 2))
    assert not _joined(d, ("C2", 2), ("C3", 2))


def test_a_raised_bar_keeps_off_the_numbers_of_the_pins(monkeypatch):
    at = {"C1": 40, "C2": 50, "C3": 60 + 2 * LONG}
    close = _low_ground(at)
    monkeypatch.setattr(Drawing, "number_boxes", lambda d, ref: [
        (x - 2, y - 2, x - 0.4, y - 0.1) for x, y in [_pin(d, ref, 2).at]])
    clear = _low_ground(at)
    foot = _pin(clear, "C1", 2).at[1]
    bars = [max(a[1] for n, a, b in d.wires if n == "GND" and a[1] == b[1]) for d in (close, clear)]
    assert bars == [foot, pytest.approx(foot + G)]


def test_a_new_symbol_does_not_stand_inside_a_bracket_of_its_own_wire():
    """Three pins of a header on one bracket of ground wire, with the crosses of the open pins 4 and
    5 under its lower wire."""
    d = Drawing(written("J1 | HEADER | x5", "GND: J1.1 J1.2 J1.3\nA: J1.4\nB: J1.5"))
    d.place("J1", (60 * G, 60 * G))
    pins = {_pin(d, "J1", n).at: _pin(d, "J1", n) for n in (1, 2, 3)}
    way = _pin(d, "J1", 1).out[0]
    ends = [(x + 2 * way * G, y) for x, y in pins]
    d.wires = [("GND", a, b) for a, b in [*zip(pins, ends, strict=True), *itertools.pairwise(ends)]]
    crossed = [_pin(d, "J1", n).at for n in (4, 5)]

    class Crossed(Scene):
        def __init__(self, d):
            super().__init__(d)
            self.crosses = [(x - 2.2, y - 0.6, x + 0.9, y + 0.6) for x, y in crossed]

    assert _put(d, Crossed, ("GND", False), {*pins, *ends}, pins)
    (_net, at, _turn), = d.powers
    assert at[1] >= max(y for _x, y in pins), "it hangs from the lower wire"


def test_the_nearest_place_is_tried_where_the_sheet_gets_worse_with_the_symbol_further_off():
    """The cross of an open pin crowds the symbol right at C2. Every other place counts as worse."""
    d = _row({"C1": 40, "C2": 40 + 2 * LONG})
    feet = [_pin(d, r, 2).at for r in ("C1", "C2")]
    d.wires = [("GND", *feet)]
    d.powers = [("GND", feet[0], 0)] + [("+5V", _pin(d, r, 1).at, 0) for r in ("C1", "C2")]
    m = SimpleNamespace(c=lambda n: "G" if n == "GND" else "P", below=lambda _n: False, serves={},
                        bank=[], d=d,
                        reading=SimpleNamespace(alone=None, capacitor_role=lambda _r: None,
                                                role=lambda _r, _p: None))

    class Crossed(Scene):
        def __init__(self, d):
            super().__init__(d)
            x, y = feet[1]
            self.crosses = [(x + 1, y + 1, x + 2, y + 2)]

    asked = []

    def worse(d):
        away = [g for g in d.powers if g[0] == "GND" and g[1] not in feet]
        asked.append(len(away))
        return (len(away),)

    assert split_long_rails(d, m, Crossed, worse)
    assert 1 in asked, "the place with room came first"
    assert sorted(g[1] for g in d.powers if g[0] == "GND") == sorted(feet)


def test_the_supply_behind_a_connector_stands_left_of_what_it_feeds():
    """The owner's own sheet: the block of J1 and the regulator is smaller than the rest."""
    spec = json.loads((Path(__file__).parent / "data/sheet_layout_1006/timer_amp.json").read_text())
    d = draw(spec, max_seconds=None).drawing
    power = [q.at[0] for r in ("J1", "C1", "C2", "U1", "C3") for q in d.pins(r)]
    assert max(power) < min(q.at[0] for r in ("C5", "U2", "U3", "J2") for q in d.pins(r))
    assert _pin(d, "R5", 1).at[1] == _pin(d, "R5", 2).at[1], "R5 lies"
    assert _lies_at(d, "C7", 1, "U3", 5)


def test_the_reference_pin_of_a_regulator_on_ground_watches_no_supply():
    m = SimpleNamespace(bank=[], serves={}, d=SimpleNamespace(
        parts=(), net_of={("U9", "1"): "GND", ("U5", "4"): "+5V"}, is_ground=lambda n: n == "GND"),
        reading=SimpleNamespace(alone=None, role=lambda _r, _p: "feedback"))  # fmt: skip
    assert bypass(m).watching == {("U5", "4")}
