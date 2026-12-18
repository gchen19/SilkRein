"""#191: the stray-pin connectivity repair must not ship a wire that rakes a
foreign pin stub.

With a single op-amp symbol the V+ pin stands on top of the body. On the MFB
band-pass corpus fixture (``mfb_bp_10k``) C4 is left to the repair, which joined
it to OUT with a horizontal wire straight across U2's V+ stub, and
``build_project`` refused the sheet (``strict_wire_on_pin``). The repair already
replaced a pick that cut a member body (SR-2101); a pick that rakes a foreign
stub now falls back the same way: a stub-clear route crossing no other net, else
a net label. Only the shipped build applies it; every other build counts the
rake, so lever selection (and every selection golden) is unchanged.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.layer1_geometry.repair_route import (
    choose_repair_route,
    foreign_stub_segments,
)

# A vertical pin stub at x=5.08 from the body edge (y=-1.27) up to its tip (y=-3.81).
_TIP = (5.08, -3.81)
_BODY = {"U1": (2.54, -1.27, 10.16, 5.08)}


def _stub_segs():
    return foreign_stub_segments({("U1", "7"): _TIP}, set(),
                                 lambda r, p: (0.0, -1.0), _BODY)


def test_stub_segment_runs_body_edge_to_tip():
    ((root, tip),) = _stub_segs()
    assert tip == _TIP
    assert root == (5.08, -1.27)


def test_own_pin_is_not_a_foreign_stub():
    assert foreign_stub_segments({("U1", "7"): _TIP}, {("U1", "7")},
                                 lambda r, p: (0.0, -1.0), _BODY) == []


def _choose(stub_segs, diag=None):
    # Stray at the left, anchor at the right, both on y=-2.54: the straight
    # route crosses the stub between body edge and tip.
    return choose_repair_route(
        (0.0, -2.54), [(10.16, -2.54)], [], bodies=[], stub_keepouts=[],
        foreign_segs=[], foreign_wires=[], existing=[], net_name="OUT",
        diag=diag, stub_segs=stub_segs)


def test_without_stubs_the_straight_route_ships():
    pts, tgt = _choose(())
    assert tgt == (10.16, -2.54)
    assert pts[0] == (0.0, -2.54)


def test_a_raking_pick_falls_back_to_a_label():
    diag = Diagnostics()
    assert _choose(_stub_segs(), diag) is None
    assert any(r.rule == "repair_pin_stub_fallback" for r in diag.records)


def test_a_route_beyond_the_tip_does_not_rake():
    # The same stray one row above the tip: its straight route clears the stub.
    route = choose_repair_route(
        (0.0, -5.08), [(10.16, -5.08)], [], bodies=[], stub_keepouts=[],
        foreign_segs=[], foreign_wires=[], existing=[], net_name="OUT",
        stub_segs=_stub_segs())
    assert route is not None


def test_off_the_ship_build_a_raking_pick_is_counted_not_changed():
    """Every build but the shipped one keeps the pre-#191 pick and counts the
    rake, so lever selection never sees the rule (``selection.ship_build``
    rebuilds the chosen combo with it on)."""
    report: dict = {}
    route = choose_repair_route(
        (0.0, -2.54), [(10.16, -2.54)], [], bodies=[], stub_keepouts=[],
        foreign_segs=[], foreign_wires=[], existing=[], net_name="OUT",
        stub_segs=_stub_segs(), stub_rule=False, report=report)
    assert route is not None and route[1] == (10.16, -2.54)
    assert report == {"stub_pending": 1}


def test_off_the_ship_build_a_clean_pick_counts_nothing():
    report: dict = {}
    choose_repair_route(
        (0.0, -5.08), [(10.16, -5.08)], [], bodies=[], stub_keepouts=[],
        foreign_segs=[], foreign_wires=[], existing=[], net_name="OUT",
        stub_segs=_stub_segs(), stub_rule=False, report=report)
    assert report == {}
