"""SR-1638 — the wire stage's connectivity contract.

``pin_attachment_census`` counts what touches each pin tip; ``connectivity_preserved``
reports the first pin a move left bare. Every score-gated actor's revert test ORs
that in, because the production lex is an overlap census and cannot see a
disconnected pin (measured: signal_bus_crossing U2.VCC floated behind an ACCEPTED
legibility nudge under the SR-1637 symbol; kicad-cli ERC pin_not_connected).
"""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd.layer1_geometry.maze_router import MazeRouter
from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import BendMinRouter
from kicad_mcp.authoring.sch_gd.wire_stage import (
    connectivity_preserved,
    maze_route_clean,
    pin_attachment_census,
)


def _geom(wires=(), labels=(), power=(), ncs=()):
    return SimpleNamespace(
        wires=[SimpleNamespace(a=a, b=b, net="N") for a, b in wires],
        labels=[SimpleNamespace(at=p, net="N") for p in labels],
        power_symbols=[SimpleNamespace(at=p, net="GND") for p in power],
        no_connects=list(ncs),
    )


TIPS = {("U1", "1"): (10.0, 10.0), ("U1", "2"): (10.0, 12.54), ("C1", "1"): (20.0, 10.0)}


def test_census_counts_every_attachment_kind():
    g = _geom(wires=[((10.0, 10.0), (20.0, 10.0))], labels=[(10.0, 12.54)], power=[(20.0, 10.0)],
              ncs=[(10.0, 12.54)])
    c = pin_attachment_census(g, TIPS)
    assert c[("U1", "1")] == 1          # wire endpoint
    assert c[("U1", "2")] == 2          # label + no-connect marker
    assert c[("C1", "1")] == 2          # wire endpoint + power symbol


def test_census_tolerance_matches_the_nudge_near_test():
    g = _geom(wires=[((10.3, 10.3), (30.0, 30.0))])     # 0.3 mm off the tip: still "at" it
    assert pin_attachment_census(g, TIPS)[("U1", "1")] == 1
    g2 = _geom(wires=[((10.6, 10.0), (30.0, 30.0))])    # 0.6 mm off: not attached
    assert pin_attachment_census(g2, TIPS)[("U1", "1")] == 0


def test_preserved_reports_first_pin_left_bare():
    before = {("U1", "1"): 1, ("U1", "2"): 0, ("C1", "1"): 2}
    assert connectivity_preserved(before, {("U1", "1"): 1, ("U1", "2"): 0, ("C1", "1"): 1}) is None
    lost_u1 = {("U1", "1"): 0, ("U1", "2"): 0, ("C1", "1"): 1}
    assert connectivity_preserved(before, lost_u1) == ("U1", "1")
    # a pin that was bare before may stay bare — the contract is "no new bare pin"
    assert connectivity_preserved(before, {("U1", "1"): 1, ("U1", "2"): 0, ("C1", "1"): 2}) is None
    # a pin missing from ``after`` counts as bare
    assert connectivity_preserved(before, {("U1", "1"): 1}) == ("C1", "1")


def test_translate_cap_style_move_is_caught():
    # the measured mechanism: a cap pin stacked on an IC pin; nudging the cap
    # drags the shared wire end away and the IC pin goes bare
    tips = {("U2", "8"): (163.83, 104.14), ("Cdac", "1"): (163.83, 104.14)}
    g = _geom(wires=[((163.83, 104.14), (163.83, 115.57))])
    c0 = pin_attachment_census(g, tips)
    g.wires[0].a = (166.37, 104.14)   # the cap moved +2.54 and took the endpoint
    lost = connectivity_preserved(c0, pin_attachment_census(g, tips))
    assert lost in (("U2", "8"), ("Cdac", "1"))


def test_pin_on_a_wire_interior_counts_as_attached():
    # dedup_collinear merges the two segments meeting at a pin into one straight
    # run; KiCad still bonds the pin (T onto the pin) — not a bare pin
    g = _geom(wires=[((0.0, 10.0), (30.0, 10.0))])
    assert pin_attachment_census(g, TIPS)[("U1", "1")] == 1
    assert pin_attachment_census(g, TIPS)[("C1", "1")] == 1
    assert pin_attachment_census(g, TIPS)[("U1", "2")] == 0


def test_maze_is_clean_is_the_routers_own_verdict():
    body = (4.0, -2.0, 6.0, 2.0)
    straight = [(0.0, 0.0), (10.0, 0.0)]
    assert MazeRouter().is_clean(straight, []) is True
    assert MazeRouter().is_clean(straight, [body]) is False          # through a body
    # a collinear ride on a different net is a visual short; a crossing is priced, not refused
    foreign = [((3.0, 0.0), (7.0, 0.0), "OTHER")]
    own = [((3.0, 0.0), (7.0, 0.0), "N")]
    assert MazeRouter().is_clean(straight, [], foreign_segs=foreign, net="N") is False
    assert MazeRouter().is_clean(straight, [], foreign_segs=own, net="N") is True


def test_hygiene_keeps_its_legacy_test_without_a_stage_router():
    # the default emit: no tracks-aware router => None => caller's legacy predicate
    run = [(0.0, 0.0), (10.0, 0.0)]
    assert maze_route_clean(None, run, [], [], [], None) is None
    assert maze_route_clean(BendMinRouter(), run, [], [], [], None) is None
    assert maze_route_clean(MazeRouter(), run, [], [], [], None) is True
    assert maze_route_clean(MazeRouter(), run, [(4.0, -2.0, 6.0, 2.0)], [], [], None) is False
