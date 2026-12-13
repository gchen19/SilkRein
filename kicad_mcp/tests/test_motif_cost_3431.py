"""SR-3431 — a recognised motif's own wiring is not priced as length or sprawl.

User decision after the SR-3281 human ballot: "Longer wires are fine so long as
motifs are used and understandable to a human reader." The selection cost
therefore leaves a motif's drawn wires out of ``objective.wire_quality`` and out
of the cluster-frame sprawl rule ``cross_cluster_wire``, and nothing else: the
LETHAL / wire-on-pin family still judges motif wiring exactly as before.
"""
from __future__ import annotations

import pytest
from silkroute.schematic.authoring.sch import cross_cluster as cc
from silkroute.schematic.authoring.sch_gd import motif_cost
from silkroute.schematic.authoring.sch_gd.ir import Geometry, WireSeg
from silkroute.schematic.authoring.sch_gd.objective import wire_quality

from kicad_mcp.authoring.sch.boundary_score import ViolationKind, score_pool
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)


@pytest.fixture
def switch_on(monkeypatch):
    monkeypatch.setattr(cc, "MOTIF_AWARE", True)


def _pool(*obs, motif=()):
    p = ObstaclePool()
    for ob in obs:
        p.add(ob)
    p.motif_segments = tuple(motif)
    return p


def _two_clusters():
    a = Obstacle(uuid="cl-A", kind=Kind.SUBSYSTEM_REGION, name="mcu",
                 anchor=(50.0, 50.0), bbox=(40.0, 40.0, 60.0, 60.0),
                 mutability=Mutability.RIGID)
    b = Obstacle(uuid="cl-B", kind=Kind.SUBSYSTEM_REGION, name="clock",
                 anchor=(150.0, 50.0), bbox=(140.0, 40.0, 160.0, 60.0),
                 mutability=Mutability.RIGID)
    return a, b


def _ccw(score):
    return [v for v in score.hard if v.kind == ViolationKind.CROSS_CLUSTER_WIRE]


# --- the cross-cluster rule ----------------------------------------------------

def test_motif_drawn_cross_cluster_wire_is_not_charged(switch_on):
    a, b = _two_clusters()
    wire = make_wire_obstacle(uuid="w", net_name="", start=(50.0, 50.0), end=(150.0, 50.0))
    assert len(_ccw(score_pool(_pool(a, b, wire)))) == 1           # the rule still holds
    seg = ((50.0, 50.0), (150.0, 50.0))
    assert _ccw(score_pool(_pool(a, b, wire, motif=[seg]))) == []  # but not on a motif's wire


def test_a_wire_split_along_the_motif_run_is_still_the_motif(switch_on):
    """A pass may split a motif's run; each piece lies on the drawing."""
    a, b = _two_clusters()
    wire = make_wire_obstacle(uuid="w", net_name="", start=(55.0, 50.0), end=(145.0, 50.0))
    segs = [((50.0, 50.0), (100.0, 50.0)), ((100.0, 50.0), (150.0, 50.0))]
    assert _ccw(score_pool(_pool(a, b, wire, motif=segs))) == []


def test_a_wire_off_the_motif_drawing_is_still_charged(switch_on):
    a, b = _two_clusters()
    wire = make_wire_obstacle(uuid="w", net_name="", start=(50.0, 52.54), end=(150.0, 52.54))
    seg = ((50.0, 50.0), (150.0, 50.0))
    assert len(_ccw(score_pool(_pool(a, b, wire, motif=[seg])))) == 1


def test_a_motif_wire_through_a_foreign_pin_is_still_lethal(switch_on):
    """The floor for misleading connectivity is not loosened (SR-3431 item 3)."""
    pin = make_pin_tip_obstacle(uuid="pin-U1.5", ref="U1", pin_number="5", tip=(50.0, 50.0))
    wire = make_wire_obstacle(uuid="w", net_name="XTAL1", start=(50.0, 40.0), end=(50.0, 60.0))
    seg = ((50.0, 40.0), (50.0, 60.0))
    plain = score_pool(_pool(pin, wire))
    motif = score_pool(_pool(pin, wire, motif=[seg]))
    assert [v.kind for v in motif.lethal] == [v.kind for v in plain.lethal] \
        == [ViolationKind.WIRE_THROUGH_FOREIGN_PIN]


# --- wire_quality ----------------------------------------------------------------

def _geometry():
    g = Geometry()
    g.wires = [WireSeg((0.0, 0.0), (30.0, 0.0), "XTAL:U1"),
               WireSeg((30.0, 0.0), (30.0, 20.0), "XTAL:U1"),
               WireSeg((0.0, 10.0), (10.0, 10.0), "SIG")]
    g.motif_nets = frozenset({"XTAL:U1"})
    return g


def test_wire_quality_leaves_out_the_motif_wiring(switch_on):
    q = wire_quality(_geometry())
    assert (q["length_mm"], q["bends"], q["segments"]) == (10.0, 0, 1)


def test_switch_off_restores_the_old_pricing(monkeypatch):
    monkeypatch.setattr(cc, "MOTIF_AWARE", False)
    g = _geometry()
    q = wire_quality(g)
    assert (q["length_mm"], q["bends"], q["segments"]) == (60.0, 1, 3)
    assert motif_cost.motif_segments(g) == ()


# --- which nets are a motif's ------------------------------------------------------

class _Net:
    def __init__(self, name):
        self.name = name


class _Circuit:
    nets = (_Net("XTAL1"), _Net("XTAL2"), _Net("VCC"), _Net("GND"))


def test_motif_nets_takes_owned_nets_and_placeholders_not_shared_spec_nets():
    engaged = [{"template": "oscillator", "owns_nets": ["XTAL1", "XTAL2"]},
               {"template": "decoupler", "owns_nets": []}]
    wires = [WireSeg((0, 0), (1, 0), "XTAL:U1"),     # the oscillator's placeholder
             WireSeg((0, 0), (0, 1), "VCC")]         # a decap tie on a routed rail
    assert motif_cost.motif_nets(engaged, wires, _Circuit()) == \
        frozenset({"XTAL1", "XTAL2", "XTAL:U1"})


def test_the_pipeline_marks_the_crystal_wiring():
    """End to end on the corpus crystal fixture: the oscillator's runs are motif
    nets on the built geometry, the routed VCC rail is not."""
    from silkroute.schematic.authoring.sch_gd.glue import _run_once
    from silkroute.schematic.authoring.sch_gd.verification.golden import load_spec
    res = _run_once(load_spec("crystal_load_caps"))
    nets = {w.net for w in res.geometry.wires}
    assert "XTAL:U1" in res.geometry.motif_nets
    assert "VCC" in nets and "VCC" not in res.geometry.motif_nets
