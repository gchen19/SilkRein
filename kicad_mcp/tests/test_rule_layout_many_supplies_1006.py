"""O4, #1006 — no lead of a supply runs through the name of another one over a chip.

With three supplies side by side the capacitors stood one row over the other, each on the right of
its pin, 2.54 mm from the next one. The lead of a left pin then ran through the name of the symbol
of the next one: 5 of 24 sheets with 19 or 20 parts had that. And where one supply stood between
two pins of another, its capacitor stood on the lead of the other: that sheet was declined.
"""
from __future__ import annotations

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.grid import drawn_width
from silkrein.schematic.authoring.rule_layout.loops import way_between
from silkrein.schematic.authoring.rule_layout.split_nets import HALF

from tests._circuits_366 import written
from tests.test_rule_layout_symbols_366 import _own

pytestmark = pytest.mark.skipif("Device:C" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")
ON_NAMES = ("wire_on_name", "wire_on_glyph", "name_on_glyph", "wire_on_foreign_pin", "crossing")


def _chip(tops, bare=()):
    """A chip with the supplies ``tops`` on its top pins, 2.54 mm apart, each with one capacitor
    but those in ``bare``. A supply may have more than one pin."""
    nets = list(dict.fromkeys(tops))
    cap = {n: f"C{i}" for i, n in enumerate(nets, 1) if n not in bare}
    pins = {n: " ".join(f"U1.{i}" for i, t in enumerate(tops, 1) if t == n) for n in nets}
    g = len(tops) + 1
    spec = written("U1 | PHY | my:PHY\nJ1 | A | x4\n" + "\n".join(f"{c} | 100nF"
                                                                 for c in cap.values()),
                   "\n".join(f"{n}: {'J1.1 ' * (n == nets[0])}{pins[n]} "
                             f"{cap[n] + '.1' if n in cap else ''}" for n in nets)
                   + f"\nGND: J1.4 U1.{g} " + " ".join(f"{c}.2" for c in cap.values())
                   + f"\nA1: J1.2 U1.{g + 1}\nA2: J1.3 U1.{g + 2}")
    x0 = -2.54 * (len(tops) // 2)
    spec["_lib_symbols"] = {"my:PHY": _own("PHY", [
        *[(i + 1, f"V{i}", "power_in", round(x0 + 2.54 * i, 2), 10.16, 270)
          for i in range(len(tops))],
        (g, "GND", "power_in", 0, -10.16, 90), (g + 1, "A1", "bidirectional", -10.16, 2.54, 0),
        (g + 2, "A2", "bidirectional", -10.16, 0, 0)])}
    return spec, cap


def _drawn(*args):
    spec, cap = _chip(*args)
    d = draw(spec).drawing
    assert d is not None
    assert netcheck(d) == set()
    return d, cap, {(r, q.num): q.at for r in d.parts for q in d.pins(r)}


@pytest.mark.parametrize("tops", [
    ("V1V2", "+3V3A", "+3V3"),
    ("VDD_CORE", "VDD_ANALOG", "VDD_IO"),
    ("+1V2", "+1V8", "+3V3", "+5V"),
    ("+3V3", "+3V3", "VR_ANA", "VR_DIG"),
])
def test_no_lead_runs_through_the_name_of_another_supply(tops):
    d, cap, at = _drawn(tops)
    found = metrics(d)
    assert {k: found[k] for k in ON_NAMES if found.get(k)} == {}
    for net, c in cap.items():
        pins = [str(i) for i, t in enumerate(tops, 1) if t == net]
        assert any(way_between(d, net, at["U1", p], at[c, "1"]) for p in pins), net


def test_the_outer_supplies_stand_low_and_the_middle_one_between_them_high():
    _d, _cap, at = _drawn(("V1V2", "+3V3A", "+3V3"))
    left, middle, right = (at[c, "1"] for c in ("C1", "C2", "C3"))
    assert left[0] < at["U1", "1"][0]
    assert right[0] > at["U1", "3"][0]
    assert left[1] == right[1]
    assert middle[1] < left[1]


def test_a_supply_between_two_pins_of_another_goes_over_it():
    d, cap, at = _drawn(("+3V3", "+3V3", "VDD_SPI", "+3V3"))
    found = metrics(d)
    assert {k: found[k] for k in ON_NAMES[:-1] if found.get(k)} == {}
    assert len(found.get("crossing", ())) <= 1  # the lead of the inner one and the outer rail
    assert at[cap["VDD_SPI"], "1"][1] < at[cap["+3V3"], "1"][1]


def test_a_lone_symbol_steps_away_from_the_lead_of_the_supply_beside_it():
    d, _cap, _at = _drawn(("+3V3", "+3V3", "VREG_AVDD"), ("VREG_AVDD",))
    assert metrics(d)["counts"] == {}


def test_the_mark_of_half_a_net_has_no_width():
    """A long name stood under a symbol, for want of the room that the marks took."""
    assert drawn_width("+3V3A" + 2 * HALF) == drawn_width("+3V3A")
