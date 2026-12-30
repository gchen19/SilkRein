"""#1190 — the bypass capacitors of two chips do not run together.

The owner on a sheet with three level shifters side by side: "strange decap cascade for U9 U10
wherein GND is oddly shared between the two components". The capacitor of one chip hung on the
supply wire of the chip before it, and one ground wire ran under the capacitors of both.
"""
from __future__ import annotations

import itertools
from types import SimpleNamespace

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, layout
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.grid import G
from silkrein.schematic.authoring.rule_layout.long_rails import LONG, split_long_rails
from silkrein.schematic.authoring.rule_layout.loops import way_between
from silkrein.schematic.authoring.rule_layout.own_ground import OwnGround
from silkrein.schematic.authoring.rule_layout.rails import rails
from silkrein.schematic.authoring.rule_layout.rules import check_rules
from silkrein.schematic.authoring.rule_layout.scene import Scene
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

from tests._circuits_366 import written
from tests.test_rule_layout_symbols_366 import _own

pytestmark = pytest.mark.skipif("Device:C" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")


def _shifter():
    """A level shifter: one supply on the left, the other one on two pins on the right."""
    left = ["VCCA", "DIR", "A1", "A2", "A3", "A4", "A5", "GND"]
    right = ["VCCB", "VCCB", "B1", "B2", "B3", "B4", "B5", "GND"]
    names = [(n, -15.24, 8.89 - 2.54 * i, 0) for i, n in enumerate(left)]
    names += [(n, 15.24, 8.89 - 2.54 * i, 180) for i, n in enumerate(right)]
    return _own("SHIFT", [(k, n, "power_in" if n[0] in "VG" else "bidirectional", x, y, turn)
                          for k, (n, x, y, turn) in enumerate(names, 1)])


def _board(chips=3, bulk=3):
    """Level shifters in a chain, each with a capacitor on +3V3, and some more on +5V."""
    on = range(1, chips + 1)
    more = range(chips + 1, chips + bulk + 1)
    nets = {"+5V": ["J1.1", *[f"U{u}.1" for u in on], *[f"C{c}.1" for c in more]],
            "+3V3": ["J1.2", *[f"U{u}.{p}" for u in on for p in (9, 10)], *[f"C{u}.1" for u in on]],
            "GND": ["J1.3", *[f"U{u}.{p}" for u in on for p in (8, 16)],
                    *[f"C{c}.2" for c in range(1, chips + bulk + 1)]]}
    for k in range(5):
        for u in range(chips - 1):
            nets[f"S{u}{k}"] = [f"U{u + 1}.{11 + k}", f"U{u + 2}.{3 + k}"]
    caps = "\n".join(f"C{c} | 100nF" for c in range(1, chips + bulk + 1))
    spec = written("\n".join(f"U{u} | SHIFT | my:SHIFT" for u in on) + f"\nJ1 | POWER | x3\n{caps}",
                   "\n".join(f"{n}: {' '.join(pins)}" for n, pins in nets.items()))
    spec["_lib_symbols"] = {"my:SHIFT": _shifter()}
    return spec


@pytest.fixture(scope="module")
def drawn():
    got = []

    def keep(result):
        got.append(result)
        return result

    lay_out = layout.lay_out
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("silkrein.schematic.authoring.rule_layout.entry.lay_out",
                      lambda *a: keep(lay_out(*a)))
        report = draw(_board(), max_seconds=None).report
    assert not report.declined
    return got[-1][0], got[-1][1], report


def _pin(d, ref, num):
    return next(q.at for q in d.pins(ref) if q.num == str(num))


def _wired(d, net, one, two):
    return any(way_between(d, net, a, b) for a in one for b in two)


def test_each_capacitor_stands_at_the_supply_pins_of_its_own_chip(drawn):
    """These pins are on the right: it has a wire to them, or it stands right of its chip and
    before the next one. It has no wire to another chip."""
    d, m, _report = drawn
    assert netcheck(d) == set()
    where = sorted(("U1", "U2", "U3"), key=lambda u: d.body(u)[0])
    ends = [d.body(u)[0] for u in where[1:]] + [float("inf")]
    vccb = {u: [_pin(d, u, 9), _pin(d, u, 10)] for u in where}
    for u, after in zip(where, ends, strict=True):
        c = next(c for c, chip in m.serves.items() if chip == u and c in ("C1", "C2", "C3"))
        at = _pin(d, c, 1)
        assert _wired(d, "+3V3", [at], vccb[u]) or d.body(u)[2] < at[0] < after, (c, u)
        assert not _wired(d, "+3V3", [at], [p for v in where if v != u for p in vccb[v]]), c


def test_the_capacitors_of_two_chips_share_no_wire(drawn):
    """Neither a ground nor a supply, for the capacitors of either supply."""
    d, m, report = drawn
    for net, caps in (("+3V3", ("C1", "C2", "C3")), ("+5V", ("C4", "C5", "C6"))):
        assert len({m.serves[c] for c in caps}) == 3
        for a, b in itertools.combinations(caps, 2):
            assert not way_between(d, "GND", _pin(d, a, 2), _pin(d, b, 2)), (a, b)
            assert not way_between(d, net, _pin(d, a, 1), _pin(d, b, 1)), (a, b)
    assert next(r for r in report.rules if r.id == "O4").met is not False


# --- the ground wires on a sheet drawn by hand ----------------------------------------------------
SUPPLIES = {"+5V", "+3V3"}


def _two(second, wired=False):
    """C1 on +5V and C2 on ``second``, side by side, each with a ground symbol, and with one
    supply wire over both where they are ``wired``."""
    same = second == "+5V"
    nets = "+5V: C1.1 C2.1" if same else f"+5V: C1.1\n{second}: C2.1"
    d = Drawing(written("C1 | 100nF\nC2 | 100nF", nets + "\nGND: C1.2 C2.2"))
    for k, c in enumerate(("C1", "C2")):
        d.place(c, ((20 + 10 * k) * G, 40 * G))
        d.power("GND", _pin(d, c, 2), 0)
        if not (wired and k):
            d.power("+5V" if same else ("+5V", second)[k], _pin(d, c, 1), 0)
    if wired:
        d.wire("+5V", _pin(d, "C1", 1), _pin(d, "C2", 1))
    assert netcheck(d) == set()
    return d


@pytest.mark.parametrize(("second", "wired", "serves", "together"), [
    ("+3V3", False, {"C1": "U1", "C2": "U2"}, False),
    ("+5V", False, {"C1": "U1", "C2": "U2"}, False),
    ("+3V3", False, {"C1": None, "C2": "U2"}, False),
    ("+3V3", False, {"C1": "U1", "C2": "U1"}, True),  # before and behind one regulator
    ("+5V", False, {"C1": None, "C2": None}, True),  # a row that nobody knows a chip for
    ("+5V", True, {"C1": "U1", "C2": "U2"}, True),  # one supply wire over both
])
def test_a_ground_wire_joins_what_belongs_together(second, wired, serves, together):
    d = _two(second, wired)
    spec = written("C1 | 100nF\nC2 | 100nF", "GND: C1.2 C2.2")
    ends = [_pin(d, c, 2) for c in ("C1", "C2")]
    assert OwnGround(d, serves).one_group(ends) is together
    rails(d, spec, plain=SUPPLIES, serves=serves)
    assert bool(way_between(d, "GND", *ends)) is together
    assert OwnGround(d, serves).mixed() == []


def test_a_part_between_two_groups_keeps_its_rail():
    """R1 stands between the capacitors of two chips and nearer to the second: the rail of those
    two still takes it in."""
    text = "GND: C1.2 R1.2 C2.2 C3.2"
    d = Drawing(written("C1 | 100nF\nR1 | 1k\nC2 | 100nF\nC3 | 100nF",
                        f"+5V: C1.1\n+3V3: C2.1 C3.1\nX: R1.1\n{text}"))
    refs = ("C1", "R1", "C2", "C3")
    for x, r in zip((20, 40, 46, 52), refs, strict=True):
        d.place(r, (x * G, 40 * G))
        d.power("GND", _pin(d, r, 2), 0)
    rails(d, written("C1 | 100nF\nR1 | 1k\nC2 | 100nF\nC3 | 100nF", text), plain=SUPPLIES,
          serves={"C1": "U1", "C2": "U2", "C3": "U2"})
    one, r, two, three = (_pin(d, x, 2) for x in refs)
    assert way_between(d, "GND", r, two)
    assert way_between(d, "GND", two, three)
    assert not way_between(d, "GND", one, r)


def test_a_capacitor_between_two_others_joins_them():
    """C2 is on the supply wire of C1 and serves the chip of C3: one group of three."""
    d = Drawing(written("C1 | 100nF\nC2 | 100nF\nC3 | 100nF",
                        "+5V: C1.1 C2.1\n+3V3: C3.1\nGND: C1.2 C2.2 C3.2"))
    for k, c in enumerate(("C1", "C2", "C3")):
        d.place(c, ((20 + 10 * k) * G, 40 * G))
    d.wire("+5V", _pin(d, "C1", 1), _pin(d, "C2", 1))
    at = [_pin(d, c, 2) for c in ("C1", "C2", "C3")]
    ground = OwnGround(d, {"C1": "U1", "C2": "U2", "C3": "U2"})
    assert ground.one_group(at)
    assert not ground.one_group([at[0], at[2]])


def _short(d, serves):
    """The sheet as :func:`split_long_rails` takes it, where every fault is allowed."""
    m = SimpleNamespace(c=lambda n: "G" if n == "GND" else "P", below=lambda _n: False, d=d,
                        serves=serves,
                        reading=SimpleNamespace(alone=None, capacitor_role=lambda _c: "bypass"))
    return split_long_rails(d, m, Scene, lambda _d: (0,))


@pytest.mark.parametrize(("serves", "cut"), [
    ({"C1": "U1", "C2": "U2"}, True), ({"C1": "U1", "C2": "U1"}, False)])
def test_a_short_ground_wire_of_two_chips_is_cut(serves, cut):
    d = _two("+3V3")
    a, b = (_pin(d, c, 2) for c in ("C1", "C2"))
    d.powers.remove(("GND", b, 0))
    d.wire("GND", a, b)
    assert abs(a[0] - b[0]) < LONG * G
    assert _short(d, serves) is cut
    assert bool(way_between(d, "GND", a, b)) is not cut
    assert netcheck(d) == set()


def test_a_capacitor_joins_its_own_on_a_wire_that_has_two_groups():
    """C1 and C2 are of two chips and share a ground wire already: C3 may still go to C2."""
    d = Drawing(written("C1 | 100nF\nC2 | 100nF\nC3 | 100nF",
                        "+5V: C1.1\n+3V3: C2.1 C3.1\nGND: C1.2 C2.2 C3.2"))
    for k, c in enumerate(("C1", "C2", "C3")):
        d.place(c, ((20 + 10 * k) * G, 40 * G))
    at = [_pin(d, c, 2) for c in ("C1", "C2", "C3")]
    d.wire("GND", *at[:2])
    ground = OwnGround(d, {"C1": "U1", "C2": "U2", "C3": "U2"})
    assert ground.mixed() == [[["C1"], ["C2"]]]
    assert ground.one_group(at[1:])
    assert not OwnGround(d, {"C1": "U1", "C2": "U2", "C3": "U3"}).one_group(at[1:])


def test_the_capacitors_around_the_only_chip_share_its_ground():
    """Nobody says whose the output capacitor is, and no wire leads to it yet: the chip is the only
    one on that supply."""
    d = Drawing(written("C1 | 100nF\nC2 | 100nF\nU1 | REG | x3\nU2 | LOAD | x2",
                        "+5V: C1.1 U1.1\n+3V3: C2.1 U1.2\nGND: C1.2 C2.2 U1.3 U2.2\nX: U2.1"),
                kinds={"U1": "ic", "U2": "ic"})
    for k, r in enumerate(("C1", "U1", "C2", "U2")):
        d.place(r, ((20 + 10 * k) * G, 40 * G))
    ends = [_pin(d, c, 2) for c in ("C1", "C2")]
    assert OwnGround(d, {"C1": "U1", "C2": None}).one_group(ends)
    assert not OwnGround(d, {"C1": "U2", "C2": None}).one_group(ends)


def test_the_ground_of_a_chip_with_its_capacitor_leads_to_no_other_chip():
    """On a sheet that goes by name, where each chip stands for its ground pins. Two chips alone
    may share a wire, and so may all of them on a smaller sheet."""
    d = Drawing(written("C1 | 100nF\nU1 | A | x2\nU2 | B | x2",
                        "+5V: C1.1 U1.1 U2.1\nGND: C1.2 U1.2 U2.2"))
    for k, r in enumerate(("U1", "C1", "U2")):
        d.place(r, ((20 + 10 * k) * G, 40 * G))
    one, cap, two = (_pin(d, r, 2) for r in ("U1", "C1", "U2"))
    ground = OwnGround(d, {"C1": "U1", "U1": "U1", "U2": "U2"})
    assert ground.one_group([one, cap])
    assert ground.one_group([one, two])
    assert not ground.one_group([cap, two])
    assert OwnGround(d, {"C1": "U1"}).one_group([cap, two])


def test_the_check_names_the_capacitors_on_one_ground_wire(drawn):
    """O4 finds the wire that the owner stumbled over, on a sheet where somebody drew it."""
    d, m, _report = drawn
    caps = sorted(("C1", "C2", "C3"), key=lambda c: _pin(d, c, 2)[0])[:2]
    a, b = (_pin(d, c, 2) for c in caps)
    old = list(d.wires)
    d.wires = [*old, ("GND", a, (a[0], b[1])), ("GND", (a[0], b[1]), b)]
    try:
        found = next(r for r in check_rules(d, m) if r.id == "O4").findings
    finally:
        d.wires = old
    assert any("share a ground wire" in f and all(c in f for c in caps) for f in found), found
