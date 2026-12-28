"""#1006 — what a sheet of more than 15 parts needs: groups in rows on a page that can be
read, and symbols at pins that end on their part."""
from __future__ import annotations

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.document import on_page
from silkrein.schematic.authoring.rule_layout.grid import boxes_overlap
from silkrein.schematic.authoring.rule_layout.page_rows import _usable, in_rows
from silkrein.schematic.authoring.rule_layout.sheet import Drawing
from silkrein.schematic.authoring.rule_layout.short_pins import lead_out

from tests._circuits_366 import written

needs_symbols = pytest.mark.skipif("Device:Polyfuse_Small" not in stock_index(),
                                   reason="KiCad's symbol libraries are not installed")


# --- rows -----------------------------------------------------------------------
def test_groups_that_fit_the_page_stay_in_one_row():
    assert in_rows([(60, 40), (60, 30), (50, 20)]) == [[0, 1, 2]]


def test_a_long_row_folds_where_that_fits_a_smaller_page():
    wide, tall = _usable("A4")
    assert in_rows([(90, 36)] * 5) == [[0, 1], [2, 3], [4]]
    assert wide >= 2 * 90 + 5
    assert tall >= 3 * 36 + 2 * 8


def test_the_rows_keep_off_the_title_block():
    """Three full rows would run into it; two end above it."""
    assert in_rows([(90, 36)] * 4) == [[0, 1], [2, 3]]
    assert in_rows([(90, 36)] * 6) == [[0, 1, 2], [3, 4, 5]]


def test_a_fold_that_saves_no_page_is_not_made():
    """On two rows it would need the same page as on one."""
    a4, a3 = _usable("A4"), _usable("A3")
    sizes = [(a4[0] - 1, a4[1] - 10), (40, a4[1] - 10)]
    assert in_rows(sizes) == [[0, 1]]
    assert sum(w for w, _h in sizes) + 5 <= a3[0]


def test_groups_that_belong_together_stay_in_one_row_where_the_page_allows():
    """The fourth to sixth are the supply units of three gates."""
    gates = [(80, 30)] * 3 + [(20, 30)] * 3
    assert in_rows(gates) == [[0, 1], [2, 3, 4, 5]]
    three = [(80, 30), (80, 30), (20, 30), (20, 30)]
    assert in_rows(three) == [[0, 1, 2], [3]]
    assert in_rows(three, tied={3}) == [[0, 1], [2, 3]]
    holes = [(181, 112), (6, 33), (2, 9), (2, 9)]  # the 33 is too high for a second row
    assert in_rows(holes) == [[0, 1, 2], [3]]
    assert in_rows(holes, tied={2, 3}) == [[0, 1], [2, 3]]
    wide = [(100, 30), (90, 30), (60, 30)]
    assert in_rows(wide, tied={1, 2}) == [[0], [1, 2]]  # all three need a larger page


def test_a_group_wider_than_every_page_leaves_one_row():
    assert in_rows([(2000, 40), (50, 40)]) == [[0, 1]]
    assert in_rows([]) == [[]]


def _stages(count):
    """So many filters that no wire joins, each on the same supply."""
    parts = "\n".join(f"U{k} | LM321 | Amplifier_Operational:LM321\nR{k}1 | 1k\nR{k}2 | 1k\n"
                      f"C{k} | 1n" for k in range(1, count + 1))
    nets = "\n".join(f"IN{k}: R{k}1.1\nA{k}: R{k}1.2 C{k}.1 U{k}.1\nB{k}: U{k}.3 R{k}2.1\n"
                     f"OUT{k}: U{k}.4 R{k}2.2" for k in range(1, count + 1))
    every = range(1, count + 1)
    return written(parts, f"{nets}\n+5V: {' '.join(f'U{k}.5' for k in every)}\n"
                          f"GND: {' '.join(f'U{k}.2 C{k}.2' for k in every)}")


@needs_symbols
def test_seven_stages_stand_in_rows_and_no_rail_leads_from_row_to_row():
    count = 7
    result = draw(_stages(count), max_parts=None, max_evals=300)
    d = result.drawing
    assert d is not None, result.report.declined
    assert netcheck(d) == set()
    rows = {round(d.body(f"U{k}")[1]) for k in range(1, count + 1)}
    assert len(rows) > 1
    assert on_page(d)[1] == "A4"
    tops = sorted(rows)
    apart = (tops[1] - tops[0]) / 2
    assert all(abs(a[1] - b[1]) < apart for n, a, b in d.wires if n in ("GND", "+5V"))


# --- a symbol at a pin that ends on its part --------------------------------------
def _faults(d):
    return metrics(d)["counts"]


@needs_symbols
@pytest.mark.parametrize("lead", [False, True])
def test_a_supply_symbol_gets_a_lead_that_clears_the_part(lead):
    """The outline of this fuse begins at the end of its pin."""
    d = Drawing(written("F1 | 1A | Device:Polyfuse_Small\nR1 | 1k",
                        "+BATT: F1.1\nVIN: F1.2 R1.1\nGND: R1.2"))
    d.place("F1", (100, 100), 90)
    d.place("R1", (150, 100))
    pin = next(q for q in d.pins("F1") if q.net == "+BATT")
    d.power("+BATT", pin.at)
    if lead:
        assert lead_out(d, _faults)
    (_net, at, _rot), = d.powers
    on_part = any(boxes_overlap(b, d.body("F1")) for b in d.glyph_boxes("+BATT", at, 0))
    assert on_part is not lead
    assert (d.wires == [("+BATT", pin.at, at)]) is lead


@needs_symbols
def test_a_lead_that_would_run_into_something_is_not_drawn():
    d = Drawing(written("F1 | 1A | Device:Polyfuse_Small\nR1 | 1k",
                        "+BATT: F1.1\nVIN: F1.2 R1.1\nGND: R1.2"))
    d.place("F1", (100, 100), 90)
    pin = next(q for q in d.pins("F1") if q.net == "+BATT")
    d.place("R1", (pin.at[0] + 2 * 1.27 * pin.out[0], pin.at[1]))
    d.power("+BATT", pin.at)
    assert not lead_out(d, _faults)
    assert d.powers == [("+BATT", pin.at, 0)]
    assert d.wires == []


# --- a part whose two pins are at opposite corners ----------------------------------
@needs_symbols
def test_a_matrix_of_slanted_buttons_keeps_its_nets():
    keys = [(r, c) for r in range(2) for c in range(3)]
    parts = "\n".join(f"SW{3 * r + c + 1} | KEY | Switch:SW_Push_45deg" for r, c in keys)
    nets = [f"ROW{r}: J1.{r + 1} " + " ".join(f"SW{3 * r + c + 1}.1" for c in range(3))
            for r in range(2)]
    nets += [f"COL{c}: J1.{c + 3} " + " ".join(f"SW{3 * r + c + 1}.2" for r in range(2))
             for c in range(3)]
    result = draw(written(parts + "\nJ1 | KEYS | Connector_Generic:Conn_01x05", "\n".join(nets)),
                  max_evals=300)
    assert result.drawing is not None, result.report.declined
    assert netcheck(result.drawing) == set()


# --- what stood in the way of single circuits -----------------------------------------
@needs_symbols
def test_two_drain_pads_of_one_net_carry_both_strings():
    """The inductor and the diode hang on the drain of a transistor that has it on two pads. One
    of them was left off the sheet."""
    result = draw(written(
        "Q1 | AO4842 | Transistor_FET:AO4842\nL1 | 10uH | Device:L\nD1 | 1N4007 | Device:D\n"
        "R1 | 100",
        "GND: Q1.1\nG: Q1.2 R1.1\nIN: R1.2\nSW: Q1.7 Q1.8 L1.2 D1.2\n+5V: L1.1\n+12V: D1.1"),
        max_evals=300)
    assert result.drawing is not None, result.report.declined
    assert {"L1", "D1"} <= result.drawing.placed
    assert netcheck(result.drawing) == set()


@needs_symbols
def test_small_capacitors_stand_clear_of_a_crystal_with_case_pins():
    chip = "U1 | ESP32-C3 | MCU_Espressif:ESP32-C3"
    result = draw(written(
        f"{chip}\nY1 | 40MHz | Device:Crystal_GND24\nC1 | 10p | Device:C_Small\n"
        "C2 | 10p | Device:C_Small",
        "XN: U1.29 Y1.3 C1.1\nXP: U1.30 Y1.1 C2.1\nGND: U1.33 Y1.2 Y1.4 C1.2 C2.2"),
        max_evals=300)
    d = result.drawing
    assert d is not None, result.report.declined
    assert not any(boxes_overlap(d.body(c), d.body("Y1")) for c in ("C1", "C2"))


@needs_symbols
def test_the_symbol_of_a_bar_keeps_off_the_wire_of_the_pin_between():
    """Two supply pins of a jack with the lead of a lamp between them: the symbol in the middle
    of their bar joined the two nets."""
    result = draw(written(
        "J1 | LAN | Connector:RJ45_RB1-125B8G1A\nR1 | 330\n"
        "J2 | HOST | Connector_Generic:Conn_01x03",
        "+3V3: J1.L1 J1.L3 J2.1\nLEDY: J1.L4 R1.2\nA: R1.1 J2.2\nGND: J1.R10 J2.3"),
        max_evals=300)
    d = result.drawing
    assert d is not None, result.report.declined
    assert netcheck(d) == set()
    ends = {q.at for q in d.pins("J1") if q.net == "+3V3"}
    assert ends <= {p for n, *run in d.wires if n == "+3V3" for p in run}  # the bar is there


def _pin(num, name, kind, x, y, turn):
    font = "(effects (font (size 1.27 1.27)))"
    return (f'(pin {kind} line (at {x} {y} {turn}) (length 2.54) (name "{name}" {font}) '
            f'(number "{num}" {font}))')


def _unit(name, unit, box, pins):
    x0, y0, x1, y1 = box
    return (f'(symbol "{name}_{unit}_1" (rectangle (start {x0} {y0}) (end {x1} {y1})'
            f' (stroke (width 0) (type default)) (fill (type none))) {" ".join(pins)})')


def _with_own(spec, name, *units):
    blocks = " ".join(_unit(name, k, *unit) for k, unit in enumerate(units, 1))
    lib = f"Own:{name}"
    spec["_lib_symbols"] = {lib: f'(symbol "{lib}" (in_bom yes) (on_board yes) {blocks})'}
    return spec


@needs_symbols
def test_a_half_of_a_module_takes_no_room_for_the_other_half():
    """The two halves of the symbol lie far apart in its own drawing. Only the first is used, and
    its supply symbols stood "on the body" of the second."""
    spec = _with_own(
        written("U1 | MODULE | Own:Twin\nR1 | 1k", "A: U1.1 R1.1\nGND: U1.2 R1.2"), "Twin",
        ((-5.08, -5.08, 5.08, 5.08), [_pin(1, "A", "output", 7.62, 2.54, 180),
                                      _pin(2, "GND", "power_in", 7.62, -2.54, 180)]),
        ((50.8, -5.08, 60.96, 5.08), [_pin(3, "B", "input", 48.26, 0, 0)]))
    x0, _y0, x1, _y1 = Drawing(spec).body("U1")
    assert (x0, x1) == (-5.08, 5.08)
    result = draw(spec, max_evals=300)
    assert result.drawing is not None, result.report.declined


@needs_symbols
def test_an_enable_net_that_a_mistyped_output_drives_gets_no_tag():
    """``OUT`` that the library calls an input drives the enable input: a wire, and no second end
    with the name of the net."""
    spec = _with_own(
        written("U1 | SWITCH | Own:Latch\nU2 | TPS7A0333 | Regulator_Linear:AP2127K-3.3",
                "LDO_EN: U1.1 U2.3\n+5V: U1.3 U2.1\nGND: U1.2 U2.2\n+3V3: U2.5"), "Latch",
        ((-5.08, -5.08, 5.08, 5.08), [_pin(1, "OUT", "input", 7.62, 0, 180),
                                      _pin(2, "GND", "power_in", 0, -7.62, 90),
                                      _pin(3, "VCC", "power_in", 0, 7.62, 270)]))
    result = draw(spec, max_evals=300)
    assert result.drawing is not None, result.report.declined
    assert "O12" not in {r.id for r in result.report.missed}
    assert sum(n == "LDO_EN" for n, *_ in result.drawing.labels) <= 1
