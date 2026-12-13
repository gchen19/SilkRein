"""SR-2101: the stray-pin connectivity repair must not route through the body of a
multi-pin member of the net it is repairing.

``_repair_floating_pins`` left the bodies of the net's own multi-pin members out
of its obstacle set, on the theory that their pins sit at the body edge. But
``ref_bboxes`` is body-only — a pin tip sits a stub length outside it — so all
that exclusion bought was a licence to cut through the part. On an NE555 whose
OUT pull-up is the stray +5V member, main ran the repair in through the side of
U1 and up into VCC (pin 8): ``wire_through_body`` LETHAL. On SR-2075's header
sheet with a ``U`` ref (a stand-in IC, still a bank consumer after SR-2099) it ran
through the 2x3 body and over two stubs.

The production scorer does not see every case: a wire that ENDS on the body's
own pin is exempt from ``wire_through_body`` (the body-stub exemption), so the
geometric test here is the body box, not the lex.
"""
from __future__ import annotations

import warnings
from types import SimpleNamespace

from kicad_mcp.authoring.sch.cross_cluster import segment_enters_bbox_interior
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.repair_route import (
    drawn_stub_len,
    member_obstacles_for,
)
from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import (
    _repair_floating_pins,
    make_router,
)

_C = {"symbol": "Device:C", "value": "100nF",
      "footprint": "Capacitor_SMD:C_0603_1608Metric"}
_R = {"symbol": "Device:R", "value": "10k",
      "footprint": "Resistor_SMD:R_0603_1608Metric"}
_HDR = {"symbol": "Connector_Generic:Conn_02x03_Odd_Even", "value": "ISP",
        "footprint": "Connector_PinHeader_2.54mm:PinHeader_2x03_P2.54mm_Vertical"}

_NE555 = {"symbol": "Timer:NE555P", "value": "NE555P",
          "footprint": "Package_DIP:DIP-8_W7.62mm"}


def _ne555_scene() -> dict:
    """NE555 with two +5V decoupling caps on VCC (pin 8, top) and two +5V
    pull-ups: R14 on RST (pin 4, left), R15 on OUT (pin 3, right). The motif
    wires the bank; R14 and R15 are left to the connectivity repair, and R15's
    nearest anchor point is pin 8's tip, across the body."""
    parts = [{"ref": "U1", **_NE555}, {"ref": "C3", **_C}, {"ref": "C4", **_C},
             {"ref": "R14", **_R}, {"ref": "R15", **_R}]
    return {
        "parts": parts,
        "nets": [
            {"name": "+5V", "nodes": [["C3", "1"], ["C4", "1"], ["U1", "8"],
                                      ["R14", "1"], ["R15", "1"]]},
            {"name": "GND", "nodes": [["C3", "2"], ["C4", "2"], ["U1", "1"]]},
            {"name": "S4", "nodes": [["R14", "2"], ["U1", "4"]]},
            {"name": "S3", "nodes": [["R15", "2"], ["U1", "3"]]},
        ],
    }


def _header_scene(ref: str) -> dict:
    """SR-2075's sheet, delta-minimised (copied from
    ``test_2075_2076_bypass_bank_consumer``): a 2x3 header symbol whose pin 2 is
    the only multi-pin pin on +5V, two +5V decoupling caps, and R14 on +5V,
    which the motif does not draw. With a ``U`` ref it is a stand-in IC — still
    a bypass-bank consumer after SR-2099 — and the repair reaches it."""
    return {
        "parts": [{"ref": ref, **_HDR}, {"ref": "R14", **_R},
                  {"ref": "C3", **_C}, {"ref": "C4", **_C}],
        "nets": [
            {"name": "+5V", "nodes": [["C3", "1"], ["C4", "1"], ["R14", "1"],
                                      [ref, "2"]]},
            {"name": "GND", "nodes": [["C3", "2"], ["C4", "2"], [ref, "6"]]},
            {"name": "RESET", "nodes": [[ref, "5"]]},
            {"name": "MOSI", "nodes": [[ref, "4"]]},
            {"name": "MISO", "nodes": [[ref, "1"]]},
            {"name": "SCK", "nodes": [[ref, "3"]]},
            {"name": "RXD", "nodes": [["R14", "2"]]},
        ],
    }


def _run(spec: dict):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return _run_once(spec)


def _net_wires_through(res, ref: str, net: str) -> list:
    bb = res.ref_bboxes[ref]
    return [(w.a, w.b) for w in res.geometry.wires
            if w.net == net and segment_enters_bbox_interior(w.a, w.b, bb)]


# --------------------------------------------------------------------------
# through the real pipeline
# --------------------------------------------------------------------------

def test_repair_does_not_route_through_an_ic_on_its_own_net():
    res = _run(_ne555_scene())
    assert _net_wires_through(res, "U1", "+5V") == []


def test_repair_does_not_route_through_a_stand_in_ic_on_its_own_net():
    """SR-2075's sheet with the header renamed ``U2``: no longer a connector, so
    still a bypass-bank consumer after SR-2099, and the repair reaches it."""
    res = _run(_header_scene("U2"))
    assert _net_wires_through(res, "U2", "+5V") == []


def test_ne555_repair_keeps_the_netlist_exact(tmp_path):
    """Routing round the body must not cost connectivity: kicad-cli's netlist
    of the emitted sheet is the spec's partition."""
    from kicad_mcp.authoring.sch_gd.verification import netlist as N
    spec = _ne555_scene()
    run = _run(spec)
    nl, _meta = N.emitted_netlist_kicadcli(run, tmp_path, "ne555", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, diff


# --------------------------------------------------------------------------
# the repair in isolation
# --------------------------------------------------------------------------

def _circuit(nets):
    return SimpleNamespace(nets=[SimpleNamespace(name=n, nodes=list(nodes))
                                 for n, nodes in nets])


# U is a multi-pin member of net A: its pin U.1 is wired (the anchor), and
# the body sits squarely between the stray R.1 and that anchor.
_PINS = {("U", "1"): (0.0, 0.0), ("R", "1"): (30.0, 0.0), ("U", "2"): (0.0, 20.0)}
_U_BODY = (5.08, -5.08, 25.4, 5.08)


def _repair(g, *, ref_bboxes, diag=None):
    circuit = _circuit([("A", [("U", "1"), ("R", "1")]), ("B", [("U", "2")])])
    return _repair_floating_pins(
        circuit, g, lambda r, p: _PINS.get((r, p)), make_router("bendmin"),
        ref_bboxes=ref_bboxes, pin_tips=dict(_PINS), avoid_foreign_pins=True,
        net_render={"A": "wire", "B": "wire"}, diag=diag)


def test_member_body_is_an_obstacle_for_the_repair():
    g = Geometry()
    g.wires.append(WireSeg(a=(0.0, 0.0), b=(-5.0, 0.0), net="A"))
    assert _repair(g, ref_bboxes={"U": _U_BODY}) == 1
    new = g.wires[1:]
    assert new, "the stray must still be wire-joined"
    for w in new:
        assert not segment_enters_bbox_interior(w.a, w.b, _U_BODY), (w.a, w.b)


def test_walled_in_member_body_is_connected_by_name_not_through_the_body():
    """When the only route left is the pre-SR-2101 one straight through the
    member body, the stray is connected BY NAME (on both sides, as the
    existing label fallback does) and the fallback is recorded — never a wire
    through the body."""
    g = Geometry()
    g.wires.append(WireSeg(a=(0.0, 0.0), b=(-5.0, 0.0), net="A"))
    walls = {"U": (5.08, -60.0, 25.4, 60.0),          # the member body, floor to ceiling
             "W1": (-60.0, 1.0, 60.0, 60.0),          # foreign walls above and below
             "W2": (-60.0, -60.0, 60.0, -1.0)}        # the straight track
    diag = Diagnostics()
    _repair(g, ref_bboxes=walls, diag=diag)
    assert len(g.wires) == 1, "no wire may be drawn through U"
    assert [lab.net for lab in g.labels] == ["A", "A"]
    assert g.labels[0].at == (30.0, 0.0)
    fb = [(r.rule, r.decision) for r in diag.records
          if r.rule == "repair_member_body_fallback"]
    assert fb == [("repair_member_body_fallback", "label")]


def test_repair_that_clears_member_bodies_is_unchanged():
    """The pre-SR-2101 pick stands whenever it does not enter a member body,
    tidy or not: here no member body is in the way, so the straight
    route ships as before."""
    g = Geometry()
    g.wires.append(WireSeg(a=(0.0, 0.0), b=(-5.0, 0.0), net="A"))
    diag = Diagnostics()
    assert _repair(g, ref_bboxes={"U": (-20.0, 30.0, -10.0, 40.0)}, diag=diag) == 1
    assert [(w.a, w.b) for w in g.wires[1:]] == [((30.0, 0.0), (0.0, 0.0))]
    assert not [r for r in diag.records if r.rule == "repair_member_body_fallback"]


def test_body_holding_an_endpoint_is_exempt():
    """A pin drawn with its tip INSIDE its body box can only be reached through
    that body; a tip on or outside the edge gets no exemption."""
    inner = ("U", (0.0, 0.0, 10.0, 10.0))
    other = ("V", (20.0, 0.0, 30.0, 10.0))
    assert member_obstacles_for([inner, other], (5.0, 5.0), (40.0, 5.0)) == [other[1]]
    assert member_obstacles_for([inner, other], (0.0, 5.0), (40.0, 5.0)) == [
        inner[1], other[1]]


def test_stub_keepout_spans_the_drawn_stub():
    body = (151.13, 88.9, 156.21, 96.52)              # Conn_02x03: 3.81 mm stubs
    assert abs(drawn_stub_len((160.02, 92.71), (1.0, 0.0), body) - 3.81) < 1e-9
    assert abs(drawn_stub_len((147.32, 92.71), (-1.0, 0.0), body) - 3.81) < 1e-9
    assert drawn_stub_len((160.02, 92.71), (1.0, 0.0), None) == 2.54
    assert drawn_stub_len((150.0, 92.71), (1.0, 0.0), body) == 2.54   # tip not outside
