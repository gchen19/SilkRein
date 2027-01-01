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


def _bus(chips=4):
    """Buffers on two buses, each with a capacitor: they stand one over the other."""
    names = [("VCC", -10.16, 5.08, 0), ("IA", -10.16, 2.54, 0), ("IB", -10.16, 0, 0),
             ("GND", -10.16, -2.54, 0), ("OA", 10.16, 5.08, 180), ("OB", 10.16, 2.54, 180)]
    kind = {"V": "power_in", "G": "power_in", "I": "input", "O": "output"}
    on = range(1, chips + 1)
    nets = {"+3V3": ["J1.1", *[f"{r}{u}.1" for u in on for r in "UC"]],
            "GND": ["J1.3", *[f"U{u}.4" for u in on], *[f"C{u}.2" for u in on]]}
    for k in range(10):
        nets[f"D{k}"] = [f"J2.{k + 1}", f"J3.{10 - k}"]
    for k in range(2 * chips):  # every third line of the bus to the next input
        nets[f"D{3 * k % 10}"].append(f"U{k // 2 + 1}.{2 + k % 2}")
        nets[f"Q{k}"] = [f"J4.{10 - k}", f"U{k // 2 + 1}.{5 + k % 2}"]
    parts = [*[f"U{u} | BUF{u} | my:BUF" for u in on], "J1 | POWER | x3",
             *[f"J{j} | BUS{j} | x10" for j in (2, 3, 4)], *[f"C{u} | 100nF" for u in on]]
    spec = written("\n".join(parts), "\n".join(f"{n}: {' '.join(p)}" for n, p in nets.items()))
    for p in spec["parts"]:
        if p["ref"][0] == "C":
            p["decouples"] = "U" + p["ref"][1:]
    spec["_lib_symbols"] = {"my:BUF": _own("BUF", [
        (k, n, kind[n[0]], x, y, turn) for k, (n, x, y, turn) in enumerate(names, 1)])}
    return spec


def _laid_out(spec):
    """The drawing, the model of the circuit and the report."""
    got = []

    def keep(result):
        got.append(result)
        return result

    lay_out = layout.lay_out
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("silkrein.schematic.authoring.rule_layout.entry.lay_out",
                      lambda *a: keep(lay_out(*a)))
        report = draw(spec, max_seconds=None).report
    assert not report.declined
    return got[-1][0], got[-1][1], report


@pytest.fixture(scope="module")
def drawn():
    return _laid_out(_board())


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


def test_the_other_supply_is_on_the_left_and_so_are_its_capacitors(drawn):
    d, m, _report = drawn
    where = sorted(("U1", "U2", "U3"), key=lambda u: d.body(u)[0])
    before = [float("-inf")] + [d.body(u)[2] for u in where[:-1]]
    for u, last in zip(where, before, strict=True):
        c = next(c for c, chip in m.serves.items() if chip == u and c in ("C4", "C5", "C6"))
        at = _pin(d, c, 1)
        assert _wired(d, "+5V", [at], [_pin(d, u, 1)]) or last < at[0] < d.body(u)[0], (c, u)
        assert not _wired(d, "+5V", [at], [_pin(d, v, 1) for v in where if v != u]), c


def test_each_capacitor_stands_level_with_its_own_chip():
    """Four chips one over the other: no row of all four capacitors at the first one."""
    d, _m, _report = _laid_out(_bus())
    chips = [f"U{u}" for u in range(1, 5)]
    assert max(d.body(u)[0] for u in chips) < min(d.body(u)[2] for u in chips)  # one column
    for k, u in enumerate(chips, 1):
        at = _pin(d, f"C{k}", 1)
        far = {v: abs(_pin(d, v, 1)[0] - at[0]) + abs(_pin(d, v, 1)[1] - at[1]) for v in chips}
        assert min(far, key=far.get) == u, (k, far)
        assert _wired(d, "+3V3", [at], [_pin(d, u, 1)])


def test_no_supply_has_two_symbols_where_one_rail_fits():
    """The third capacitor stands at its chip: one rail takes both (O2)."""
    report = draw(_board(bulk=0), max_seconds=None).report
    assert not report.declined
    assert [r.findings for r in report.missed] == []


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
    ("+5V", False, {"C1": None, "C2": "U2"}, False),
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
                        serves=serves, bank=[],
                        reading=SimpleNamespace(alone=None, capacitor_role=lambda _c: "bypass",
                                                role=lambda _r, _p: None))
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


def _three(nets, serves, refs=("C1", "C2", "C3")):
    """Three parts side by side with one ground wire under them, taken through the cuts."""
    d = Drawing(written("\n".join(f"{r} | 100nF" for r in refs),
                        nets + "\nGND: " + " ".join(f"{r}.2" for r in refs)))
    for k, r in enumerate(refs):
        d.place(r, ((20 + 12 * k) * G, 40 * G))
    at = {n: [_pin(d, r, n) for r in refs] for n in (1, 2)}
    d.wire("GND", *at[2])
    d.power("GND", at[2][0], 0)
    first = d.pins(refs[0])
    supply = next(q.net for q in first if q.net != "GND")
    d.power(supply, at[1][0], 0)
    if all(any(q.net == supply for q in d.pins(r)) for r in (refs[0], refs[2])):
        up = [(x, y - 3 * G) for x, y in (at[1][0], at[1][2])]
        d.wire(supply, at[1][0], *up, at[1][2])
    else:
        d.power(next(q.net for q in d.pins(refs[1]) if q.net != "GND"), at[1][1], 0)
        d.power(next(q.net for q in d.pins(refs[2]) if q.net != "GND"), at[1][2], 0)
    assert netcheck(d) == set()
    assert _short(d, serves)
    assert netcheck(d) == set()
    return d


@pytest.mark.parametrize("supply", ["+5V", "VDD"])
def test_a_supply_is_cut_before_the_ground_under_it(supply):
    """Whatever its name: until then the two share a supply wire, and may share the ground."""
    serves = {"C1": "U1", "C2": "U2"}
    d = _three(f"{supply}: C1.1 C2.1\nX: R1.1", serves, ("C1", "R1", "C2"))
    assert not way_between(d, supply, _pin(d, "C1", 1), _pin(d, "C2", 1))
    assert OwnGround(d, serves).mixed() == []


def test_a_ground_wire_with_the_two_chips_in_turn_is_cut():
    """C1 and C3 serve one chip and C2 between them another: no one cut parts them."""
    serves = {"C1": "U1", "C2": "U2", "C3": "U1"}
    d = _three("+5V: C1.1\n+3V3: C2.1\n+1V8: C3.1", serves)
    assert OwnGround(d, serves).mixed() == []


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


def test_a_capacitor_takes_no_wire_to_the_supply_of_the_chip_next_door():
    """C2 stands right beside U1 and serves U2: the wire would make it the capacitor of U1."""
    parts = "C2 | 100nF\nU1 | A | x2\nU2 | B | x2"
    nets = "+3V3: C2.1 U1.1 U2.1\nGND: C2.2 U1.2 U2.2"
    d = Drawing(written(parts, nets), kinds={"U1": "ic", "U2": "ic"})
    for r, x, y in (("C2", 20, 40), ("U1", 32, 40), ("U2", 90, 70)):
        d.place(r, (x * G, y * G))
        d.power("+3V3", _pin(d, r, 1), 0)
        d.power("GND", _pin(d, r, 2), 0)
    cap, one = (_pin(d, r, 1) for r in ("C2", "U1"))
    assert OwnGround(d, {"C2": "U1"}).one_group([cap, one])
    assert not OwnGround(d, {"C2": "U2"}).one_group([cap, one])
    rails(d, written(parts, nets), serves={"C2": "U2"})
    assert not way_between(d, "+3V3", cap, one)
    assert netcheck(d) == set()


def test_a_rail_that_gets_shorter_still_joins_one_group_only():
    """C1 is on a wire to both chips and holds C2 and C3 together. It is too far off to be worth
    its wire, and without it the two are of two chips."""
    parts, nets = ("C1 | 1u\nC2 | 1u\nC3 | 1u\nU1 | A | x2\nU2 | B | x2",
                   "+5V: C1.1 U1.1 U2.1\n+3V3: C2.1\n+1V8: C3.1\nGND: C1.2 C2.2 C3.2 U1.2 U2.2")
    d = Drawing(written(parts, nets), kinds={"U1": "ic", "U2": "ic"})
    for r, x in (("C1", 20), ("C2", 110), ("C3", 120)):
        d.place(r, (x * G, 40 * G))
        d.power("GND", _pin(d, r, 2), 0)
    d.place("U1", (20 * G, 10 * G))
    d.place("U2", (30 * G, 10 * G))
    d.wires += [("+5V", _pin(d, "C1", 1), _pin(d, u, 1)) for u in ("U1", "U2")]  # as the crow flies
    serves = {"C1": "U1", "C2": "U1", "C3": "U2"}
    ends = [_pin(d, c, 2) for c in ("C1", "C2", "C3")]
    assert OwnGround(d, serves).one_group(ends)
    rails(d, written("C1 | 1u\nC2 | 1u\nC3 | 1u", "GND: C1.2 C2.2 C3.2"), plain=SUPPLIES,
          serves=serves)
    assert not way_between(d, "GND", *ends[1:]) or way_between(d, "GND", *ends[:2])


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
