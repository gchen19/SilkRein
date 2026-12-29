"""Unit gate for the shared foreign-net wire-contact predicate (Phase 0 — the two
ERC-clean shorts fix).

``layer1_geometry.foreign_wire`` is the narrow predicate both producers import:
  - the port-label stub router (opamp V-/NINV: anchor on a foreign wire INTERIOR);
  - the power-stub serializer relocate (bq +3V3/SDA: vertex on a foreign wire CORNER).

These tests pin the geometric core (point-on-interior, shared-corner, collinear
overlap, perpendicular crossing) and the endpoint-coincidence exemption, plus the
WireNetResolver's net resolution and its STABLE (deterministic) wire iteration.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.foreign_wire import (
    WireNetResolver,
    path_is_foreign_wire_contact,
    point_is_foreign_wire_contact,
    segment_is_foreign_wire_contact,
)
from kicad_mcp.authoring.sch_gd.serialize import _seg_foreign_contact
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)


def _resolver(wires, pin_net=None, pin_tips=None):
    g = Geometry(wires=list(wires))
    return WireNetResolver(g, pin_net=pin_net or {}, pin_tips=pin_tips or {})


# --- resolver net identity --------------------------------------------------

def test_resolver_resolves_wire_net_via_pin_tip():
    # A wire from a pin on net SDA resolves to "SDA"; a wire on +3V3 to "+3V3".
    w_sda = WireSeg(a=(0.0, 0.0), b=(10.0, 0.0), net="SDA:U1")  # template-internal name
    w_pwr = WireSeg(a=(0.0, 5.0), b=(10.0, 5.0), net="net:+3V3")
    res = _resolver(
        [w_sda, w_pwr],
        pin_net={("U1", "12"): "SDA", ("R3", "1"): "+3V3"},
        pin_tips={("U1", "12"): (0.0, 0.0), ("R3", "1"): (0.0, 5.0)},
    )
    assert res.net_of_wire(w_sda) == "SDA"
    assert res.net_of_wire(w_pwr) == "+3V3"


def test_resolver_iteration_is_deterministic():
    # Same wires in different list orders → identical resolution (stable sort,
    # never id()-hashed). Guards the Phase-0a determinism contract.
    ws = [WireSeg(a=(0.0, 0.0), b=(10.0, 0.0), net="A"),
          WireSeg(a=(10.0, 0.0), b=(10.0, 9.0), net="A"),
          WireSeg(a=(0.0, 3.0), b=(5.0, 3.0), net="B")]
    pin_net = {("X", "1"): "A", ("Y", "1"): "B"}
    pin_tips = {("X", "1"): (0.0, 0.0), ("Y", "1"): (0.0, 3.0)}
    r1 = _resolver(list(ws), pin_net, pin_tips)
    r2 = _resolver(list(reversed(ws)), pin_net, pin_tips)
    assert [r1.net_of_wire(w) for w in ws] == [r2.net_of_wire(w) for w in ws]


# --- point on a foreign wire's interior (the opamp V-/NINV class) ------------

def test_point_on_foreign_interior_is_contact():
    bus = WireSeg(a=(0.0, 0.0), b=(15.0, 0.0), net="NINV")
    res = _resolver([bus], pin_net={("U1", "2"): "NINV"},
                    pin_tips={("U1", "2"): (15.0, 0.0)})
    # a V- anchor at x=7 lands on the NINV bus interior → contact.
    assert point_is_foreign_wire_contact((7.0, 0.0), "V-", res, [bus])
    # off the bus → clear.
    assert not point_is_foreign_wire_contact((7.0, 2.0), "V-", res, [bus])


def test_point_at_foreign_endpoint_is_exempt():
    """A point coinciding with a foreign wire's TRUE endpoint is a legitimate
    connection node — NOT flagged by the generic predicate (only interior is)."""
    bus = WireSeg(a=(0.0, 0.0), b=(15.0, 0.0), net="NINV")
    res = _resolver([bus], pin_net={("U1", "2"): "NINV"},
                    pin_tips={("U1", "2"): (15.0, 0.0)})
    assert not point_is_foreign_wire_contact((0.0, 0.0), "V-", res, [bus])
    assert not point_is_foreign_wire_contact((15.0, 0.0), "V-", res, [bus])


def test_same_net_point_never_contact():
    bus = WireSeg(a=(0.0, 0.0), b=(15.0, 0.0), net="NINV")
    res = _resolver([bus], pin_net={("U1", "2"): "NINV"},
                    pin_tips={("U1", "2"): (15.0, 0.0)})
    # a NINV stub tapping the NINV bus mid-span is fine (same net).
    assert not point_is_foreign_wire_contact((7.0, 0.0), "NINV", res, [bus])


# --- segment crossing / collinear overlap (the bq +3V3/SDA class) ------------

def test_segment_perp_crossing_with_endpoint_on_interior():
    bus = WireSeg(a=(0.0, 0.0), b=(15.0, 0.0), net="SDA")
    res = _resolver([bus], pin_net={("U1", "12"): "SDA"},
                    pin_tips={("U1", "12"): (15.0, 0.0)})
    # a vertical +3V3 leg ENDING on the bus interior → contact.
    assert segment_is_foreign_wire_contact((7.0, -3.0), (7.0, 0.0), "+3V3", res, [bus])


def test_segment_collinear_overlap_is_contact():
    leg = WireSeg(a=(5.0, 0.0), b=(12.0, 0.0), net="SDA")
    res = _resolver([leg], pin_net={("R2", "2"): "SDA"},
                    pin_tips={("R2", "2"): (5.0, 0.0)})
    # a +3V3 stub leg running ON TOP of the SDA leg (overlapping span) → contact.
    assert segment_is_foreign_wire_contact((8.0, 0.0), (15.0, 0.0), "+3V3", res, [leg])


# --- _seg_foreign_contact (serialize relocate trigger; no endpoint exemption) -

def test_seg_foreign_contact_corner_touch_no_endpoint_exemption():
    """The serialize-stage trigger does NOT exempt endpoint coincidence: a power
    stub VERTEX landing on a foreign wire's CORNER (its endpoint, shared by two
    collinear foreign wires = a junction node) IS the bq short."""
    # foreign wire whose endpoint is the corner (209.55,163.83) (scaled here).
    fwire = ((9.0, 6.0), (9.0, 4.0))   # vertical SDA leg ending at the corner (9,6)
    stub_leg = ((9.0, 8.0), (9.0, 6.0))  # +3V3 leg ending AT that corner
    assert _seg_foreign_contact(stub_leg, fwire)
    # collinear overlap also trips it.
    assert _seg_foreign_contact(((9.0, 6.0), (14.0, 6.0)), ((9.0, 6.0), (14.0, 6.0)))
    # a clean perpendicular near-miss (no touch) does not.
    assert not _seg_foreign_contact(((0.0, 0.0), (0.0, 5.0)), ((2.0, 2.0), (8.0, 2.0)))


# --- path predicate (vertex OR leg) -----------------------------------------

def test_path_contact_detects_leg_on_interior():
    """The GENERIC path predicate (used by the port-label router) flags a stub leg
    whose vertex lands on a foreign wire's INTERIOR (the opamp-class T-junction),
    while EXEMPTING a vertex that merely coincides with the foreign wire's true
    endpoint (a connection node). The corner-touch-at-an-endpoint case (bq) is the
    serialize-stage ``_seg_foreign_contact`` job, asserted above."""
    bus = WireSeg(a=(2.0, 6.0), b=(14.0, 6.0), net="SDA")  # one long span
    res = _resolver([bus], pin_net={("R2", "2"): "SDA"},
                    pin_tips={("R2", "2"): (2.0, 6.0)})
    stub = [(9.0, 8.0), (9.0, 6.0), (12.0, 6.0)]  # vertex (9,6) on the bus INTERIOR
    assert path_is_foreign_wire_contact(stub, "+3V3", res, [bus])
    # a +3V3 stub exiting the other way (no contact) is clear.
    clear = [(9.0, 8.0), (9.0, 10.0), (14.0, 10.0)]
    assert not path_is_foreign_wire_contact(clear, "+3V3", res, [bus])


# --- SR-715: the hop-reroute accept gate must see the bonding class ------------
#
# The predicates above are the LEAF geometry. SR-715 was the same class one level
# up, in a producer none of the earlier fixes covered: the hop-reroute passes
# (routing.resolve_pin_stub_rakes / resolve_inter_net_crossings). Their accept
# gate scores with detect_net_merge=True and STILL accepted a candidate that
# fused three nets, because that detector — exactly like
# verification.netlist.emitted_netlist_inprocess — unions wire ENDPOINT to wire
# ENDPOINT and never tests an endpoint against a segment's INTERIOR.
#
# Note the direction of the failure, which is the opposite of the port-label and
# power-stub cases: nothing was placed onto an existing wire. The VIN and VOUT
# label stubs were placed FIRST, on then-clear space, and the FB trunk was
# rerouted onto their tips afterwards. A keep-out on the stub producer cannot fix
# it; the gate that accepts the reroute has to be able to see the contact.

def _emitted_bonding_contacts(fixture: str):
    """``(net_a, net_b)`` pairs whose emitted wires BOND in ``fixture``'s emit.

    Bonding = the ``_seg_foreign_contact`` bar (endpoint/corner coincidence or
    collinear overlap), NOT a proper X-crossing — KiCad bonds the former and not
    the latter. Geometry-level and kicad-cli-free, so it is a fast inner-loop
    gate; ``test_netlist_equivalence.py::test_netlist_equiv_kicadcli[tps56a37]``
    is the authoritative oracle for the same defect.
    """
    import contextlib

    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd.glue import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.verification.golden import load_spec

    spec = load_spec(fixture)
    run = cached_run_once(spec)                      # memoized; read-only
    circuit = parse_spec(spec, strict=False)
    pin_net = {(r, str(pad)): n.name for n in circuit.nets for r, pad in n.nodes}
    # Real pin tips, so an unlabelled net (FB has no label glyph — it is drawn
    # entirely as wire) resolves to its SPEC NAME rather than a synthetic
    # component token, and a failure names the nets that fused.
    pin_tips = {}
    for (ref, pad) in pin_net:
        part = run.parts.get(ref)
        if part is None:
            continue
        with contextlib.suppress(Exception):
            pin_tips[(ref, pad)] = pin_world_position(part, pad, run.catalog)
    res = WireNetResolver(run.geometry, pin_net=pin_net, pin_tips=pin_tips)
    ws = list(run.geometry.wires)
    out = set()
    for i, wa in enumerate(ws):
        na = res.net_of_wire(wa)
        for wb in ws[i + 1:]:
            nb = res.net_of_wire(wb)
            if na == nb:
                continue
            if _seg_foreign_contact((wa.a, wa.b), (wb.a, wb.b)):
                out.add(tuple(sorted((str(na), str(nb)))))
    return out


def test_tps56a37_trunk_does_not_rest_on_foreign_label_stub_tips():
    """SR-715 regression. Before the fix the FB trunk settled at y=109.22 spanning
    x=127.0..166.37, and the VIN stub (from C1.1) and VOUT stub (from C3.1) both
    terminated ON it — two T-junctions fusing FB+VIN+VOUT into one 12-pin net
    (C1.1 C2.1 C3.1 C4.1 L1.2 R1.1 R1.2 R2.1 R4.2 U1.1 U1.2 U1.8).

    ERC was clean, and so was the in-process netlist tier (9 == 9 nets) — its
    endpoint-only union cannot represent this — so only kicad-cli caught it.
    """
    assert _emitted_bonding_contacts("tps56a37") == set()
