"""SR-3165 — the uncross pass may not "resolve" a crossing by putting a vertex on it.

``wire_cleanup.resolve_wire_crossings`` scored a candidate with the
strict-interior ``_crossings_of_segs``. A pin-escape candidate whose escape
vertex lands exactly on the foreign wire in front of the pin is the same
straight line, split there, and scored 0 crossings, so the pass took it: the
lead shipped as two collinear segments meeting on the other net's wire (the
``split_wire_crossing`` shape SR-3140 reports). Every instance on the routine
corpus came from here (lm2662, bus_with_third_consumer, tlv70033,
timer_555_pwm at ``{}``). The pass now counts on the drawn line.
"""
from __future__ import annotations

import pytest
from silkroute.schematic.authoring.sch_gd.ir import Geometry, WireSeg
from silkroute.schematic.authoring.sch_gd.layer1_geometry.wire_cleanup import (
    resolve_wire_crossings,
)

_E = 1e-3


@pytest.fixture(autouse=True)
def _count_on_the_drawn_line(monkeypatch):
    """The count ships ON since SR-3535 (see ``same_ink.COUNT_ON_DRAWN_LINE``);
    pinned here so these tests hold what it does when ON whatever ships."""
    from silkroute.schematic.authoring.sch_gd.layer1_geometry import same_ink
    monkeypatch.setattr(same_ink, "COUNT_ON_DRAWN_LINE", True)


def _split_crossings(wires):
    """(point, net) for each net drawn as two collinear segments meeting
    strictly inside a perpendicular foreign wire."""
    ends: dict = {}
    for w in wires:
        for p, q in ((w.a, w.b), (w.b, w.a)):
            ends.setdefault((round(p[0], 3), round(p[1], 3)), []).append((w, q))
    out = []
    for p, hits in ends.items():
        if len(hits) != 2 or hits[0][0].net != hits[1][0].net:
            continue
        (w, q1), (_, q2) = hits
        vert = abs(q1[0] - p[0]) < _E and abs(q2[0] - p[0]) < _E
        hor = abs(q1[1] - p[1]) < _E and abs(q2[1] - p[1]) < _E
        for f in wires:
            if f.net == w.net:
                continue
            lo_x, hi_x = sorted((f.a[0], f.b[0]))
            lo_y, hi_y = sorted((f.a[1], f.b[1]))
            if hor and abs(f.a[0] - f.b[0]) < _E and abs(f.a[0] - p[0]) < _E \
                    and lo_y + _E < p[1] < hi_y - _E:
                out.append((p, w.net))
            if vert and abs(f.a[1] - f.b[1]) < _E and abs(f.a[1] - p[1]) < _E \
                    and lo_x + _E < p[0] < hi_x - _E:
                out.append((p, w.net))
    return out


def _sheet(riser_half: float):
    """Net A: a straight lead from U1.1 (0, 0) to U2.1 (20, 0), U2.1 facing
    left, so its escape point is (18.73, 0). Net B: a riser at x = 18.73 from
    U3.1 to U4.1 — right in front of U2.1, crossing A at the escape point."""
    x = 18.73
    geo = Geometry(wires=[WireSeg(a=(0.0, 0.0), b=(20.0, 0.0), net="A"),
                          WireSeg(a=(x, -riser_half), b=(x, riser_half), net="B")])
    tips = {("U1", "1"): (0.0, 0.0), ("U2", "1"): (20.0, 0.0),
            ("U3", "1"): (x, -riser_half), ("U4", "1"): (x, riser_half)}
    pins = {"A": {("U1", "1"), ("U2", "1")}, "B": {("U3", "1"), ("U4", "1")}}
    outward = {(0.0, 0.0): (-1.0, 0.0), (20.0, 0.0): (-1.0, 0.0),
               (x, -riser_half): (0.0, -1.0), (x, riser_half): (0.0, 1.0)}
    # B is a rail here (an obstacle only), so the pass can only move A.
    return geo, {"ref_bboxes": {}, "net_pins": pins, "pin_tips": tips, "pin_outward": outward,
                 "power_nets": frozenset({"B"})}


def test_ink_key_drops_only_pass_through_vertices():
    from silkroute.schematic.authoring.sch_gd.layer1_geometry.same_ink import ink_key
    assert ink_key([(0, 0), (5, 0), (10, 0)]) == ((0, 0), (10, 0))
    assert ink_key([(0, 0), (0, 5), (0, 5), (0, 10), (3, 10)]) == ((0, 0), (0, 10), (3, 10))
    # a corner and a retrace are drawn ink, not pass-throughs
    assert ink_key([(0, 0), (5, 0), (5, 3)]) == ((0, 0), (5, 0), (5, 3))
    assert ink_key([(0, 0), (5, 0), (2, 0)]) == ((0, 0), (5, 0), (2, 0))


def test_a_crossing_is_not_resolved_by_a_vertex_on_the_foreign_wire():
    """No crossing-free route exists inside the detour fan (the riser spans
    +-40 mm), so the only "resolution" main found was the same line split at
    (18.73, 0). Head keeps the crossing as one counted, unsplit crossing."""
    geo, kw = _sheet(40.0)
    n = resolve_wire_crossings(geo, **kw)
    assert _split_crossings(geo.wires) == [], geo.wires
    assert n == 0
    assert sorted((w.a, w.b) for w in geo.wires if w.net == "A") == [((0.0, 0.0), (20.0, 0.0))]


def test_a_real_detour_is_still_taken():
    """A short riser (+-2 mm) can be walked around: the pass still reroutes A
    off it, with no split and no crossing left."""
    geo, kw = _sheet(2.0)
    n = resolve_wire_crossings(geo, **kw)
    assert n == 1
    assert _split_crossings(geo.wires) == []
    a = [w for w in geo.wires if w.net == "A"]
    assert not any(min(w.a[0], w.b[0]) < 18.73 < max(w.a[0], w.b[0])
                   and abs(w.a[1]) < 2.0 for w in a), a
