"""#786 — two ways a right wire is read wrongly: the wire of a resistor runs past its row and
turns back, and an upright wire stands at the very end of a net name."""
from __future__ import annotations

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.grid import G
from silkrein.schematic.authoring.rule_layout.near_misses import (
    beside_names,
    clear_of_their_wires,
    off_the_names,
    straight_pulls,
    turned_back,
)
from silkrein.schematic.authoring.rule_layout.paint import tidy
from silkrein.schematic.authoring.rule_layout.scene import Scene
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

from tests._circuits_366 import written


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Device:R" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _faults(d):
    return sum(metrics(d)["counts"].values())


def _pull_up(turn):
    """R1 hangs from +5V beside the level wire of R2, 6 rows under its pin. Its own wire goes down
    to ``turn`` rows under the pin, then left, and from there to that wire."""
    d = Drawing(written("R1 | 10k\nR2 | 10k", "+5V: R1.1\nA: R1.2 R2.2\nB: R2.1"))
    d.place("R1", (60 * G, 20 * G))
    x, y = next(q.at for q in d.pins("R1") if q.net == "A")
    row = round(y + 6 * G, 4)
    d.place("R2", (40 * G, row), 90)
    corner, left = round(y + turn * G, 4), 54 * G
    d.wire("A", next(q.at for q in d.pins("R2") if q.net == "A"), (left, row))
    d.wire("A", (x, y), (x, corner), (left, corner), (left, row))
    d.power("+5V", next(q.at for q in d.pins("R1") if q.net == "+5V"), 0)
    tidy(d)
    assert netcheck(d) == set()
    return d, (x, y), row


def test_a_pull_up_whose_wire_turns_back_is_wired_straight():
    d, (x, y), row = _pull_up(turn=10)
    assert turned_back(d) == [("A", "R1")]
    assert metrics(d)["counts"]["wire_turns_back"] == 1
    assert straight_pulls(d, Scene, _faults)
    tidy(d)
    assert turned_back(d) == []
    assert netcheck(d) == set()
    assert ("A", (x, y), (x, row)) in d.wires
    assert max(b[1] for n, *ab in d.wires if n == "A" for b in ab) == row


def test_a_wire_that_steps_aside_on_its_way_does_not_turn_back():
    d, _pin, _row = _pull_up(turn=3)
    assert turned_back(d) == []
    before = list(d.wires)
    assert not straight_pulls(d, Scene, _faults)
    assert d.wires == before


def test_a_wire_that_has_to_go_round_stays():
    """Something stands under the resistor: it is counted, and drawn as it was."""
    d, (x, y), _row = _pull_up(turn=10)
    d.wire("B", (x - 2 * G, y + 3 * G), (x + 2 * G, y + 3 * G))
    before = list(d.wires)
    assert not straight_pulls(d, Scene, _faults)
    assert d.wires == before
    assert metrics(d)["counts"]["wire_turns_back"] == 1


def _named(length, gap):
    """``DATA`` written at the left end of a level wire of ``length`` steps, and an upright wire of
    another net ``gap`` millimetres past the end of the name."""
    d = Drawing(written("R1 | 10k\nR2 | 10k", "DATA: R1.1\nB: R2.1\nX: R1.2 R2.2"))
    d.place("R1", (100 * G, 100 * G))
    d.place("R2", (120 * G, 100 * G))
    at = (20 * G, 40 * G)
    d.wire("DATA", at, ((20 + length) * G, at[1]))
    d.label("DATA", at)
    end = d.label_box("DATA", at, "right")[2]
    x = round((end + gap) / G) * G
    d.wire("B", (x - 10 * G, 30 * G), (x, 30 * G), (x, 39.5 * G), (x + 20 * G, 39.5 * G))
    return d, x


def test_a_name_with_room_beside_it_is_no_near_miss():
    d, _x = _named(4, 4.0)
    assert beside_names(d) == []


def test_a_wire_at_the_end_of_a_name_steps_aside():
    d, x = _named(4, 1.0)
    assert beside_names(d) == [("DATA", "B")]
    assert metrics(d)["counts"]["wire_beside_name"] == 1
    joined = netcheck(d)
    assert off_the_names(d, Scene, _faults)
    assert beside_names(d) == []
    assert netcheck(d) == joined
    assert min(a[0] for n, a, b in d.wires if n == "B" and a[0] == b[0]) > x


def test_a_name_slides_along_its_own_wire_first():
    d, x = _named(4, 1.0)
    d.wire("DATA", (10 * G, 40 * G), (20 * G, 40 * G))
    assert off_the_names(d, Scene, _faults)
    assert beside_names(d) == []
    ((_net, at, _side),) = d.labels
    assert at[0] < 20 * G
    assert any(n == "B" and a[0] == b[0] == x for n, a, b in d.wires)


def _grounded_pair():
    """R1 and R2 lie one over the other; an upright wire joins their ground pins two steps out.
    The ground symbol stands one step inside it, on the wire of the lower pin, and points left."""
    spec = written("R1 | 10k\nR2 | 10k", "GND: R1.1 R2.1\nA: R1.2\nB: R2.2")
    d = Drawing(spec)
    for ref, row in (("R1", 20), ("R2", 24)):
        d.place(ref, (60 * G, row * G), 90)
    ends = sorted((q.at for r in ("R1", "R2") for q in d.pins(r) if q.net == "GND"),
                  key=lambda p: p[1])  # fmt: skip
    way = next(q.out[0] for q in d.pins("R1") if q.net == "GND")
    far = round(ends[0][0] + 2 * way * G, 4)
    d.wire("GND", ends[0], (far, ends[0][1]), (far, ends[1][1]), ends[1])
    foot = (round(far - way * G, 4), ends[1][1])
    d.power("GND", foot, 270 if way < 0 else 90)
    tidy(d)
    assert netcheck(d) == set()
    return d, foot, far


def test_the_wire_of_a_ground_symbol_runs_through_its_foot():
    d, foot, far = _grounded_pair()
    assert metrics(d)["wire_on_glyph"]
    assert clear_of_their_wires(d, Scene, _faults)
    tidy(d)
    assert not metrics(d)["wire_on_glyph"]
    assert netcheck(d) == set()
    assert d.powers[0][1] == foot
    assert not any(p[0] == far for n, *ab in d.wires if n == "GND" for p in ab)


def test_the_symbol_moves_where_the_wire_cannot():
    d, foot, far = _grounded_pair()
    d.notes.append(("x", (foot[0], round(foot[1] - 2 * G, 4))))  # in the way of the wire
    assert clear_of_their_wires(d, Scene, _faults)
    assert d.powers[0][1] == (far, foot[1])
    assert not metrics(d)["wire_on_glyph"]
    assert netcheck(d) == set()


def test_a_ground_symbol_at_the_end_of_its_wire_is_left():
    d, foot, far = _grounded_pair()
    d.powers[0] = ("GND", (far, foot[1]), d.powers[0][2])
    before = list(d.wires), list(d.powers)
    assert not clear_of_their_wires(d, Scene, _faults)
    assert (d.wires, d.powers) == before
