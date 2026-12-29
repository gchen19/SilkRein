"""#1006 — the owner's third look (2026-12-29): "can be made more compact now - no need for long
wire to R3, or long I2C2 wires" and "connectors can be grouped together", the header of another
board among them."""
from __future__ import annotations

import itertools
from types import SimpleNamespace

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import compact, draw, layout
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.grid import G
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


def _compact(d, monkeypatch, figures=None):
    monkeypatch.setattr(compact, "stage_of", lambda _m: figures or {})
    return compact.compact(d, SimpleNamespace(), Scene)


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


def test_a_short_wire_is_left_alone(monkeypatch):
    d = _row(far=compact.LONG)
    before = list(d.wires)
    assert not _compact(d, monkeypatch) and d.wires == before


def test_no_strip_passes_through_the_copies_of_a_stage(monkeypatch):
    d = _row()
    before = dict(d.parts)
    assert not _compact(d, monkeypatch, {"R1": (0, 0), "R2": (0, 1)}) and d.parts == before


def test_a_cut_that_makes_the_sheet_worse_is_taken_back(monkeypatch):
    d, faults = _row(), iter(range(1, 99))
    monkeypatch.setattr(compact, "metrics", lambda _d: {"counts": {"crossing": next(faults)}})
    before = list(d.wires), dict(d.parts), dict(d.text)
    assert not _compact(d, monkeypatch) and (d.wires, d.parts, d.text) == before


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

def _board(sides, grounds):
    """U1 with eight pins on ``sides`` of a symbol of the project, ``grounds`` of them on GND."""
    pins = "".join(
        f'(pin passive line (at {-5.08 if s == "l" else 5.08} {round(10.16 - 2.54 * k, 2)} '
        f'{0 if s == "l" else 180}) (length 2.54) (name "P{k}" (effects (font (size 1.27 1.27))))'
        f' (number "{k}" (effects (font (size 1.27 1.27)))))'
        for k, s in enumerate(sides, 1))
    lib = ('(symbol "Own:HOST" (in_bom yes) (on_board yes) (property "Reference" "U" (at 0 14 0)) '
           '(property "Value" "HOST" (at 0 12 0)) (symbol "HOST_0_1" (rectangle (start -2.54 10.16)'
           ' (end 2.54 -12.7) (stroke (width 0.254) (type default)) (fill (type background)))) '
           f'(symbol "HOST_1_1" {pins}))')
    nets = "GND: J1.8 " + " ".join(f"U1.{k}" for k in range(1, grounds + 1))
    nets += "".join(f"\nS{k}: U1.{k} J1.{k - grounds}" for k in range(grounds + 1, 9))
    return written("U1 | HOST | Own:HOST\nJ1 | X | x8", nets) | {"_lib_symbols": {"Own:HOST": lib}}


@pytest.mark.parametrize(("sides", "grounds", "kind"), [
    ("llllllll", 2, "connector"),  # one side, and grounds between the signals
    ("llllllll", 1, "ic"),         # a sensor module
    ("llllrrrr", 2, "ic"),
])
def test_a_symbol_with_all_pins_on_one_side_and_two_grounds_is_a_header(sides, grounds, kind):
    assert Reading(_board(sides, grounds)).kinds["U1"] == kind
