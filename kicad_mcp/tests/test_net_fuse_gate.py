"""SR-271 terminal emit gate — the in-memory netlister-fuse model + conversion loop.

The model must implement EXACTLY the measured kicad-cli 10.0.0 semantics
(design/sch_gd_249_track_touch_ban_2026-07-14.md §1): shared vertex fuses,
collinear FULL containment fuses, junction-at-touch fuses; partial collinear
overlap and junction-less perpendicular T do NOT. Wider would convert healthy
nets (false positives); narrower would ship merges.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.net_fuse import (
    _predicted_junctions,
    predicted_fused_groups,
)

_IDENT = lambda v: v  # noqa: E731 — grid-free coordinates in these fixtures


def _groups(geometry, pin_net, pin_tips):
    return predicted_fused_groups(geometry, pin_net=pin_net, pin_tips=pin_tips,
                                  snap=_IDENT)


def _two_net_setup(w_a, w_b):
    g = Geometry(wires=[w_a, w_b])
    pin_net = {("P", "1"): "A", ("Q", "1"): "B"}
    pin_tips = {("P", "1"): w_a.a, ("Q", "1"): w_b.b}
    return g, pin_net, pin_tips


# --- the fuse truth table (must match the measured netlister) ----------------

def test_shared_vertex_fuses():
    g, pn, pt = _two_net_setup(WireSeg((0.0, 0.0), (5.0, 0.0), "A"),
                               WireSeg((5.0, 0.0), (10.0, 0.0), "B"))
    assert [sorted(x["nets"]) for x in _groups(g, pn, pt)] == [["A", "B"]]


def test_containment_fuses():
    g, pn, pt = _two_net_setup(WireSeg((0.0, 0.0), (10.0, 0.0), "A"),
                               WireSeg((3.0, 0.0), (7.0, 0.0), "B"))
    assert [sorted(x["nets"]) for x in _groups(g, pn, pt)] == [["A", "B"]]


def test_partial_overlap_does_not_fuse():
    # Measured: each wire has an endpoint OUTSIDE the other's span — separate.
    g, pn, pt = _two_net_setup(WireSeg((0.0, 0.0), (6.0, 0.0), "A"),
                               WireSeg((4.0, 0.0), (10.0, 0.0), "B"))
    assert _groups(g, pn, pt) == []


def test_perpendicular_T_without_junction_does_not_fuse():
    # ⚠ Note (SR-790, MEASURED in SR-1513): ``_two_net_setup`` colours net B with a
    # pin at ``w_b.b``, which for this fixture is the free end (5, -4), not the T
    # point — so this row is clean. The open question the note used to carry
    # (pin-on-foreign-wire-interior) is now measured against kicad-cli 10.0.0 in
    # ``test_pin_on_wire_interior_oracle_1513``: a pin on a wire's INTERIOR does
    # NOT bond — KiCad names it ``unconnected-(R2-Pad1)`` — while a pin at an
    # ENDPOINT does. So the assertion below is right, and it agrees with the
    # codebase calling a wire through a foreign pin a LETHAL short
    # (``wire_through_foreign_pin``): it looks connected and is not.
    #
    # The model used to get this row right by ACCIDENT (the colouring pin was
    # already a node, so ``_attach`` never reached its ``_on_seg`` interior scan).
    # Since SR-1513 it is right by RULE: a pin attaches with ``endpoint_only=True``,
    # and ``test_part_pin_on_interior_must_not_fuse`` pins the case the accident
    # did not cover.
    g, pn, pt = _two_net_setup(WireSeg((0.0, 0.0), (10.0, 0.0), "A"),
                               WireSeg((5.0, -4.0), (5.0, 0.0), "B"))
    assert _groups(g, pn, pt) == []


def test_x_crossing_does_not_fuse():
    g, pn, pt = _two_net_setup(WireSeg((0.0, 0.0), (10.0, 0.0), "A"),
                               WireSeg((5.0, -4.0), (5.0, 4.0), "B"))
    assert _groups(g, pn, pt) == []


def test_same_net_T_junction_bonds_foreign_wire_through_it():
    # A's elbow Ts into A's trunk -> the serializer emits a junction there;
    # B's wire passing THROUGH that dot is bonded (measured: junction-at-touch).
    g = Geometry(wires=[
        WireSeg((0.0, 0.0), (10.0, 0.0), "A"),     # A trunk
        WireSeg((5.0, 0.0), (5.0, 3.0), "A"),      # A stub Ts at (5,0) -> junction
        WireSeg((2.0, 0.0), (8.0, 0.0), "B"),      # B collinear THROUGH (5,0)...
    ])
    # ...but collinear containment already fuses that; use a perpendicular B:
    g.wires[2] = WireSeg((5.0, -4.0), (5.0, -0.0), "B")  # B ends ON the junction
    pin_net = {("P", "1"): "A", ("Q", "1"): "B"}
    pin_tips = {("P", "1"): (0.0, 0.0), ("Q", "1"): (5.0, -4.0)}
    assert [sorted(x["nets"]) for x in _groups(g, pin_net, pin_tips)] == [["A", "B"]]


def test_label_anchor_on_wire_interior_colors():
    # A label named B sitting mid-span on A's wire = a name bond (KiCad attaches
    # the label to the wire it touches).
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "A")],
                 labels=[LabelGlyph(at=(5.0, 0.0), net="B", rotation=0.0)])
    pin_net = {("P", "1"): "A"}
    pin_tips = {("P", "1"): (0.0, 0.0)}
    assert [sorted(x["nets"]) for x in _groups(g, pin_net, pin_tips)] == [["A", "B"]]


def test_label_anchor_on_wire_interior_colors_even_when_it_owns_a_stub():
    """SR-790 — the case the test above cannot reach.

    ``test_label_anchor_on_wire_interior_colors`` gives net B a label and NO wire,
    so its anchor is not already a union-find node and the old ``_attach`` fell
    through to the segment scan. Give the label a stub of its own and the anchor
    becomes a node via F1 — whereupon ``if pt in parent: return find(pt)`` returned
    its OWN component and never tested the foreign segment the anchor also lies
    inside. The model then reported a fuse-free geometry and the terminal gate
    never fired, so the short shipped.

    Coordinates are the measured solar_charger ones: the ``+3V0_Display`` label at
    (167.64, 92.71) is an endpoint of its own stub to (170.18, 92.71) AND interior
    to ``Net-(C30-Pad2)``'s wire (167.64, 77.47)-(167.64, 100.33). kicad-cli 10.0.0
    fuses the two nets on the shipped sheet.
    """
    g = Geometry(wires=[
        WireSeg((167.64, 77.47), (167.64, 100.33), "Net-(C30-Pad2)"),
        WireSeg((167.64, 92.71), (170.18, 92.71), "+3V0_Display"),
    ], labels=[LabelGlyph(at=(167.64, 92.71), net="+3V0_Display", rotation=0.0)])
    pin_net = {("C30", "2"): "Net-(C30-Pad2)", ("U7", "6"): "+3V0_Display"}
    pin_tips = {("C30", "2"): (167.64, 100.33), ("U7", "6"): (170.18, 92.71)}
    assert [sorted(x["nets"]) for x in _groups(g, pin_net, pin_tips)] == \
        [["+3V0_Display", "Net-(C30-Pad2)"]]


def test_label_anchor_clear_of_the_foreign_wire_stays_fuse_free():
    """Control for the above: slide the same label off the foreign wire's span and
    the geometry must be fuse-free again — otherwise the fix would report a fuse
    for every label that merely owns a stub."""
    g = Geometry(wires=[
        WireSeg((167.64, 77.47), (167.64, 100.33), "Net-(C30-Pad2)"),
        WireSeg((175.26, 92.71), (177.80, 92.71), "+3V0_Display"),
    ], labels=[LabelGlyph(at=(175.26, 92.71), net="+3V0_Display", rotation=0.0)])
    pin_net = {("C30", "2"): "Net-(C30-Pad2)", ("U7", "6"): "+3V0_Display"}
    pin_tips = {("C30", "2"): (167.64, 100.33), ("U7", "6"): (177.80, 92.71)}
    assert _groups(g, pin_net, pin_tips) == []


def test_power_stub_shared_vertex_fuses():
    # A GND power-symbol stub ending exactly on net A's wire vertex.
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "A")],
                 power_symbols=[PowerSym(at=(10.0, 0.0), net="GND",
                                         sym_at=(10.0, -3.0),
                                         stub=[(10.0, 0.0), (10.0, -3.0)])])
    pin_net = {("P", "1"): "A"}
    pin_tips = {("P", "1"): (0.0, 0.0)}
    assert [sorted(x["nets"]) for x in _groups(g, pin_net, pin_tips)] == [["A", "GND"]]


def test_template_wire_strings_do_not_color():
    # Wire net strings are untrusted (template-qualified names); a lone wire
    # tagged "XTAL:U1" with net-A pins at both ends is ONE net — no group.
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "XTAL:U1")])
    pin_net = {("P", "1"): "A", ("P", "2"): "A"}
    pin_tips = {("P", "1"): (0.0, 0.0), ("P", "2"): (10.0, 0.0)}
    assert _groups(g, pin_net, pin_tips) == []


# --- junction-rule parity with the serializer --------------------------------

def test_junction_rule_matches_serializer():
    """The local junction mirror must agree with serialize._junction_points_from
    on wires-only inputs (the pin that keeps the two from drifting apart)."""
    from kicad_mcp.authoring.sch_gd.serialize import _junction_points_from
    cases = [
        # >=3 coincident endpoints
        [((0.0, 0.0), (5.0, 0.0), "A"), ((5.0, 0.0), (10.0, 0.0), "A"),
         ((5.0, 0.0), (5.0, 5.0), "A")],
        # same-net T
        [((0.0, 0.0), (10.0, 0.0), "A"), ((5.0, 0.0), (5.0, 5.0), "A")],
        # different-net T -> NO junction
        [((0.0, 0.0), (10.0, 0.0), "A"), ((5.0, 0.0), (5.0, 5.0), "B")],
        # no touching
        [((0.0, 0.0), (10.0, 0.0), "A"), ((0.0, 5.0), (10.0, 5.0), "B")],
    ]
    for segs in cases:
        ours = set(_predicted_junctions(segs))
        ends = [(a, b) for a, b, _n in segs]
        nets = [n for _a, _b, n in segs]
        theirs = {(round(p[0], 3), round(p[1], 3))
                  for p in _junction_points_from(ends, nets)}
        assert ours == theirs, f"junction drift on {segs}: {ours} != {theirs}"


# --- the glue gate: conversion + no-op guarantees -----------------------------

def test_gate_converts_fused_net_and_emitted_netlist_is_exact(monkeypatch):
    """Force the toy pipeline into a fuse via the ban-off monkeypatch (the SR-249
    negative control) — WITH the terminal gate the artifact must still netlist
    exact: the gate converts a participating net to labels."""
    import json
    import subprocess
    import tempfile
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd import glue as G
    from kicad_mcp.authoring.sch_gd.verification.netlist import (
        KICAD_CLI, compare, emit_bundle, parse_kicad_netlist, spec_netlist)
    from tests.test_sch_gd_track_touch import _toy_spec

    from tests.util.rebind import rebind_everywhere

    calls = []

    def ban_off(*a, **k):                              # re-open the SR-249 hole
        calls.append(1)
        return False

    # SR-1669: the router moved into glue_stages_wire, which binds the ban itself — a
    # rebind on the façade alone missed it and this test passed VACUOUSLY (no fuse
    # to convert). Patch every binding, and prove the router actually asked.
    patched = rebind_everywhere(monkeypatch, G, "segments_touch_foreign", ban_off)
    assert G.__name__ + "_stages_wire" in patched, patched
    spec = _toy_spec(6)
    run = G._run_once(spec)
    assert calls, "the patched SR-249 ban was never consulted — the negative control is off"
    d = Path(tempfile.mkdtemp(prefix="fuse_gate_"))
    sch = emit_bundle(run, d, "toy")
    out = d / "n.net"
    r = subprocess.run([KICAD_CLI, "sch", "export", "netlist",
                        "-o", str(out), str(sch)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:300]
    ok, diff = compare(parse_kicad_netlist(out.read_text()), spec_netlist(spec))
    assert ok, f"terminal gate let a fuse ship:\n{json.dumps(diff, indent=1)[:800]}"


def test_gate_is_noop_on_fuse_free_build(monkeypatch):
    """A fuse-free build must be BYTE-identical with the gate on vs off —
    the no-op-by-construction contract."""
    from kicad_mcp.authoring.sch_gd import serialize as ser
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from tests.test_sch_gd_track_touch import _toy_spec

    spec = _toy_spec(4)
    a = _run_once(spec, terminal_fuse_gate=True)
    b = _run_once(spec, terminal_fuse_gate=False)
    ta = ser.serialize(a.geometry, a.parts, a.catalog,
                       driven_power_nets=a.driven_power_nets)
    tb = ser.serialize(b.geometry, b.parts, b.catalog,
                       driven_power_nets=b.driven_power_nets)
    assert ta == tb


# --- the conversion loop, tested directly on a hand-built fused state --------

def _gate_setup():
    from types import SimpleNamespace
    # Net A elbows through the MID-ROUTE corner (5,0) (not a pin); net B's wire
    # endpoint lands EXACTLY on that corner — a measured shared-vertex fuse
    # that ONE conversion clears (after removing A's wires nothing electrical
    # remains at (5,0)).
    g = Geometry(wires=[
        WireSeg((0.0, 0.0), (5.0, 0.0), "A"),
        WireSeg((5.0, 0.0), (10.0, 0.0), "A"),
        WireSeg((5.0, 0.0), (5.0, 5.0), "B"),
    ])
    circuit = SimpleNamespace(nets=[
        SimpleNamespace(name="A", nodes=[("P", "1"), ("P", "2")]),
        SimpleNamespace(name="B", nodes=[("Q", "1"), ("R", "1")]),
    ])
    pins = {("P", "1"): (0.0, 0.0), ("P", "2"): (10.0, 0.0),
            ("Q", "1"): (5.0, 5.0), ("R", "1"): (5.0, 8.0)}
    return g, circuit, pins


def test_gate_converts_and_reaches_fuse_free():
    from kicad_mcp.authoring.sch_gd.glue import _apply_terminal_fuse_gate

    g, circuit, pins = _gate_setup()
    net_render = {"A": "wire", "B": "wire"}
    n = _apply_terminal_fuse_gate(
        g, circuit, net_render, lambda r, p: pins.get((r, p)),
        lambda r, p: (1.0, 0.0), dict(pins), None)
    assert n == 1
    # both nets have 2 pins; the tie breaks lexicographically -> "A" converts.
    converted = [name for name, r in net_render.items() if r == "label"]
    assert converted == ["A"]
    assert all(w.net != "A" for w in g.wires)
    assert sorted(l.net for l in g.labels) == ["A", "A"]
    # fuse-free now
    pin_net = {(r, p): n_.name for n_ in circuit.nets for (r, p) in n_.nodes}
    assert predicted_fused_groups(g, pin_net=pin_net, pin_tips=pins,
                                  snap=_IDENT) == []


def test_gate_reports_power_only_group_unrepaired():
    from types import SimpleNamespace

    from kicad_mcp.authoring.sch_gd.glue import _apply_terminal_fuse_gate

    g = Geometry(wires=[
        WireSeg((0.0, 0.0), (10.0, 0.0), "GND"),
        WireSeg((10.0, 0.0), (10.0, 5.0), "VCC"),
    ])
    circuit = SimpleNamespace(nets=[
        SimpleNamespace(name="GND", nodes=[("P", "1")]),
        SimpleNamespace(name="VCC", nodes=[("Q", "1")]),
    ])
    pins = {("P", "1"): (0.0, 0.0), ("Q", "1"): (10.0, 5.0)}
    net_render = {"GND": "power", "VCC": "power"}

    class Diag:
        recs = []
        def record(self, **kw):
            self.recs.append(kw)

    d = Diag()
    n = _apply_terminal_fuse_gate(
        g, circuit, net_render, lambda r, p: pins.get((r, p)),
        lambda r, p: (1.0, 0.0), dict(pins), d)
    assert n == 0
    assert len(g.wires) == 2, "power geometry must not be touched"
    assert any(kw.get("decision") == "unrepaired" for kw in d.recs)
