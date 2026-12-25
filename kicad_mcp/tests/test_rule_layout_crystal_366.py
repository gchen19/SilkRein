"""#366 — the crystal of a chip is drawn as one figure, whatever its nets and parts are called.

The convention: the crystal beside the oscillator pins, its two load capacitors behind it as a
level pair with one ground symbol of their own, a resistor across it parallel to it, a series
resistor in its line, and the case pins on that same ground.
"""
from __future__ import annotations

import functools
from pathlib import Path

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.part_identity import identify_parts
from silkrein.schematic.authoring.rule_layout import draw, sheet_text
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck, pieces
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.sch_gd.verification.netlist import (
    KICAD_CLI,
    _run_cli_netlist,
    compare,
    parse_kicad_netlist,
    spec_netlist,
)

G = 1.27
pytestmark = pytest.mark.skipif("Device:Crystal_GND24" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")

_FONT = "(effects (font (size 1.27 1.27)))"


def _block(lib: str, pins: list[tuple], box: tuple) -> str:
    """A project symbol: pins ``(number, name, x, y, angle, type)`` round a rectangle."""
    name = lib.split(":")[1]
    x0, y0, x1, y1 = box
    drawn = " ".join(
        f'(pin {t} line (at {x} {y} {a}) (length 2.54) (name "{n}" {_FONT}) (number "{p}" {_FONT}))'
        for p, n, x, y, a, t in pins)
    props = " ".join(f'(property "{k}" "{v}" (at 0 0 0) {_FONT})' for k, v in (
        ("Reference", "U"), ("Value", name), ("Footprint", ""), ("Datasheet", "")))
    return (f'(symbol "{lib}" (pin_names (offset 1.016)) (in_bom yes) (on_board yes) {props} '
            f'(symbol "{name}_0_1" (rectangle (start {x0} {y0}) (end {x1} {y1}) '
            f'(stroke (width 0.254) (type default)) (fill (type background)))) '
            f'(symbol "{name}_1_1" {drawn}))')


def _chip(a: tuple[str, int], b: tuple[str, int], rows: int) -> str:
    """A chip whose oscillator pins 1 and 2 are at ``(side, row)``; the others count from 10."""
    pins, half, other = [], rows * 1.27 + 2.54, iter(range(10, 90))
    for side, x, angle in (("L", -15.24, 0), ("R", 15.24, 180)):
        for row in range(rows):
            pad = {a: 1, b: 2}.get((side, row)) or next(other)
            y = round((rows - 1) * 1.27 - row * 2.54, 2)
            pins.append((pad, f"P{pad}", x, y, angle, "bidirectional" if pad > 2 else "passive"))
    pins += [(90, "VDD", 0, round(half + 2.54, 2), 270, "power_in"),
             (91, "GND", 0, round(-half - 2.54, 2), 90, "power_in")]
    return _block("Test:CHIP", pins, (-12.7, half, 12.7, -half))


def _circuit(symbol="Device:Crystal", *, a=("L", 3), b=("L", 4), rows=8, ref="Y1", value="16MHz",
             live=("1", "2"), case=(), supply=(), caps=(True, True), across=None, series=False):
    """A chip with a crystal, and other parts for company. No net has a telling name."""
    parts = [("U1", "MCU", "Test:CHIP"), (ref, value, symbol), ("C9", "100nF", "Device:C"),
             ("R9", "10k", "Device:R"), ("J1", "IO", "Connector_Generic:Conn_01x03")]
    nets = {"A": [("U1", "1"), (ref, live[0])], "B": [("U1", "2")],
            "GND": [("U1", "91"), ("C9", "2"), *((ref, p) for p in case)],
            "+3V3": [("U1", "90"), ("C9", "1"), ("R9", "2"), *((ref, p) for p in supply)],
            "N": [("U1", "10"), ("R9", "1")]}
    nets |= {f"N{i}": [("J1", str(i)), ("U1", str(12 + i))] for i in (1, 2, 3)}
    far = "B"
    if series:
        parts.append(("R2", "1k", "Device:R"))
        nets["B"].append(("R2", "1"))
        far, nets["K"] = "K", [("R2", "2")]
    nets[far].append((ref, live[1]))
    for name, net, there in zip(("C1", "C2"), ("A", far), caps, strict=True):
        if there:
            parts.append((name, "22pF", "Device:C"))
            nets[net].append((name, "1"))
            nets["GND"].append((name, "2"))
    if across:
        parts.append(("R1", "1M", "Device:R"))
        nets["A"].append(("R1", "1"))
        nets[across].append(("R1", "2"))
    return {"parts": [{"ref": r, "value": v, "symbol": s, "footprint": ""} for r, v, s in parts],
            "nets": [{"name": n, "nodes": [list(p) for p in ps]} for n, ps in nets.items()],
            "_lib_symbols": {"Test:CHIP": _chip(a, b, rows)}}


G24 = {"symbol": "Device:Crystal_GND24", "live": ("1", "3"), "case": ("2", "4")}
RESONATOR = {"live": ("1", "3"), "case": ("2",), "caps": (False, False)}
RIGHT = {"a": ("R", 3), "b": ("R", 4)}
FACING = {"a": ("L", 3), "b": ("R", 3)}
PAIRED = {
    "two pins": {},
    "chip on the left": RIGHT,
    "pins in the other order": {"a": ("L", 4), "b": ("L", 3)},
    "case pins": G24,
    "case pins, chip on the left": G24 | RIGHT,
    "pins far apart": {"a": ("L", 0), "b": ("L", 11), "rows": 12},
    "pins on two sides": FACING,
    "small symbol": {"symbol": "Device:Crystal_Small"},
    "resistor across": {"across": "B"},
    "resistor in line": {"series": True},
    "both resistors": {"across": "B", "series": True},
    "both resistors, on two sides": FACING | {"across": "B", "series": True},
    "called X1, plain box": {"ref": "X1", "value": "14.7456MHz", "symbol": "Test:BOX"},
}
OTHERS = {
    "one capacitor": {"caps": (True, False)},
    "the other capacitor": {"caps": (False, True)},
    "no capacitor": {"caps": (False, False)},
    "resonator": RESONATOR | {"symbol": "Device:Resonator"},
    "small resonator": RESONATOR | {"symbol": "Device:Resonator_Small"},
    "resonator, chip on the left": RESONATOR | RIGHT | {"symbol": "Device:Resonator"},
}
CASES = PAIRED | OTHERS


def _spec(case: str) -> dict:
    spec = _circuit(**CASES[case])
    spec["_lib_symbols"]["Test:BOX"] = _block(
        "Test:BOX", [(1, "1", -5.08, 0, 0, "passive"), (2, "2", 5.08, 0, 180, "passive")],
        (-2.54, 1.27, 2.54, -1.27))
    return spec


@functools.cache
def _drawn(case: str):
    result = draw(_spec(case))
    assert result.drawing is not None, result.report.declined
    return result.drawing


def _pin(d, ref: str, pad: str):
    return next(q for q in d.pins(ref) if q.num == pad)


def _crystal(d) -> str:
    return "X1" if "X1" in d.parts else "Y1"


def _live(d) -> list:
    return [q for q in d.pins(_crystal(d)) if q.net != "GND"]


def _on_the_wire_of(d, end: tuple[str, str]) -> tuple[set, int]:
    """The pins and the number of power symbols joined to ``end`` by drawn wires alone."""
    piece, find, names = pieces(d)
    return ({e for e, k in piece.items() if k == piece[end]},
            len({spot for spot, _name in names if find(spot) == piece[end]}))


# --- every figure --------------------------------------------------------------------


@pytest.mark.parametrize("case", CASES)
def test_the_sheet_is_right_and_free_of_faults(case):
    d = _drawn(case)
    assert netcheck(d) == set()
    found = {k: n for k, n in metrics(d)["counts"].items() if n}
    # the far pin, or the pin on the other side, is reached past another wire of the chip
    assert found.pop("crossing", 0) <= (1 if "far" in case or "two sides" in case else 0)
    # a wire of the crystal runs one step beside open pins with long numbers: the crosses have no
    # room further out. They stood there before anything counted them.
    beside = 3 if case in ("no capacitor", "resonator", "small resonator") else 0
    assert found.pop("cross_on_number", 0) <= beside
    assert found == {}


@pytest.mark.parametrize("case", CASES)
def test_both_crystal_nets_are_wires(case):
    d = _drawn(case)
    piece, crystal = pieces(d)[0], _crystal(d)
    first, second = CASES[case].get("live", ("1", "2"))
    ends = [("U1", "1"), (crystal, first)], [("U1", "2"), (crystal, second)]
    if CASES[case].get("series"):
        ends = ends[0], [("U1", "2"), ("R2", "1")]
        assert piece["R2", "2"] == piece[crystal, second]
    assert all(piece[p] == piece[q] for p, q in ends)
    tags = {n for n, *_ in d.labels} - d.named  # a name along the wire is no tag in its place
    assert not tags & {"A", "B", "K"}


@pytest.mark.parametrize("case", [c for c in CASES if "two sides" not in c])
def test_the_crystal_stands_on_the_side_of_its_pins_and_near_them(case):
    d = _drawn(case)
    pins = [_pin(d, "U1", p) for p in "12"]
    assert pins[0].out == pins[1].out
    way = pins[0].out[0]
    away = [(q.at[0] - pins[0].at[0]) * way for q in _live(d)]
    assert min(away) > 0
    assert max(away) <= 32 * G  # room for one resistor of each sort and one other column


# --- the pair of load capacitors -------------------------------------------------------


@pytest.mark.parametrize("case", PAIRED)
def test_the_capacitors_are_a_level_pair_at_the_crystal(case):
    d = _drawn(case)
    pair = [[_pin(d, c, p).at for p in "12"] for c in ("C1", "C2")]
    turned = [d.parts[c].rotation_deg % 180 for c in ("C1", "C2")]
    assert turned[0] == turned[1]
    axis = 1 if "two sides" in case else 0  # they stand side by side, or one over the other
    assert [p[axis] for p in pair[0]] == [p[axis] for p in pair[1]]
    ends = sorted(q.at[1 - axis] for q in _live(d))
    rows = sorted(c[0][1 - axis] for c in pair)
    assert rows[0] - ends[0] == pytest.approx(ends[1] - rows[1])  # each as far from its pin
    for ref, net in (("C1", "A"), ("C2", "K" if CASES[case].get("series") else "B")):
        near = next(q for q in _live(d) if q.net == net)
        hot = _pin(d, ref, "1").at
        assert abs(hot[0] - near.at[0]) + abs(hot[1] - near.at[1]) <= 6 * G


@pytest.mark.parametrize("case", PAIRED)
def test_the_pair_has_one_short_ground_of_its_own(case):
    d = _drawn(case)
    joined, symbols = _on_the_wire_of(d, ("C1", "2"))
    assert {("C1", "2"), ("C2", "2")} <= joined
    assert {r for r, _p in joined} <= {"C1", "C2", _crystal(d)}  # no run to the ground of others
    assert symbols == 1


@pytest.mark.parametrize("case", ["case pins", "case pins, chip on the left"])
def test_the_case_pins_are_on_the_ground_of_the_pair(case):
    d = _drawn(case)
    joined, _symbols = _on_the_wire_of(d, ("C1", "2"))
    assert {p for r, p in joined if r == "Y1"}


@pytest.mark.parametrize("case", [c for c in CASES if "across" in CASES[c]])
def test_the_resistor_across_is_parallel_to_the_crystal(case):
    d = _drawn(case)
    axis = 1 if "two sides" in case else 0
    for ends in ([q.at for q in d.pins("R1")], [q.at for q in _live(d)]):
        assert ends[0][axis] == ends[1][axis]


@pytest.mark.parametrize("case", [c for c in CASES if "series" in CASES[c]])
def test_the_series_resistor_lies_in_its_line(case):
    d = _drawn(case)
    assert _pin(d, "R2", "1").at[1] == _pin(d, "R2", "2").at[1]
    chip, crystal = _pin(d, "U1", "2").at, next(q for q in _live(d) if q.net == "K").at
    xs = [chip[0], *(_pin(d, "R2", p).at[0] for p in "12"), crystal[0]]
    if "two sides" not in case:
        assert xs in (sorted(xs), sorted(xs, reverse=True))


@pytest.mark.parametrize("case", ["one capacitor", "the other capacitor", *(
    c for c in OTHERS if "resonator" in c)])
def test_a_single_ground_pin_has_its_symbol_beside_it(case):
    d = _drawn(case)
    end = ("Y1", "2") if "resonator" in case else ("C1" if case == "one capacitor" else "C2", "2")
    joined, symbols = _on_the_wire_of(d, end)
    assert joined == {end}
    assert symbols == 1


# --- what is not this figure ------------------------------------------------------------


def test_an_oscillator_with_a_supply_is_drawn_as_a_part_with_a_supply():
    spec = _circuit("Test:MODULE", live=("1", "3"), case=("2",), supply=("4",))
    spec["_lib_symbols"]["Test:MODULE"] = _block("Test:MODULE", [
        (1, "EN", -7.62, 0, 0, "input"), (3, "OUT", 7.62, 0, 180, "output"),
        (4, "VDD", 0, 7.62, 270, "power_in"), (2, "GND", 0, -7.62, 90, "power_in")],
        (-5.08, 5.08, 5.08, -5.08))
    result = draw(spec)
    assert result.drawing is not None, result.report.declined
    assert netcheck(result.drawing) == set()
    joined, _symbols = _on_the_wire_of(result.drawing, ("C1", "2"))
    assert ("U1", "91") in joined  # its capacitors keep the ground they had


def test_a_second_crystal_on_a_pin_of_the_first_loses_no_net():
    spec = _circuit()
    spec["parts"].append({"ref": "Y2", "value": "8MHz", "symbol": "Device:Crystal",
                          "footprint": ""})
    next(n for n in spec["nets"] if n["name"] == "B")["nodes"].append(["Y2", "1"])
    spec["nets"].append({"name": "D", "nodes": [["Y2", "2"], ["U1", "16"]]})
    result = draw(spec)
    assert result.drawing is not None, result.report.declined
    assert netcheck(result.drawing) == set()


@pytest.mark.parametrize(("part", "kind"), [
    ({"ref": "X1", "value": "14.7456MHz", "symbol": "Test:BOX"}, "crystal"),
    ({"ref": "J1", "value": "16MHz", "symbol": "Test:BOX"}, "connector"),
    ({"ref": "X1", "value": "OUTPUT", "symbol": "Test:BOX"}, "connector"),
    ({"ref": "CR1", "value": "8MHz", "symbol": "Device:Resonator"}, "crystal"),
])
def test_a_frequency_between_two_signals_is_a_crystal(part, kind):
    spec = _circuit(**{**part, "ref": "Y1"})
    for p in spec["parts"]:
        p["ref"] = {"Y1": part["ref"], "J1": "J8"}.get(p["ref"], p["ref"])
    for net in spec["nets"]:
        for node in net["nodes"]:
            node[0] = {"Y1": part["ref"], "J1": "J8"}.get(node[0], node[0])
    assert identify_parts(spec).parts[part["ref"]].kind == kind


# --- the netlist KiCad reads ---------------------------------------------------------------


@pytest.mark.skipif(not Path(KICAD_CLI).exists(), reason="kicad-cli is not installed")
@pytest.mark.parametrize("case", ["case pins", "both resistors", "both resistors, on two sides",
                                  "resonator"])
def test_kicad_reads_the_nets_of_the_spec(case, tmp_path):
    sheet = tmp_path / "sheet.kicad_sch"
    sheet.write_text(sheet_text(_drawn(case)))
    nets = parse_kicad_netlist(_run_cli_netlist(sheet)[0])
    assert compare(nets, spec_netlist(_spec(case))) == (True, {})
