"""#785 — a supply or ground wire that runs far across the sheet to the next group of parts
becomes a symbol at each of the two. The rail inside a group stays whole (O2)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import layout
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.grid import G
from silkrein.schematic.authoring.rule_layout.long_rails import LONG, split_long_rails
from silkrein.schematic.authoring.rule_layout.loops import way_between
from silkrein.schematic.authoring.rule_layout.paint import tidy
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.scene import Scene
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

from tests._circuits_366 import written

_RAILS = {"+5V": "P", "GND": "G", "-5V": "P"}
MODEL = SimpleNamespace(c=lambda n: _RAILS.get(n, "S"), below=lambda n: n == "-5V",
                        # no capacitor is there for a supply
                        d=SimpleNamespace(parts=(), net_of={}), bank=[],
                        reading=SimpleNamespace(alone=None))


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Device:R" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _faults(d):
    return (sum(metrics(d)["counts"].values()),)


def _two(net, steps, rows=0):
    """R1 and R2, ``steps`` apart, on one wire of ``net`` with one symbol at R1."""
    other = 1 if net == "+5V" else 2
    d = Drawing(written("R1 | 10k\nR2 | 10k",
                        f"{net}: R1.{other} R2.{other}\nA: R1.{3 - other}\nB: R2.{3 - other}"))
    d.place("R1", (20 * G, 40 * G))
    d.place("R2", ((20 + steps) * G, (40 + rows) * G))
    a, b = (next(q.at for q in d.pins(r) if q.net == net) for r in ("R1", "R2"))
    d.wire(net, a, (b[0], a[1]), b)
    d.power(net, a, 180 if net == "-5V" else 0)
    tidy(d)
    assert netcheck(d) == set()
    return d, a, b


@pytest.mark.parametrize("net", ["+5V", "GND", "-5V"])
def test_a_long_wire_between_two_groups_becomes_a_second_symbol(net):
    d, a, b = _two(net, LONG + 10)
    assert split_long_rails(d, MODEL, Scene, _faults)
    turn = 180 if net == "-5V" else 0
    assert sorted(d.powers) == [(net, a, turn), (net, b, turn)]
    assert [w for w in d.wires if w[0] == net] == []
    assert netcheck(d) == set()
    assert metrics(d)["counts"] == {}


def test_a_short_wire_stays():
    d, _a, _b = _two("GND", LONG - 1)
    before = (list(d.wires), list(d.powers))
    assert not split_long_rails(d, MODEL, Scene, _faults)
    assert (d.wires, d.powers) == before


def test_a_cut_that_breaks_a_rule_is_taken_back():
    """What speaks against the drawing rises with every symbol here, as O2 does inside a group."""
    d, _a, _b = _two("GND", LONG + 10)
    before = (list(d.wires), list(d.powers))
    assert not split_long_rails(d, MODEL, Scene, lambda d: (0, len(d.powers)))
    assert (d.wires, d.powers) == before


def test_no_cut_where_the_far_side_has_no_room_for_a_symbol():
    d, _a, b = _two("GND", LONG + 10)
    y = b[1]
    for k in range(1, 12):  # wires of another net all round the foot of R2
        d.wire("A", (b[0] - 12 * G, y + k * G), (b[0] + 12 * G, y + k * G))
    before = (list(d.wires), list(d.powers))
    assert not split_long_rails(d, MODEL, Scene, _faults)
    assert (d.wires, d.powers) == before


def test_a_symbol_at_the_end_of_a_long_wire_comes_to_its_pin():
    d, a, b = _two("GND", LONG + 10)
    d.wires = [w for w in d.wires if w[0] != "GND"]
    far = (a[0], a[1] + (LONG + 5) * G)
    d.wire("GND", a, far)
    d.powers = [("GND", far, 0), ("GND", b, 0)]
    assert split_long_rails(d, MODEL, Scene, _faults)
    assert sorted(d.powers) == [("GND", a, 0), ("GND", b, 0)]
    assert netcheck(d) == set()


def test_a_part_that_is_cut_off_joins_the_rail_of_its_neighbour():
    """R3 hung from the far R2 and not from R1 beside it. It gets no symbol of its own."""
    d = Drawing(written("R1 | 10k\nR2 | 10k\nR3 | 10k",
                        "GND: R1.2 R2.2 R3.2\nA: R1.1\nB: R2.1\nC: R3.1"))
    d.place("R1", (20 * G, 40 * G))
    d.place("R3", (32 * G, 40 * G))
    d.place("R2", (32 * G, (50 + LONG) * G))
    r1, r2, r3 = (next(q.at for q in d.pins(r) if q.net == "GND") for r in ("R1", "R2", "R3"))
    aside = round(r3[0] + 5 * G, 4)
    d.wire("GND", r3, (r3[0], r3[1] + G), (aside, r3[1] + G), (aside, r2[1]), r2)
    d.powers = [("GND", r1, 0), ("GND", r2, 0)]
    tidy(d)
    assert netcheck(d) == set()
    assert split_long_rails(d, MODEL, Scene, _faults)
    assert sorted(d.powers) == [("GND", r1, 0), ("GND", r2, 0)]
    assert way_between(d, "GND", r1, r3)
    assert netcheck(d) == set()


def test_the_rail_inside_a_group_stays_whole():
    """The two capacitors of a regulator hang from one ground, whatever the length asked for: the
    owner's rules find a cut there, and it is taken back."""
    spec = written("U1 | AP2112K-3.3 | Regulator_Linear:AP2112K-3.3\nC1 | 1uF\nC2 | 1uF",
                   "+5V: U1.1 U1.3 C1.1\nGND: U1.2 C1.2 C2.2\n+3V3: U1.5 C2.1")
    d, m, _trace = layout.lay_out(Reading(spec), spec, 200)
    grounds = [g for g in d.powers if g[0] == "GND"]
    assert len(grounds) == 1
    split_long_rails(d, m, Scene, lambda d: layout.marks_down(d, m), long=1)
    assert [g for g in d.powers if g[0] == "GND"] == grounds
