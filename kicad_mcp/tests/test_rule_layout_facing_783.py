"""O14 — a connector faces its circuit, however few signals it has and however they get there.

The search paid only for a wire that has all it runs to behind its header, and turned a header only
towards a part that shares two signals with it. The rule counts the parts behind each header.
"""
from __future__ import annotations

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, facing
from silkrein.schematic.authoring.rule_layout.arrange import Task, first
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.reading import Reading

from tests._circuits_366 import nobody_named, written

pytestmark = pytest.mark.skipif("MCU_Microchip_ATtiny:ATtiny85-20P" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")

_MCU = "U1 | ATtiny85 | MCU_Microchip_ATtiny:ATtiny85-20P | Package_DIP:DIP-8_W7.62mm"
_LDO = "U3 | AP2112K-3.3 | Regulator_Linear:AP2112K-3.3 | Package_TO_SOT_SMD:SOT-23-5"


def _fed_by_the_connector(signal, *parts):
    """A header brings the supply to a regulator and one signal to the chip behind it."""
    return written("\n".join([_MCU, _LDO, "J1 | LED | x3", "C1 | 1uF", "C2 | 1uF", "C3 | 100nF",
                              *parts]),
                   "+5V: J1.3 U3.1 U3.3 C1.1\nGND: J1.1 U3.2 U1.4 C1.2 C2.2 C3.2\n"
                   f"+3V3: U3.5 U1.8 C2.1 C3.1\n{signal}")


CIRCUITS = {
    "one_signal": _fed_by_the_connector("D: J1.2 U1.5"),
    "another_pin": _fed_by_the_connector("D: J1.2 U1.6"),
    "through_a_resistor": _fed_by_the_connector("D: J1.2 R1.1\nE: R1.2 U1.5", "R1 | 330"),
}


@pytest.mark.parametrize("name", CIRCUITS)
def test_a_connector_with_one_signal_faces_its_circuit(name):
    result = draw(CIRCUITS[name])
    rule = next(r for r in result.report.rules if r.id == "O14")
    assert rule.met is True, rule.findings
    assert netcheck(result.drawing) == set()


def _solved(name):
    reading = Reading(CIRCUITS[name])
    best = first(Task(reading, reading.source, 60))
    return next((sv, s) for sv, s in zip(best.svs, best.sols, strict=True) if "J1" in sv.names)


def test_the_search_pays_for_what_the_rule_forbids():
    """Each way to turn the header stands on one side of its circuit and faces it, and the same
    place with the header turned about costs :data:`facing.AWAY` more."""
    sv, s = _solved("one_signal")
    ways = facing.ways_to_turn(sv, s.at, s.opt, "J1")
    assert {opt["J1"]["mir"] for _lay, opt in ways} == {None, "x", "y", "xy"}
    sv.most = 10 ** 6
    for lay, opt in ways:
        new = sv.solve(lay, opt)
        assert not facing.faces_away(sv, new, opt, "J1")
        mir = facing._turned(opt["J1"]["mir"], True, False)
        about = {**opt, "J1": {**opt["J1"], "mir": mir}}
        old = sv.solve(lay, about)
        assert facing.faces_away(sv, old, about, "J1")
        assert facing.back_price(sv, old, about) - facing.back_price(sv, new, opt) \
            >= facing.AWAY


def test_a_signal_by_name_does_not_count():
    sv, s = _solved("one_signal")
    named = {**s.opt, "J1": {**s.opt["J1"], "lab": ("D",)}}
    assert not facing.faces_away(sv, s, named, "J1")
    assert facing.ways_to_turn(sv, s.at, named, "J1") == []


def test_a_resistor_in_the_line_is_not_the_circuit():
    """A resistor in front of a header does not make it face a chip that stands behind it."""
    sv, s = _solved("through_a_resistor")
    pins = {pin for _net, _face, _node, pin in facing.wired_to(sv, s.opt, "J1")}
    assert pins == {("U1", "E")}
    chip, mir = s.at["U1"], s.opt["J1"]["mir"]
    face = facing.wired_to(sv, s.opt, "J1")[0][1]
    lay = {**s.at, "J1": chip + face * 2, "R1": chip + face * 4}
    sv.most = 10 ** 6
    assert facing.faces_away(sv, sv.solve(lay, s.opt), s.opt, "J1")
    about = {**s.opt, "J1": {**s.opt["J1"], "mir": facing._turned(mir, True, False)}}
    assert not facing.faces_away(sv, sv.solve(lay, about), about, "J1")


def test_the_rule_looks_through_a_resistor_too():
    result = draw(CIRCUITS["through_a_resistor"])
    d = result.drawing
    d.wires[:] = [w for w in d.wires if w[0] not in ("D", "E")]
    chip = next(q.at for q in d.pins("U1") if q.net == "E")
    ahead = next(q for q in d.pins("J1") if q.net == "D").out[0]

    def put(ref, net, to):
        at, part = next(q.at for q in d.pins(ref) if q.net == net), d.parts[ref]
        d.place(ref, (part.at_mm[0] + to[0] - at[0], part.at_mm[1] + to[1] - at[1]),
                part.rotation_deg, part.mirror)

    y = chip[1] - 101.6
    put("J1", "D", (chip[0] + ahead * 50.8, y))
    put("R1", "D", (chip[0] + ahead * 76.2, y))
    for net, ref in (("D", "J1"), ("E", "U1")):
        a = next(q.at for q in d.pins(ref) if q.net == net)
        b = next(q.at for q in d.pins("R1") if q.net == net)
        d.wire(net, a, (a[0], b[1]))
        d.wire(net, (a[0], b[1]), b)
    rule = next(r for r in result.check(d).rules if r.id == "O14")
    assert "connector J1 does not face its circuit" in rule.findings


def test_a_signal_on_a_bus_does_not_count():
    """The rule counts what a wire joins. The search also counted what a bus leads to, and turned
    headers for pins that the rule does not look at."""
    nets = [f"S{i}" for i in range(8)]
    spec = written("J1 | A | x9\nJ2 | B | x9", "GND: J1.9 J2.9\n" + "\n".join(
        f"{n}: J1.{i + 1} J2.{8 - i}" for i, n in enumerate(nets)))
    spec = nobody_named(spec, nets, "J3")
    reading = Reading(spec)
    best = first(Task(reading, reading.source, 60))
    sv, s = next((sv, s) for sv, s in zip(best.svs, best.sols, strict=True) if "J1" in sv.names)
    assert len(sv.m.busof) == 8
    assert facing.wired_to(sv, s.opt, "J1") == []
    assert facing.back_price(sv, s, s.opt) == 0
