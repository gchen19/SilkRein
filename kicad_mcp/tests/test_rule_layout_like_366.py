"""#366: like channels are drawn alike, and a small group stands at the pin it serves.

The owner, of a button filter and of analog filters: "there's wonkiness".
"""
from __future__ import annotations

import functools
import json
import re
from pathlib import Path

import pytest
from silkrein.core.authoring.netlist_partition import check_netlist_partition
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, search, sheet_text
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.likeness import drawn_alike
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.sch_gd.verification.netlist import KICAD_CLI

from tests._circuits_366 import written
from tests._owner_circuits_366 import _HEAD, _MCU, _TVS, owner_circuit

pytestmark = pytest.mark.skipif("MCU_ST_STM32F0:STM32F030F4Px" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")


def _filters(count, clamped=False, turned=False):
    """``count`` RC filters from a header to the pins PA0, PA1, ... of a controller."""
    parts = [f"J1 | SENSORS | {_HEAD.format(n=count + 2)}", f"U1 | STM32F030F4P6 | {_MCU}",
             "C9 | 100nF"]
    nets, ground = [], f"GND: J1.{count + 2} C9.2 U1.15 U1.1"
    for i in range(1, count + 1):
        parts += [f"R{i} | 1k", f"C{i} | 10nF"] + [f"D{i} | PESD5V0 | {_TVS}"] * clamped
        pin = 6 + (count - i if turned else i - 1)
        nets += [f"AIN{i}: J1.{i + 1} R{i}.1" + f" D{i}.1" * clamped,
                 f"ADC{i}: R{i}.2 C{i}.1 U1.{pin}"]
        ground += f" C{i}.2" + f" D{i}.2" * clamped
    return written("\n".join(parts), "\n".join([*nets, "+3V3: J1.1 C9.1 U1.16 U1.5", ground]))


def _model(spec):
    reading = Reading(spec)
    return Model(reading.source, reading)


def _groups(spec):
    return [[c.nodes for c in group] for group in _model(spec).figures]


@functools.cache
def _drawn(name):
    return draw(owner_circuit(name))


# --- which parts are like channels --------------------------------------------------

def test_the_groups_come_from_the_circuit_and_not_from_the_names():
    spec = _filters(3)
    assert _groups(spec) == [[("R1", "C1"), ("R2", "C2"), ("R3", "C3")]]
    names = {"AIN1": "FOO", "AIN2": "LEVEL", "AIN3": "N7", "ADC1": "X", "ADC2": "B2", "ADC3": "Q",
             "R1": "R40", "R2": "R7", "R3": "R11", "C1": "C5", "C2": "C80", "C3": "C2"}
    other = json.loads(re.sub(r'"(A(?:IN|DC)\d|[RC][123])"', lambda m: f'"{names[m[1]]}"',
                              json.dumps(spec)))
    assert _groups(other) == [[("R40", "C5"), ("R7", "C80"), ("R11", "C2")]]


def test_a_group_stands_in_the_order_of_the_pins_of_the_chip():
    assert [c[0] for c in _groups(_filters(4, turned=True))[0]] == ["R4", "R3", "R2", "R1"]


def test_a_part_with_another_role_is_no_channel():
    spec = _filters(2)
    ground = next(n for n in spec["nets"] if n["name"] == "GND")
    ground["nodes"].remove(["C2", "2"])
    next(n for n in spec["nets"] if n["name"] == "+3V3")["nodes"].append(["C2", "2"])
    assert _groups(spec) == []


# --- a part between two channels (#926) ---------------------------------------------

def _resistors(count, value):
    return "\n".join(f"R{i} | {value}" for i in range(1, count + 1))


def _pairs():
    """Three pairs of signals from a header to a controller, a resistor in each line and one
    across each pair."""
    return written("J1 | in | x8\nU1 | ATtiny85 | MCU_Microchip_ATtiny:ATtiny85-20P\n"
                   + _resistors(9, "330"), """
GND: J1.2 U1.4
+5V: J1.1 U1.8
C0: J1.3 R1.2
B0: J1.4 R3.2
A0: U1.5 R1.1 R2.1
D0: U1.6 R2.2 R3.1
C1: J1.5 R4.2
B1: J1.6 R6.2
A1: U1.2 R4.1 R5.1
D1: U1.3 R5.2 R6.1
C2: J1.7 R7.2
B2: J1.8 R9.2
A2: U1.7 R7.1 R8.1
D2: U1.1 R8.2 R9.1
""")


def _collectors():
    """Five resistors in a row from one collector to the other, and five between two pins of the
    header: the middle ones, R3 and R8, look alike, and only R3 is between the transistors."""
    npn = "BC847 | Transistor_BJT:BC847 | Package_TO_SOT_SMD:SOT-23"
    return written(f"J1 | io | x6\nQ1 | {npn}\nQ2 | {npn}\n" + _resistors(10, "1k"), """
GND: J1.2 Q1.2 Q2.2
B1: J1.3 Q1.1
B2: J1.4 Q2.1
O1: Q1.3 R1.1
N1: R1.2 R2.1
N2: R2.2 R3.1
N3: R3.2 R4.1
N4: R4.2 R5.1
O2: R5.2 Q2.3
P1: J1.5 R6.1
P2: R6.2 R7.1
P3: R7.2 R8.1
P4: R8.2 R9.1
P5: R9.2 R10.1
P6: J1.6 R10.2
""")


def test_a_part_between_two_channels_belongs_to_neither():
    assert _groups(_pairs()) == [[("R1",), ("R3",), ("R7",), ("R4",), ("R6",), ("R9",)],
                                 [("R2",), ("R5",), ("R8",)]]
    ((one, other),) = _model(_collectors()).channels
    assert [one.nodes, other.nodes] == [("Q1", "R1", "R2"), ("Q2", "R5", "R4")]


@pytest.mark.skipif(not Path(KICAD_CLI).exists(), reason="kicad-cli is not installed")
@pytest.mark.parametrize("circuit", [_pairs, _collectors])
def test_a_sheet_with_a_part_between_two_channels_is_drawn(circuit, tmp_path):
    spec = circuit()
    result = draw(spec)
    assert not result.report.declined
    assert netcheck(result.drawing) == set()
    sheet = tmp_path / "s.kicad_sch"
    sheet.write_text(sheet_text(result.drawing))
    partition = check_netlist_partition(
        sheet, [(n["name"], [tuple(q) for q in n["nodes"]]) for n in spec["nets"]])
    assert partition["checked"]
    assert partition["ok"], partition


# --- how they are drawn -------------------------------------------------------------

@pytest.mark.parametrize(("count", "more"), [(2, {}), (3, {}), (5, {}), (3, {"clamped": True}),
                                             (4, {"turned": True})])
def test_filters_are_one_figure_repeated_at_one_pitch(count, more):
    result = draw(_filters(count, **more))
    ((refs, alike),) = result.report.like
    assert len(refs) == count and alike
    d = result.drawing
    assert len({d.parts[r].at_mm[0] for r in refs}) == 1
    assert not result.report.faults.get("wire_through_body")


def test_without_the_wish_the_search_draws_them_in_several_ways(monkeypatch):
    """Else the tests above would show nothing."""
    monkeypatch.setattr(search, "wishes", lambda _sv: [])
    assert [ok for _refs, ok in draw(_filters(3)).report.like] == [False]


def test_a_like_drawing_may_not_cost_a_crossing(monkeypatch):
    """Here the wish asks for the impossible: the arrangement there was is the one that stays."""
    spec = owner_circuit("usb_tvs")
    monkeypatch.setattr(search, "wishes", lambda _sv: [])
    before = draw(spec)

    class Never:
        def worth(self, _m, _s):
            return 1000.0

        def miss(self, _m, _s):
            return 1

        def price(self, _m, _s):
            return 40.0

        def starts(self, _m, lay, opt):
            yield lay, opt

    monkeypatch.setattr(search, "wishes", lambda _sv: [Never()])
    after = draw(spec)
    assert {r: p.at_mm for r, p in after.drawing.parts.items()} == \
        {r: p.at_mm for r, p in before.drawing.parts.items()}


@pytest.mark.parametrize("takes", [True, False])
def test_a_stop_while_a_wish_is_tried_gives_the_best_sheet_there_was(monkeypatch, takes):
    """What is shown and handed out is the best right sheet, not the try in hand."""
    spec = written(
        f"U1 | STM32F030F4P6 | {_MCU}\nJ1 | IO | {_HEAD.format(n=8)}\n"
        f"J2 | SENS | {_HEAD.format(n=6)}\nR1 | 1k\nC2 | 10nF\nR3 | 1k\nC4 | 10nF",
        "+3V3: U1.16 U1.5 J1.1\nGND: U1.15 U1.1 J1.2 C2.2 C4.2\nN0: J2.4 R1.1\n"
        "M0: R1.2 U1.17 C2.1\nN1: J2.5 R3.1 C4.1\nM1: R3.2 U1.20")
    seen, before = [], []
    real, descend = search._Search._wishes, search._Search._descend

    def wishes(self):
        before.append(self.top[0].cross)
        monkeypatch.setattr(search._Search, "_descend", trying)
        real(self)

    def trying(self, limit):
        self.stop.asked = lambda: seen.append(1) or len(seen) > 150
        descend(self, limit)

    monkeypatch.setattr(search, "ASK_EVERY", 0)
    monkeypatch.setattr(search._Search, "_wishes", wishes)
    got = draw(spec, max_seconds=None, asked=lambda: False,
               accept=(lambda _r: True) if takes else None)
    assert got.report.cut_short == search.REQUESTED
    assert (before[0], got.report.faults.get("crossing", 0)) == (0, 0)


def test_the_measure_sees_a_channel_that_stands_out():
    spec = owner_circuit("adc_filters")
    d, m = _drawn("adc_filters").drawing, _model(spec)
    assert [ok for _refs, ok in drawn_alike(m, d)] == [True]
    p = d.parts["C2"]
    try:
        d.place("C2", (p.at_mm[0] + 5.08, p.at_mm[1]), p.rotation_deg, p.mirror)
        assert [ok for _refs, ok in drawn_alike(m, d)] == [False]
    finally:
        d.place("C2", p.at_mm, p.rotation_deg, p.mirror)


# --- a small group at its pin -------------------------------------------------------

@pytest.mark.parametrize("name", ["reset_button", "reset_button_plain", "sensor_node"])
def test_the_reset_parts_hang_on_the_wire_of_the_pin(name):
    d = _drawn(name).drawing
    row = next(q.at[1] for r in d.parts for q in d.pins(r)
               if q.net == "NRST" and r in ("U1", "U2"))
    hung = [q for r in d.parts for q in d.pins(r) if q.net == "NRST" and q.out[0] == 0]
    assert len(hung) == 3
    level = [sorted((a[0], b[0])) for n, a, b in d.wires if n == "NRST" and a[1] == b[1] == row]
    assert all(any(x0 <= q.at[0] <= x1 for x0, x1 in level) for q in hung)


# --- a group that reads as alike already ------------------------------------------

def _buttons():
    """Two buttons with their pull-ups at neighbouring pins of a header."""
    return written("""
J1 | IO | Connector:Conn_01x07_Socket | x
J2 | ANT | Connector:Conn_01x01_Socket | x
J3 | POWER | Connector:Conn_01x02_Socket | x
R1 | 10k
R2 | 10k
SW1 | STOP | Switch:SW_Push | x
SW2 | START | Switch:SW_Push | x
""", """
+9V: J1.2 J1.5 J1.6 J3.2 R1.1 R2.1
GND: J1.1 J3.1 SW1.2 SW2.2
STOP: J1.3 R1.2 SW1.1
START: J1.4 R2.2 SW2.1
ANT: J1.7 J2.1
""")


def test_buttons_that_differ_in_their_widths_alone_stay_as_they_are(monkeypatch):
    """The wires of both pins ran straight, each with its pull-up above and its button below. The
    like drawing put one under the other, with a jog at the header."""
    with_wish = sheet_text(draw(_buttons()).drawing)
    monkeypatch.setattr(search._Search, "_wishes", lambda self: None)
    assert sheet_text(draw(_buttons()).drawing) == with_wish


def test_the_wish_takes_no_share_from_the_steps_after_it(monkeypatch):
    seen, wishes = [], search._Search._wishes

    def watched(self):
        before = self.max_evals
        wishes(self)
        seen.append((before, self.max_evals, bool(self.sv.wishes)))

    monkeypatch.setattr(search._Search, "_wishes", watched)
    assert draw(_filters(3)).drawing
    assert any(kept for *_n, kept in seen)
    assert all(before == after for before, after, _kept in seen)
