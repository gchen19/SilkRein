"""#1006 — the owner's third look (2026-12-29): "can be made more compact now - no need for long
wire to R3, or long I2C2 wires" and "connectors can be grouped together", the header of another
board among them."""
from __future__ import annotations

import itertools
from types import SimpleNamespace

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import compact, draw, layout
from silkrein.schematic.authoring.rule_layout.by_name import on_names
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.grid import G
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.scene import Scene
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

from tests._circuits_366 import written

pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")


def _at(d, ref, x, y, rot=0):
    d.place(ref, (x * G, y * G), rot)
    d.placed.add(ref)


def _pin(d, ref, num):
    return next(q.at for q in d.pins(ref) if q.num == num)


def _row(far=70, above=()):
    """A resistor R1 left and a resistor R2 ``far`` steps right of it, joined by a level wire, and
    capacitors at ``above`` steps, in a row 12 steps higher."""
    caps = {f"C{k}": x for k, x in enumerate(above, 1)}
    d = Drawing(written("\n".join(["R1 | 1k", "R2 | 1k", *(f"{c} | 1n" for c in caps)]),
                        "SIG: R1.2 R2.1"))
    _at(d, "R1", 20, 60, 90)
    _at(d, "R2", 20 + far, 60, 90)
    for c, x in caps.items():
        _at(d, c, x, 48)
    d.wire("SIG", _pin(d, "R1", "2"), _pin(d, "R2", "1"))
    return d


def _faults(d):
    return (sum(metrics(d)["counts"].values()),)


def _compact(d, monkeypatch, figures=None, worse=_faults):
    monkeypatch.setattr(compact, "stage_of", lambda _m: figures or {})
    return compact.compact(d, SimpleNamespace(), Scene, worse)


def _length(d, net="SIG"):
    return sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for n, a, b in d.wires if n == net) / G


def _steps(d, refs):
    left = [d.body(r)[0] for r in refs]
    return pytest.approx([b - a for a, b in itertools.pairwise(left)])


def test_a_long_bare_wire_is_made_short(monkeypatch):
    d = _row()
    assert _compact(d, monkeypatch)
    assert compact.LEFT_OVER <= round(_length(d), 3) < compact.LONG
    assert not netcheck(d) and not any(metrics(d)["counts"].values())


def test_the_strip_steps_aside_for_a_wide_row_above(monkeypatch):
    """The bank stays as it is, and what stood under its far end moves below it."""
    bank = (34, 42, 50, 58, 66, 74, 82)
    d, caps = _row(above=bank), [f"C{k}" for k in range(1, 8)]
    before = _steps(d, caps)
    assert _compact(d, monkeypatch)
    assert _steps(d, caps).expected == before
    assert _length(d) < compact.LONG and d.body("R2")[0] < d.body("C7")[0]
    assert not netcheck(d)


def test_what_is_side_by_side_keeps_its_air(monkeypatch):
    d = _row()
    d.label("SIG", _pin(d, "R1", "2"), "right")
    assert _compact(d, monkeypatch)
    end = d.label_box(*d.labels[0])[2]
    assert d.body("R2")[0] - end >= compact.AIR * G - 0.01


def test_no_strip_is_cut_once_it_is_enough():
    d = _row()
    before = _length(d)
    assert not compact.compact(d, None, Scene, _faults, lambda: True)
    assert _length(d) == before


def test_a_short_wire_is_left_alone(monkeypatch):
    d = _row(far=compact.LONG)
    before = list(d.wires)
    assert not _compact(d, monkeypatch) and d.wires == before


def test_no_strip_passes_through_the_copies_of_a_stage(monkeypatch):
    d = _row()
    before = dict(d.parts)
    assert not _compact(d, monkeypatch, {"R1": (0, 0), "R2": (0, 1)}) and d.parts == before


def test_a_cut_after_which_one_number_is_worse_is_taken_back(monkeypatch):
    """Not only a fault counts: a missed rule does too, here the second number."""
    d, asked = _row(), itertools.count()
    before = list(d.wires), dict(d.parts), dict(d.text)
    assert not _compact(d, monkeypatch, worse=lambda _d: (5 - (n := next(asked)), n))
    assert (d.wires, d.parts, d.text) == before


def test_a_column_of_like_parts_stays_one(monkeypatch):
    """Four pull-ups over each other: the strip passes left or right of all of them."""
    refs = [f"R{k}" for k in range(3, 7)]
    d = Drawing(written("\n".join(f"{r} | 1k" for r in ("R1", "R2", *refs)), "SIG: R1.2 R2.1"))
    _at(d, "R1", 20, 80, 90)
    _at(d, "R2", 90, 80, 90)
    d.wire("SIG", _pin(d, "R1", "2"), _pin(d, "R2", "1"))
    for k, r in enumerate(refs):
        _at(d, r, 50, 30 + 11 * k)
    assert _compact(d, monkeypatch)
    assert len({d.body(r)[0] for r in refs}) == 1


def test_a_wire_that_cannot_be_cut_keeps_none_of_its_row_from_it(monkeypatch):
    d = Drawing(written("R1 | 1k\nR2 | 1k\nR3 | 1k\nR4 | 1k", "SIG: R1.2 R2.1 R3.2 R4.1"))
    for r, x in (("R1", 20), ("R2", 90), ("R3", 110), ("R4", 170)):
        _at(d, r, x, 60, 90)
    for a, b in (("R1", "R2"), ("R3", "R4")):
        d.wire("SIG", _pin(d, a, "2"), _pin(d, b, "1"))
    assert _compact(d, monkeypatch, {"R1": (0, 0), "R2": (0, 1)})
    first, second = (abs(a[0] - b[0]) / G for _n, a, b in d.wires)
    assert first > 60 and second < compact.LONG


@pytest.mark.parametrize("by_name", [True, False])
def test_only_a_sheet_that_goes_by_name_is_cut(monkeypatch, by_name):
    asked = []
    monkeypatch.setattr(layout, "compact", lambda *_a: asked.append(1))
    if by_name:
        monkeypatch.setattr(Reading, "__init__", _alone(Reading.__init__))
    got = draw(written("J1 | IN | x3\nR1 | 1k\nR2 | 1k", "A: J1.1 R1.1\nB: R1.2 R2.1 J1.2\n"
                       "GND: R2.2 J1.3"), max_evals=50)
    assert got.drawing is not None and bool(asked) == by_name


def _alone(make):
    def wrapped(self, *a, **k):
        make(self, *a, **{**k, "alone": k.get("alone") or ()})
    return wrapped


# --- the header of another board -----------------------------------------------------------------

def _board(sides, names):
    """U1 on a symbol of the project: its eight pins on ``sides``, called ``names``. Each that is
    called ``GND``, or starts with a ``-``, is on ground."""
    pins = "".join(
        f'(pin passive line (at {-5.08 if s == "l" else 5.08} {round(10.16 - 2.54 * k, 2)} '
        f'{0 if s == "l" else 180}) (length 2.54)'
        f' (name "{n.strip("-")}" (effects (font (size 1.27 1.27))))'
        f' (number "{k}" (effects (font (size 1.27 1.27)))))'
        for k, (s, n) in enumerate(zip(sides, names, strict=True), 1))
    lib = ('(symbol "Own:HOST" (in_bom yes) (on_board yes) (property "Reference" "U" (at 0 14 0)) '
           '(property "Value" "HOST" (at 0 12 0)) (symbol "HOST_0_1" (rectangle (start -2.54 10.16)'
           ' (end 2.54 -12.7) (stroke (width 0.254) (type default)) (fill (type background)))) '
           f'(symbol "HOST_1_1" {pins}))')
    down = [k for k, n in enumerate(names, 1) if n == "GND" or n.startswith("-")]
    nets = "GND: J1.8 " + " ".join(f"U1.{k}" for k in down)
    nets += "".join(f"\nS{k}: U1.{k} J1.{i}"
                    for i, k in enumerate((k for k in range(1, 9) if k not in down), 1))
    return written("U1 | HOST | Own:HOST\nJ1 | X | x8", nets) | {"_lib_symbols": {"Own:HOST": lib}}


_HOST = ["SWCLK", "GND", "SWDIO", "GND", "5V", "5V", "DP", "DM"]
_SENSOR = ["VCC", "GND", "SCL", "SDA", "XDA", "XCL"]


@pytest.mark.parametrize(("sides", "names", "header"), [
    ("llllllll", _HOST, True),  # one side, and grounds between the signals
    ("llllrrrr", _HOST, False),
    ("llllllll", [*_SENSOR, "AD0", "INT"], False),   # a sensor module
    ("llllllll", [*_SENSOR, "-AD0", "INT"], False),  # and with its address tied
])
def test_a_symbol_with_all_pins_on_one_side_and_two_grounds_may_be_a_header(sides, names, header):
    read = Reading(_board(sides, names))
    assert read.sockets == ({"U1"} if header else set())
    assert read.kinds["U1"] == "ic"  # as long as the sheet goes by wires


@pytest.mark.parametrize("wired", [False, True])
def test_such_a_part_is_a_connector_on_a_sheet_that_goes_by_name_if_no_wire_needs_it(wired):
    """A transistor on one of its pins is wired to it: then it is a part of the circuit."""
    spec = _board("llllllll", _HOST)
    if wired:
        more = written("Q1 | 2N7002 | Transistor_FET:2N7002 | Package_TO_SOT_SMD:SOT-23", "")
        spec["parts"] += more["parts"]
        next(n for n in spec["nets"] if n["name"] == "S7")["nodes"].append(["Q1", "1"])
        next(n for n in spec["nets"] if n["name"] == "GND")["nodes"].append(["Q1", "2"])
    read, _nets = on_names(Reading(spec), frozenset(), {}, Model)
    assert (read.kinds["U1"] == "connector") != wired and ("U1" in read.alone) != wired


def test_a_chip_on_a_header_symbol_is_still_a_box():
    spec = written("U1 | XR7731 | Connector_Generic:Conn_01x09 | "
                   "Package_SO:SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.29x3mm\nJ1 | X | x8",
                   "GND: U1.4 U1.9 J1.8\n"
                   + "\n".join(f"S{k}: U1.{k} J1.{k}" for k in (1, 2, 3, 5, 6, 7)))
    read = Reading(spec)
    assert not read.sockets and "U1" in read.boxes
