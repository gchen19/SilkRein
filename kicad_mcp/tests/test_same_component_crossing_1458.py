"""SR-1458 — a wire crossing inside ONE wire tree is a same-net crossing, named or not.

``_classify_pair``'s WIRE × WIRE branch decided "same net" by intersecting the
two wires' inferred net-NAME sets. A net drawn purely as wires — no label, no
power glyph — colours every segment ``frozenset()``, so two segments of the
very same tree intersected to nothing and the crossing was reported as
``inter_net_wire_crossing`` ("different nets"), LETHAL under
``detect_wire_body_lethal``. ecc83's only LETHAL (the heater net, ERC 0) was
exactly this. The union-find component is the stronger fact: KiCad bonds wires
at shared endpoints, so one component IS one net whether or not it has a name.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.boundary_score import (
    Tier,
    ViolationKind,
    score_pool,
)
from kicad_mcp.authoring.sch.incremental_score import IncrementalScorer
from kicad_mcp.authoring.sch.obstacle_pool import ObstaclePool, make_wire_obstacle


def _pool(*obstacles) -> ObstaclePool:
    p = ObstaclePool()
    for ob in obstacles:
        p.add(ob)
    return p


def _unnamed_tree_with_a_self_crossing():
    """ecc83's shape, minus the tube: a trunk from the left, a drop from pin A
    that loops under the trunk and rejoins it where pin B's drop lands. No
    label or power symbol anywhere, so every segment infers an EMPTY net set."""
    trunk = make_wire_obstacle("trunk", "", (10.0, 50.0), (60.0, 50.0))
    # drop_a crosses the trunk at (40, 50); up rejoins the trunk's end
    drop_a = make_wire_obstacle("drop-a", "", (40.0, 30.0), (40.0, 55.0))
    under = make_wire_obstacle("under", "", (40.0, 55.0), (60.0, 55.0))
    up = make_wire_obstacle("up", "", (60.0, 55.0), (60.0, 50.0))
    drop_b = make_wire_obstacle("drop-b", "", (60.0, 30.0), (60.0, 50.0))
    return trunk, drop_a, under, up, drop_b


def test_same_component_crossing_is_cosmetic_not_lethal():
    score = score_pool(_pool(*_unnamed_tree_with_a_self_crossing()),
                       detect_wire_body_lethal=True)
    assert score.lethal == [], [v.kind for v in score.lethal]
    kinds = [v.kind for v in score.all()]
    assert ViolationKind.INTER_NET_WIRE_CROSSING not in kinds, kinds
    assert ViolationKind.SAME_NET_WIRE_CROSSING in kinds, kinds
    v = next(v for v in score.all() if v.kind == ViolationKind.SAME_NET_WIRE_CROSSING)
    assert v.tier == Tier.COSMETIC


def test_two_disconnected_unnamed_wires_crossing_stay_lethal():
    """The control: same geometry, but the drop is NOT bonded to the trunk
    (its loop rejoins nothing). Two components, no names ⇒ still the
    conservative "different nets" verdict."""
    trunk = make_wire_obstacle("trunk", "", (10.0, 50.0), (60.0, 50.0))
    drop_a = make_wire_obstacle("drop-a", "", (40.0, 30.0), (40.0, 70.0))
    score = score_pool(_pool(trunk, drop_a), detect_wire_body_lethal=True)
    assert [v.kind for v in score.lethal] == [ViolationKind.INTER_NET_WIRE_CROSSING]


def test_component_evidence_does_not_override_a_real_name_conflict():
    """Two DIFFERENTLY named trees crossing are still different nets — the
    component map only ever adds same-net evidence, never removes it."""
    from kicad_mcp.authoring.sch.boundary_score import Kind
    from kicad_mcp.authoring.sch.obstacle_pool import Mutability, Obstacle
    def label(uuid, name, anchor):
        return Obstacle(uuid=uuid, kind=Kind.LABEL, name=name,
                        bbox=(anchor[0] - 0.5, anchor[1] - 0.5, anchor[0] + 0.5, anchor[1] + 0.5),
                        anchor=anchor, mutability=Mutability.ANCHOR_LOCKED)
    a = make_wire_obstacle("wire-A", "", (10.0, 50.0), (60.0, 50.0))
    b = make_wire_obstacle("wire-B", "", (40.0, 30.0), (40.0, 70.0))
    score = score_pool(_pool(label("la", "SIG_A", (10.0, 50.0)), a,
                             label("lb", "SIG_B", (40.0, 30.0)), b),
                       detect_wire_body_lethal=True)
    assert [v.kind for v in score.lethal] == [ViolationKind.INTER_NET_WIRE_CROSSING]


def test_incremental_score_agrees_with_the_full_score():
    """``IncrementalScore`` mirrors ``score_pool`` byte-for-byte (its documented
    contract) — so it has to see the component map too."""
    pool = _pool(*_unnamed_tree_with_a_self_crossing())
    full = score_pool(pool)
    inc = IncrementalScorer(pool)
    assert inc.current()[0] == full.lex_tuple()
