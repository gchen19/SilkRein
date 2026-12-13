"""SR-2152 — the floating-pin repair must treat two same-net pins whose tips
COINCIDE as already connected.

KiCad bonds coincident pins (no wire needed); SR-2133 taught the in-process
netlist that. ``_repair_floating_pins`` built its union-find from wire
endpoints, power-symbol chains and wire mid-span taps only, so two abutting
same-net pins each came back from ``comp(p)`` as ``None`` — both "floating" —
and the pass "repaired" one onto the other (a ``[p, p]`` zero-length route,
dropped since SR-2114 but still counted and recorded as a repair). On a net that
ALSO had a wired member, both abutting pins were routed to the anchor
separately: a redundant wire for a pin that was already connected.

Evidence fixture: ``tps7h4012`` under ``pin_anchor`` (C7.1 on U1.6, LDOCAP, at
(146.05, 69.85)).
"""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import (
    _repair_floating_pins,
    make_router,
)


def _circuit(nets):
    return SimpleNamespace(nets=[SimpleNamespace(name=n, nodes=list(nodes))
                                 for n, nodes in nets])


def _repair(g, circuit, pins, diag):
    return _repair_floating_pins(
        circuit, g, lambda r, p: pins.get((r, p)), make_router("bendmin"),
        ref_bboxes={}, pin_tips=dict(pins), avoid_foreign_pins=True,
        net_render={n.name: "wire" for n in circuit.nets}, diag=diag)


def _fp_records(diag):
    return [r for r in diag.records if r.rule == "floating_pin"]


def test_two_abutting_same_net_pins_are_not_repaired():
    pins = {("U", "6"): (146.05, 69.85), ("C", "1"): (146.05, 69.85)}
    g = Geometry()
    diag = Diagnostics()
    n = _repair(g, _circuit([("LDOCAP", [("U", "6"), ("C", "1")])]), pins, diag)
    assert n == 0
    assert g.wires == [] and g.labels == []
    assert _fp_records(diag) == []


def test_abutting_pair_off_float_quantisation_still_joins():
    """Same quantisation as the pass's own ``K``: tips a float ULP apart abut."""
    pins = {("U", "6"): (146.05, 69.85), ("C", "1"): (146.05 + 1e-9, 69.85 - 1e-9)}
    g = Geometry()
    diag = Diagnostics()
    assert _repair(g, _circuit([("N", [("U", "6"), ("C", "1")])]), pins, diag) == 0
    assert g.wires == [] and _fp_records(diag) == []


def test_three_member_net_abutting_pair_plus_wired_member_routes_once():
    """U.1 and C.1 abut; R.1 sits on its own wire. Exactly one route joins the
    two components — not one per abutting pin."""
    pins = {("U", "1"): (0.0, 0.0), ("C", "1"): (0.0, 0.0), ("R", "1"): (30.0, 0.0)}
    g = Geometry()
    g.wires.append(WireSeg(a=(30.0, 0.0), b=(30.0, 10.0), net="A"))
    diag = Diagnostics()
    circuit = _circuit([("A", [("U", "1"), ("C", "1"), ("R", "1")])])
    n = _repair(g, circuit, pins, diag)
    assert n == 1
    recs = _fp_records(diag)
    assert len(recs) == 1 and "joined 1 stray" in recs[0].rationale
    # The one route ties the two components together: every vertex it wrote
    # is on a single path between the pair's point and the wire.
    new = g.wires[1:]
    assert new
    ends = {w.a for w in new} | {w.b for w in new}
    assert (0.0, 0.0) in ends or any(
        min(w.a[0], w.b[0]) <= 0.0 <= max(w.a[0], w.b[0])
        and min(w.a[1], w.b[1]) <= 0.0 <= max(w.a[1], w.b[1]) for w in new)


def test_different_net_coincident_pins_are_not_merged_by_the_repair():
    """The join is per net: a coincident DIFFERENT-net pin does not lend its
    component to this net (the pair is still a stray of net A)."""
    pins = {("U", "1"): (0.0, 0.0), ("Q", "1"): (0.0, 0.0), ("R", "1"): (30.0, 0.0)}
    g = Geometry()
    g.wires.append(WireSeg(a=(30.0, 0.0), b=(30.0, 10.0), net="A"))
    diag = Diagnostics()
    circuit = _circuit([("A", [("U", "1"), ("R", "1")]), ("B", [("Q", "1")])])
    _repair(g, circuit, pins, diag)
    # net B has one member: never touched. Net A's U.1 is still joined.
    assert [r.subject for r in _fp_records(diag)] == ["A"]
