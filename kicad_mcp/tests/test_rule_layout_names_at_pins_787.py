"""#787 — a bundle of named signals has its names at the pins (owner, 2026-12-25).

Between two chips and between two connectors alike. Signals that nobody named are as they were:
separate wires, or a bus from five on where more than two connectors share them.
"""
from __future__ import annotations

import collections
import importlib
from pathlib import Path

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import arrange, draw, hold, sheet_text
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.loops import way_between
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.net_use import is_auto_name
from silkrein.schematic.authoring.rule_layout.pulls import kept_wired
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.split_nets import real

from tests._circuits_366 import nobody_named, written

pytestmark = pytest.mark.skipif("74xx:74HC595" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")

_CHECKS = Path(__file__).resolve().parents[2] / "experiments" / "rule_layout"
_LATCH = "74xx:74LS573 | Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm"


def _chips(lines, *more):
    """Two latches, the outputs of one on the inputs of the other."""
    nets = [f"D{i}: U1.{19 - i} U2.{i + 2}" for i in range(lines)]
    return written(f"U1 | 74HC573 | {_LATCH}\nU2 | 74HC573 | {_LATCH}\nC1 | 100nF",
                   "\n".join(["+5V: U1.20 U2.20 C1.1", "GND: U1.10 U2.10 U1.1 U2.1 C1.2",
                              *nets, *more]))


def _headers(names, rows=1):
    """Two headers joined pin to pin, with a supply and a ground."""
    n = len(names) + 2
    nets = "\n".join(f"{w}: J1.{i} J2.{i}" for i, w in enumerate(names, 3))
    size = (f"x{n}" if rows == 1 else f"Connector_Generic:Conn_02x{n // 2:02d}_Odd_Even | "
            f"Connector_PinHeader_2.54mm:PinHeader_2x{n // 2:02d}_P2.54mm_Vertical")
    return written(f"J1 | A | {size}\nJ2 | B | {size}", f"+5V: J1.1 J2.1\nGND: J1.2 J2.2\n{nets}")


def _said(d):
    """How many names each net has, of those that have more than one."""
    ends = collections.Counter(n for n, *_ in d.labels)
    return {n: many for n, many in ends.items() if many > 1}


def _o7(result):
    return next(r for r in result.report.rules if r.id == "O7")


@pytest.mark.parametrize("spec", [_chips(8), _headers([f"D{i}" for i in range(8)]),
                                  _headers([f"D{i}" for i in range(16)], rows=2)],
                         ids=["chips", "headers", "two_rows"])
def test_a_named_bundle_has_its_names_at_the_pins(spec):
    result = draw(spec)
    d = result.drawing
    assert not d.buses
    lines = [n["name"] for n in spec["nets"] if n["name"].startswith("D")]
    assert _said(d) == dict.fromkeys(lines, 2)
    assert _o7(result).met is True
    assert set(lines) <= set(result.report.joined_by_name)
    assert not netcheck(d)


def test_seven_like_signals_stay_wires():
    result = draw(_chips(7))
    assert not result.drawing.buses
    assert not _said(result.drawing)


def test_the_other_signals_of_such_a_header_have_names_as_well():
    """Eight data lines had names, and nine more rows of the same two headers long wires."""
    others = ["CPUCLK", "GROM", "VIDEO", "SOUND", "RESET", "MODE", "STROBE", "READY"]
    result = draw(_headers([*(f"CD{i}" for i in range(8)), *others], rows=2))
    assert set(_said(result.drawing)) == {*others, *(f"CD{i}" for i in range(8))}
    assert not result.report.faults.get("crossing")


def test_a_few_other_signals_stay_wires():
    result = draw(_chips(6, "CLOCK: U1.13 U2.8", "LATCH: U1.12 U2.11"))
    assert not _said(result.drawing)


def test_the_names_on_one_side_of_a_part_make_a_column_clear_of_the_numbers():
    """``10`` and ``D1`` stood 0.06 mm apart and read as one word, and the names of the pins 2
    to 9 began a step further in than those of the pins from 10 on."""
    d = draw(_headers([f"D{i}" for i in range(10)])).drawing
    for ref in ("J1", "J2"):
        pins = [q for q in d.pins(ref) if q.net in _said(d)]
        assert len(pins) == 10
        far = {q.num: abs(end[0] - q.at[0]) for q in pins for n, *ends in d.wires
               if n == q.net and q.at in ends for end in ends if end != q.at}
        assert len(far) == 10
        far.pop("3")  # it goes round the symbol of the pin beside it
        assert len(set(far.values())) == 1, far
        names = [d.label_box(n, at, side) for n, at, side in d.labels
                 if any(n == q.net and at[1] == q.at[1] for q in pins)]
        gaps = [max(a[0] - b[2], b[0] - a[2]) for a in d.number_boxes(ref) for b in names
                if a[1] < b[3] and b[1] < a[3]]
        assert min(gaps) >= 0.29


def test_a_bundle_that_nobody_named_keeps_its_bus():
    spec = _headers([f"D{i}" for i in range(8)])
    result = draw(nobody_named(spec, [f"D{i}" for i in range(8)], "J3"))
    (members, *_rest), = result.drawing.buses
    assert len(members) == 8
    assert all(map(is_auto_name, members))
    assert _o7(result).met is True


def test_named_signals_on_a_bus_are_a_miss_of_o7():
    result = draw(_headers([f"D{i}" for i in range(8)]))
    d = result.drawing
    d.bus([f"D{i}" for i in range(8)], (0, -50.8), (25.4, -50.8))
    told = next(r for r in result.check(d).rules if r.id == "O7")
    assert told.met is False
    assert "have names of their own and are on a bus" in told.findings[0]


def _behind_a_clamp(chip):
    """Eight lines from a header past a clamp array, and on to a chip with ``chip``."""
    lines = [f"D{i}: J1.{i + 1} D1.{i + 1}" + f" U1.{i + 2}" * chip for i in range(8)]
    parts = ("J1 | HOST | x9\nC1 | 100n\nD1 | TPD8F003 | Power_Protection:TPD8F003 | "
             "Package_SON:Texas_X2SON-16_1.7x3.3mm_P0.4mm\n"
             f"U1 | 74HC573 | {_LATCH}")
    return written(parts, "\n".join([*lines, "GND: J1.9 D1.17 U1.10 U1.1 C1.2",
                                     "+5V: U1.20 U1.11 C1.1"]))


@pytest.mark.parametrize("chip", [True, False])
def test_the_part_that_protects_a_connector_is_wired_to_it(chip):
    """O16: only what lies behind the clamp goes on by name."""
    result = draw(_behind_a_clamp(chip))
    d = result.drawing
    ends = {(r, q.net): q.at for r in ("J1", "D1") for q in d.pins(r) if q.net}
    for net in (f"D{i}" for i in range(8)):
        assert way_between(d, net, ends["J1", net], ends["D1", net]), net
    assert set(_said(d)) == ({f"D{i}" for i in range(8)} if chip else set())
    assert set(result.report.joined_by_name) == set(_said(d))
    assert _o7(result).met is not False
    assert netcheck(d) == set()


def test_the_check_of_the_sheet_lets_a_clamp_be_wired(tmp_path, monkeypatch):
    """O7 and O16 asked for opposite things: eight named signals were a fault as wires."""
    monkeypatch.syspath_prepend(str(_CHECKS))
    owner_rules = importlib.import_module("owner_rules")
    spec = _behind_a_clamp(True)
    sheet = tmp_path / "p.kicad_sch"
    sheet.write_text(sheet_text(draw(spec).drawing))
    said = owner_rules.check(sheet, spec)
    assert said["O7"]["applicable"], said["O7"]
    assert {k: said[k]["findings"] for k in ("O7", "O16") if said[k]["findings"]} == {}


_LINES = [f"D{i}" for i in range(8)]


def _between_two(first="J1 | HOST | x9", second="J2 | BOARD | x9", purpose="", some=8):
    """Eight lines from connector to connector, with a clamp array on them. The second connector
    has ``some`` of them."""
    clamp = ("D1 | TPD8F003 | Power_Protection:TPD8F003 | "
             "Package_SON:Texas_X2SON-16_1.7x3.3mm_P0.4mm")
    return written(f"{first}\n{second}\n{clamp} | {purpose}", "\n".join(
        [*(f"{n}: J1.{i} D1.{i}" + f" J2.{i}" * (i <= some) for i, n in enumerate(_LINES, 1)),
         "GND: J1.9 D1.17 J2.9"]))


def _joined(d, a, b, nets):
    """The nets on which a wire joins two parts."""
    ends = {(q.ref, q.net): q.at for r in (a, b) for q in d.pins(r) if q.net}
    return [n for n in nets if way_between(d, n, ends[a, n], ends[b, n])]


@pytest.mark.parametrize(("spec", "its", "other"), [
    (_between_two(), "J1", "J2"),
    (_between_two(purpose="ESD protection of J2"), "J2", "J1"),
    (_between_two(second="J2 | USB cable | x9"), "J2", "J1"),
], ids=["first", "said", "socket"])
def test_a_clamp_between_two_connectors_is_wired_to_the_one_it_protects(
        spec, its, other, tmp_path, monkeypatch):
    """The owner chose names at the other one (2026-12-25)."""
    result = draw(spec)
    d = result.drawing
    assert _joined(d, its, "D1", _LINES) == _LINES
    assert _joined(d, its, other, _LINES) == []
    assert set(_said(d)) == set(_LINES)
    assert not result.report.faults.get("crossing")
    assert _o7(result).met is True
    monkeypatch.syspath_prepend(str(_CHECKS))
    owner_rules = importlib.import_module("owner_rules")
    (sheet := tmp_path / "p.kicad_sch").write_text(sheet_text(d))
    said = owner_rules.check(sheet, spec)
    assert {k: said[k]["findings"] for k in ("O7", "O16") if said[k]["findings"]} == {}


def test_of_two_headers_a_clamp_protects_the_one_with_more_of_its_lines():
    reading = Reading(_between_two(second="J2 | BOARD | x9", some=5))
    assert {r for pins in Model(reading.source, reading).guards.values() for r, _p in pins} \
        == {"J1", "D1"}


def _facing_by_hand(result, ref, other):
    """The sheet with one connector turned about and put straight in front of another."""
    d = result.drawing
    p, q = d.parts[ref], d.parts[other]
    return hold(d, {ref: ((q.at_mm[0] - 38.1, q.at_mm[1]), p.rotation_deg,
                          None if p.mirror else "y")})


def test_names_stay_at_every_pin_when_a_part_is_moved_by_hand():
    """The owner chose that (2026-12-25). The rows were wired straight across."""
    rows = "\n".join(f"{n}: U1.{20 - i} J1.{i} J2.{i}" for i, n in enumerate(_LINES, 1))
    result = draw(written(f"U1 | 74HC573 | {_LATCH}\nJ1 | A | x10\nJ2 | B | x10\nC1 | 100nF",
                          "+5V: U1.20 C1.1 J1.10 J2.10\nGND: U1.10 U1.1 C1.2 J1.9 J2.9\n" + rows))
    out = _facing_by_hand(result, "J1", "J2")
    assert _joined(out, "J1", "J2", _LINES) == []
    assert _said(out) == dict.fromkeys(_LINES, 3)
    assert netcheck(out) == set()
    assert next(r for r in result.check(out).rules if r.id == "O7").met is True
    ground = next(q.at for q in out.pins("J1") if q.net == "GND")
    assert (ground[1], "GND") in {(at[1], net) for net, at, _turn in out.powers}, "its own symbol"
    assert not {k: n for k, n in metrics(out)["counts"].items()
                if n > metrics(result.drawing)["counts"].get(k, 0)}
    a, b = (next(q.at for q in out.pins(r) if q.net == "D3") for r in ("J1", "J2"))
    out.wire("D3", a, b)
    told = next(r for r in result.check(out).rules if r.id == "O7")
    assert told.findings == ("D3 is wired, and the bundle it is of has names at its pins",)


@pytest.mark.parametrize("ref", ["D1", "J1"])
def test_a_clamp_moved_by_hand_stays_wired_to_its_connector(ref):
    result = draw(_between_two())
    d = result.drawing
    (x, y), p = d.parts[ref].at_mm, d.parts[ref]
    out = hold(d, {ref: ((x, y + 63.5), p.rotation_deg, p.mirror)})
    assert _joined(out, "J1", "D1", _LINES) == _LINES
    assert _joined(out, "J1", "J2", _LINES) == []
    assert netcheck(out) == set()


def test_a_tangle_behind_a_clamp_is_named_on_the_far_side_only():
    """The names come after the first search, which left each resistor on the whole net. It goes on
    with the half of the net that the resistor has now."""
    lines = [f"A{i}: J1.{i + 1} D1.{i + 1} R{i + 1}.1\nB{i}: R{i + 1}.2 U1.{i + 2}"
             for i in range(8)]
    parts = "\n".join(f"R{i} | 33" for i in range(1, 9))
    spec = written("J1 | HOST | x9\nD1 | TPD8F003 | Power_Protection:TPD8F003 | "
                   f"Package_SON:Texas_X2SON-16_1.7x3.3mm_P0.4mm\nU1 | 74HC573 | {_LATCH}\n{parts}",
                   "\n".join([*lines, "GND: J1.9 D1.17 U1.10 U1.1", "+5V: U1.20 U1.11"]))
    reading = Reading(spec)
    task = arrange.Task(reading, reading.source, 60)
    nets = {f"A{i}" for i in range(8)}
    best = arrange.first(task)
    new = arrange.again(task, best, nets, 1, -1e9)
    assert new is not best
    m = new.m
    for i in range(8):
        near, = (n for n in m.nodes_of if n == f"A{i}")
        assert {r for r, _p in m.nodes_of[near]} == {"J1", "D1"}
        far = next(n for n in m.nodes[f"R{i + 1}"].nets if real(n) == f"A{i}")
        assert far != near
        for s in new.sols:
            if f"R{i + 1}" in s.opt:
                assert s.opt[f"R{i + 1}"]["left"] in m.nodes[f"R{i + 1}"].nets
            for r in ("J1", "D1"):
                assert near not in s.opt.get(r, {}).get("lab", ())


def test_a_supply_that_a_clamp_shares_with_its_connector_is_not_split():
    """It has symbols. Only a signal is laid out as the piece at the connector and the rest."""
    spec = written("J1 | USB | Connector:USB_C_Receptacle_USB2.0_16P | x\n"
                   "D1 | USBLC6 | Power_Protection:USBLC6-2SC6 | x\n"
                   "U1 | FT232RL | Interface_USB:FT232RL | x",
                   "GND: J1.A1 D1.2 U1.7\nVBUS: J1.A4 D1.5 U1.20\n"
                   "DP: J1.A6 D1.1 U1.15\nDM: J1.A7 D1.3 U1.16")
    reading = Reading(spec)
    assert set(kept_wired(Model(reading.source, reading), {"VBUS", "DP", "DM"})) == {"DP", "DM"}
