"""#366 — the rule layout joins copper where KiCad joins it: on one point, not beside it.

* a symbol with its pins off the drawing grid is drawn as a box, and a near miss is no joint;
* two supply symbols that become one stay joined, and the name of a bus sits on no foreign wire.
"""
from __future__ import annotations

import dataclasses
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, sheet_text
from silkrein.schematic.authoring.rule_layout.board_names import longest_run
from silkrein.schematic.authoring.rule_layout.bus_names import name_buses
from silkrein.schematic.authoring.rule_layout.buses import draw_buses
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.rails import _join_two
from silkrein.schematic.authoring.rule_layout.scene import Scene
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

from tests._circuits_366 import written


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Regulator_Linear:MCP1700x-330xxTT" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _drawn(spec):
    result = draw(spec)
    assert result.drawing is not None, result.report.declined
    assert netcheck(result.drawing) == set()
    return result.drawing, result.report


def _erc(d, tmp_path: Path) -> list[str]:
    """The errors KiCad's rule check finds on the sheet."""
    sch, out = tmp_path / "s.kicad_sch", tmp_path / "erc.json"
    sch.write_text(sheet_text(d))
    subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "-o", str(out), str(sch)],
                   check=True, capture_output=True)
    return [v["type"] for s in json.loads(out.read_text())["sheets"] for v in s["violations"]
            if v["severity"] == "error"]


def _pitch(mm: float) -> dict:
    """A socket with its pins ``mm`` apart and no names on them, wired to a header."""
    pins = "".join(
        f'(pin passive line (at -5.08 {-k * mm} 0) (length 2.54) (name "~" (effects (font '
        f'(size 1.27 1.27)))) (number "{k + 1}" (effects (font (size 1.27 1.27)))))'
        for k in range(4))
    symbol = (f'(symbol "own:SOCKET" (in_bom yes) (on_board yes) (property "Reference" "J" (at 0 '
              f'5.08 0)) (property "Value" "SOCKET" (at 0 2.54 0)) (symbol "SOCKET_0_1" (rectangle '
              f'(start -2.54 2.54) (end 7.62 {-4 * mm}) (stroke (width 0.254) (type default)) '
              f'(fill (type background)))) (symbol "SOCKET_1_1" {pins}))')
    spec = written(
        "U1 | SOCKET | own:SOCKET | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm\nJ1 | HOST | x4",
        "\n".join(f"Net-(J1-Pin_{k}): J1.{k} U1.{k}" for k in range(1, 5)))
    return {**spec, "_lib_symbols": {"own:SOCKET": symbol}}


def test_a_symbol_off_the_drawing_grid_becomes_a_box(tmp_path):
    d, report = _drawn(_pitch(2.5))
    assert any(s.ref == "U1" and "do not lie on one grid" in s.why for s in report.substitutions)
    assert all(abs(v / 1.27 - round(v / 1.27)) < 1e-6 for q in d.pins("U1") for v in q.at)
    assert {q.name for q in d.pins("U1")} <= {"", "~"}  # no name of KiCad's making in the box
    assert _erc(d, tmp_path) == []


def test_a_symbol_on_the_drawing_grid_stays():
    _d, report = _drawn(_pitch(2.54))
    assert not any("do not lie on one grid" in s.why for s in report.substitutions)


def test_a_wire_beside_a_pin_does_not_join_it():
    d, _report = _drawn(_pitch(2.54))
    pin = next(q for q in d.pins("U1") if q.net)
    beside = tuple(round(v + 0.3 * o, 4) for v, o in zip(pin.at, pin.out, strict=True))
    assert any(pin.at in w[1:] for w in d.wires)
    near = dataclasses.replace(d)
    near.parts, near.net_of = d.parts, d.net_of
    near.wires = [(n, *(beside if p == pin.at else p for p in ends)) for n, *ends in d.wires]
    assert pin.net in netcheck(near)


def test_a_wire_joins_two_symbols_whose_leads_point_apart():
    """The upright wire between them reaches both, also past the end of a lead."""
    d = Drawing(written("J1 | A | x2\nJ2 | B | x2", "GND: J1.1 J2.1\nA: J1.2 J2.2"))
    d.place("J1", (25.4, 25.4), 180)
    d.place("J2", (63.5, 12.7), 0)
    a, b = (next(q for q in d.pins(r) if q.num == "1") for r in ("J1", "J2"))
    ends = [(q.at[0] + 1.27 * q.out[0], q.at[1]) for q in (a, b)]
    for q, end in zip((a, b), ends, strict=True):
        d.wire("GND", q.at, end)
        d.powers.append(("GND", end, 0))
    assert _join_two(d, {"J1": "", "J2": ""}, ())
    d.powers = []  # by the wires alone
    assert "GND" not in netcheck(d)


BUS = written("J1 | LEFT | x10\nJ2 | RIGHT | x10", "\n".join(
    f"Net-(J1-Pin_{k}): J1.{k} J2.{k}" for k in range(1, 11)))


def _named_bus(*crossing):
    """Where the name of a level bus goes, with upright wires at these places."""
    d = Drawing(BUS)
    for x in crossing:
        d.wire("Net-(J1-Pin_1)", (x, 40.64), (x, 60.96))
    draw_buses(d, {"b": [((25.4, 50.8), (76.2, 50.8))]},
               SimpleNamespace(buses={"b": ["D0", "D1", "D2"]}))
    name_buses(d)
    (_ms, _points, at, _side), = d.buses
    return at


def test_the_name_of_a_bus_is_not_put_on_a_wire_that_crosses_it():
    """KiCad joins the name to such a wire (``bus_to_net_conflict``)."""
    free = _named_bus()
    assert _named_bus(free[0]) != free


def test_the_name_of_a_wire_is_not_put_where_the_wire_crosses_a_bus():
    """The wire ends at its name, and KiCad joins a wire that ends on a bus to it."""
    d = Drawing(BUS)
    d.wire("X", (25.4, 50.8), (76.2, 50.8))
    at, _side = longest_run(d, Scene(d), "X", "X")
    d.bus(["D0", "D1", "D2"], (at[0], 40.64), (at[0], 60.96))
    assert d.on_bus(at)
    assert not d.on_bus(longest_run(d, Scene(d), "X", "X")[0])
