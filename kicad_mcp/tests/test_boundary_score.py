"""Tier-classifier tests for :mod:`kicad_mcp.authoring.sch.boundary_score`.

Each test builds a tiny synthetic :class:`ObstaclePool` with exactly
the obstacles needed to trigger one violation kind, then asserts the
classifier emits the right tier + kind. No ``build_project``, no
schematic file on disk — toy pools constructed in-memory in 5-10 lines
each.

The classifier is the unified ruler for boundary tiers. Pinning each
kind atomically here means a future refactor of the resolver or the
emitter can't quietly change what a "HARD" violation means without
this file flipping red.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.boundary_score import (
    BoundaryScore,
    Tier,
    Violation,
    ViolationKind,
    score_pool,
)
from kicad_mcp.authoring.sch.crossing_junction import demote_junction_free_crossings
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_body_obstacle,
    make_pin_text_obstacle,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)


# --- Test scaffolding -------------------------------------------------------


def _pool(*obstacles: Obstacle) -> ObstaclePool:
    """Build a pool from obstacles. Bypasses ``add``'s dedup check
    because every test passes distinct UUIDs."""
    p = ObstaclePool()
    for ob in obstacles:
        p.add(ob)
    return p


def _label(
    uuid: str, name: str, bbox: tuple[float, float, float, float],
    *,
    kind: Kind = Kind.LABEL,
    anchor: tuple[float, float] | None = None,
) -> Obstacle:
    """Test helper for label-class obstacles.

    The production factory (``make_label_obstacle``) requires a
    ``bbox_at_rotation`` dict and only emits :attr:`Kind.LABEL`.
    Tests want a simpler signature plus the ability to mint
    HIER_LABEL / GLOBAL_LABEL with one call."""
    if anchor is None:
        anchor = ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)
    return Obstacle(
        uuid=uuid, kind=kind, name=name,
        anchor=anchor, bbox=bbox,
        mutability=Mutability.ANCHOR_LOCKED,
    )


def _power_symbol(
    uuid: str, net_name: str, bbox: tuple[float, float, float, float],
    *, anchor: tuple[float, float] | None = None,
) -> Obstacle:
    if anchor is None:
        anchor = ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)
    return Obstacle(
        uuid=uuid, kind=Kind.POWER_SYMBOL, name=net_name,
        anchor=anchor, bbox=bbox,
        mutability=Mutability.ANCHOR_LOCKED,
    )


def _pin_text(
    uuid: str, name: str, bbox: tuple[float, float, float, float],
) -> Obstacle:
    anchor = ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)
    return make_pin_text_obstacle(uuid=uuid, name=name, bbox=bbox, anchor=anchor)


def _pin_tip(uuid: str, ref: str, pin: str, tip: tuple[float, float]) -> Obstacle:
    return make_pin_tip_obstacle(uuid=uuid, ref=ref, pin_number=pin, tip=tip)


def _dummy_violation(tier: Tier) -> Violation:
    return Violation(
        tier=tier, kind=ViolationKind.SUB_THRESHOLD_GRAZE,
        items=("u1", "u2"), overlap_area_mm2=0.0, location=(0.0, 0.0),
        description="dummy",
    )


# --- 1. Empty + lex-tuple ordering ------------------------------------------


def test_empty_pool_produces_empty_score():
    score = score_pool(_pool())
    assert score.lex_tuple() == (0, 0, 0, 0)
    assert score.total_violations() == 0


def test_lex_tuple_orders_lethal_first():
    """A score with 1 LETHAL beats a score with 100 HARD when
    compared lexicographically — that's the contract fixers will rely
    on."""
    s_lethal = BoundaryScore(lethal=[_dummy_violation(Tier.LETHAL)])
    s_hard = BoundaryScore(hard=[_dummy_violation(Tier.HARD)] * 100)
    assert s_lethal.lex_tuple() > s_hard.lex_tuple()
    assert BoundaryScore().lex_tuple() < s_lethal.lex_tuple()


# --- 2. LETHAL: wire through foreign pin ------------------------------------


def test_wire_through_foreign_pin_is_lethal():
    """A wire whose interior passes through a pin tip not on its
    own net = LETHAL. KiCad's connect-by-coord rule silently merges
    the nets."""
    pin = _pin_tip("pin-U1.5", "U1", "5", (50.0, 50.0))
    # Wire runs vertically through (50, 50). No label/power_symbol
    # anchor at the pin → net unknown → classifier conservatively
    # flags as foreign-net crossing.
    wire = make_wire_obstacle(
        uuid="wire-SIG-1", net_name="SIG_A",
        start=(50.0, 40.0), end=(50.0, 60.0),
    )
    score = score_pool(_pool(pin, wire))
    assert len(score.lethal) == 1
    assert score.lethal[0].kind == ViolationKind.WIRE_THROUGH_FOREIGN_PIN


def test_wire_through_same_net_pin_is_not_lethal():
    """When a power_symbol's anchor sits at the pin tip AND the wire
    carries the same net, KiCad bonds them correctly via connect-by-
    name. No electrical mismatch."""
    pin = _pin_tip("pin-U1.5", "U1", "5", (50.0, 50.0))
    pwr_at_pin = _power_symbol(
        "pwr-3v3-at-pin", "+3V3",
        bbox=(48.0, 48.0, 52.0, 52.0),
        anchor=(50.0, 50.0),
    )
    wire = make_wire_obstacle(
        uuid="wire-3v3-1", net_name="+3V3",
        start=(50.0, 40.0), end=(50.0, 60.0),
    )
    score = score_pool(_pool(pin, pwr_at_pin, wire))
    assert score.lethal == []


# --- 2b. Wire net inference via union-find ----------------------------------


def test_wire_through_same_net_via_wire_graph_is_not_lethal():
    """The dense-corpus case: a wire bend point with no direct label
    coincidence, connected through a stub wire to a power_symbol.
    The union-find resolves the wire-graph back to the +3V3 net, so
    crossing the +3V3 PWR_FLAG pin is recognized as same-net (not
    foreign).

    Layout (matches solar_charger / dense-corpus dense layouts):

      A: (35.56, 59.69)  ──wire1──  B: (39.37, 59.69)
                          \\
                           wire2 ──→  C: (38.1, 59.69)  = +3V3 PWR_FLAG anchor

    wire1's endpoints have no direct label coincidence. wire2's
    endpoint C is at the +3V3 power_symbol's anchor. Through union-
    find, wire1's group is colored +3V3 (transitively through the
    shared endpoint A). The pin tip at C is on +3V3. Same net →
    skip.

    Pre-fix: wire1's endpoints don't resolve via direct coincidence
    → wire_nets empty → tip foreign → false LETHAL.
    Post-fix: union-find catches the transitive coloring.
    """
    pin = _pin_tip("pin-#PWR_+3V3.1", "#PWR_+3V3", "1", (38.1, 59.69))
    power = _power_symbol(
        "pwr-3v3", "+3V3",
        bbox=(36.0, 58.0, 40.0, 62.0),
        anchor=(38.1, 59.69),
    )
    wire1 = make_wire_obstacle(
        uuid="wire1", net_name="",
        start=(35.56, 59.69), end=(39.37, 59.69),
    )
    wire2 = make_wire_obstacle(
        uuid="wire2", net_name="",
        start=(35.56, 59.69), end=(38.1, 59.69),
    )
    score = score_pool(_pool(pin, power, wire1, wire2))
    assert score.lethal == [], (
        f"wire1's net is +3V3 via union-find through wire2; the "
        f"pin tip is +3V3. Same-net crossing should NOT be LETHAL. "
        f"Got {score.lex_tuple()}."
    )


def test_wire_through_pin_with_no_inferable_net_is_lethal_when_wire_has_name():
    """Synthetic test wire with an explicit ``net_name`` set: a
    SIG_A wire crossing a foreign pin (no label/power_symbol at the
    pin coord) stays LETHAL because the wire's name reveals its net
    and the pin's net is unknown → conservatively foreign.

    Preserves the original LETHAL contract for test-built wires that
    carry their net name; the union-find addition doesn't downgrade
    these cases."""
    pin = _pin_tip("pin-U1.5", "U1", "5", (50.0, 50.0))
    wire = make_wire_obstacle(
        uuid="wire-SIG-1", net_name="SIG_A",
        start=(50.0, 40.0), end=(50.0, 60.0),
    )
    score = score_pool(_pool(pin, wire))
    assert len(score.lethal) == 1


def test_wire_crossing_foreign_net_pin_after_graph_inference_is_lethal():
    """Genuinely foreign crossing: wire on net SIG_A (via union-find
    coloring from a SIG_A label at its endpoint) passes through a
    pin that's on +3V3 (a power_symbol at the pin coord). The
    union-find correctly resolves the wire to SIG_A; the pin is
    +3V3 ≠ SIG_A → LETHAL flags."""
    # SIG_A label at wire endpoint.
    sig_label = _label(
        "label-SIG_A", "SIG_A",
        bbox=(48.0, 39.5, 52.0, 40.5),
        anchor=(50.0, 40.0),
    )
    # +3V3 power_symbol on the wire's interior.
    pwr = _power_symbol(
        "pwr-3v3", "+3V3",
        bbox=(48.0, 49.0, 52.0, 51.0),
        anchor=(50.0, 50.0),
    )
    pin = _pin_tip("pin-#PWR_+3V3.1", "#PWR_+3V3", "1", (50.0, 50.0))
    wire = make_wire_obstacle(
        uuid="wire-SIG-1", net_name="",
        start=(50.0, 40.0), end=(50.0, 60.0),
    )
    score = score_pool(_pool(sig_label, pwr, pin, wire))
    assert len(score.lethal) == 1, (
        f"wire is on SIG_A (via union-find from label at endpoint), "
        f"pin is on +3V3 — foreign-net crossing should be LETHAL. "
        f"Got {score.lex_tuple()}."
    )
    assert score.lethal[0].kind == ViolationKind.WIRE_THROUGH_FOREIGN_PIN


# --- 2c. Wire-on-wire and label-on-wire detection ---------------------------


def test_inter_net_wires_crossing_at_interior_is_soft():
    """Two wires of different nets crossing at non-endpoint coords =
    SOFT visual mess. KiCad does NOT bond them (no junction symbol),
    so this is electrically valid but visually busy on dense
    designs. Catches the long_pin_ic_with_neighbors pattern the
    score was missing."""
    # Horizontal wire on net SIG_A.
    sig_a_label = _label(
        "label-SIG_A", "SIG_A", bbox=(9.5, 49.5, 10.5, 50.5),
        anchor=(10.0, 50.0),
    )
    wire_a = make_wire_obstacle(
        uuid="wire-A", net_name="",
        start=(10.0, 50.0), end=(60.0, 50.0),
    )
    # Vertical wire on net SIG_B; crosses wire_a at (40, 50).
    sig_b_label = _label(
        "label-SIG_B", "SIG_B", bbox=(39.5, 29.5, 40.5, 30.5),
        anchor=(40.0, 30.0),
    )
    wire_b = make_wire_obstacle(
        uuid="wire-B", net_name="",
        start=(40.0, 30.0), end=(40.0, 70.0),
    )
    score = score_pool(_pool(sig_a_label, wire_a, sig_b_label, wire_b))
    assert any(
        v.kind == ViolationKind.INTER_NET_WIRE_CROSSING for v in score.soft
    ), f"expected inter-net wire crossing SOFT: {score.lex_tuple()}"


def _sig_a_b_crossing_pool():
    sig_a_label = _label(
        "label-SIG_A", "SIG_A", bbox=(9.5, 49.5, 10.5, 50.5), anchor=(10.0, 50.0))
    wire_a = make_wire_obstacle(
        uuid="wire-A", net_name="", start=(10.0, 50.0), end=(60.0, 50.0))
    sig_b_label = _label(
        "label-SIG_B", "SIG_B", bbox=(39.5, 29.5, 40.5, 30.5), anchor=(40.0, 30.0))
    wire_b = make_wire_obstacle(
        uuid="wire-B", net_name="", start=(40.0, 30.0), end=(40.0, 70.0))
    return _pool(sig_a_label, wire_a, sig_b_label, wire_b)


def _crossing_tiers(score):
    return sorted(v.tier.name for v in score.all()
                  if v.kind == ViolationKind.INTER_NET_WIRE_CROSSING)


def test_the_selection_frame_keeps_avoiding_a_junction_free_crossing():
    """SR-1699: ``detect_wire_body_lethal`` (the selector / emission frames) still
    prices a different-net crossing LETHAL. That is an AVOIDANCE policy — moving
    it moved lmr33630's shipped sheet past the legibility floor — so the reader
    rule is a separate, opt-in post-pass."""
    pool = _sig_a_b_crossing_pool()
    assert _crossing_tiers(score_pool(pool)) == ["SOFT"]
    assert _crossing_tiers(score_pool(pool, detect_wire_body_lethal=True)) == ["LETHAL"]


def test_the_reader_rule_demotes_a_junction_free_crossing():
    """SR-1699: a crossing with no junction is NOT a connection — in KiCad and in
    every schematic convention. Measured on the 42 hand references: 69 such
    crossings, zero on a junction, `kicad-cli sch erc` clean on the heaviest
    carriers, both blind judges "not connected"."""
    pool = _sig_a_b_crossing_pool()
    score = score_pool(pool, detect_wire_body_lethal=True)
    assert demote_junction_free_crossings(score, pool) == 1
    assert _crossing_tiers(score) == ["SOFT"]
    assert score.lex_tuple()[0] == 0


def test_the_reader_rule_keeps_a_crossing_ON_a_junction_lethal():
    """The case the promotion is really for: a dot at the crossing bonds the two
    nets. sch_gd never emits one (junctions go where >= 3 wire ENDPOINTS meet) and
    the net union-find bonds at endpoints too, so ``net_merge`` cannot see it —
    on an imported sheet this rule is the only thing that catches the short."""
    pool = _sig_a_b_crossing_pool()
    pool.add_junction((40.0, 50.0))          # the dot AT the crossing
    score = score_pool(pool, detect_wire_body_lethal=True)
    assert demote_junction_free_crossings(score, pool) == 0
    assert any("JUNCTION" in v.description for v in score.lethal)
    # A junction somewhere ELSE on the sheet does not make this crossing a short.
    other = _sig_a_b_crossing_pool()
    other.add_junction((12.0, 50.0))
    score = score_pool(other, detect_wire_body_lethal=True)
    assert demote_junction_free_crossings(score, other) == 1
    assert _crossing_tiers(score) == ["SOFT"]


def test_same_net_wires_crossing_is_cosmetic():
    """Two wires on the same net crossing at non-junction coords —
    the user forgot the junction dot. Electrically harmless but
    slightly imprecise; COSMETIC."""
    # Both wires on net SHARED via shared label at one endpoint of each.
    shared_label = _label(
        "label-shared", "SHARED",
        bbox=(9.5, 49.5, 10.5, 50.5), anchor=(10.0, 50.0),
    )
    # Horizontal wire from the label coord (anchored on SHARED via endpoint).
    wire_h = make_wire_obstacle(
        uuid="wire-h", net_name="",
        start=(10.0, 50.0), end=(60.0, 50.0),
    )
    # Vertical wire also anchored at the shared label coord, going
    # the other way; they share endpoint (10, 50). To force a non-
    # endpoint CROSSING, build a different geometry: two parallel
    # wires can't cross. Use a tee at a shared endpoint elsewhere:
    shared_label_2 = _label(
        "label-shared-2", "SHARED",
        bbox=(39.5, 69.5, 40.5, 70.5), anchor=(40.0, 70.0),
    )
    wire_v = make_wire_obstacle(
        uuid="wire-v", net_name="",
        start=(40.0, 70.0), end=(40.0, 30.0),  # vertical
    )
    # Now wire_h (horizontal at y=50) and wire_v (vertical at x=40)
    # cross at (40, 50). Both bonded to SHARED via separate label
    # endpoints. Union-find joins them via the wire graph IF the
    # wires share an endpoint, but here they don't share endpoints —
    # they only meet at the interior crossing. So inferred nets:
    #   wire_h's group: {(10,50), (60,50)} → SHARED (via label at (10,50))
    #   wire_v's group: {(40,30), (40,70)} → SHARED (via label at (40,70))
    score = score_pool(_pool(shared_label, wire_h, shared_label_2, wire_v))
    assert any(
        v.kind == ViolationKind.SAME_NET_WIRE_CROSSING for v in score.cosmetic
    ), f"expected same-net wire crossing COSMETIC: {score.lex_tuple()}"


def test_wires_sharing_endpoint_is_not_flagged():
    """Wires meeting at a vertex coord (KiCad junction or simple
    T-bend) are not crossings — skip them entirely."""
    wire_a = make_wire_obstacle(
        uuid="wire-a", net_name="",
        start=(10.0, 50.0), end=(40.0, 50.0),
    )
    wire_b = make_wire_obstacle(
        uuid="wire-b", net_name="",
        start=(40.0, 50.0), end=(40.0, 70.0),
    )
    score = score_pool(_pool(wire_a, wire_b))
    assert score.lex_tuple() == (0, 0, 0, 0), (
        f"shared-endpoint wires should be silent: {score.lex_tuple()}"
    )


def test_label_anchor_on_foreign_wire_is_lethal():
    """A label whose anchor coord lies on a different net's wire
    interior bonds the wire to the label's net via KiCad's
    connect-by-coord rule. Silent merger — LETHAL."""
    # Wire on net SIG_A.
    sig_a_label = _label(
        "label-SIG_A", "SIG_A", bbox=(9.5, 49.5, 10.5, 50.5),
        anchor=(10.0, 50.0),
    )
    wire = make_wire_obstacle(
        uuid="wire-a", net_name="",
        start=(10.0, 50.0), end=(60.0, 50.0),
    )
    # Foreign-net label anchored AT a coord on wire's interior.
    foreign_label = _label(
        "label-FOREIGN", "FOREIGN", bbox=(33.0, 49.0, 37.0, 51.0),
        anchor=(35.0, 50.0),
    )
    score = score_pool(_pool(sig_a_label, wire, foreign_label))
    assert any(
        v.kind == ViolationKind.LABEL_ANCHOR_ON_FOREIGN_WIRE
        for v in score.lethal
    ), (
        f"foreign-label-on-wire-interior should be LETHAL: "
        f"{score.lex_tuple()}"
    )


def test_label_text_overlapping_foreign_wire_is_soft():
    """A label whose text bbox crosses a foreign-net wire (but
    whose anchor is NOT on the wire's interior) is just visually
    busy — KiCad doesn't bond on text-overlap. SOFT."""
    sig_a_label = _label(
        "label-SIG_A", "SIG_A", bbox=(9.5, 49.5, 10.5, 50.5),
        anchor=(10.0, 50.0),
    )
    wire = make_wire_obstacle(
        uuid="wire-a", net_name="",
        start=(10.0, 50.0), end=(60.0, 50.0),
    )
    # Foreign label NOT on the wire's path — its anchor is elsewhere
    # (off-wire) but its text bbox extends across the wire.
    foreign_label = _label(
        "label-FOREIGN", "FOREIGN",
        bbox=(20.0, 49.6, 40.0, 50.4),  # text crosses wire
        anchor=(20.0, 45.0),  # anchor NOT on wire (off by 5mm in y)
    )
    score = score_pool(_pool(sig_a_label, wire, foreign_label))
    assert any(
        v.kind == ViolationKind.LABEL_OVER_FOREIGN_WIRE
        for v in score.soft
    ), (
        f"label-text-over-foreign-wire should be SOFT: "
        f"{score.lex_tuple()}"
    )


def test_cross_cluster_wire_is_hard():
    """A wire whose endpoints sit in different SUBSYSTEM_REGION
    bboxes = HARD. Cross-cluster connections must be net labels per
    the cluster-perimeter-port architecture."""
    from kicad_mcp.authoring.sch.obstacle_pool import Obstacle, Mutability
    cluster_a = Obstacle(
        uuid="cluster-A", kind=Kind.SUBSYSTEM_REGION, name="cluster_a",
        anchor=(50.0, 50.0), bbox=(40.0, 40.0, 60.0, 60.0),
        mutability=Mutability.RIGID,
    )
    cluster_b = Obstacle(
        uuid="cluster-B", kind=Kind.SUBSYSTEM_REGION, name="cluster_b",
        anchor=(150.0, 50.0), bbox=(140.0, 40.0, 160.0, 60.0),
        mutability=Mutability.RIGID,
    )
    # Wire crosses from cluster_a (endpoint at 50, 50) to cluster_b (150, 50).
    wire = make_wire_obstacle(
        uuid="wire-AB", net_name="",
        start=(50.0, 50.0), end=(150.0, 50.0),
    )
    score = score_pool(_pool(cluster_a, cluster_b, wire))
    assert any(
        v.kind == ViolationKind.CROSS_CLUSTER_WIRE for v in score.hard
    ), f"cross-cluster wire should be HARD: {score.lex_tuple()}"


def test_same_cluster_wire_is_not_flagged():
    """A wire whose endpoints both sit in the SAME cluster region
    is normal intra-cluster routing — don't flag."""
    from kicad_mcp.authoring.sch.obstacle_pool import Obstacle, Mutability
    cluster_a = Obstacle(
        uuid="cluster-A", kind=Kind.SUBSYSTEM_REGION, name="cluster_a",
        anchor=(50.0, 50.0), bbox=(40.0, 40.0, 60.0, 60.0),
        mutability=Mutability.RIGID,
    )
    # Wire entirely inside cluster_a.
    wire = make_wire_obstacle(
        uuid="wire-A1A2", net_name="",
        start=(45.0, 45.0), end=(55.0, 45.0),
    )
    score = score_pool(_pool(cluster_a, wire))
    assert not any(
        v.kind == ViolationKind.CROSS_CLUSTER_WIRE for v in score.hard
    ), f"intra-cluster wire should NOT be HARD: {score.lex_tuple()}"


def test_no_clusters_does_not_flag_cross_cluster():
    """When the schematic has no cluster regions at all (single-
    cluster or unclustered sheet), no wires can be 'cross-cluster'
    — skip the check entirely so unclustered sheets stay clean."""
    wire = make_wire_obstacle(
        uuid="wire-X", net_name="",
        start=(10.0, 10.0), end=(50.0, 10.0),
    )
    score = score_pool(_pool(wire))
    assert not any(
        v.kind == ViolationKind.CROSS_CLUSTER_WIRE for v in score.hard
    )


def _adjacent_clusters():
    from kicad_mcp.authoring.sch.obstacle_pool import Obstacle, Mutability
    a = Obstacle(uuid="cl-A", kind=Kind.SUBSYSTEM_REGION, name="cluster_a",
                 anchor=(50.0, 50.0), bbox=(40.0, 40.0, 60.0, 60.0),
                 mutability=Mutability.RIGID)
    b = Obstacle(uuid="cl-B", kind=Kind.SUBSYSTEM_REGION, name="cluster_b",
                 anchor=(80.0, 50.0), bbox=(70.0, 40.0, 90.0, 60.0),
                 mutability=Mutability.RIGID)
    return a, b


def test_short_clean_cross_cluster_wire_is_exempt():
    """A SHORT, CLEAN crossing that just hops the gap between adjacent
    clusters is the correct human layout for a simple design — exempt.
    (cluster_a east edge x=60 → cluster_b west edge x=70, a 10 mm hop.)"""
    a, b = _adjacent_clusters()
    wire = make_wire_obstacle(
        uuid="wire-short", net_name="", start=(60.0, 50.0), end=(70.0, 50.0),
    )
    score = score_pool(_pool(a, b, wire))
    assert not any(
        v.kind == ViolationKind.CROSS_CLUSTER_WIRE for v in score.hard
    ), f"short clean cross-cluster wire should be exempt: {score.lex_tuple()}"


def test_long_cross_cluster_wire_still_hard():
    """A crossing that sprawls across the sheet (span > the short-hop
    threshold) still flags — labels are the tool at that scale."""
    from kicad_mcp.authoring.sch.obstacle_pool import Obstacle, Mutability
    a = Obstacle(uuid="cl-A", kind=Kind.SUBSYSTEM_REGION, name="cluster_a",
                 anchor=(50.0, 50.0), bbox=(40.0, 40.0, 60.0, 60.0),
                 mutability=Mutability.RIGID)
    b = Obstacle(uuid="cl-B", kind=Kind.SUBSYSTEM_REGION, name="cluster_b",
                 anchor=(150.0, 50.0), bbox=(140.0, 40.0, 160.0, 60.0),
                 mutability=Mutability.RIGID)
    wire = make_wire_obstacle(
        uuid="wire-long", net_name="", start=(50.0, 50.0), end=(150.0, 50.0),
    )
    score = score_pool(_pool(a, b, wire))
    assert any(
        v.kind == ViolationKind.CROSS_CLUSTER_WIRE for v in score.hard
    ), f"long cross-cluster wire should stay HARD: {score.lex_tuple()}"


def test_short_but_body_crossing_cross_cluster_wire_still_hard():
    """A short crossing that drives THROUGH a body interior is messy —
    stays HARD even under the short-hop threshold."""
    a, b = _adjacent_clusters()
    # A body sitting in the gap, with the wire driven through its interior.
    body = make_body_obstacle(uuid="bd", ref="U9", bbox=(61.0, 46.0, 69.0, 54.0))
    wire = make_wire_obstacle(
        uuid="wire-thru", net_name="", start=(60.0, 50.0), end=(70.0, 50.0),
    )
    score = score_pool(_pool(a, b, body, wire))
    assert any(
        v.kind == ViolationKind.CROSS_CLUSTER_WIRE for v in score.hard
    ), f"body-crossing cross-cluster wire should stay HARD: {score.lex_tuple()}"


def test_annotation_over_foreign_body_is_hard():
    """Component A's Reference annotation overlapping component B's
    body indicates A and B are too close together. The placer must
    move them apart. Surfaces as HARD with
    ANNOTATION_OVER_FOREIGN_BODY."""
    from kicad_mcp.authoring.sch.obstacle_pool import Obstacle, Mutability
    body_b = make_body_obstacle(
        uuid="sym-B-uuid", ref="B",
        bbox=(50.0, 50.0, 56.0, 56.0),
    )
    # Component A's Reference annotation lands inside B's body bbox.
    annotation_a = Obstacle(
        uuid="sym-A-uuid/prop/reference",
        kind=Kind.FREE_TEXT,
        name="[Reference] R7",
        anchor=(51.0, 53.0),
        bbox=(51.0, 52.5, 55.0, 53.5),
        mutability=Mutability.FULLY_MUTABLE,
    )
    score = score_pool(_pool(body_b, annotation_a))
    assert len(score.hard) == 1
    assert score.hard[0].kind == ViolationKind.ANNOTATION_OVER_FOREIGN_BODY


def test_annotation_over_own_body_is_not_flagged():
    """Component A's Reference annotation rendered AT/inside its
    own body bbox is a symbol-library-default placement (e.g.
    pin-name-region of a connector). Don't flag — same-component
    is allowed."""
    from kicad_mcp.authoring.sch.obstacle_pool import Obstacle, Mutability
    body_a = make_body_obstacle(
        uuid="sym-A-uuid", ref="A",
        bbox=(50.0, 50.0, 56.0, 56.0),
    )
    annotation_a = Obstacle(
        uuid="sym-A-uuid/prop/reference",
        kind=Kind.FREE_TEXT,
        name="[Reference] U1",
        anchor=(52.0, 53.0),
        bbox=(52.0, 52.5, 55.0, 53.5),
        mutability=Mutability.FULLY_MUTABLE,
    )
    score = score_pool(_pool(body_a, annotation_a))
    # Own-component annotation × own body must NOT trigger
    # ANNOTATION_OVER_FOREIGN_BODY. It might still trip other paths
    # (LABEL_INSIDE_BODY etc.) so we only assert the specific kind.
    assert not any(
        v.kind == ViolationKind.ANNOTATION_OVER_FOREIGN_BODY
        for v in score.all()
    )


def test_label_over_component_annotation_is_hard():
    """The C7/C8 + VBAT case: a net label's text bbox crashes
    through a component's auto-rendered Reference annotation. The
    annotation can't move (it's tied to the component); the label
    is what needs to move. Surface as HARD."""
    # Simulate a parser-registered Reference annotation as FREE_TEXT.
    from kicad_mcp.authoring.sch.obstacle_pool import Obstacle, Mutability
    annotation = Obstacle(
        uuid="prop-C8-ref",
        kind=Kind.FREE_TEXT,
        name="[Reference] C8",
        anchor=(50.0, 50.0),
        bbox=(50.0, 49.5, 56.0, 50.5),  # "C8" rendered ~6mm wide at anchor
        mutability=Mutability.FULLY_MUTABLE,
    )
    # A net label whose text bbox crosses the annotation.
    vbat_label = _label(
        "label-VBAT", "VBAT",
        bbox=(48.0, 49.5, 58.0, 50.5),  # extends through C8 annotation
        anchor=(48.0, 50.0),
    )
    score = score_pool(_pool(annotation, vbat_label))
    assert len(score.hard) == 1
    assert score.hard[0].kind == ViolationKind.LABEL_OVER_ANNOTATION


def test_annotation_over_annotation_is_hard_and_opt_in():
    """Two pieces of fixed annotation text overlapping — a part's Reference
    stacked on its Value (the "C5"+"100nF" → "C00nF" merge) or a subsystem-box
    title crashing a part's refdes. Neither can move: HARD since #129 (it was
    SOFT; the SR-3598 human ballot saw the kind on 3 of 3 pairs). OPT-IN via
    ``detect_annotation_stack`` (the ``detect_net_merge`` idiom) so the
    score-gated refine passes — which serialize with destack OFF — don't chase
    the transient symbol-default stack."""
    from kicad_mcp.authoring.sch.obstacle_pool import Obstacle, Mutability
    ref = Obstacle(
        uuid="sym-C5/prop/reference", kind=Kind.FREE_TEXT, name="[Reference] C5",
        anchor=(50.0, 50.0), bbox=(50.0, 49.5, 56.0, 50.5),
        mutability=Mutability.FULLY_MUTABLE)
    val = Obstacle(
        uuid="sym-C5/prop/value", kind=Kind.FREE_TEXT, name="[Value] 100nF",
        anchor=(50.0, 50.0), bbox=(50.0, 49.5, 56.0, 50.5),  # stacked on ref
        mutability=Mutability.FULLY_MUTABLE)
    # Default OFF: the pair is not flagged (preserves byte-identical gate scores).
    off = score_pool(_pool(ref, val))
    assert not any(
        v.kind == ViolationKind.ANNOTATION_OVER_ANNOTATION for v in off.all())
    # Opt-in ON: surfaced as a single HARD annotation_over_annotation.
    on = score_pool(_pool(ref, val), detect_annotation_stack=True)
    assert len(on.hard) == 1
    assert on.hard[0].kind == ViolationKind.ANNOTATION_OVER_ANNOTATION
    assert on.lethal == [] and on.soft == []


def test_annotation_over_annotation_subthreshold_graze_is_cosmetic():
    """A sub-0.5 mm² annotation-text touch is COSMETIC (the area demotion every
    text kind shares), not HARD — even with the kind enabled."""
    from kicad_mcp.authoring.sch.obstacle_pool import Obstacle, Mutability
    a = Obstacle(
        uuid="sym-A/prop/reference", kind=Kind.FREE_TEXT, name="[Reference] R1",
        anchor=(50.0, 50.0), bbox=(50.0, 50.0, 56.0, 51.0),
        mutability=Mutability.FULLY_MUTABLE)
    b = Obstacle(
        uuid="sym-B/prop/reference", kind=Kind.FREE_TEXT, name="[Reference] R2",
        anchor=(55.9, 50.0), bbox=(55.9, 50.0, 61.9, 51.0),  # 0.1mm × 1mm = 0.1mm²
        mutability=Mutability.FULLY_MUTABLE)
    on = score_pool(_pool(a, b), detect_annotation_stack=True)
    assert not any(
        v.kind == ViolationKind.ANNOTATION_OVER_ANNOTATION for v in on.all())
    assert any(v.kind == ViolationKind.SUB_THRESHOLD_GRAZE for v in on.cosmetic)


def test_dense_wire_crossing_cluster_escalates_to_hard():
    """A single inter-net wire crossing is SOFT (busy but acceptable).
    4+ crossings within a 10mm radius indicates a tangled region the
    reader can't follow — escalate to HARD via the
    EXCESSIVE_WIRE_OVERLAP density pass.

    Build 4 inter-net crossings clustered around (40, 40); expect
    one HARD aggregate violation alongside the 4 SOFTs."""
    obstacles = []
    cx, cy = 40.0, 40.0
    for i in range(4):
        # 4 vertical wires on net SIG_<i> threading through the
        # center cluster, each crossing one horizontal wire.
        sig_a_label = _label(
            f"label-A{i}", f"H_NET_{i}",
            bbox=(9.5 + i*2, cy + i*0.5 - 0.5,
                  10.5 + i*2, cy + i*0.5 + 0.5),
            anchor=(10.0 + i*2, cy + i*0.5),
        )
        wire_a = make_wire_obstacle(
            uuid=f"wire-h-{i}", net_name="",
            start=(10.0 + i*2, cy + i*0.5),
            end=(60.0 + i*2, cy + i*0.5),
        )
        sig_b_label = _label(
            f"label-B{i}", f"V_NET_{i}",
            bbox=(cx + i*0.5 - 0.5, 9.5,
                  cx + i*0.5 + 0.5, 10.5),
            anchor=(cx + i*0.5, 10.0),
        )
        wire_b = make_wire_obstacle(
            uuid=f"wire-v-{i}", net_name="",
            start=(cx + i*0.5, 10.0),
            end=(cx + i*0.5, 70.0),
        )
        obstacles.extend([sig_a_label, wire_a, sig_b_label, wire_b])

    score = score_pool(_pool(*obstacles))
    # SOFTs from the 4 individual crossings + the density HARD.
    soft_crossings = sum(
        1 for v in score.soft
        if v.kind == ViolationKind.INTER_NET_WIRE_CROSSING
    )
    hard_aggregates = sum(
        1 for v in score.hard
        if v.kind == ViolationKind.EXCESSIVE_WIRE_OVERLAP
    )
    assert soft_crossings >= 4, (
        f"expected ≥4 SOFT crossings, got {soft_crossings}: "
        f"{score.lex_tuple()}"
    )
    assert hard_aggregates >= 1, (
        f"expected dense-cluster HARD escalation: {score.lex_tuple()}"
    )


def test_stacked_same_net_power_symbols_is_hard():
    """The C1-C4 case: 4 +3V3 power_symbols anchored vertically in one column,
    glyphs overlapping. Escalate to HARD.

    SR-1429 REWROTE THE FIXTURE, and the old one is worth recording because it is
    where the whole defect came from. It built the column at 7.62 mm pitch with
    5.0 mm-tall bboxes — i.e. **+2.62 mm of clear air** between neighbours — and
    asserted HARD anyway, with a docstring that conceded "their bboxes don't
    quite overlap (gaps of 2-3 mm)" and asserted "but the rendered glyphs
    visually stack" without measuring it. Nothing downstream ever did measure
    it: the detector keyed on the cluster's narrow axis alone, so this test
    passed for a reason unrelated to its own subject, and 2-3 mm of air became
    the de facto definition of "stacked". Corpus evidence says otherwise —
    tps65263 ships four labels at +0.72 mm and renders with white space between
    the rows.

    So the pitch here is now 3.0 mm against the same 5.0 mm glyph: a gap of
    -2.0 mm, glyphs genuinely on top of each other. The separated arm lives in
    `test_dense_anchor_cluster_is_clean_when_the_glyphs_are_separated`.
    """
    obstacles = []
    for i in range(4):
        obstacles.append(_power_symbol(
            f"pwr-3v3-{i}", "+3V3",
            bbox=(40.0, 60.0 + i*3.0 - 5.0,
                  44.0, 60.0 + i*3.0),
            anchor=(42.0, 60.0 + i*3.0),
        ))
    score = score_pool(_pool(*obstacles))
    assert any(
        v.kind == ViolationKind.DENSE_ANCHOR_CLUSTER for v in score.hard
    ), f"stacked same-net power symbols should be HARD: {score.lex_tuple()}"


def test_the_old_stacked_fixture_had_two_and_a_half_mm_of_air():
    """Pin the arithmetic the rewrite above rests on, so nobody has to trust the
    prose. The pre-SR-1429 fixture's own numbers — 7.62 mm pitch, 5.0 mm glyph —
    describe a column with MORE clear air between neighbours than the tightest
    legitimate cluster in either corpus, and it must score clean."""
    obstacles = [
        _power_symbol(
            f"pwr-3v3-{i}", "+3V3",
            bbox=(40.0, 60.0 + i*7.62 - 5.0, 44.0, 60.0 + i*7.62),
            anchor=(42.0, 60.0 + i*7.62),
        )
        for i in range(4)
    ]
    assert 7.62 - 5.0 > 0.72, "the premise: this is wider than tps65263's row"
    score = score_pool(_pool(*obstacles))
    assert not any(
        v.kind == ViolationKind.DENSE_ANCHOR_CLUSTER for v in score.hard
    ), f"+2.62 mm of air is not a pile: {score.lex_tuple()}"


def test_isolated_same_net_power_symbols_do_not_escalate():
    """Two same-net +3V3 power_symbols 25 mm apart (just a typical
    paired-rail layout) is not stacking — don't escalate."""
    obstacles = [
        _power_symbol(
            "pwr-3v3-a", "+3V3",
            bbox=(40.0, 55.0, 44.0, 60.0), anchor=(42.0, 60.0),
        ),
        _power_symbol(
            "pwr-3v3-b", "+3V3",
            bbox=(40.0, 80.0, 44.0, 85.0), anchor=(42.0, 85.0),
        ),
    ]
    score = score_pool(_pool(*obstacles))
    assert not any(
        v.kind == ViolationKind.DENSE_ANCHOR_CLUSTER for v in score.hard
    ), f"isolated pair should not escalate: {score.lex_tuple()}"


def test_isolated_wire_crossings_do_not_escalate():
    """3 wire crossings spread out across the sheet (>10 mm apart)
    stay SOFT — the readability failure only fires on tight
    clusters, not on a few scattered crossings."""
    obstacles = []
    # 3 crossings far apart.
    for i, (cx, cy) in enumerate([(20.0, 20.0), (80.0, 80.0), (150.0, 20.0)]):
        sig_a = _label(
            f"label-A{i}", f"H{i}",
            bbox=(cx - 10.5, cy - 0.5, cx - 9.5, cy + 0.5),
            anchor=(cx - 10.0, cy),
        )
        wire_a = make_wire_obstacle(
            uuid=f"wire-h-{i}", net_name="",
            start=(cx - 10.0, cy), end=(cx + 10.0, cy),
        )
        sig_b = _label(
            f"label-B{i}", f"V{i}",
            bbox=(cx - 0.5, cy - 10.5, cx + 0.5, cy - 9.5),
            anchor=(cx, cy - 10.0),
        )
        wire_b = make_wire_obstacle(
            uuid=f"wire-v-{i}", net_name="",
            start=(cx, cy - 10.0), end=(cx, cy + 10.0),
        )
        obstacles.extend([sig_a, wire_a, sig_b, wire_b])
    score = score_pool(_pool(*obstacles))
    assert not any(
        v.kind == ViolationKind.EXCESSIVE_WIRE_OVERLAP for v in score.hard
    ), f"scattered crossings should not escalate: {score.lex_tuple()}"


def test_label_on_own_net_wire_is_not_flagged():
    """A label on its own net's wire is legitimate (label attaches
    to wire by connect-by-coord). Don't flag."""
    sig_label = _label(
        "label-SIG", "SIG_X", bbox=(9.5, 49.5, 10.5, 50.5),
        anchor=(10.0, 50.0),
    )
    wire = make_wire_obstacle(
        uuid="wire-x", net_name="",
        start=(10.0, 50.0), end=(60.0, 50.0),
    )
    # Second SIG_X label at the wire's interior — same net. Legit.
    same_net_label = _label(
        "label-SIG-2", "SIG_X", bbox=(34.0, 49.5, 36.0, 50.5),
        anchor=(35.0, 50.0),
    )
    score = score_pool(_pool(sig_label, wire, same_net_label))
    # The two SIG_X labels overlap at neither — they're at different
    # x coords. The only label-on-wire question: is same_net_label
    # on wire's net? Wire's inferred nets via union-find should
    # include SIG_X (from sig_label's endpoint). same_net_label is
    # also SIG_X → not a violation.
    assert not any(
        v.kind == ViolationKind.LABEL_ANCHOR_ON_FOREIGN_WIRE
        for v in score.all()
    )
    assert not any(
        v.kind == ViolationKind.LABEL_OVER_FOREIGN_WIRE
        for v in score.all()
    )


# --- 3. HARD: wire through body ---------------------------------------------


def test_body_overlap_is_hard():
    """Two component bodies physically overlapping = HARD. Distinct
    from wire_through_body — this is parts piling on top of each
    other. The user flagged stacked capacitor bodies on
    long_pin_ic_with_neighbors; this is the case."""
    body_a = make_body_obstacle(
        uuid="body-C1", ref="C1",
        bbox=(40.0, 40.0, 50.0, 50.0),
    )
    # B overlaps A by a 5×5 mm region.
    body_b = make_body_obstacle(
        uuid="body-C2", ref="C2",
        bbox=(45.0, 45.0, 55.0, 55.0),
    )
    score = score_pool(_pool(body_a, body_b))
    assert len(score.hard) == 1
    assert score.hard[0].kind == ViolationKind.BODY_OVERLAP


def test_sub_threshold_body_graze_is_cosmetic():
    """A tiny body-body overlap (<0.5 mm²) is below the readability
    threshold — COSMETIC. Sub-render-pixel ambiguity, not a real
    overlap."""
    body_a = make_body_obstacle(
        uuid="body-C1", ref="C1",
        bbox=(40.0, 40.0, 50.0, 50.0),
    )
    # 0.1 × 0.1 mm overlap = 0.01 mm² (well under 0.5 threshold).
    body_b = make_body_obstacle(
        uuid="body-C2", ref="C2",
        bbox=(49.9, 49.9, 55.0, 55.0),
    )
    score = score_pool(_pool(body_a, body_b))
    assert score.hard == []
    assert len(score.cosmetic) == 1


def test_wire_through_body_is_hard():
    """A wire crossing a body interior (no pin involved) = HARD.
    Visually catastrophic, ERC-clean — the readability failure that
    the post-emit revert is supposed to catch."""
    body = make_body_obstacle(
        uuid="body-U1", ref="U1",
        bbox=(40.0, 40.0, 60.0, 60.0),
    )
    wire = make_wire_obstacle(
        uuid="wire-SIG-1", net_name="SIG",
        start=(30.0, 50.0), end=(70.0, 50.0),
    )
    score = score_pool(_pool(body, wire))
    assert len(score.hard) == 1
    assert score.hard[0].kind == ViolationKind.WIRE_THROUGH_BODY


# --- 4. HARD: label inside body ---------------------------------------------


def test_label_inside_body_is_hard():
    """A label bbox overlapping a body bbox = HARD. The user CAN'T
    read the label or the part name when they're stacked."""
    body = make_body_obstacle(
        uuid="body-U1", ref="U1",
        bbox=(40.0, 40.0, 60.0, 60.0),
    )
    label = _label("label-SIG", "SIG", bbox=(45.0, 49.0, 55.0, 51.0))
    score = score_pool(_pool(body, label))
    assert len(score.hard) == 1
    assert score.hard[0].kind == ViolationKind.LABEL_INSIDE_BODY


def test_hier_label_inside_body_is_hard():
    """Hierarchical labels get the same tier as plain labels."""
    body = make_body_obstacle(
        uuid="body-U1", ref="U1",
        bbox=(40.0, 40.0, 60.0, 60.0),
    )
    hlabel = _label(
        "hlabel-PORT", "PORT", bbox=(45.0, 49.0, 55.0, 51.0),
        kind=Kind.HIER_LABEL,
    )
    score = score_pool(_pool(body, hlabel))
    assert len(score.hard) == 1
    assert score.hard[0].kind == ViolationKind.LABEL_INSIDE_BODY


def test_power_symbol_inside_body_is_hard():
    """Power symbols share the label-inside-body fate — the GND/+3V3
    glyph stacked on an IC body is unreadable."""
    body = make_body_obstacle(
        uuid="body-U1", ref="U1",
        bbox=(40.0, 40.0, 60.0, 60.0),
    )
    pwr = _power_symbol("pwr-GND-1", "GND", bbox=(48.0, 48.0, 52.0, 52.0))
    score = score_pool(_pool(body, pwr))
    assert len(score.hard) == 1
    assert score.hard[0].kind == ViolationKind.POWER_SYMBOL_INSIDE_BODY


# --- 5. SOFT: label-on-pin-text, wire-on-pin-text, inter-net label overlap


def test_label_over_pin_text_is_soft():
    """A label's text overlapping a pin's name text = SOFT. Reader
    can still trace the connection; just visually noisy."""
    pin_t = _pin_text(
        "pintext-U1.VCC", "VCC", bbox=(40.0, 49.0, 50.0, 51.0),
    )
    label = _label("label-NET", "NET", bbox=(43.0, 49.0, 47.0, 51.0))
    score = score_pool(_pool(pin_t, label))
    assert len(score.soft) == 1
    assert score.soft[0].kind == ViolationKind.LABEL_OVER_PIN_TEXT


def test_wire_over_pin_text_is_soft_when_not_terminating_at_pin():
    """A wire crossing a pin-text bbox WITHOUT terminating at that
    pin = SOFT. Wire endpoints at the pin are legitimate connections
    that always graze the pin_text — they should NOT be flagged."""
    pin_t = _pin_text(
        "pintext-U1.VCC", "VCC", bbox=(40.0, 49.0, 50.0, 51.0),
    )
    # Wire runs through pin_text bbox vertically, endpoints far away.
    wire = make_wire_obstacle(
        uuid="wire-SIG-1", net_name="SIG",
        start=(45.0, 30.0), end=(45.0, 70.0),
    )
    score = score_pool(_pool(pin_t, wire))
    assert len(score.soft) == 1
    assert score.soft[0].kind == ViolationKind.WIRE_OVER_PIN_TEXT


def test_wire_terminating_at_pin_does_not_flag_pin_text_overlap():
    """Conversely: a wire whose endpoint coincides with the pin's
    anchor coord is a legitimate wire-to-pin connection. Grazing
    the pin_text bbox is unavoidable; classifier must filter."""
    # Pin_text anchor is its bbox centre by construction (in our helper).
    pin_t = _pin_text(
        "pintext-U1.VCC", "VCC", bbox=(40.0, 49.0, 50.0, 51.0),
    )
    # Wire endpoint at pin_text anchor (45, 50). Grazes the bbox but
    # is the legitimate connection.
    wire = make_wire_obstacle(
        uuid="wire-SIG-1", net_name="SIG",
        start=(45.0, 50.0), end=(45.0, 30.0),
    )
    score = score_pool(_pool(pin_t, wire))
    # Soft list should be empty — terminating wire is not flagged.
    assert score.soft == []


def test_inter_net_label_overlap_is_soft():
    """Two labels for DIFFERENT nets overlapping = SOFT. Confusing
    but the eye eventually picks out which name belongs to which
    wire."""
    label_a = _label("label-A", "NET_A", bbox=(45.0, 49.0, 55.0, 51.0))
    label_b = _label("label-B", "NET_B", bbox=(45.0, 49.0, 55.0, 51.0))
    score = score_pool(_pool(label_a, label_b))
    assert len(score.soft) == 1
    assert score.soft[0].kind == ViolationKind.INTER_NET_LABEL_OVERLAP


# --- 6. COSMETIC: sub-threshold + same-net -----------------------------------


def test_sub_threshold_graze_is_cosmetic():
    """An overlap smaller than the cosmetic-area threshold (0.5 mm²
    by default) lands in COSMETIC regardless of which kinds clash.
    Sub-render-pixel — invisible to a reviewer."""
    body = make_body_obstacle(
        uuid="body-U1", ref="U1",
        bbox=(40.0, 40.0, 60.0, 60.0),
    )
    # Wire grazes the body's edge: ~10mm × 0.05mm = 0.5mm² right
    # at the threshold. Use a thinner overlap to stay clearly below.
    wire = make_wire_obstacle(
        uuid="wire-SIG-1", net_name="SIG",
        start=(30.0, 60.02), end=(45.0, 60.02),
    )
    score = score_pool(_pool(body, wire))
    assert score.hard == [], f"tiny graze should NOT be HARD: {score.lex_tuple()}"
    assert len(score.cosmetic) == 1
    assert score.cosmetic[0].kind == ViolationKind.SUB_THRESHOLD_GRAZE


def test_same_net_label_overlap_is_cosmetic():
    """Two labels for the SAME net overlapping = COSMETIC. They
    carry the same name; the redundancy is wasteful but not
    confusing."""
    label_a = _label("label-A", "SIG_X", bbox=(45.0, 49.0, 55.0, 51.0))
    label_b = _label("label-B", "SIG_X", bbox=(45.0, 49.0, 55.0, 51.0))
    score = score_pool(_pool(label_a, label_b))
    assert score.soft == []
    assert len(score.cosmetic) == 1
    assert score.cosmetic[0].kind == ViolationKind.SAME_NET_LABEL_OVERLAP


def test_same_net_power_symbol_overlap_is_cosmetic():
    """Two power_symbols on the same net overlapping = COSMETIC.
    Multiple GND symbols touching is fine — they're the same node."""
    pwr_a = _power_symbol("pwr-GND-1", "GND", bbox=(48.0, 48.0, 52.0, 52.0))
    pwr_b = _power_symbol("pwr-GND-2", "GND", bbox=(48.0, 48.0, 52.0, 52.0))
    score = score_pool(_pool(pwr_a, pwr_b))
    assert len(score.cosmetic) == 1
    assert score.cosmetic[0].kind == ViolationKind.SAME_NET_POWER_SYMBOL_OVERLAP


def test_cross_net_power_symbol_overlap_default_is_soft():
    """Two DIFFERENT-net power_symbols overlapping, default flags: stays SOFT
    ``inter_net_label_overlap`` — the legacy/build_sch path is byte-identical to
    before the tier split (``detect_overlay_short`` opt-in OFF)."""
    gnd = _power_symbol("pwr-GND-1", "GND", bbox=(48.0, 48.0, 52.0, 52.0))
    v3 = _power_symbol("pwr-3V3-1", "+3V3", bbox=(48.0, 48.0, 52.0, 52.0))
    score = score_pool(_pool(gnd, v3))
    assert len(score.soft) == 1 and not score.lethal
    assert score.soft[0].kind == ViolationKind.INTER_NET_LABEL_OVERLAP


def test_cross_net_power_symbol_overlap_is_lethal_opt_in():
    """A GND glyph drawn on a +3V3 glyph reads as a rail-to-rail bond KiCad never
    makes (no junction ⇒ ERC 0/0). Under ``detect_overlay_short`` it promotes to
    its own LETHAL ``INTER_NET_POWER_SYMBOL_OVERLAP`` kind — no longer lumped into
    the cosmetic-graded SOFT label bucket."""
    gnd = _power_symbol("pwr-GND-1", "GND", bbox=(48.0, 48.0, 52.0, 52.0))
    v3 = _power_symbol("pwr-3V3-1", "+3V3", bbox=(48.0, 48.0, 52.0, 52.0))
    score = score_pool(_pool(gnd, v3), detect_overlay_short=True)
    assert len(score.lethal) == 1 and not score.soft
    assert score.lethal[0].kind == ViolationKind.INTER_NET_POWER_SYMBOL_OVERLAP


def test_same_net_power_symbol_overlap_stays_cosmetic_under_overlay_short():
    """The promotion is cross-net ONLY: two SAME-net power_symbols are a doubled
    rail marker, not a short — still COSMETIC even with the detector on."""
    pwr_a = _power_symbol("pwr-GND-1", "GND", bbox=(48.0, 48.0, 52.0, 52.0))
    pwr_b = _power_symbol("pwr-GND-2", "GND", bbox=(48.0, 48.0, 52.0, 52.0))
    score = score_pool(_pool(pwr_a, pwr_b), detect_overlay_short=True)
    assert len(score.cosmetic) == 1 and not score.lethal
    assert score.cosmetic[0].kind == ViolationKind.SAME_NET_POWER_SYMBOL_OVERLAP


# --- 7. JSON serialization --------------------------------------------------


def test_score_serializes_to_dict():
    """``BoundaryScore.to_dict`` produces a JSON-able payload with
    summary counts + per-tier violation lists. Used by the run-
    baseline script for fixture-level reports."""
    body = make_body_obstacle(
        uuid="body-U1", ref="U1",
        bbox=(40.0, 40.0, 60.0, 60.0),
    )
    wire = make_wire_obstacle(
        uuid="wire-SIG-1", net_name="SIG",
        start=(30.0, 50.0), end=(70.0, 50.0),
    )
    score = score_pool(_pool(body, wire))
    payload = score.to_dict()
    assert payload["summary"]["hard"] == 1
    assert payload["summary"]["total"] == 1
    assert len(payload["violations"]["hard"]) == 1
    assert payload["violations"]["hard"][0]["kind"] == "wire_through_body"


# --- 8. Threshold parameterization ------------------------------------------


# --- 9. Structural pin-label downgrade (Phase 2 refinement) ----------------


def test_label_at_body_pin_tip_is_cosmetic_not_hard():
    """A label anchored exactly at one of the body's own pin tips is
    standard schematic-convention pin labeling — the user can't move
    it without losing the electrical bond. Downgraded from HARD to
    COSMETIC with kind STRUCTURAL_PIN_LABEL.

    Matches the solar_charger Conn_01x24 case: 24 labels at J6 pin
    tips inside the body bbox were 24 HARDs under the original
    rubric; the user confirmed they're unfixable structural artifacts."""
    body = make_body_obstacle(
        uuid="body-J6", ref="J6",
        bbox=(203.0, 70.0, 206.0, 130.0),  # thin connector body
    )
    # Pin tip at (204.5, 80) — inside the body's thin bbox.
    pin = _pin_tip("pin-J6.1", "J6", "1", (204.5, 80.0))
    # Label anchored at the same pin tip coord.
    label = _label(
        "label-NC", "NC",
        bbox=(202.0, 79.0, 207.0, 81.0),  # straddles the body bbox
        anchor=(204.5, 80.0),
    )
    score = score_pool(_pool(body, pin, label))
    assert score.hard == [], f"label-at-pin-tip should NOT be HARD: {score.lex_tuple()}"
    assert len(score.cosmetic) == 1
    assert score.cosmetic[0].kind == ViolationKind.STRUCTURAL_PIN_LABEL


def test_wire_from_bodys_pin_crossing_its_own_body_is_flagged():
    """The BQ25622 case, INVERTED by the SR-180 user ruling (2026-07-20): a wire
    from one of the IC's pins (U3.3, left side) to a peer component (R1) on the
    opposite side TRAVERSES the IC's body bbox — 30 mm of interior run. That is
    a body cut like any other, regardless of the wire touching this body's own
    pin; the old unconditional own-pin exemption hid every large-IC traversal.
    The "own wiring" downgrade now covers only the pin-STUB span
    (``_OWN_WIRING_MAX_RUN_MM``) — see the companion test below."""
    # IC body in center.
    ic = make_body_obstacle(
        uuid="body-U3", ref="U3",
        bbox=(150.0, 18.0, 180.0, 48.0),
    )
    # Two IC pins, one on each side (long pin extensions like BQ25622).
    pin_left = _pin_tip("pin-U3.3", "U3", "3", (143.51, 30.48))
    pin_right = _pin_tip("pin-U3.12", "U3", "12", (189.23, 30.48))
    # A peer component (resistor) far right.
    r1 = make_body_obstacle(
        uuid="body-R1", ref="R1",
        bbox=(184.0, 29.0, 186.0, 32.0),
    )
    r1_pin = _pin_tip("pin-R1.0", "R1", "1", (185.42, 30.48))
    # Wire from U3.3 across through U3's body to R1.0.
    wire = make_wire_obstacle(
        uuid="wire-U3.3-to-R1.0", net_name="",
        start=(143.51, 30.48), end=(185.42, 30.48),
    )

    score = score_pool(_pool(ic, pin_left, pin_right, r1, r1_pin, wire))
    assert any(v.kind == ViolationKind.WIRE_THROUGH_BODY for v in score.hard), (
        f"wire from U3.3 traversing 30 mm of U3's own body must be a HARD "
        f"wire_through_body (SR-180 ruling): {score.lex_tuple()}"
    )


def test_wire_at_own_pin_within_stub_span_stays_cosmetic():
    """SR-180 companion: the own-wiring downgrade still covers the pin-STUB span.
    A wire terminating at this body's pin whose in-bbox run is a standard
    2.54 mm stub (pins + their name text render inside the graphical bbox —
    the measured population on the whole 33-fixture floor) stays COSMETIC."""
    ic = make_body_obstacle(
        uuid="body-U3", ref="U3",
        bbox=(150.0, 18.0, 180.0, 48.0),
    )
    pin_left = _pin_tip("pin-U3.3", "U3", "3", (150.0, 30.48))
    # Wire from the pin tip runs 2.54 mm INTO the bbox (recessed anchor), then
    # away to a peer on the left — interior run = 2.54 <= _OWN_WIRING_MAX_RUN_MM.
    wire = make_wire_obstacle(
        uuid="wire-U3.3-stub", net_name="",
        start=(152.54, 30.48), end=(150.0, 30.48),
    )
    score = score_pool(_pool(ic, pin_left, wire))
    assert score.hard == [], (
        f"a 2.54 mm own-pin stub run must stay cosmetic: {score.lex_tuple()}")
    assert any(v.kind == ViolationKind.STRUCTURAL_PIN_LABEL for v in score.cosmetic)


def test_wire_cutting_compact_passive_own_body_stays_hard():
    """False-negative fix (2026-06-28): a wire that slices through a COMPACT
    2-pin passive (R/C/L/LED/D) is a real ``wire_through_body`` even when it
    reaches that part's OWN pin — the IC "own-wiring crosses its body" downgrade
    must NOT apply. A real passive pin sits OUTSIDE its body bbox, so a wire with
    interior run is threading the body, not connecting to it (U3's TS divider leg
    cut clean through its 5.23k body and was silently hidden as cosmetic)."""
    # Compact R: body 2.0 x 5.0 mm, pins OUTSIDE the body (above/below), as real.
    r = make_body_obstacle(uuid="body-R2", ref="R2", bbox=(100.0, 100.0, 102.0, 105.0))
    pin_top = _pin_tip("pin-R2.1", "R2", "1", (101.0, 98.73))
    pin_bot = _pin_tip("pin-R2.2", "R2", "2", (101.0, 106.27))
    # Wire from R2.1 that runs DOWN through the body interior (a pierced leg).
    wire = make_wire_obstacle(uuid="wire-R2.1", net_name="TS_BIAS",
                              start=(101.0, 98.73), end=(101.0, 104.0))
    score = score_pool(_pool(r, pin_top, pin_bot, wire))
    assert any(v.kind == ViolationKind.WIRE_THROUGH_BODY for v in score.hard), (
        f"wire cutting a compact passive's own body should stay HARD: {score.lex_tuple()}"
    )


def test_wire_reaching_pin_recessed_in_loose_bbox_is_cosmetic():
    """The flip side of the compact-passive guard: a rotated LED/diode's graphic
    bbox can extend ~0.8 mm PAST its own pin, so a legitimate connection clips the
    bbox to reach the (recessed) pin. That shallow reach — matched pin INSIDE the
    bbox — must stay cosmetic, NOT be re-flagged as a body cut."""
    led = make_body_obstacle(uuid="body-D5", ref="D5", bbox=(100.0, 100.0, 102.0, 105.0))
    # Pin sits 1 mm INSIDE the loose bbox (the rotated-graphic margin).
    pin = _pin_tip("pin-D5.1", "D5", "1", (101.0, 101.0))
    pin2 = _pin_tip("pin-D5.2", "D5", "2", (101.0, 106.27))
    # Wire approaches from OUTSIDE (below the bbox) up to the recessed pin.
    wire = make_wire_obstacle(uuid="wire-D5.1", net_name="LEDNET",
                              start=(101.0, 98.0), end=(101.0, 101.0))
    score = score_pool(_pool(led, pin, pin2, wire))
    assert score.hard == [], f"reaching a recessed pin should NOT be HARD: {score.lex_tuple()}"
    assert any(v.kind == ViolationKind.STRUCTURAL_PIN_LABEL for v in score.cosmetic)


def test_recessed_pin_demotion_is_endpoint_order_independent():
    """SR-823: the recessed-pin demotion must not depend on which END of the wire the
    scorer happens to visit last.

    The real shape (``indicator_not_anchored`` D1, and ``ldo_3v3_board``'s LED):
    ``Device:LED``'s emission arrows reach 0.762 mm past the cathode's connection
    point along the pin axis, so the axis-aligned bbox swallows the first stretch of
    the GND wire leaving K — over blank canvas. Both wire ends match a pin the
    nearest-bbox heuristic assigns to the LED: the recessed K pin INSIDE the bbox,
    and the GND power symbol's own pin just OUTSIDE it. ``_wire_is_body_stub`` kept
    the match in a single last-write-wins slot, so whichever end came second decided
    the verdict — and the outside one won, promoting a clean sheet to a LETHAL.

    Checked BOTH ways: the answer must be COSMETIC whichever end is drawn first.
    """
    for reversed_endpoints in (False, True):
        # LED bbox extends 0.762 mm below the cathode's connection point.
        led = make_body_obstacle(uuid="body-D1", ref="D1",
                                 bbox=(100.0, 100.0, 102.0, 105.842))
        k_pin = _pin_tip("pin-D1.1", "D1", "1", (101.0, 105.08))     # recessed INSIDE
        a_pin = _pin_tip("pin-D1.2", "D1", "2", (101.0, 98.73))      # outside, other end
        gnd_pin = _pin_tip("pin-PWR.1", "#PWR", "1", (101.0, 107.62))  # outside, below
        ends = (((101.0, 107.62), (101.0, 105.08)) if reversed_endpoints
                else ((101.0, 105.08), (101.0, 107.62)))
        wire = make_wire_obstacle(uuid="wire-D1.1-gnd", net_name="GND",
                                  start=ends[0], end=ends[1])
        score = score_pool(_pool(led, k_pin, a_pin, gnd_pin, wire))
        assert score.hard == [] and score.lethal == [], (
            f"reaching the recessed cathode must stay cosmetic regardless of "
            f"endpoint order (reversed={reversed_endpoints}): {score.lex_tuple()}"
        )
        assert any(v.kind == ViolationKind.STRUCTURAL_PIN_LABEL
                   for v in score.cosmetic)


def test_wire_raking_compact_body_edge_is_hard():
    """Edge-rake (2026-06-28): a wire that runs collinear with a compact passive's
    body edge ACROSS its full span lies visually ON the part (the body edge sits on
    a pin row, so a wire routed there rakes it) — flagged HARD, not demoted to a
    cosmetic graze. U3's TS divider leg rakes the ILIM pull R1's top edge."""
    r = make_body_obstacle(uuid="body-R1", ref="R1", bbox=(118.36, 30.48, 120.4, 35.56))
    pin0 = _pin_tip("pin-R1.1", "R1", "1", (119.38, 29.21))
    pin1 = _pin_tip("pin-R1.2", "R1", "2", (119.38, 36.83))
    # Wire collinear with R1's TOP edge (y=30.48), spanning past both sides.
    wire = make_wire_obstacle(uuid="wire-rake", net_name="TS_BIAS",
                              start=(121.67, 30.48), end=(117.09, 30.48))
    score = score_pool(_pool(r, pin0, pin1, wire))
    assert any(v.kind == ViolationKind.WIRE_THROUGH_BODY for v in score.hard), (
        f"a full-span body-edge rake should be HARD: {score.lex_tuple()}"
    )
    assert score.lethal == [], f"a rake is HARD, not LETHAL: {score.lex_tuple()}"


def test_wire_tangent_to_body_edge_stays_cosmetic():
    """The flip side: a wire that only briefly touches a body edge (does NOT span
    the body) is a corner tangent, not a rake — not a wire_through_body."""
    r = make_body_obstacle(uuid="body-R9", ref="R9", bbox=(118.36, 30.48, 120.4, 35.56))
    pin0 = _pin_tip("pin-R9.1", "R9", "1", (119.38, 29.21))
    pin1 = _pin_tip("pin-R9.2", "R9", "2", (119.38, 36.83))
    # Wire along the top-edge y but only reaching ~halfway across (and off one side).
    wire = make_wire_obstacle(uuid="wire-tan", net_name="OTHER",
                              start=(119.5, 30.48), end=(123.0, 30.48))
    score = score_pool(_pool(r, pin0, pin1, wire))
    assert not any(v.kind == ViolationKind.WIRE_THROUGH_BODY for v in score.hard + score.lethal), (
        f"a corner tangent should NOT be a wire_through_body: {score.lex_tuple()}"
    )


def test_wire_through_foreign_body_stays_hard():
    """A wire whose endpoints are pins of OTHER bodies, passing
    through a third body's interior, is a genuine routing error.
    Stays HARD. The crucial counterpart to the body-own-wiring
    downgrade: only the body whose pin is at the wire endpoint
    gets the structural treatment."""
    # Body A at left, body B at right, body C unfortunately in middle.
    body_a = make_body_obstacle(
        uuid="body-A", ref="A", bbox=(10.0, 30.0, 20.0, 40.0),
    )
    pin_a = _pin_tip("pin-A.1", "A", "1", (20.0, 35.0))
    body_b = make_body_obstacle(
        uuid="body-B", ref="B", bbox=(80.0, 30.0, 90.0, 40.0),
    )
    pin_b = _pin_tip("pin-B.1", "B", "1", (80.0, 35.0))
    # Foreign body C: a third part in the wire's path.
    body_c = make_body_obstacle(
        uuid="body-C", ref="C", bbox=(40.0, 30.0, 60.0, 40.0),
    )
    pin_c = _pin_tip("pin-C.1", "C", "1", (40.0, 50.0))  # C's pin is elsewhere
    wire = make_wire_obstacle(
        uuid="wire-A.1-to-B.1", net_name="",
        start=(20.0, 35.0), end=(80.0, 35.0),
    )

    score = score_pool(_pool(body_a, pin_a, body_b, pin_b, body_c, pin_c, wire))
    # The wire-C crossing should stay HARD (wire's endpoints are
    # pins of A and B, not C).
    assert any(
        v.kind == ViolationKind.WIRE_THROUGH_BODY and "C" in v.description
        for v in score.hard
    ), f"wire through foreign body C should stay HARD: {score.lex_tuple()}"


def test_dangling_label_on_body_pin_axis_is_cosmetic():
    """Mcu_touch_display pattern: label dangling inside a connector
    body at the pin-name-text region. Pin tip is OUTSIDE the body
    on the pin's horizontal axis, label is INSIDE the body on the
    same axis (5.08 mm from pin tip). No wire connects them. The
    label is still structurally a pin annotation. Downgrade."""
    # J6-style: pin extends outward 3.81 mm from body's left edge.
    # Body x range 275.59..278.13, pin tip at x=271.78, label at x=276.86.
    body = make_body_obstacle(
        uuid="body-J6", ref="J6",
        bbox=(275.59, 62.18, 278.13, 124.46),
    )
    pin = _pin_tip("pin-J6.1", "J6", "1", (271.78, 121.92))
    label = _label(
        "label-VGL", "VGL",
        bbox=(275.0, 121.0, 279.0, 123.0),
        anchor=(276.86, 121.92),  # 5.08 mm from pin tip, same Y
    )
    score = score_pool(_pool(body, pin, label))
    assert score.hard == [], f"label on body's pin axis should NOT be HARD: {score.lex_tuple()}"
    assert any(v.kind == ViolationKind.STRUCTURAL_PIN_LABEL for v in score.cosmetic)


def test_label_anchored_far_from_body_pins_stays_hard():
    """The R26 case: a global_label anchored at the MCU's pin
    coord with its text bbox extending sideways through R26's body.
    The label anchor is NOT on any of R26's pin axes (R26's pins
    are at (165, 104.14) and (165, 111.76); the label anchored at
    (144.78, 110.49) is 20+ mm away). Stays HARD."""
    body = make_body_obstacle(
        uuid="body-R26", ref="R26",
        bbox=(164.08, 105.41, 166.12, 110.49),
    )
    # R26's two pins on its vertical axis.
    pin0 = _pin_tip("pin-R26.0", "R26", "1", (165.1, 104.14))
    pin1 = _pin_tip("pin-R26.1", "R26", "2", (165.1, 111.76))
    # A label anchored 20+ mm to the left of R26 (at the MCU pin)
    # but with a long text bbox that extends rightward through R26.
    label = _label(
        "label-FT6336U_I2C_SCL", "FT6336U_I2C_SCL",
        bbox=(144.78, 109.22, 165.97, 111.76),  # extends through R26
        anchor=(144.78, 110.49),
    )
    score = score_pool(_pool(body, pin0, pin1, label))
    assert len(score.hard) == 1
    assert score.hard[0].kind == ViolationKind.LABEL_INSIDE_BODY


def test_label_at_stub_end_from_body_pin_is_cosmetic():
    """The dominant KiCad pattern: a label anchored at the END of a
    short stub wire whose OTHER end is at a pin tip.

    Solar_charger's Conn_01x24 labels show this — labels at coord
    (204.47, y) connected via wires to pin tips at (199.39, y), one
    5.08 mm grid stub away. Both ends are inside / on the body bbox
    but the label-at-stub-end is standard convention, not a real
    overlap. Downgrade just like the direct pin-tip case."""
    body = make_body_obstacle(
        uuid="body-J6", ref="J6",
        bbox=(203.0, 70.0, 206.0, 130.0),
    )
    pin = _pin_tip("pin-J6.1", "J6", "1", (199.39, 80.0))
    # Stub wire from pin tip to label end (5.08 mm grid).
    stub = make_wire_obstacle(
        uuid="stub-J6.1", net_name="NC",
        start=(199.39, 80.0), end=(204.47, 80.0),
    )
    label = _label(
        "label-NC", "NC",
        bbox=(202.0, 79.0, 207.0, 81.0),  # straddles body bbox
        anchor=(204.47, 80.0),  # at stub end, inside body bbox
    )
    score = score_pool(_pool(body, pin, stub, label))
    assert score.hard == [], f"label-at-stub-end should NOT be HARD: {score.lex_tuple()}"
    assert any(v.kind == ViolationKind.STRUCTURAL_PIN_LABEL for v in score.cosmetic), (
        f"expected STRUCTURAL_PIN_LABEL in cosmetic: {[v.kind for v in score.cosmetic]}"
    )


def test_label_inside_body_off_pin_axes_stays_hard():
    """A label inside a body whose anchor is not on any of the
    body's pin axes is a real placement error. Stays HARD.

    Distinct from the on-axis case (which is structural). Here the
    label sits at a coord that doesn't align with any pin — e.g.
    a free-text annotation accidentally placed inside an IC."""
    body = make_body_obstacle(
        uuid="body-U1", ref="U1",
        bbox=(50.0, 50.0, 80.0, 80.0),
    )
    # Two pins on the left edge of the body.
    pin0 = _pin_tip("pin-U1.1", "U1", "1", (48.0, 55.0))
    pin1 = _pin_tip("pin-U1.2", "U1", "2", (48.0, 60.0))
    # Label anchored deep inside the body, NOT on either pin's
    # horizontal axis (y=65 ≠ 55, 60) and far from pin x (lx=70).
    label = _label(
        "label-MISC", "MISC",
        bbox=(65.0, 64.0, 75.0, 66.0),
        anchor=(70.0, 65.0),
    )
    score = score_pool(_pool(body, pin0, pin1, label))
    assert len(score.hard) == 1
    assert score.hard[0].kind == ViolationKind.LABEL_INSIDE_BODY
    assert score.cosmetic == []


def test_power_symbol_at_body_pin_tip_is_cosmetic():
    """Same discriminator applies to power_symbols anchored at pin
    tips — the canonical \"GND symbol on an IC's GND pin\" case
    shouldn't surface as a HARD violation."""
    body = make_body_obstacle(
        uuid="body-U1", ref="U1",
        bbox=(50.0, 50.0, 70.0, 70.0),
    )
    pin = _pin_tip("pin-U1.GND", "U1", "8", (60.0, 70.0))
    pwr = _power_symbol(
        "pwr-GND", "GND",
        bbox=(58.0, 69.0, 62.0, 71.0),  # overlaps body bbox top edge
        anchor=(60.0, 70.0),
    )
    score = score_pool(_pool(body, pin, pwr))
    assert score.hard == [], f"power@pin should not be HARD: {score.lex_tuple()}"
    assert len(score.cosmetic) == 1
    assert score.cosmetic[0].kind == ViolationKind.STRUCTURAL_PIN_LABEL


def test_cosmetic_threshold_is_configurable():
    """The 0.5 mm² threshold is a default, not a contract — callers
    can tighten or loosen via the kwarg. Tighter threshold pushes
    sub-threshold grazes into their real tier."""
    body = make_body_obstacle(
        uuid="body-U1", ref="U1",
        bbox=(40.0, 40.0, 60.0, 60.0),
    )
    # Label bbox extends slightly inside the body — overlap rect is
    # (40, 40, 41, 40.3) → 1.0 mm × 0.3 mm = 0.3 mm². Between strict
    # (0.1) and default (0.5) thresholds so the dispatch flips.
    label = _label(
        "label-SIG", "SIG", bbox=(39.0, 39.0, 41.0, 40.3),
    )
    # Default 0.5 mm² → graze (0.3 mm²) becomes COSMETIC.
    score_default = score_pool(_pool(body, label))
    assert score_default.cosmetic, (
        f"expected COSMETIC at default threshold: {score_default.lex_tuple()}"
    )

    # Strict (0.1 mm²) → graze (0.3 mm²) crosses the bar and becomes HARD.
    score_strict = score_pool(
        _pool(body, label),
        cosmetic_area_threshold_mm2=0.1,
    )
    assert score_strict.hard, (
        f"expected HARD at strict threshold: {score_strict.lex_tuple()}"
    )


# --- overlay-short family (opt-in detect_overlay_short) ---------------------
# A power glyph / stub or wire drawn ON TOP of foreign-net geometry → reads as a
# short ERC misses (no junction node). Default-OFF; opt-in promotes to LETHAL.


def _gnd_glyph(uuid: str, anchor: tuple[float, float], *, depth: float = 4.0,
               net: str = "GND") -> Obstacle:
    """A power symbol whose anchor (pin tip) sits at the TOP edge of its bbox; the
    glyph + net-name text extend ``depth`` mm downward (the KiCad render shape)."""
    ax, ay = anchor
    return _power_symbol(uuid, net, bbox=(ax - 1.3, ay, ax + 1.3, ay + depth),
                         anchor=anchor)


def test_wire_over_power_glyph_is_lethal_opt_in():
    """A FOREIGN-net wire raking a power glyph (~one grid from the anchor) is a
    visual short — LETHAL when opt-in, invisible by default (byte-identical)."""
    glyph = _gnd_glyph("pwr-gnd", (50.0, 50.0))
    wire = make_wire_obstacle(uuid="w-vcc", net_name="VCC",
                              start=(46.0, 52.54), end=(54.0, 52.54))
    assert score_pool(_pool(glyph, wire)).lethal == []           # default off
    on = score_pool(_pool(glyph, wire), detect_overlay_short=True)
    assert len(on.lethal) == 1
    assert on.lethal[0].kind == ViolationKind.WIRE_OVER_POWER_GLYPH


def test_wire_over_power_glyph_same_net_exempt():
    """A same-net wire grazing its own rail glyph is legitimate — not a short."""
    glyph = _gnd_glyph("pwr-gnd", (50.0, 50.0))
    wire = make_wire_obstacle(uuid="w-gnd", net_name="GND",
                              start=(46.0, 52.54), end=(54.0, 52.54))
    assert score_pool(_pool(glyph, wire), detect_overlay_short=True).lethal == []


def test_wire_terminating_at_glyph_anchor_exempt():
    """The wire that CONNECTS to the power pin (endpoint at the glyph anchor) is the
    power connection, not a rake — excluded even if net inference can't color it."""
    glyph = _gnd_glyph("pwr-gnd", (50.0, 50.0))
    stub = make_wire_obstacle(uuid="w-stub", net_name="",
                              start=(50.0, 50.0), end=(50.0, 56.0))
    assert score_pool(_pool(glyph, stub), detect_overlay_short=True).lethal == []


def test_wire_over_power_symbol_text_region_not_lethal():
    """A wire crossing the net-name TEXT region (far from the anchor) is label
    clutter, not a glyph short — measured against the glyph region only, so it is
    NOT promoted to LETHAL."""
    glyph = _gnd_glyph("pwr-gnd", (50.0, 50.0), depth=5.5)   # tall: text extends out
    wire = make_wire_obstacle(uuid="w-vcc", net_name="VCC",
                              start=(46.0, 55.0), end=(54.0, 55.0))  # 5 mm from anchor
    assert score_pool(_pool(glyph, wire), detect_overlay_short=True).lethal == []


def test_power_glyph_on_compact_body_is_lethal_opt_in():
    """A power glyph sitting on a compact cap/IC body → LETHAL when opt-in (was the
    HARD/COSMETIC structural demotion). Default path unchanged (HARD here)."""
    body = make_body_obstacle("c4", "C4", bbox=(48.0, 48.0, 52.0, 52.0))
    glyph = _power_symbol("pwr-gnd", "GND", bbox=(49.0, 49.0, 51.5, 53.0),
                          anchor=(50.0, 53.0))
    off = score_pool(_pool(body, glyph))
    assert all(v.kind != ViolationKind.POWER_GLYPH_ON_BODY for v in off.lethal)
    on = score_pool(_pool(body, glyph), detect_overlay_short=True)
    assert any(v.kind == ViolationKind.POWER_GLYPH_ON_BODY for v in on.lethal)


def test_power_glyph_on_connector_body_not_lethal():
    """A long-thin connector body (aspect >= 5) renders pin labels inside its
    outline by design — a power glyph there stays the structural/HARD case, NOT a
    LETHAL overlay short."""
    body = make_body_obstacle("j1", "J1", bbox=(48.0, 30.0, 50.54, 60.0))  # 2.54 x 30
    glyph = _power_symbol("pwr-gnd", "GND", bbox=(48.0, 40.0, 50.54, 44.0),
                          anchor=(49.27, 44.0))
    on = score_pool(_pool(body, glyph), detect_overlay_short=True)
    assert all(v.kind != ViolationKind.POWER_GLYPH_ON_BODY for v in on.lethal)


def test_inter_net_wire_overlap_is_lethal_opt_in():
    """Two DIFFERENT-net wires drawn collinearly on top of each other read as one
    bonded wire — LETHAL when opt-in. Same-net collinear is a doubled wire (not)."""
    a = make_wire_obstacle(uuid="w-a", net_name="NET_A",
                           start=(40.0, 50.0), end=(55.0, 50.0))
    b = make_wire_obstacle(uuid="w-b", net_name="NET_B",
                           start=(50.0, 50.0), end=(60.0, 50.0))
    assert score_pool(_pool(a, b)).lethal == []                  # default off
    on = score_pool(_pool(a, b), detect_overlay_short=True)
    assert any(v.kind == ViolationKind.INTER_NET_WIRE_OVERLAP for v in on.lethal)
    # Same-net collinear overlap is a redundant doubled wire, not a short.
    b_same = make_wire_obstacle(uuid="w-b2", net_name="NET_A",
                                start=(50.0, 50.0), end=(60.0, 50.0))
    same = score_pool(_pool(a, b_same), detect_overlay_short=True)
    assert all(v.kind != ViolationKind.INTER_NET_WIRE_OVERLAP for v in same.lethal)


# ---------------------------------------------------------------------------
# 2026-06-12 eyeball-truth detectors (opt-in): glyph pierce + pin-text pile
# ---------------------------------------------------------------------------

def test_wire_through_own_glyph_body_fires_opt_in():
    """A wire that reaches the glyph anchor THROUGH the glyph body (the
    crystal_rotated GND: approach from below runs the full triangle height)
    is the pierced-glyph HARD — same-net/own-connection NOT exempt, since the
    own connection IS the offender. Off by default (byte-identical)."""
    glyph = _gnd_glyph("pwr-gnd", (50.0, 50.0))           # body spans y 50..54
    pierce = make_wire_obstacle(uuid="w-own", net_name="GND",
                                start=(50.0, 53.0), end=(50.0, 50.0))
    off = score_pool(_pool(glyph, pierce))
    assert all(v.kind != ViolationKind.WIRE_THROUGH_OWN_POWER_BODY
               for v in off.hard)
    on = score_pool(_pool(glyph, pierce), detect_glyph_pierce=True)
    assert any(v.kind == ViolationKind.WIRE_THROUGH_OWN_POWER_BODY
               for v in on.hard), [str(v) for v in on.all()]


def test_wire_touching_glyph_anchor_from_pin_side_clean():
    """The legitimate connection approaches from the PIN side: it touches the
    glyph box only at the anchor edge (~0 mm interior run) — no pierce."""
    glyph = _gnd_glyph("pwr-gnd", (50.0, 50.0))           # body spans y 50..54
    stub = make_wire_obstacle(uuid="w-own", net_name="GND",
                              start=(50.0, 46.0), end=(50.0, 50.0))
    on = score_pool(_pool(glyph, stub), detect_glyph_pierce=True)
    assert all(v.kind != ViolationKind.WIRE_THROUGH_OWN_POWER_BODY
               for v in on.hard), [str(v) for v in on.all()]


def test_foreign_wire_across_glyph_fires_pierce_too():
    """A foreign wire lying across the glyph region pierces it visually no
    matter the net — the pierce check is net-blind (the overlay-short LETHAL
    additionally fires when ITS flag is on; the two kinds are complementary).
    This wire runs through the body INTERIOR (y 52.54, mid-triangle), not the
    apex edge — so it penetrates and fires."""
    glyph = _gnd_glyph("pwr-gnd", (50.0, 50.0))
    wire = make_wire_obstacle(uuid="w-vcc", net_name="VCC",
                              start=(46.0, 52.54), end=(54.0, 52.54))
    on = score_pool(_pool(glyph, wire), detect_glyph_pierce=True)
    assert any(v.kind == ViolationKind.WIRE_THROUGH_OWN_POWER_BODY
               for v in on.hard)


def test_wire_grazing_glyph_apex_edge_is_not_a_pierce():
    """The 2026-06-12 refinement: a wire running ALONG the anchor-edge row of the
    glyph box — touching the apex while the triangle body hangs clear on the
    far side — is NOT a pierce (it over-fired ~70% of corpus hits before). The
    discriminator is penetration into the BODY direction, not raw box overlap.
    crystal_rotated's horizontal GND approach is exactly this case: the stub and
    its onward wire run across the apex (y == anchor_y) but never enter the body
    below."""
    glyph = _gnd_glyph("pwr-gnd", (50.0, 50.0))   # GND, body extends +Y (50..54)
    # Horizontal wire AT the anchor row (y == 50): spans the box width but sits
    # on the apex edge, zero penetration into the body.
    apex = make_wire_obstacle(uuid="w-apex", net_name="GND",
                              start=(46.0, 50.0), end=(54.0, 50.0))
    on = score_pool(_pool(glyph, apex), detect_glyph_pierce=True)
    assert all(v.kind != ViolationKind.WIRE_THROUGH_OWN_POWER_BODY
               for v in on.hard), [str(v) for v in on.all()]
    # Sanity: the SAME wire shifted one row into the body (y 52) DOES pierce.
    body = make_wire_obstacle(uuid="w-body", net_name="GND",
                              start=(46.0, 52.0), end=(54.0, 52.0))
    on2 = score_pool(_pool(glyph, body), detect_glyph_pierce=True)
    assert any(v.kind == ViolationKind.WIRE_THROUGH_OWN_POWER_BODY
               for v in on2.hard), [str(v) for v in on2.all()]


def test_pin_text_pile_fires_opt_in():
    """Two pin-name texts on top of each other (the four_sided QFN16 center
    mash) — SOFT when opt-in, silent by default. Same-part pairs included:
    that IS the dominant case."""
    a = make_pin_text_obstacle(uuid="pt-a", name="IO_L1",
                               bbox=(48.0, 49.0, 53.0, 50.3), anchor=(48.0, 49.6))
    b = make_pin_text_obstacle(uuid="pt-b", name="IO_R1",
                               bbox=(50.0, 49.0, 55.0, 50.3), anchor=(55.0, 49.6))
    off = score_pool(_pool(a, b))
    assert all(v.kind != ViolationKind.PIN_TEXT_OVER_PIN_TEXT for v in off.soft)
    on = score_pool(_pool(a, b), detect_pin_text_pile=True)
    assert any(v.kind == ViolationKind.PIN_TEXT_OVER_PIN_TEXT for v in on.soft)


def test_pin_text_graze_demotes_below_threshold():
    """A sub-threshold pin-text graze (adjacent fine-pitch names just kissing)
    demotes to the cosmetic graze, not SOFT — and only when the flag is on
    (off keeps the historical silent fall-through, no cosmetic drift)."""
    a = make_pin_text_obstacle(uuid="pt-a", name="IO_L1",
                               bbox=(48.0, 49.0, 50.05, 50.3), anchor=(48.0, 49.6))
    b = make_pin_text_obstacle(uuid="pt-b", name="IO_R1",
                               bbox=(49.95, 49.0, 52.0, 50.3), anchor=(52.0, 49.6))
    off = score_pool(_pool(a, b))
    assert not off.cosmetic and not off.soft
    on = score_pool(_pool(a, b), detect_pin_text_pile=True)
    assert all(v.kind != ViolationKind.PIN_TEXT_OVER_PIN_TEXT for v in on.soft)


# --- SR-181 pin-NUMBER text modeling (faithful-path only) --------------------


def _mini_sch_tree(*, names_hidden: bool, numbers_hidden: bool):
    """Minimal ``(kicad_sch …)`` sexpr with one rectangle-bodied IC-like symbol
    ('Test:IC') placed at (100,100), one pin with name 'FOO' and number '5'.
    Lets the SR-181 tests exercise the real ``build_pool_from_sch`` path without a
    corpus file."""
    import sexpdata
    S = sexpdata.Symbol
    pin_names = [S("pin_names"), [S("offset"), 1.016]]
    if names_hidden:
        pin_names.append([S("hide"), S("yes")])
    pin_numbers = [S("pin_numbers")]
    if numbers_hidden:
        pin_numbers.append([S("hide"), S("yes")])
    pin = [S("pin"), S("passive"), S("line"),
           [S("at"), -5.08, 0.0, 0.0],          # tip left of body, pointing +X inward
           [S("length"), 2.54],
           [S("name"), "FOO", [S("effects"), [S("font"), [S("size"), 1.27, 1.27]]]],
           [S("number"), "5", [S("effects"), [S("font"), [S("size"), 1.27, 1.27]]]]]
    lib_sym = [S("symbol"), "Test:IC", pin_names, pin_numbers,
               [S("rectangle"), [S("start"), -2.54, 2.54], [S("end"), 2.54, -2.54]],
               [S("symbol"), "Test:IC_1_1", pin]]
    lib_symbols = [S("lib_symbols"), lib_sym]
    placed = [S("symbol"), [S("lib_id"), "Test:IC"], [S("at"), 100.0, 100.0, 0.0],
              [S("uuid"), "sym-U1"],
              [S("property"), "Reference", "U1"],
              [S("property"), "Value", "IC"]]
    return [S("kicad_sch"), lib_symbols, placed]


def test_pin_numbers_hidden_detects_directive():
    """``_pin_numbers_hidden`` mirrors the name-hide detector: only an explicit
    ``(pin_numbers … hide)`` / ``(pin_numbers (hide yes))`` hides the pad numbers;
    absence of the directive means DEFAULT-VISIBLE."""
    from kicad_mcp.authoring.sch.obstacle_pool_parser import _pin_numbers_hidden
    import sexpdata
    S = sexpdata.Symbol
    vis = [S("symbol"), "X", [S("pin_numbers"), [S("offset"), 0]]]
    hid_yes = [S("symbol"), "X", [S("pin_numbers"), [S("hide"), S("yes")]]]
    hid_bare = [S("symbol"), "X", [S("pin_numbers"), S("hide")]]
    none = [S("symbol"), "X"]
    assert not _pin_numbers_hidden(vis)
    assert not _pin_numbers_hidden(none)   # default-visible
    assert _pin_numbers_hidden(hid_yes)
    assert _pin_numbers_hidden(hid_bare)


def test_model_pin_numbers_builds_pinnum_obstacle_only_when_opted_in():
    """SR-181: a symbol that HIDES pin names but shows pin NUMBERS (the
    Connector-as-IC placeholder) must, under the faithful ``model_pin_numbers``
    flag, register a PIN_TEXT obstacle for the visible number — so a net label
    over it can flag ``label_over_pin_text``. Default OFF ⇒ no such obstacle
    (the emission pool stays byte-identical)."""
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    tree = _mini_sch_tree(names_hidden=True, numbers_hidden=False)
    off = build_pool_from_sch(tree=tree, drop_hidden_pin_names=True, model_pin_numbers=False)
    on = build_pool_from_sch(tree=tree, drop_hidden_pin_names=True, model_pin_numbers=True)
    off_num = [o for o in off.iter_kind(Kind.PIN_TEXT) if "/pinnum/" in o.uuid]
    on_num = [o for o in on.iter_kind(Kind.PIN_TEXT) if "/pinnum/" in o.uuid]
    assert off_num == [], "default (emission) pool must NOT model pin numbers"
    assert len(on_num) == 1, f"faithful pool must model the visible pin number: {on_num}"
    assert on_num[0].name == "5"
    # name text is dropped (hidden) in both — only the number is the faithful text
    on_name = [o for o in on.iter_kind(Kind.PIN_TEXT) if "/pin/" in o.uuid]
    assert on_name == [], "hidden pin NAME must still be dropped by drop_hidden_pin_names"


def test_model_pin_numbers_skips_when_numbers_hidden():
    """If the symbol ALSO hides pin numbers, the faithful pool models nothing —
    KiCad draws no text there at all."""
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    tree = _mini_sch_tree(names_hidden=True, numbers_hidden=True)
    on = build_pool_from_sch(tree=tree, drop_hidden_pin_names=True, model_pin_numbers=True)
    assert [o for o in on.iter_kind(Kind.PIN_TEXT)] == []


def test_model_pin_numbers_skips_when_name_visible():
    """SCOPING (user decision 2026-07-05): when the pin NAME is VISIBLE, the number is
    drawn beside the name and a label grazing it is routine, not a defect — so the number
    is NOT modeled (avoids dinging clean goldens + the same-pin number×name artifact).
    Only the name PIN_TEXT is present."""
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    tree = _mini_sch_tree(names_hidden=False, numbers_hidden=False)
    on = build_pool_from_sch(tree=tree, drop_hidden_pin_names=True, model_pin_numbers=True)
    assert [o for o in on.iter_kind(Kind.PIN_TEXT) if "/pinnum/" in o.uuid] == []
    # the visible NAME text is still modeled
    assert [o for o in on.iter_kind(Kind.PIN_TEXT) if "/pin/" in o.uuid] != []


# --- SR-182 divider-as-floaters intent detector -----------------------------


def _divider_spec(*, tap="VSNS", other_a="VOUT", other_b="GND",
                  ra="R1", rb="R2", extra_tap_nodes=()):
    """A minimal series-divider spec: ``ra`` between ``other_a``↔``tap``,
    ``rb`` between ``tap``↔``other_b``. ``extra_tap_nodes`` adds more members
    to the tap net (e.g. a feedback IC pin)."""
    return {
        "parts": [{"ref": ra, "symbol": "Device:R"},
                  {"ref": rb, "symbol": "Device:R"},
                  {"ref": "U1", "symbol": "MyLib:IC"}],
        "nets": [
            {"name": other_a, "nodes": [[ra, "1"], ["U1", "10"]]},
            {"name": tap, "nodes": [[ra, "2"], [rb, "1"], *extra_tap_nodes]},
            {"name": other_b, "nodes": [[rb, "2"], ["U1", "20"]]},
        ],
    }


def _floater_pool(*net_labels):
    """Pool holding the given (name, x) net labels (all Kind.LABEL)."""
    obs = []
    for i, (name, x) in enumerate(net_labels):
        obs.append(_label(f"lab-{i}", name, (x, 10.0, x + 4.0, 11.3)))
    return _pool(*obs)


def test_divider_floaters_flags_label_connected_split_divider():
    """SR-182: a 2-R series divider whose tap net is realized by >=2 net labels
    (each leg separately labelled, no R-over-R stack) flags DIVIDER_AS_FLOATERS."""
    from kicad_mcp.authoring.sch.boundary_score import _detect_divider_floaters
    spec = _divider_spec(extra_tap_nodes=[["U1", "42"]])
    pool = _floater_pool(("VSNS", 20.0), ("VSNS", 80.0), ("VSNS", 120.0))
    vios = _detect_divider_floaters(pool, spec)
    assert len(vios) == 1
    assert vios[0].kind == ViolationKind.DIVIDER_AS_FLOATERS
    assert vios[0].tier == Tier.SOFT
    assert set(vios[0].items) == {"R1", "R2"}


def test_divider_wired_stack_not_flagged():
    """A properly drawn divider (wired junction) carries 0-1 tap labels ⇒ clean.
    Mirrors the committed goldens regulator/mosfet_gate_drive/opamp_inverter,
    which score 0 here."""
    from kicad_mcp.authoring.sch.boundary_score import _detect_divider_floaters
    spec = _divider_spec()
    assert _detect_divider_floaters(_floater_pool(), spec) == []            # 0 labels
    assert _detect_divider_floaters(_floater_pool(("VSNS", 20.0)), spec) == []  # 1 tap label


def test_divider_rail_net_excluded():
    """A tap net with many nodes is a power rail, not a divider tap — excluded
    even with several same-name labels."""
    from kicad_mcp.authoring.sch.boundary_score import _detect_divider_floaters
    spec = _divider_spec(tap="VCC",
                         extra_tap_nodes=[["U1", "1"], ["U1", "2"], ["U1", "3"]])
    pool = _floater_pool(("VCC", 20.0), ("VCC", 80.0))
    assert _detect_divider_floaters(pool, spec) == []


def test_divider_parallel_resistors_not_flagged():
    """Two resistors whose OTHER pins land on the SAME net are parallel, not a
    series divider — not a DIVIDER_AS_FLOATERS even with labels on the shared net."""
    from kicad_mcp.authoring.sch.boundary_score import _detect_divider_floaters
    spec = {
        "parts": [{"ref": "R1", "symbol": "Device:R"},
                  {"ref": "R2", "symbol": "Device:R"},
                  {"ref": "U1", "symbol": "MyLib:IC"}],
        "nets": [
            {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"], ["U1", "5"]]},
            {"name": "RAILX", "nodes": [["R1", "1"], ["R2", "2"], ["U1", "6"]]},
        ],
    }
    pool = _floater_pool(("MID", 20.0), ("MID", 80.0))
    assert _detect_divider_floaters(pool, spec) == []


# --- SR-192 S3: own-pin pad-only label exemption (measurement calibration) ----
# The plain label's invisible LABEL_CONNECTION_PAD_MM strip reaching back over
# its OWN pin's text keepout is bookkeeping over the bare stub, not glyph ink
# (104/104 pad-only + 8/8 clean render crops on interf_u —
# design/sch_gd_192_s3_padreach_analysis_2026-07-11.md). GEOMETRIC predicate
# (own-pin ∧ pad-only), never an area signature: the same phantom is 2.27 mm²
# on pin-name zones but 0.93 mm² on pin-number zones.

def _padreach_label(uuid: str, name: str, anchor, *, justify: str = "",
                    rotation_deg: int = 0, bbox) -> Obstacle:
    return Obstacle(
        uuid=uuid, kind=Kind.LABEL, name=name, anchor=anchor, bbox=bbox,
        rotation_deg=rotation_deg, mutability=Mutability.ANCHOR_LOCKED,
        justify=justify,
    )


def _lopt(score: BoundaryScore) -> list[Violation]:
    return [v for v in score.soft
            if v.kind == ViolationKind.LABEL_OVER_PIN_TEXT]


def test_own_pin_pad_only_label_contact_is_exempt():
    """The canonical interf_u BUS1 '/PC-DB7' geometry: tip-anchored label, text
    extends outward (+X, justify left), only the connection pad reaches back
    over the (trimmed) own-pin text keepout. Flagged without the exemption,
    silent with it — including the sub-threshold graze path."""
    from kicad_mcp.authoring.sch.boundary_score import _own_pin_pad_only_label_pairs

    tip = (48.26, 31.75)
    pin_text = _pin_text("U1/pin/33", "DB7", (41.347, 31.115, 48.140, 32.385))
    pin_tip = _pin_tip("U1/pintip/33", "U1", "33", tip)
    label = _padreach_label(
        "lab1", "/PC-DB7", tip, bbox=(45.720, 30.226, 55.816, 32.055))
    pool = _pool(pin_text, pin_tip, label)

    pairs = _own_pin_pad_only_label_pairs(pool)
    assert ("U1/pin/33", "lab1") in pairs
    # Without the exemption the pad-only contact scores the phantom SOFT…
    assert len(_lopt(score_pool(pool))) == 1
    # …with it the pair is skipped entirely.
    score = score_pool(pool, exempt_pin_text_label_pairs=pairs)
    assert _lopt(score) == []
    assert not [v for v in score.cosmetic if set(v.items) == {"U1/pin/33", "lab1"}]


def test_own_pin_pad_only_exempt_justify_right():
    """The post-S0 L-side mirror image: justify=right label at a left pin's
    tip, text extends −X (outward), pad reaches +X over the own pin text."""
    from kicad_mcp.authoring.sch.boundary_score import _own_pin_pad_only_label_pairs

    tip = (28.0, 31.75)
    pin_text = _pin_text("U1/pin/5", "RESET", (28.12, 31.115, 37.0, 32.385))
    pin_tip = _pin_tip("U1/pintip/5", "U1", "5", tip)
    label = _padreach_label(
        "lab1", "/PC-RST", tip, justify="right", rotation_deg=180,
        bbox=(17.904, 30.226, 30.54, 32.055))
    pool = _pool(pin_text, pin_tip, label)

    pairs = _own_pin_pad_only_label_pairs(pool)
    assert ("U1/pin/5", "lab1") in pairs
    assert _lopt(score_pool(pool, exempt_pin_text_label_pairs=pairs)) == []


def test_own_pin_real_ink_overlap_still_flagged():
    """The pre-S0 L-side wrong-direction class: tip-anchored label whose TEXT
    ZONE (justify left → +X) lies over the own pin's text. Real ink — the
    exemption must not fire."""
    from kicad_mcp.authoring.sch.boundary_score import _own_pin_pad_only_label_pairs

    tip = (28.0, 31.75)
    pin_text = _pin_text("U1/pin/5", "RESET", (28.12, 31.115, 37.0, 32.385))
    pin_tip = _pin_tip("U1/pintip/5", "U1", "5", tip)
    label = _padreach_label(
        "lab1", "/PC-RST", tip, bbox=(25.46, 30.226, 35.62, 32.055))
    pool = _pool(pin_text, pin_tip, label)

    pairs = _own_pin_pad_only_label_pairs(pool)
    assert pairs == frozenset()
    assert len(_lopt(score_pool(pool, exempt_pin_text_label_pairs=pairs))) == 1


def test_foreign_pin_pad_contact_still_flagged():
    """A FOREIGN pin's text under the pad strip stays flagged — the pad's
    resolver no-go purpose is exactly that case (own-pin scoping is
    load-bearing)."""
    from kicad_mcp.authoring.sch.boundary_score import _own_pin_pad_only_label_pairs

    tip = (48.26, 31.75)
    own_tip = _pin_tip("U1/pintip/33", "U1", "33", tip)
    # Facing IC's pin text crammed under the label's pad strip; its own tip is
    # elsewhere, so the (foreign) pair must not be exempted.
    foreign_text = _pin_text("U2/pin/1", "IN1", (45.0, 31.115, 47.5, 32.385))
    foreign_tip = _pin_tip("U2/pintip/1", "U2", "1", (40.0, 31.75))
    label = _padreach_label(
        "lab1", "/PC-DB7", tip, bbox=(45.720, 30.226, 55.816, 32.055))
    pool = _pool(own_tip, foreign_text, foreign_tip, label)

    pairs = _own_pin_pad_only_label_pairs(pool)
    assert pairs == frozenset()
    assert len(_lopt(score_pool(pool, exempt_pin_text_label_pairs=pairs))) == 1


# --- SR-1260: what the SOFT tier is actually made of --------------------------
#
# The 2026-08-28 testing kickoff (design/sch_gd_testing_kickoff_2026-08-28.md
# §A) recorded that `score_schematic` and `diagnose` disagree about the SOFT
# tier by the WHOLE tier — flasher_astable reads (0,0,13,4) from production and
# (0,0,0,4) from diagnose — and asked whether `wire_over_pin_text` at 0.06 mm²
# is a real defect or a phantom.
#
# Measured answer (design/sch_gd_1260_soft_tier_adjudication_2026-08-29.md):
# the two scorers do not disagree about a TIER, they disagree about one
# obstacle. `diagnose` passes `faithful_pin_text=True`, which implies
# `drop_hidden_pin_names`; that single flag carries the entire delta. A symbol
# with `(pin_names (hide yes))` — Device:R, Device:LED, Transistor_BJT:*,
# Connector_Generic:* — renders NO pin-name glyph, but the default pool still
# registers a PIN_TEXT keepout there, so a wire crossing blank canvas scores
# SOFT. Corpus-wide that is 672 of the 1102 SOFT (61 %), and dropping it moves
# no fixture's LETHAL or HARD slot.
#
# The two tests below pin the discriminator (it is the SYMBOL's hide flag, not
# the overlap area) so the follow-on flip has a gate, and the phantom cannot
# come back unnoticed.


def _mini_sch_tree_with_wire(*, names_hidden: bool):
    """`_mini_sch_tree` plus a wire that runs THROUGH the pin-name keepout
    without terminating at the pin — the geometry the corpus renders show
    over and over at a hidden-name part's stub."""
    import sexpdata
    S = sexpdata.Symbol
    tree = _mini_sch_tree(names_hidden=names_hidden, numbers_hidden=True)
    # Pin tip is 5.08 mm left of the body centre (100,100); the name keepout
    # sits inboard of the tip. A vertical wire at x=96.5 crosses it with both
    # endpoints well clear of the tip.
    tree.append([S("wire"),
                 [S("pts"), [S("xy"), 96.5, 90.0], [S("xy"), 96.5, 110.0]],
                 [S("uuid"), "wire-SIG-1"]])
    return tree


def test_wire_over_pin_text_is_a_phantom_when_the_symbol_hides_pin_names():
    """SR-1260: the SAME wire over the SAME pin scores SOFT or nothing depending
    on whether KiCad draws that pin's name — and the default pool models the
    name either way.

    This is the whole `score_schematic` vs `diagnose` divergence: not a
    threshold, not a tier disagreement, one obstacle that has no ink behind it.
    """
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch

    hidden = _mini_sch_tree_with_wire(names_hidden=True)
    # Default (emission) pool: the hidden name is modelled, so the wire is a SOFT.
    default_pool = build_pool_from_sch(tree=hidden)
    default_names = [o for o in default_pool.iter_kind(Kind.PIN_TEXT)
                     if "/pin/" in o.uuid]
    assert len(default_names) == 1, (
        "the default pool models a pin-name keepout for a symbol that hides "
        f"pin names: {default_names}")
    hits = [v for v in score_pool(default_pool).soft
            if v.kind == ViolationKind.WIRE_OVER_PIN_TEXT]
    assert len(hits) == 1, f"expected the phantom SOFT, got {hits}"

    # Faithful pool: KiCad draws nothing there, so neither does the scorer.
    faithful_pool = build_pool_from_sch(tree=hidden, drop_hidden_pin_names=True)
    assert [o for o in faithful_pool.iter_kind(Kind.PIN_TEXT)
            if "/pin/" in o.uuid] == []
    assert [v for v in score_pool(faithful_pool).soft
            if v.kind == ViolationKind.WIRE_OVER_PIN_TEXT] == []


def test_wire_over_pin_text_survives_when_the_pin_name_is_drawn():
    """The other half of the discriminator — and the reason the fix is NOT
    'delete the kind'. With the name VISIBLE the wire really does cross drawn
    glyphs, and the SOFT stands under BOTH pools. 274 of the corpus's 738
    `wire_over_pin_text` are of this kind: real, and worth driving down.
    """
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch

    visible = _mini_sch_tree_with_wire(names_hidden=False)
    for kwargs in ({}, {"drop_hidden_pin_names": True}):
        pool = build_pool_from_sch(tree=visible, **kwargs)
        hits = [v for v in score_pool(pool).soft
                if v.kind == ViolationKind.WIRE_OVER_PIN_TEXT]
        assert len(hits) == 1, f"{kwargs or 'default'}: expected the real SOFT, got {hits}"


def test_a_wire_crossing_a_caption_is_a_finding_not_a_graze():
    """SR-1289. A wire straight through a part's Reference/Value caption is one
    of the most visible defects on a sheet, and it could not be scored above
    COSMETIC.

    The arithmetic below is why, and it is asserted rather than described: the
    area gate is UNREACHABLE for this shape. A wire is modelled 0.1 mm thick
    and a caption box is ~1.70 mm tall, so a perpendicular crossing tops out at
    0.17 mm² against a 0.5 mm² threshold. 0 of 230 corpus wire x caption
    overlaps ever reached it.

    So the verdict is no longer read from the area. It is read from whether the
    wire's centreline SPANS the caption — the text cut in half — which is the
    thing the reader actually sees.

    SR-1802: this one is PERPENDICULAR to the reading direction, so it is a SOFT,
    not a HARD — the tier a bbox ruler can defend when the wire cuts a single
    character column. ``..._perpendicular_crossing_is_SOFT...`` below is the
    measurement; this test pins only that the pair escapes COSMETIC at all.
    """
    from kicad_mcp.authoring.sch.boundary_score import (
        DEFAULT_COSMETIC_AREA_THRESHOLD_MM2 as THRESHOLD,
    )

    _WIRE_THICKNESS_MM = 0.1          # make_wire_obstacle / the parser's wire bbox
    _CAPTION_HEIGHT_MM = 1.27 * 1.1 + 2 * 0.15   # font_h*1.1 + _PROP_PAD_MM both sides
    assert _WIRE_THICKNESS_MM * _CAPTION_HEIGHT_MM < THRESHOLD, (
        "the crossing's area is still below the gate — which is the whole "
        "reason the verdict must not be read from the area")

    caption = Obstacle(
        uuid="sym-Q1/prop/value", kind=Kind.FREE_TEXT, name="[Value] MMBT3904",
        anchor=(50.0, 50.0), bbox=(50.0, 49.15, 58.94, 50.85),
        mutability=Mutability.FULLY_MUTABLE)
    wire = make_wire_obstacle(uuid="wire-C-1", net_name="C",
                              start=(54.0, 40.0), end=(54.0, 60.0))
    score = score_pool(_pool(caption, wire),
                       detect_wire_through_caption=True)
    # SR-1870: perpendicular ⇒ the split kind ``wire_crosses_annotation_band``.
    hits = [v for v in score.all()
            if v.kind == ViolationKind.WIRE_CROSSES_ANNOTATION_BAND]
    assert len(hits) == 1, [v.kind for v in score.all()]
    assert hits[0].tier is Tier.SOFT, hits[0]
    assert "crosses annotation" in hits[0].description
    assert not score.cosmetic, [v.kind for v in score.cosmetic]


def test_a_stub_that_stops_at_a_caption_edge_is_still_only_a_graze():
    """The discriminator, and the reason the predicate is a traversal rather
    than a lowered threshold.

    Same caption, same 0.1 mm wire, same net — but the wire ENDS just inside
    the caption instead of passing through it. The reader sees a stub touching
    the text, not text cut in half. Without this test the change above would
    pass for a rule that simply promoted every wire x caption contact, which is
    exactly what lowering the area threshold would have done to all 230.
    """
    caption = Obstacle(
        uuid="sym-Q1/prop/value", kind=Kind.FREE_TEXT, name="[Value] MMBT3904",
        anchor=(50.0, 50.0), bbox=(50.0, 49.15, 58.94, 50.85),
        mutability=Mutability.FULLY_MUTABLE)
    # ends at 49.6 — inside the box (49.15..50.85), nowhere near spanning it
    wire = make_wire_obstacle(uuid="wire-C-2", net_name="C",
                              start=(54.0, 40.0), end=(54.0, 49.6))
    score = score_pool(_pool(caption, wire),
                       detect_wire_through_caption=True)
    assert not any(v.kind in (ViolationKind.LABEL_OVER_ANNOTATION,
                              ViolationKind.WIRE_CROSSES_ANNOTATION_BAND)
                   for v in score.all()), [v.description for v in score.all()]
    assert [v.kind for v in score.cosmetic] == [ViolationKind.SUB_THRESHOLD_GRAZE]


def test_a_wire_running_lengthwise_under_a_caption_also_reads_as_through():
    """The other traversal axis. A wire running the length of a caption
    obliterates it just as thoroughly as one crossing it — and under the old
    rule this was the ONLY way to reach the branch (>=5 mm of lengthwise run),
    which the issue notes is not the defect anyone actually sees. Still a HARD,
    now for the right reason."""
    caption = Obstacle(
        uuid="sym-Q1/prop/value", kind=Kind.FREE_TEXT, name="[Value] MMBT3904",
        anchor=(50.0, 50.0), bbox=(50.0, 49.15, 58.94, 50.85),
        mutability=Mutability.FULLY_MUTABLE)
    wire = make_wire_obstacle(uuid="wire-C-3", net_name="C",
                              start=(48.0, 50.0), end=(61.0, 50.0))
    score = score_pool(_pool(caption, wire),
                       detect_wire_through_caption=True)
    assert any(v.kind == ViolationKind.LABEL_OVER_ANNOTATION
               for v in score.all()), [v.kind for v in score.all()]


def test_a_wire_beside_a_caption_is_not_a_violation_at_all():
    """The null control. The predicate must not fire on a wire whose centreline
    misses the caption — otherwise 'traversal' would be measuring bbox
    adjacency rather than ink."""
    caption = Obstacle(
        uuid="sym-Q1/prop/value", kind=Kind.FREE_TEXT, name="[Value] MMBT3904",
        anchor=(50.0, 50.0), bbox=(50.0, 49.15, 58.94, 50.85),
        mutability=Mutability.FULLY_MUTABLE)
    wire = make_wire_obstacle(uuid="wire-C-4", net_name="C",
                              start=(70.0, 40.0), end=(70.0, 60.0))
    score = score_pool(_pool(caption, wire),
                       detect_wire_through_caption=True)
    # list(): `all()` is a generator, and a generator is always truthy — the
    # bare `not score.all()` would have passed for ANY result.
    assert not list(score.all()), [v.description for v in score.all()]


def test_the_promotion_is_OPT_IN_so_no_existing_score_moves():
    """SR-1289 ships default-OFF, and this pins why.

    The predicate is right, but promoting COSMETIC -> HARD moves every gate
    that counts the kind. Measured with it default-ON over the affected set:
    **12 gates fail** — ratchets, ceilings, gold-regression and lever gates,
    e.g. ``test_sch_gd_does_not_regress_toward_gold[bq25622_charger]``,
    ``test_annotation_over_annotation_kind_under_ceiling[signal_bus_crossing]``,
    ``test_exp_g_wire_over_pin_text_ratchet[crystal_rotated]``.

    None of those is evidence the scoring is wrong — every one is a frozen
    number taken under the old mis-pricing. But re-recording twelve gates is a
    measured re-baseline lane of its own, not a rider on the modelling fix.
    This is the same call SR-1197 made for its T-junction pass and SR-984 for
    ``detect_text_eclipse``.

    So: the default must stay OFF, and the identical pool must score the
    crossing as a graze without the flag and a HARD with it.
    """
    caption = Obstacle(
        uuid="sym-Q1/prop/value", kind=Kind.FREE_TEXT, name="[Value] MMBT3904",
        anchor=(50.0, 50.0), bbox=(50.0, 49.15, 58.94, 50.85),
        mutability=Mutability.FULLY_MUTABLE)
    wire = make_wire_obstacle(uuid="wire-C-9", net_name="C",
                              start=(54.0, 40.0), end=(54.0, 60.0))
    off = score_pool(_pool(caption, wire))
    # SR-1870: the flag's promotion now lands on either caption kind, so the
    # OPT-IN control has to deny BOTH — otherwise a rename would read as "the
    # default stopped promoting" and the test would pass vacuously.
    _CAPTION_KINDS = (ViolationKind.LABEL_OVER_ANNOTATION,
                      ViolationKind.WIRE_CROSSES_ANNOTATION_BAND)
    assert not any(v.kind in _CAPTION_KINDS
                   for v in off.all()), "default must not promote"
    assert [v.kind for v in off.cosmetic] == [ViolationKind.SUB_THRESHOLD_GRAZE]

    on = score_pool(_pool(caption, wire), detect_wire_through_caption=True)
    assert any(v.kind in _CAPTION_KINDS for v in on.all())


# --- SR-1802: the caption ruler measured against the DRAWN INK -----------------
#
# Every fixture below is one of the 48 findings the ruler reported on the 101
# routine goldens, with its real geometry, and its verdict is the SVG-ink oracle's
# (``design/data/sch_gd_1802/hard_label_over_annotation_verdicts.csv``, method and
# positive control in ``COLUMNS.txt``): 30 PHANTOM (zero shared ink, 0.075-3.87 mm
# of clearance), 7 BORDERLINE (zero ink, under half a pixel at 300 dpi) and 11
# REAL. Each test carries the measured ink area and pen clearance so a future
# reader can re-derive the verdict instead of trusting the name.


def test_a_wire_inside_a_text_box_FRAME_is_measured_on_its_header_ink():
    """SR-1802 fix 1: the wire branch reads ``ink_bbox``, as SR-1560's ink branch does.

    ``signal_bus_crossing``'s ``mcu`` subsystem title is a ``(text_box …)``: the
    registered bbox is the whole bordered frame, 102.68 → 127.44 mm, while the only
    ink in it is the header block ending at 108.28. The wire sits at x = 114.30 —
    **3.87 mm of clear air**, measured 0.00000 mm² of shared ink — and the ruler
    called it "crosses 100% of it". It was the worst phantom in the census, and the
    one the issue body's "escaped into the subsystem title banner" reading came from.
    """
    frame = Obstacle(
        uuid="tb/0", kind=Kind.FREE_TEXT, name="mcu",
        anchor=(102.68, 87.67), bbox=(102.68, 87.67, 127.444, 92.67),
        ink_bbox=(102.68, 87.67, 108.28, 91.17),
        mutability=Mutability.FULLY_MUTABLE)
    wire = make_wire_obstacle(uuid="wire-BUS-1", net_name="BUS0",
                              start=(114.3, 86.36), end=(114.3, 93.98))
    score = score_pool(_pool(frame, wire), detect_wire_through_caption=True)
    assert not [v for v in score.all()
                if v.kind in (ViolationKind.LABEL_OVER_ANNOTATION,
                              ViolationKind.WIRE_CROSSES_ANNOTATION_BAND)], (
        [v.description for v in score.all()])

    # The control: the SAME pool with the ink frame unrecorded is the old verdict,
    # so this test cannot pass for a pool that simply stopped generating the pair.
    # (SR-1870: the wire is perpendicular to the header, so the old verdict now
    # carries the split kind — the point of the control is that it FIRES.)
    blind = Obstacle(**{**frame.__dict__, "ink_bbox": None})
    assert [v.kind for v in score_pool(_pool(blind, wire),
                                       detect_wire_through_caption=True).all()] == [
        ViolationKind.WIRE_CROSSES_ANNOTATION_BAND]


def test_a_wire_in_a_captions_leading_side_bearing_is_not_drawn_through_it():
    """SR-1802 fix 2: the traversal runs on the DRAWN GLYPH BAND, not the keepout.

    ``adp5052``'s ``[Reference] R2``. A symbol field's scored box is
    ``n·0.85·font + 0.3`` wide, and KiCad starts inking 0.56 mm inside its left
    edge; a vertical wire hugging R2's pin lands in that blank margin. The
    centreline IS inside the keepout — asserted below, because that is the whole
    reason the old ruler fired — at 6 % across it, and the oracle measured
    0.00000 mm² of ink with +0.2611 mm of pen clearance. This shape was 21 of the
    30 phantoms; SR-1705's lesson, that a keep-out box is not ink, verbatim.
    """
    from kicad_mcp.authoring.sch.label_geometry import glyph_ink_bbox

    KEEPOUT = (98.91, 141.8515, 101.369, 143.5485)
    band = glyph_ink_bbox((99.06, 142.7), n_chars=len("R2"), font_mm=1.27,
                          rotation_deg=0)
    caption = Obstacle(
        uuid="sym-R2/prop/reference", kind=Kind.FREE_TEXT, name="[Reference] R2",
        anchor=(99.06, 142.7), bbox=KEEPOUT, rotation_deg=0,
        glyph_ink_bbox=(max(band[0], KEEPOUT[0]), max(band[1], KEEPOUT[1]),
                        min(band[2], KEEPOUT[2]), min(band[3], KEEPOUT[3])),
        mutability=Mutability.FULLY_MUTABLE)
    wire = make_wire_obstacle(uuid="wire-FB-1", net_name="FB1",
                              start=(99.06, 140.97), end=(99.06, 143.51))
    assert KEEPOUT[0] <= 99.06 <= KEEPOUT[2], "the wire must be inside the KEEPOUT"
    assert caption.glyph_ink_bbox[0] > 99.06, (
        "and outside the glyph band — 0.33 mm of side bearing is the gap the "
        f"oracle measured: {caption.glyph_ink_bbox}")
    score = score_pool(_pool(caption, wire), detect_wire_through_caption=True)
    assert not [v for v in score.all()
                if v.kind in (ViolationKind.LABEL_OVER_ANNOTATION,
                              ViolationKind.WIRE_CROSSES_ANNOTATION_BAND)], (
        [v.description for v in score.all()])

    # SR-1870: the wire is perpendicular to the field's reading axis, so the
    # blind control's old verdict carries the split kind.
    blind = Obstacle(**{**caption.__dict__, "glyph_ink_bbox": None})
    assert [v.kind for v in score_pool(_pool(blind, wire),
                                       detect_wire_through_caption=True).all()] == [
        ViolationKind.WIRE_CROSSES_ANNOTATION_BAND]


def test_a_wire_running_parallel_below_a_caption_does_not_traverse_it():
    """SR-1802 fix 3: the ACROSS test — the centreline must be WITHIN the band.

    ``back_to_back_fet``'s ``[Value] 50``, and the defect that made
    ``_wire_caption_traversal`` disagree with its own docstring. The traversal
    fraction is measured along the wire's OWN axis, so a HORIZONTAL wire running
    parallel 0.23 mm UNDER a horizontal caption "crosses 98 %" of it — it runs the
    length of the text without touching a glyph. Oracle: 0.00000 mm², +0.2007 mm
    clearance. Five of the 101 goldens carried exactly this, all at
    ``across_frac_box`` 0.977.

    The two asserts are the discriminator: 0.98 on the keepout, 0.0 on the band.
    """
    from kicad_mcp.authoring.sch.caption_ruler import _wire_caption_traversal
    from kicad_mcp.authoring.sch.label_geometry import glyph_ink_bbox

    KEEPOUT = (159.87, 122.8015, 162.329, 124.4985)
    band = glyph_ink_bbox((160.02, 123.65), n_chars=len("50"), font_mm=1.27,
                          rotation_deg=0)
    band = (max(band[0], KEEPOUT[0]), max(band[1], KEEPOUT[1]),
            min(band[2], KEEPOUT[2]), min(band[3], KEEPOUT[3]))
    wire_bbox = (160.02, 124.41, 165.1, 124.51)      # centreline y = 124.46
    assert _wire_caption_traversal(wire_bbox, KEEPOUT) > 0.9, (
        "on the keepout the parallel wire reads as a strike-through — the bug")
    assert _wire_caption_traversal(wire_bbox, band) == 0.0, (
        f"on the drawn band it is beside the glyphs: band={band}")

    caption = Obstacle(
        uuid="sym-R5/prop/value", kind=Kind.FREE_TEXT, name="[Value] 50",
        anchor=(160.02, 123.65), bbox=KEEPOUT, rotation_deg=0,
        glyph_ink_bbox=band, mutability=Mutability.FULLY_MUTABLE)
    wire = make_wire_obstacle(uuid="wire-G-1", net_name="G",
                              start=(160.02, 124.46), end=(165.1, 124.46))
    score = score_pool(_pool(caption, wire), detect_wire_through_caption=True)
    assert not [v for v in score.all()
                if v.kind == ViolationKind.LABEL_OVER_ANNOTATION], (
        [v.description for v in score.all()])


def test_only_a_strike_through_is_HARD_a_perpendicular_crossing_is_SOFT():
    """SR-1802 fix 4: the unconditional HARD bypass, and why it had to go.

    The traversal promoted to HARD *before* the area gate — deliberately, since
    the gate is unreachable — which meant nothing downstream could demote a false
    positive. Measured against the ink oracle, the predicate's precision depends
    entirely on the wire's direction relative to the reading axis:

      * ALONG it (a strike-through, a clean line through "10uF"): **4 of 4** carry
        real ink, 0.120-0.147 mm². The bbox ruler is exact here — a wire inside the
        glyph band running the length of the text crosses every character.
      * ACROSS it (one character column): **7 of 18**. Whether that column holds a
        stem or the whitespace beside it is sub-glyph detail a bbox cannot resolve.

    So HARD is reserved for the strike-through and the perpendicular crossing
    reports SOFT. Both fixtures below are oracle-REAL; the tiers differ because
    what the *ruler* can prove differs.
    """
    from kicad_mcp.authoring.sch.label_geometry import glyph_ink_bbox

    def _caption(uuid, name, anchor, keepout, rot, justify_h="left"):
        b = glyph_ink_bbox(anchor, n_chars=len(name.split("] ")[1]), font_mm=1.27,
                           rotation_deg=rot, justify_h=justify_h)
        return Obstacle(
            uuid=uuid, kind=Kind.FREE_TEXT, name=name, anchor=anchor,
            bbox=keepout, rotation_deg=rot,
            glyph_ink_bbox=(max(b[0], keepout[0]), max(b[1], keepout[1]),
                            min(b[2], keepout[2]), min(b[3], keepout[3])),
            mutability=Mutability.FULLY_MUTABLE)

    # instrumentation_amp: a horizontal wire through a horizontal "10k" at
    # y = 123.19, dead centre of the glyph band. ink 0.12437 mm², clearance -0.1524.
    strike = _caption("sym-R4/prop/value", "[Value] 10k", (151.94, 123.19),
                      (148.5515, 122.3415, 152.09, 124.0385), 180)
    along = make_wire_obstacle(uuid="wire-REF-1", net_name="REF",
                               start=(130.81, 123.19), end=(153.67, 123.19))
    scored = score_pool(_pool(strike, along),
                        detect_wire_through_caption=True).all()
    hits = [v for v in scored if v.kind == ViolationKind.LABEL_OVER_ANNOTATION]
    assert [v.tier for v in hits] == [Tier.HARD], [str(v) for v in hits]
    assert "drawn THROUGH" in hits[0].description
    # SR-1870: the strike-through KEEPS ``label_over_annotation`` — it is the half
    # of the old kind that is a genuine readability failure, and the half the
    # legibility floor ratchets toward zero.
    assert not [v for v in scored
                if v.kind == ViolationKind.WIRE_CROSSES_ANNOTATION_BAND], \
        [str(v) for v in scored]

    # mcu_dec_bank: a vertical wire across a horizontal "100nF" at x = 124.46.
    # ink 0.12262 mm², clearance -0.1497 — REAL, but indistinguishable from the
    # 11 zero-ink crossings of the same shape, so the tier the ruler may claim is
    # SOFT.
    nicked = _caption("sym-C7/prop/value", "[Value] 100nF", (127.048, 118.11),
                      (121.5005, 117.2615, 127.198, 118.9585), 0,
                      justify_h="right")   # the field reads leftward from its anchor
    across = make_wire_obstacle(uuid="wire-3V3-1", net_name="+3V3",
                                start=(124.46, 92.71), end=(124.46, 121.92))
    scored = score_pool(_pool(nicked, across),
                        detect_wire_through_caption=True).all()
    # SR-1870: the perpendicular crossing is its OWN kind. Same SOFT tier SR-1802
    # gave it — the lex does not move — but the kind name is what
    # ``legibility_floor``'s LEGIBILITY_KINDS / RESCUE_KINDS key on, and while
    # one name covered both defects this benign graze entered a hard-tier floor
    # ratcheted at zero (4 fixtures) and the emission-deciding rescue ladder.
    hits = [v for v in scored
            if v.kind == ViolationKind.WIRE_CROSSES_ANNOTATION_BAND]
    assert [v.tier for v in hits] == [Tier.SOFT], [str(v) for v in hits]
    assert "at right angles" in hits[0].description
    assert not [v for v in scored
                if v.kind == ViolationKind.LABEL_OVER_ANNOTATION], \
        [str(v) for v in scored]


def test_the_residual_inter_glyph_phantom_is_SOFT_not_HARD():
    """The residual this fix does NOT remove, pinned so it stays visible.

    ``bq25622``'s ``[Value] 10k``: the wire crosses the glyph band at 66 % of its
    width and lands in the whitespace between '0' and 'k'. Oracle: 0.00000 mm²,
    +0.0746 mm of clearance — a PHANTOM. No bbox-resolution test separates it from
    the seven REAL crossings of the same shape (see the tier note in
    ``caption_ruler``), so three such phantoms plus six BORDERLINEs survive as
    SOFT. Removing them needs glyph geometry, not a threshold. What this asserts
    is that none of them can reach HARD.
    """
    from kicad_mcp.authoring.sch.label_geometry import glyph_ink_bbox

    KEEPOUT = (174.2055, 113.4515, 177.744, 115.1485)
    b = glyph_ink_bbox((177.594, 114.3), n_chars=len("10k"), font_mm=1.27,
                       rotation_deg=180)
    caption = Obstacle(
        uuid="sym-R7/prop/value", kind=Kind.FREE_TEXT, name="[Value] 10k",
        anchor=(177.594, 114.3), bbox=KEEPOUT, rotation_deg=180,
        glyph_ink_bbox=(max(b[0], KEEPOUT[0]), max(b[1], KEEPOUT[1]),
                        min(b[2], KEEPOUT[2]), min(b[3], KEEPOUT[3])),
        mutability=Mutability.FULLY_MUTABLE)
    wire = make_wire_obstacle(uuid="wire-VSET-1", net_name="VSET",
                              start=(176.53, 104.14), end=(176.53, 119.38))
    scored = score_pool(_pool(caption, wire),
                        detect_wire_through_caption=True).all()
    # SR-1870: a phantom of this shape is perpendicular, so it lands on the split
    # kind — and must NOT reach ``label_over_annotation``, which is now the
    # strike-through-only kind the floor ratchets.
    hits = [v for v in scored
            if v.kind == ViolationKind.WIRE_CROSSES_ANNOTATION_BAND]
    assert [v.tier for v in hits] == [Tier.SOFT], [str(v) for v in hits]
    assert not [v for v in scored
                if v.kind == ViolationKind.LABEL_OVER_ANNOTATION], \
        [str(v) for v in scored]


def test_the_parser_records_a_glyph_band_inside_every_caption_keepout():
    """The wiring: ``build_pool_from_sch`` is what puts the band on the obstacle,
    and it must always be a SUBSET of the keepout.

    The subset property is what makes the substitution safe on the ACROSS test —
    a band that could escape its keepout would let the ruler fire where the old
    one did not. (It is not a blanket guarantee for the traversal FRACTION, whose
    denominator shrinks with the band; ``timer_555_pwm``'s ``NE555`` is the one
    corpus finding that appeared for that reason, oracle BORDERLINE, and it
    reports SOFT.)
    """
    import sexpdata

    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch

    S = sexpdata.Symbol
    tree = _mini_sch_tree(names_hidden=True, numbers_hidden=True)
    # `_mini_sch_tree`'s properties carry no `(at …)`, which the parser skips.
    # Give them one each, at both reading directions, so the band is exercised
    # on a horizontal field and a vertical one.
    placed = next(n for n in tree
                  if isinstance(n, list) and n and n[0] == S("symbol")
                  and any(isinstance(c, list) and c and c[0] == S("lib_id")
                          for c in n))
    for child in placed:
        if isinstance(child, list) and child and child[0] == S("property"):
            rot = 0.0 if child[1] == "Reference" else 90.0
            child.append([S("at"), 103.0, 96.0, rot])
            child.append([S("effects"), [S("font"), [S("size"), 1.27, 1.27]],
                          [S("justify"), S("left")]])

    pool = build_pool_from_sch(tree=tree)
    captions = [o for o in pool.iter_kind(Kind.FREE_TEXT) if "/prop/" in o.uuid]
    assert len(captions) == 2, [o.name for o in captions]
    assert {o.rotation_deg for o in captions} == {0, 90}, captions
    for ob in captions:
        band, box = ob.glyph_ink_bbox, ob.bbox
        assert band is not None, ob.name
        assert band[0] >= box[0] and band[1] >= box[1], (ob.name, band, box)
        assert band[2] <= box[2] and band[3] <= box[3], (ob.name, band, box)
        assert band[2] > band[0] and band[3] > band[1], (ob.name, band)


# --- SR-1429: dense_anchor_cluster must track SPACING, not cluster aspect ------


def _stacked_column_pool(pitch_mm: float, *, glyph_h: float = 4.0, n: int = 4):
    """``n`` same-net power symbols in a column at ``pitch_mm``.

    Literally the case `_escalate_stacked_annotations`' own comment names as the
    bad one ("4 +3V3 symbols at SAME x, different y"), with the glyph height
    fixed so that pitch alone decides whether the glyphs touch.
    """
    from kicad_mcp.authoring.sch.obstacle_pool import ObstaclePool
    pool = ObstaclePool()
    for i in range(n):
        y = 100.0 + i * pitch_mm
        pool.add(Obstacle(
            uuid=f"pwr-{i}", kind=Kind.POWER_SYMBOL, name="+3V3",
            anchor=(50.0, y), bbox=(48.7, y, 51.3, y + glyph_h),
            mutability=Mutability.RIGID,
        ))
    return pool


def _dense_anchor_count(pool) -> int:
    from kicad_mcp.authoring.sch.boundary_score import (
        _escalate_stacked_annotations,
    )
    score = BoundaryScore()
    _escalate_stacked_annotations(pool, score)
    return sum(1 for v in score.all()
               if v.kind is ViolationKind.DENSE_ANCHOR_CLUSTER)


def test_dense_anchor_cluster_fires_when_glyphs_actually_overlap():
    """A pile is a pile — negative gap must stay HARD."""
    assert _dense_anchor_count(_stacked_column_pool(2.0)) == 1   # gap -2.0
    assert _dense_anchor_count(_stacked_column_pool(3.0)) == 1   # gap -1.0
    assert _dense_anchor_count(_stacked_column_pool(4.0)) == 1   # gap  0.0


def test_dense_anchor_cluster_is_clean_when_the_glyphs_are_separated():
    """Well-spaced rows and columns are how you label a decap bank or a
    multi-pin rail. Before SR-1429 every one of these fired."""
    assert _dense_anchor_count(_stacked_column_pool(5.08)) == 0  # gap +1.08
    assert _dense_anchor_count(_stacked_column_pool(8.0)) == 0   # gap +4.0


def test_dense_anchor_cluster_response_is_not_flat():
    """THE regression guard. SR-1429's defect was not a wrong threshold — it was
    that the detector was insensitive to spacing altogether: it fired
    identically at 2 mm pitch (glyphs overlapping by 2 mm) and at 8 mm pitch
    (4 mm of clear air). Assert the curve actually turns over, so nobody can
    re-flatten it without a red.
    """
    from kicad_mcp.authoring.sch.boundary_score import _STACKED_MIN_GAP_MM
    glyph_h = 4.0
    verdicts = {
        pitch: _dense_anchor_count(_stacked_column_pool(pitch, glyph_h=glyph_h))
        for pitch in (2.0, 3.0, 4.0, 5.08, 8.0)
    }
    assert any(v for v in verdicts.values()), verdicts
    assert not all(v for v in verdicts.values()), verdicts
    # …and it turns over exactly at the declared gap, not somewhere else.
    edge = glyph_h + _STACKED_MIN_GAP_MM
    assert _dense_anchor_count(_stacked_column_pool(edge - 0.1)) == 1
    assert _dense_anchor_count(_stacked_column_pool(edge + 0.1)) == 0


def test_dense_anchor_cluster_tolerates_the_pin_pitch_case():
    """`tps65263` labels four VIN pins one label per pin, at the 2.54 mm pin
    pitch of the symbol — the tightest legitimate cluster in either corpus. Its
    1.82 mm-tall label glyphs leave +0.72 mm of air and render legibly, so the
    calibration has to clear it."""
    assert _dense_anchor_count(
        _stacked_column_pool(2.54, glyph_h=1.82, n=4)) == 0
