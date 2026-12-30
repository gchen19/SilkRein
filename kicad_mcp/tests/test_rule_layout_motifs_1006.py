"""#1006 — what the owner asked for on 2026-12-29 after rating 20 sheets of 17 to 33 parts: the
figure of a repeated stage, of a chain and of a ladder, names for digital signals once the wires are
hard to follow, and the parts between two pins of a chip right beside it."""
from __future__ import annotations

import functools
import itertools
from collections import Counter

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, layout, search, tangles
from silkrein.schematic.authoring.rule_layout.arrange import Task
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck, pieces
from silkrein.schematic.authoring.rule_layout.copies import as_copies, blocks, chains, stages
from silkrein.schematic.authoring.rule_layout.cost import ONE_ROW, _apart
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.digital import CROSSINGS, SHORT, at_once, short_search
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.pin_parts import between_pins
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.signal_names import names_for, signals

from tests._circuits_366 import written
from tests.test_rule_layout_wires_366 import CIRCUITS, WORDS

pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")

_SOT = "Package_TO_SOT_SMD:SOT-23"
_SO20 = "Package_SO:SOIC-20W_7.5x12.8mm_P1.27mm"
_SO8 = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"


def _drivers(count):
    """A controller that switches up to five loads, each by a transistor with its two resistors."""
    each, pins = range(1, count + 1), (5, 6, 7, 2, 3)
    parts = "\n".join(f"Q{k} | MMBT3904 | Transistor_BJT:MMBT3904 | {_SOT}\nR{k}1 | 1k\n"
                      f"R{k}2 | 10k\nJ{k} | LOAD{k} | x2" for k in each)
    nets = "\n".join(f"IO{k}: U1.{pins[k - 1]} R{k}1.1\nB{k}: R{k}1.2 R{k}2.1 Q{k}.1\n"
                     f"N{k}: Q{k}.3 J{k}.2" for k in each)
    return written(f"U1 | ATtiny85-20S | MCU_Microchip_ATtiny:ATtiny85-20S | {_SO8}\n{parts}",
                   f"+5V: U1.8 {' '.join(f'J{k}.1' for k in each)}\n"
                   f"GND: U1.4 {' '.join(f'Q{k}.2 R{k}2.2' for k in each)}\n{nets}")


def _model(spec):
    return Model(spec, Reading(spec))


def _ladder(bits):
    """An R-2R ladder on a header, the output on the last pin."""
    each = range(bits)
    parts = "\n".join(f"R{k}1 | 20k" + (f"\nR{k}2 | 10k" if k else "") for k in each)
    tap = [f"T{k}: R{k}1.2 " + (f"R{k}2.2 " if k else "R0.1 ")
           + (f"R{k + 1}2.1" if k + 1 < bits else f"J1.{bits + 1}") for k in each]
    return written(f"J1 | DAC | x{bits + 2}\nR0 | 20k\n{parts}",
                   "\n".join(f"D{k}: J1.{k + 1} R{k}1.1" for k in each)
                   + "\n" + "\n".join(tap) + f"\nGND: R0.2 J1.{bits + 2}")


def _leds(count):
    """A chain of LED chips from one connector."""
    each = range(1, count + 1)
    parts = "\n".join(f"D{k} | WS2812B | LED:WS2812B | LED_SMD:LED_WS2812B_PLCC4_5.0x5.0mm_P3.2mm"
                      for k in each)
    links = "\n".join(f"L{k}: D{k}.2 D{k + 1}.4" for k in each if k < count)
    return written(f"J1 | IN | x3\n{parts}",
                   f"+5V: J1.1 {' '.join(f'D{k}.1' for k in each)}\n"
                   f"GND: J1.3 {' '.join(f'D{k}.3' for k in each)}\nDIN: J1.2 D1.4\n{links}")


@functools.cache
def _drawn(what, count):
    got = draw(what(count), max_parts=None)
    assert got.drawing is not None, got.report.declined
    assert not netcheck(got.drawing)
    return got


def _middle(d, ref):
    x0, y0, x1, y1 = d.body(ref)
    return (x0 + x1) / 2, (y0 + y1) / 2


# --- a repeated stage ---------------------------------------------------------------
def test_three_equal_drivers_are_copies_and_two_are_not():
    m = _model(_drivers(3))
    (group,) = stages(m)
    assert len(group) == 3
    _names, told, bare = as_copies(m)
    assert told == {"IO1", "IO2", "IO3"}  # what the controller drives them with goes by name
    assert {("J1", "1"), ("J2", "1"), ("J3", "1")} <= bare  # each has a supply symbol of its own
    assert set(Counter(blocks(m).values()).values()) == {4}  # a transistor, two resistors, a load
    assert stages(_model(_drivers(2))) == []


def test_the_stages_look_alike_and_no_rail_runs_through_them():
    d = _drawn(_drivers, 3).drawing
    own = [[(round(x - _middle(d, f"Q{k}")[0], 2), round(y - _middle(d, f"Q{k}")[1], 2))
            for x, y in (_middle(d, r) for r in (f"R{k}1", f"R{k}2", f"J{k}"))] for k in (1, 2, 3)]
    assert own[0] == own[1] == own[2]
    wire, _find, _names = pieces(d)
    assert len({wire[f"J{k}", "1"] for k in (1, 2, 3)}) == 3
    assert wire["Q1", "3"] == wire["J1", "2"]  # the load stays on its wire


# --- a ladder ---------------------------------------------------------------------
def test_a_ladder_is_read_from_its_far_end_to_its_output():
    m = _model(_ladder(6))
    assert m.ladders == [[f"T{k}" for k in range(6)]]
    assert m.ladder_bits == {f"D{k}" for k in range(6)}
    # the foot of a rung has the bit's name, and the output has its own at the connector
    assert as_copies(m)[1] == {f"D{k}" for k in range(6)} | {"T5"}


def test_three_taps_are_no_ladder():
    m = _model(_ladder(3))
    assert m.ladders == []
    assert m.ladder_bits == set()


def test_the_spine_of_a_ladder_lies_in_a_line_and_its_rungs_hang_alike():
    d = _drawn(_ladder, 6).drawing
    spine = [_middle(d, f"R{k}2") for k in range(1, 6)]
    assert len({y for _x, y in spine}) == 1
    assert spine == sorted(spine)
    # the last rung hangs right at the output, with no piece of the spine over it
    assert len({round(_middle(d, f"R{k}1")[1], 2) for k in range(5)}) == 1
    assert not metrics(d).get("crossing")


# --- a chain ------------------------------------------------------------------------
def test_the_chips_of_a_chain_stand_level_in_their_order():
    m = _model(_leds(5))
    assert chains(m) == [[f"D{k}" for k in range(1, 6)]]
    d = _drawn(_leds, 5).drawing
    at = [_middle(d, f"D{k}") for k in range(1, 6)]
    assert len({y for _x, y in at}) == 1
    assert at == sorted(at)


def test_two_chips_are_no_chain():
    assert chains(_model(_leds(2))) == []


# --- parts between two pins -----------------------------------------------------------
def _pump(extra=""):
    return written("""
U1 | MAX232 | Interface_UART:MAX232 | Package_SO:SOIC-16_3.9x9.9mm_P1.27mm
C1 | 1uF
C2 | 1uF
C3 | 100nF
J1 | TTL | x4
""", f"""
VCC: U1.16 C3.1 J1.1
GND: U1.15 C3.2 J1.2
C1P: U1.1 C1.1
C1M: U1.3 C1.2 {extra}
C2P: U1.4 C2.1
C2M: U1.5 C2.2
TX: U1.11 J1.3
RX: U1.12 J1.4
""")


def test_a_pump_capacitor_belongs_to_the_chip_whose_pins_it_joins():
    assert between_pins(_model(_pump())) == {"C1": "U1", "C2": "U1"}


# --- names for digital signals --------------------------------------------------------
def _wired(count, step, made_up=False):
    """A 74HC245 and a header with ``count`` signals between them, their order mixed by ``step``."""
    pins = [2, 3, 4, 5, 6, 7, 8, 9, 18, 17, 16, 15, 14, 13, 12, 11][:count]
    called = [f"Net-(U1-Pad{p})" for p in pins] if made_up else WORDS  # no bundle of like names
    nets = "\n".join(f"{called[i]}: U1.{pins[i]} J1.{i * step % count + 1}" for i in range(count))
    return written(f"U1 | 74HC245 | 74xx:74HC245 | {_SO20}\nJ1 | BUS | x{count + 2}",
                   f"+5V: U1.20 J1.{count + 1}\nGND: U1.10 J1.{count + 2}\n{nets}")


def test_a_sheet_that_can_be_followed_keeps_its_wires():
    result = draw(_wired(6, 1), max_evals=2000)
    assert not result.report.joined_by_name
    assert not result.report.renamed


def test_a_tangle_of_digital_signals_goes_by_name():
    result = draw(_wired(15, 7), max_evals=2000)
    named = set(result.report.joined_by_name)
    assert len(named) >= 8
    assert len(metrics(result.drawing).get("crossing", ())) < CROSSINGS
    assert not netcheck(result.drawing)


def test_signals_without_a_name_get_that_of_the_pin():
    result = draw(_wired(15, 7, made_up=True), max_evals=2000)
    assert len(result.report.renamed) >= 8
    assert all(new.startswith("U1_") for new in result.report.renamed.values())
    assert not netcheck(result.drawing)


def test_a_short_search_names_the_signals_of_a_hopeless_sheet_only():
    def asked(spec):
        reading = Reading(spec)
        task = Task(reading, reading.source, SHORT)
        return at_once(task, short_search(task))
    nets, names = asked(CIRCUITS["nine"]())
    assert len(nets) >= 8
    assert names == {}
    assert asked(_wired(6, 1)) == (frozenset(), {})


@pytest.mark.parametrize("hopeless", [True, False])
def test_a_stop_while_digital_signals_are_named_gives_a_right_sheet(monkeypatch, hopeless):
    """Asked to stop in the search with names, whether they came at once or after the first."""
    if not hopeless:
        monkeypatch.setattr(layout, "at_once", lambda *_a: (frozenset(), {}))
    # names found after the first search make the sheet be read again, and searched with them
    begun, module = [], tangles if hopeless else layout
    name = "first" if hopeless else "on_names"
    real = getattr(module, name)

    def watched(*args):
        begun.append(1)
        return real(*args)

    monkeypatch.setattr(module, name, watched)
    monkeypatch.setattr(search, "ASK_EVERY", 0.0)
    result = draw(CIRCUITS["nine"](), max_evals=2000, max_seconds=600, asked=lambda: bool(begun))
    assert result.report.cut_short == search.REQUESTED
    assert not netcheck(result.drawing)


@pytest.mark.parametrize(("nets", "share"), [({"ANT", "BEL"}, 3), (set(), 1)])
def test_a_sheet_with_its_names_from_the_start_gets_a_third_of_the_search(
        monkeypatch, nets, share):
    """Names cut one large group into several, each with the budget of a small sheet: `big024` took
    94 of its 120 seconds for one of them."""
    monkeypatch.setattr(layout, "at_once", lambda *_a: (frozenset(nets), {}))
    efforts, real = [], layout.Task
    monkeypatch.setattr(layout, "Task", lambda *a: efforts.append(a[2]) or real(*a))
    assert draw(_wired(6, 1), max_evals=900).drawing is not None
    assert efforts[:2] == [900, 900 // share]  # the short search asks for less by itself


@pytest.mark.parametrize("seconds", [None, 0])
def test_a_sheet_that_nobody_can_follow_is_declined_also_when_the_time_ran_out(
        monkeypatch, seconds):
    """After the time limit the search engine can still draw it. Who asks to stop gets it."""
    monkeypatch.setattr(layout, "TANGLE", -1)
    how = {} if seconds is None else {"max_seconds": seconds}
    assert "nobody can follow" in draw(_wired(6, 1), max_evals=300, **how).report.declined
    assert draw(_wired(6, 1), max_evals=300, asked=lambda: True).drawing is not None


def test_a_name_is_that_of_the_pin_and_no_name_is_given_twice():
    spec = _pump()
    m = _model(spec)
    names = names_for(m, {"TX", "RX"})
    assert set(names) == {"TX", "RX"}
    assert all(v.startswith("U1_") for v in names.values())
    assert len({v.upper() for v in names.values()}) == 2


def test_a_signal_between_a_chip_and_a_connector_is_digital_and_a_supply_is_not():
    found = signals(_model(_pump()))
    assert {"TX", "RX"} <= set(found)
    assert not {"VCC", "GND", "C1P"} & set(found)


# --- the order of the tracks ----------------------------------------------------------
def test_tracks_move_until_no_two_wires_are_on_one_row():
    """A chain of seven tracks: each has to be left of the next one, or they share a row."""
    n = 7
    price = [[ONE_ROW if b == a - 1 else 0 for b in range(n)] for a in range(n)]
    assert _apart(price, range(n)[::-1]) == list(range(n))


def test_a_ring_of_tracks_keeps_the_one_clash_it_must_have():
    n = 6
    price = [[ONE_ROW if b == (a - 1) % n else 0 for b in range(n)] for a in range(n)]
    order = _apart(price, range(n)[::-1])
    assert sum(price[a][b] for a, b in itertools.combinations(order, 2)) == ONE_ROW
    assert sorted(order) == list(range(n))


@pytest.mark.parametrize(("step", "kept"), [(1, True), (2, False)])
def test_a_signal_whose_pins_have_no_room_for_names_stays_a_wire(monkeypatch, step, kept):
    reading = Reading(_wired(6, 1))
    m = Model(reading.source, reading)
    real = m.dev_pins

    def dense(ref, *how):
        pins, *rest = real(ref, *how)
        return [(p, n, t, (at[0], at[1] / 2 * step) if ref == "J1" else at, way)
                for p, n, t, at, way in pins], *rest  # fmt: skip

    assert len(signals(m)) == 6
    monkeypatch.setattr(m, "dev_pins", dense)
    assert bool(signals(m)) is not kept
