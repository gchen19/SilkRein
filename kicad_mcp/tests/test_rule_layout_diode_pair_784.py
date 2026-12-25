"""#784 — a pair of diodes in one package has its common pin at a supply up, at a ground down."""
from __future__ import annotations

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck

from tests._circuits_366 import written


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if not {"Diode:BAT54A", "Diode:BAT54C"} <= set(stock_index()):
        pytest.skip("KiCad's symbol libraries are not installed")


def _common_pin(parts, nets):
    """The drawing, and pin 3 of its D1."""
    d = draw(written(parts, nets)).drawing
    assert netcheck(d) == set()
    return d, next(q for q in d.pins("D1") if q.num == "3")


def test_the_cathodes_of_two_sources_point_up_to_their_supply():
    d, pin = _common_pin("""
D1 | BAT54C | Diode:BAT54C | Package_TO_SOT_SMD:SOT-23
J1 | USB | x2
J2 | BATTERY | x2
U1 | MCP1700 | Regulator_Linear:MCP1700x-330xxTT | Package_TO_SOT_SMD:SOT-23
C1 | 1uF
C2 | 1uF
J3 | OUT | x2
""", """
+5V: J1.1 D1.1
+BATT: J2.1 D1.2
VCC: D1.3 U1.3 C1.1
GND: J1.2 J2.2 U1.1 C1.2 C2.2 J3.2
+3V3: U1.2 C2.1 J3.1
""")
    assert pin.out == (0, -1)
    (symbol,) = [g for g in d.powers if g[0] == "VCC"]
    assert symbol[1][0] == pin.at[0]
    assert symbol[1][1] <= pin.at[1]


def test_the_anodes_of_a_clamp_point_down_to_ground():
    d, pin = _common_pin("""
D1 | BAT54A | Diode:BAT54A | Package_TO_SOT_SMD:SOT-23
J1 | BUS | x3
R1 | 10k
R2 | 10k
J2 | IN | x2
""", """
A: J1.1 D1.1 R1.1
B: J1.2 D1.2 R2.1
GND: J1.3 D1.3
C: R1.2 J2.1
D: R2.2 J2.2
""")
    assert pin.out == (0, 1)
    assert ("GND", pin.at, 0) in d.powers
