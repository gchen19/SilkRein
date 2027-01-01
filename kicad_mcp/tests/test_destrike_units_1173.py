"""#1173 — the last passes find the pins of a part that is listed once per unit.

The circuit says ``U1``, the drawing holds ``U1#u1`` and ``U1#u2``. Before, the pass
that turns a wire into labels skipped such a pin: it took the wire away and gave the
pin no label, and the netlist comparison skipped the same pin and saw no change."""
from __future__ import annotations

from itertools import pairwise
from types import SimpleNamespace

import pytest
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.sch.geometry import pin_world_position
from silkrein.schematic.authoring.sch.multi_unit_instances import _expand_multi_unit_instances
from silkrein.schematic.authoring.sch_gd import trunk_destrike as td
from silkrein.schematic.authoring.sch_gd._util import _catalog_for
from silkrein.schematic.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg
from silkrein.schematic.authoring.sch_gd.verification import netlist as NL

_FONT = "(effects (font (size 1.27 1.27)))"


def _pin(number, x, y, angle):
    return (f'(pin passive line (at {x} {y} {angle}) (length 2.54) '
            f'(name "P{number}" {_FONT}) (number "{number}" {_FONT}))')


def _symbol(name, units):
    drawn = "".join(f'(symbol "{name}_{unit}_1" {"".join(_pin(*p) for p in pins)})'
                    for unit, pins in units.items())
    return (f'(symbol "test:{name}" (property "Reference" "U" (at 0 0 0) {_FONT}) '
            f'(property "Value" "{name}" (at 0 0 0) {_FONT}) {drawn})')


#: Two gates, and pin 8 common to both (KiCad draws it on each).
_DUAL = _symbol("DUAL", {0: [(8, 0, 7.62, 270)],
                         1: [(3, -7.62, 2.54, 0), (1, 7.62, 0, 180)],
                         2: [(5, -7.62, 2.54, 0), (7, 7.62, 0, 180)]})
_TWO = _symbol("TWO", {1: [(1, -5.08, 0, 0), (2, 5.08, 0, 180)]})
_AT = {"U1#u1": (50.8, 50.8), "U1#u2": (50.8, 101.6), "R1": (101.6, 101.6),
       "R2": (76.2, 76.2)}


def _part(ref, symbol, **more):
    return {"ref": ref, "value": "x", "symbol": f"test:{symbol}", "footprint": "0603", **more}


def _sheet(nodes):
    """The net SIG of ``nodes`` as a wire through all its drawn pins, and a label of the
    net OTHER in its way: ``(spec, circuit, catalog, parts, geometry)``."""
    spec = {"parts": [_part("U1", "DUAL", unit=1), _part("U1", "DUAL", unit=2),
                      _part("R1", "TWO"), _part("R2", "TWO")],
            "nets": [{"name": "SIG", "nodes": nodes}, {"name": "OTHER", "nodes": [["R2", "1"]]}],
            "_lib_symbols": {"test:DUAL": _DUAL, "test:TWO": _TWO}}
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec["_lib_symbols"])
    drawn, _ = _expand_multi_unit_instances(circuit, catalog)
    parts = {p.ref: p for p in drawn.parts}
    for ref, at in _AT.items():
        parts[ref].at_mm = at
    g = Geometry()
    x, y = pin_world_position(parts["R2"], "1", catalog)
    g.labels.append(LabelGlyph(at=(x, y), net="OTHER", rotation=0.0))
    return spec, circuit, catalog, parts, g


def _tips(parts, catalog, *pins):
    at = [pin_world_position(parts[ref], pad, catalog) for ref, pad in pins]
    return [(round(x, 4), round(y, 4)) for x, y in at]


def _trunk(g, tips):
    """A wire from each of ``tips`` to one upright trunk through the label of OTHER."""
    x = g.labels[0].at[0] + 1.27
    g.wires.extend(WireSeg(a=t, b=(x, t[1]), net="SIG") for t in tips)
    ys = sorted({t[1] for t in tips} | {g.labels[0].at[1] - 5.08})
    g.wires.extend(WireSeg(a=(x, a), b=(x, b), net="SIG") for a, b in pairwise(ys))


@pytest.fixture
def _strikes_only(monkeypatch):
    """The keep rule asks only for fewer strikes, so these tests are about the pins."""
    flat = (0, 0, 0, 0)
    monkeypatch.setattr(td._Sheet, "read", lambda self: (
        flat, flat, sum(td.strikes_by_net(self.geometry).values())))


def _groups(g, parts, catalog, spec, missing=None):
    run = SimpleNamespace(geometry=g, parts=parts, catalog=catalog)
    args = () if missing is None else (missing,)
    return {frozenset(v) for v in NL.emitted_netlist_inprocess(run, spec, *args).values()}


@pytest.mark.usefixtures("_strikes_only")
def test_a_pin_of_a_unit_gets_its_label():
    nodes = [("U1", "7"), ("R1", "1"), ("R2", "2")]
    spec, circuit, catalog, parts, g = _sheet(nodes)
    tips = _tips(parts, catalog, ("U1#u2", "7"), ("R1", "1"), ("R2", "2"))
    _trunk(g, tips)
    assert td.destrike_trunks(g, parts, catalog, circuit, spec) == ["SIG"]
    assert {lab.at for lab in g.labels if lab.net == "SIG"} == set(tips)
    assert not [w for w in g.wires if w.net == "SIG"]
    assert frozenset(nodes) in _groups(g, parts, catalog, spec)


@pytest.mark.usefixtures("_strikes_only")
def test_a_pin_common_to_all_units_is_labelled_on_each():
    spec, circuit, catalog, parts, g = _sheet([["U1", "8"], ["R1", "1"]])
    tips = _tips(parts, catalog, ("U1#u1", "8"), ("U1#u2", "8"), ("R1", "1"))
    _trunk(g, tips)
    assert td.destrike_trunks(g, parts, catalog, circuit, spec) == ["SIG"]
    assert {lab.at for lab in g.labels if lab.net == "SIG"} == set(tips)


@pytest.mark.usefixtures("_strikes_only")
def test_a_pin_nobody_can_place_stops_the_pass_and_says_so():
    spec, circuit, catalog, parts, g = _sheet([["U1", "7"], ["R1", "1"], ["R1", "9"]])
    _trunk(g, _tips(parts, catalog, ("U1#u2", "7"), ("R1", "1")))
    wires, labels, said = list(g.wires), list(g.labels), []
    diag = SimpleNamespace(record=lambda **kw: said.append(kw))
    assert td.destrike_trunks(g, parts, catalog, circuit, spec, diag=diag) == []
    assert g.wires == wires
    assert g.labels == labels
    assert [d["decision"] for d in said] == ["refused"]
    assert "R1.9" in said[0]["rationale"]


def test_a_net_with_a_pin_that_is_not_found_has_no_tips():
    _spec, circuit, catalog, parts, _g = _sheet([["R1", "1"], ["R1", "9"]])
    assert td._pin_tips(circuit.nets[0], parts, catalog) is None


def test_the_netlist_reports_the_pins_of_units_by_the_reference_of_the_part():
    spec, _circuit, catalog, parts, g = _sheet([["U1", "7"], ["U1", "3"], ["R1", "1"]])
    tips = _tips(parts, catalog, ("U1#u2", "7"), ("U1#u1", "3"), ("R1", "1"))
    _trunk(g, tips)
    assert frozenset({("U1", "7"), ("U1", "3"), ("R1", "1")}) in _groups(g, parts, catalog, spec)
    g.wires[:] = [w for w in g.wires if tips[0] not in (w.a, w.b)]      # cut U1 pin 7 off
    found = _groups(g, parts, catalog, spec)
    assert frozenset({("U1", "7")}) in found
    assert frozenset({("U1", "3"), ("R1", "1")}) in found


def test_the_netlist_says_which_pins_it_could_not_find():
    spec, _circuit, catalog, parts, g = _sheet([["U1", "7"], ["R1", "9"]])
    missing: list = []
    _groups(g, parts, catalog, spec, missing)
    assert missing == [("R1", "9")]
    with pytest.raises(NL.UnplacedPinsError, match=r"R1\.9"):
        NL.guard_partition(g, parts, catalog, spec)
