"""Escalations over the raw overlaps: stacked annotations, cluster-bbox overlap, cross-cluster
wires, dense wire clusters and the crossing / cosmetic-graze verdicts.

Split out of :mod:`boundary_score` (SR-1978); re-exported there.
"""
from __future__ import annotations

from collections.abc import Iterator

from .boundary_score_model import (
    _LABEL_KINDS,
    BoundaryScore,
    Tier,
    Violation,
    ViolationKind,
    _wire_endpoints,
)
from .cross_cluster import (
    CROSS_CLUSTER_SHORT_MM,
    is_short_clean_crossing,
    on_motif_drawing,
)
from .obstacle_pool import Kind, Obstacle, ObstaclePool
from .stacked_gap import _STACKED_MIN_GAP_MM, _STACKED_NARROW_AXIS_MM
from .stacked_gap import line_cluster_min_gap as _line_cluster_min_gap

# Density thresholds for the wire-overlap escalation pass. A single
# inter_net_wire_crossing or label_over_foreign_wire SOFT is just
# "visually busy"; N+ within a small radius is a real readability
# failure that should escalate to HARD.
#
# Calibrated against the adjacent_subsystems_share_nets fixture
# 2026-05-19 — sensor_block has ~5 crossings within ~12 mm of each
# other (the user-flagged tangle). Threshold 4 crossings within
# 10 mm catches that without firing on isolated single-crossings
# that the user accepts as visual noise.
_EXCESSIVE_WIRE_OVERLAP_RADIUS_MM = 10.0
_EXCESSIVE_WIRE_OVERLAP_COUNT = 4


# Density thresholds for the same-net anchor-stacking check. The
# screenshot case (C1-C4 +3V3 power_symbols on long_pin_ic_with_neighbors)
# has 4 same-net anchors within ~22 mm. Threshold 3 within 15 mm
# catches that; tighter values would miss the user's case, looser
# values would false-fire on legitimately-grouped decoupling pairs.
_DENSE_ANCHOR_CLUSTER_RADIUS_MM = 15.0
_DENSE_ANCHOR_CLUSTER_COUNT = 3


def _escalate_stacked_annotations(
    pool: ObstaclePool, score: "BoundaryScore",
) -> None:
    """Detect N+ same-net same-kind label/power-symbol anchors
    clustered within :data:`_DENSE_ANCHOR_CLUSTER_RADIUS_MM`.

    Why a separate pass from :func:`_escalate_dense_wire_clusters`:
    that one operates on already-classified VIOLATIONS (bbox
    overlaps). This one operates on raw OBSTACLES because the bbox
    model underestimates rendered glyph extent — same-net power
    symbols anchored 2 mm apart visually stack even though their
    bboxes are technically separate.

    Greedy single-pass clustering, same O(N²) as the wire pass.
    Cheap enough for solar_charger-scale pools.
    """
    import math

    # Group obstacles by (kind, name). Power symbols and labels of
    # the same net stacking is the visual mess; obstacles of different
    # kinds or nets don't share the same anchor coord by accident.
    by_key: dict[tuple[Kind, str], list[Obstacle]] = {}
    for ob in pool.iter_obstacles():
        if ob.kind not in (Kind.POWER_SYMBOL, *_LABEL_KINDS):
            continue
        by_key.setdefault((ob.kind, ob.name), []).append(ob)

    radius_sq = _DENSE_ANCHOR_CLUSTER_RADIUS_MM ** 2
    for (kind, name), items in by_key.items():
        if len(items) < _DENSE_ANCHOR_CLUSTER_COUNT:
            continue
        # Union-find by pairwise proximity. Chain-like patterns (4
        # items in a column where adjacent pairs are within R but
        # the endpoints aren't) need transitive closure to register
        # as one cluster.
        parent = list(range(len(items)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i in range(len(items)):
            ax, ay = items[i].anchor
            for j in range(i + 1, len(items)):
                ox, oy = items[j].anchor
                if (ax - ox) ** 2 + (ay - oy) ** 2 <= radius_sq:
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[ri] = rj

        groups: dict[int, list[Obstacle]] = {}
        for i, ob in enumerate(items):
            groups.setdefault(find(i), []).append(ob)

        for cluster in groups.values():
            if len(cluster) < _DENSE_ANCHOR_CLUSTER_COUNT:
                continue
            cx = sum(o.anchor[0] for o in cluster) / len(cluster)
            cy = sum(o.anchor[1] for o in cluster) / len(cluster)
            # Distinguish "stacked in a line" (real visual mess) from
            # "spread around a chip" (intentional shared-net clustering
            # the hand-wired references demonstrate). The bad case
            # (long_pin_ic_with_neighbors: 4 +3V3 symbols at SAME x,
            # different y) has a cluster bbox whose narrower axis is
            # ≤ 1 mm. The good case (3 GND symbols below adjacent
            # decoupling caps) spreads the anchors across both axes
            # by ≥ ~5 mm. User flagged this 2026-05-20 after
            # hand-wired bq25622_charger + dual_ldo_power_tree fired
            # spurious HARDs on legitimate cap-clustering layouts.
            xs = [o.anchor[0] for o in cluster]
            ys = [o.anchor[1] for o in cluster]
            cluster_w = max(xs) - min(xs)
            cluster_h = max(ys) - min(ys)
            if min(cluster_w, cluster_h) > _STACKED_NARROW_AXIS_MM:
                # Spread cluster — anchors are spaced in both axes,
                # so the user has visually distributed them. Not
                # the "glyphs piled on top of each other" failure.
                continue
            # SR-1429: the axis test above says the cluster is a LINE. It does not
            # say the glyphs on that line TOUCH, and until now nothing did — see
            # ``stacked_gap`` for the flat-response bug and the calibration.
            if _line_cluster_min_gap(cluster, cluster_w, cluster_h) \
                    >= _STACKED_MIN_GAP_MM:
                continue
            score.append(Violation(
                tier=Tier.HARD,
                kind=ViolationKind.DENSE_ANCHOR_CLUSTER,
                items=tuple(o.uuid for o in cluster),
                overlap_area_mm2=0.0,
                location=(round(cx, 3), round(cy, 3)),
                description=(
                    f"{len(cluster)} {kind.value} '{name}' anchors "
                    f"chain-clustered within "
                    f"{_DENSE_ANCHOR_CLUSTER_RADIUS_MM:.0f} mm of "
                    f"({cx:.1f}, {cy:.1f}) — visually stacked "
                    f"(cluster {cluster_w:.1f}×{cluster_h:.1f} mm)"
                ),
            ))


def _point_in_bbox(
    p: tuple[float, float], bbox: tuple[float, float, float, float],
    *, tol: float = 0.5,
) -> bool:
    """True if ``p`` lies inside ``bbox`` (with ``tol`` mm slack on
    each side). Slack lets wire endpoints anchored on a cluster's
    perimeter pin coord count as 'inside' the cluster even if the
    rectangle was emitted a hair tighter than the pin tip."""
    x0, y0, x1, y1 = bbox
    return (x0 - tol <= p[0] <= x1 + tol) and (y0 - tol <= p[1] <= y1 + tol)


def _detect_cluster_bbox_overlap(pool: ObstaclePool) -> Iterator[Violation]:
    """HARD: two cluster (subsystem) region rectangles overlap.

    Each cluster's rectangle is supposed to delimit "the visual zone
    that belongs to this subsystem". When two rectangles spatially
    overlap, the reader can't tell which parts belong to which
    cluster — every part inside the intersection is ambiguous. The
    placer's shelf-pack puts a ``CLUSTER_GAP_MM`` (18 mm) gap
    between clusters, but the autoplacer is free to move parts
    within a cluster, and a refinement that grows the bbox can spill
    into the next cluster. Without this kind, the optimizer's
    accept gate (``lex_tuple`` non-increase) treats the spill as
    invisible.
    """
    regions = list(pool.iter_kind(Kind.SUBSYSTEM_REGION))
    if len(regions) < 2:
        return
    for i, a in enumerate(regions):
        ax0, ay0, ax1, ay1 = a.bbox
        for b in regions[i + 1:]:
            bx0, by0, bx1, by1 = b.bbox
            ox = min(ax1, bx1) - max(ax0, bx0)
            oy = min(ay1, by1) - max(ay0, by0)
            if ox <= 0 or oy <= 0:
                continue
            cx = (max(ax0, bx0) + min(ax1, bx1)) / 2.0
            cy = (max(ay0, by0) + min(ay1, by1)) / 2.0
            yield Violation(
                tier=Tier.HARD,
                kind=ViolationKind.CLUSTER_BBOX_OVERLAP,
                items=(a.uuid, b.uuid),
                overlap_area_mm2=ox * oy,
                location=(cx, cy),
                description=(
                    f"cluster '{a.name}' bbox overlaps cluster "
                    f"'{b.name}' bbox by {ox:.1f} × {oy:.1f} mm"
                ),
            )


# The short-clean-crossing threshold + acceptability predicate now live in the
# shared ``cross_cluster`` module (Step 3 unification) so the classifier and this
# scorer apply the SAME rule. Alias kept for any external reference.
_CROSS_CLUSTER_SHORT_MM = CROSS_CLUSTER_SHORT_MM


def _detect_cross_cluster_wires(pool: ObstaclePool) -> Iterator[Violation]:
    """HARD: a wire's two endpoints lie in different cluster regions
    (or one in a cluster + one outside).

    Architectural rule (per the cluster-perimeter-port design):
    inter-cluster connections must be net labels — NOT drawn wires.
    A wire crossing a cluster boundary indicates the topology-aware
    label classifier failed to demote the net, OR the cluster
    placement put two parts that should be in the same cluster into
    different ones.

    Same-cluster wires (both endpoints inside the same region) and
    wires entirely outside any cluster (both endpoints in no region)
    do NOT fire. Only crossings.

    Skips wires whose endpoints both sit on a power_symbol anchor —
    those are part of a power net (rail / GND) and KiCad's power
    propagation handles the cross-cluster delivery via the symbol's
    name. Drawn power-net wires within a cluster are still fine.
    """
    regions = list(pool.iter_kind(Kind.SUBSYSTEM_REGION))
    if len(regions) < 2:
        return  # only flag when there's a cluster topology to cross
    bodies = list(pool.iter_kind(Kind.BODY))
    for wire in pool.iter_kind(Kind.WIRE_SEGMENT):
        endpoints = _wire_endpoints(wire)
        if endpoints is None:
            continue
        a, b = endpoints
        a_regions = [r for r in regions if _point_in_bbox(a, r.bbox)]
        b_regions = [r for r in regions if _point_in_bbox(b, r.bbox)]
        # Same region (or both outside any region) → not cross-cluster.
        if a_regions and b_regions:
            same = {r.uuid for r in a_regions} & {r.uuid for r in b_regions}
            if same:
                continue
        if not a_regions and not b_regions:
            continue  # outside all clusters — sheet-level wiring
        # One endpoint in a cluster + one outside, OR endpoints in
        # different clusters. Either way the wire crosses a boundary.
        #
        # Exemption: labels are the tool for cluster-SCALE routing, but a
        # design simple enough — a SHORT, CLEAN crossing that just hops the
        # gap between adjacent clusters — may draw the wire, and that's the
        # correct human layout (e.g. a 4-bit bus between two adjacent SOIC
        # clusters). Only LONG or body-crossing inter-cluster wires (the
        # ones that sprawl across the sheet and genuinely confuse) stay
        # HARD. See project-cross-cluster-wire-simple-designs. The predicate is
        # shared with cluster_topology.classify_nets (Step 3 unification) so the
        # classifier and scorer can't disagree on what's acceptable.
        if is_short_clean_crossing(a, b, [bd.bbox for bd in bodies]):
            continue
        # SR-3431: a wire a recognised motif drew (the crystal's run to the OSC
        # pins, a divider's tap) is that motif's standard form, not a
        # cluster-scale connection — the classifier already leaves motif nets
        # wired, so the scorer may not charge them for it.
        if on_motif_drawing(a, b, getattr(pool, "motif_segments", ())):
            continue
        a_names = ",".join(r.name for r in a_regions) or "(none)"
        b_names = ",".join(r.name for r in b_regions) or "(none)"
        yield Violation(
            tier=Tier.HARD,
            kind=ViolationKind.CROSS_CLUSTER_WIRE,
            items=(wire.uuid,),
            overlap_area_mm2=0.0,
            location=((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0),
            description=(
                f"wire crosses cluster boundary: endpoint at {a} in "
                f"{a_names}, endpoint at {b} in {b_names} — should "
                f"be a label, not a drawn wire"
            ),
        )


def _escalate_dense_wire_clusters(score: "BoundaryScore") -> None:
    """Append HARD :attr:`ViolationKind.EXCESSIVE_WIRE_OVERLAP`
    violations for any spatial cluster of wire-related SOFT
    violations whose count crosses the density threshold.

    The individual SOFT entries are NOT removed — the breakdown
    stays informative — but a single aggregate HARD entry surfaces
    the cluster as a top-tier violation. Reviewers can drill into
    the cluster's items list to find which crossings comprise it.

    Greedy single-pass clustering: starting from the first un-
    grouped violation, find every other un-grouped violation within
    :data:`_EXCESSIVE_WIRE_OVERLAP_RADIUS_MM` and absorb them. Cheap
    O(N²) over the wire-related SOFT count. Approximate vs. optimal
    clustering but good enough — the goal is to flag obvious dense
    regions, not to draw perfect cluster boundaries.
    """
    import math

    wire_kinds = (
        ViolationKind.INTER_NET_WIRE_CROSSING,
        ViolationKind.LABEL_OVER_FOREIGN_WIRE,
    )
    candidates = [v for v in score.soft if v.kind in wire_kinds]
    if len(candidates) < _EXCESSIVE_WIRE_OVERLAP_COUNT:
        return

    radius_sq = _EXCESSIVE_WIRE_OVERLAP_RADIUS_MM ** 2
    processed: set[int] = set()
    clusters: list[list[Violation]] = []
    for i, anchor_v in enumerate(candidates):
        if i in processed:
            continue
        cluster = [anchor_v]
        processed.add(i)
        ax, ay = anchor_v.location
        for j, other_v in enumerate(candidates):
            if j in processed:
                continue
            ox, oy = other_v.location
            if (ax - ox) ** 2 + (ay - oy) ** 2 <= radius_sq:
                cluster.append(other_v)
                processed.add(j)
        if len(cluster) >= _EXCESSIVE_WIRE_OVERLAP_COUNT:
            clusters.append(cluster)

    for cluster in clusters:
        cx = sum(v.location[0] for v in cluster) / len(cluster)
        cy = sum(v.location[1] for v in cluster) / len(cluster)
        score.append(Violation(
            tier=Tier.HARD,
            kind=ViolationKind.EXCESSIVE_WIRE_OVERLAP,
            items=tuple({u for v in cluster for u in v.items}),
            overlap_area_mm2=0.0,
            location=(round(cx, 3), round(cy, 3)),
            description=(
                f"{len(cluster)} wire / label-on-wire crossings within "
                f"{_EXCESSIVE_WIRE_OVERLAP_RADIUS_MM:.0f} mm of "
                f"({cx:.1f}, {cy:.1f}) — readability failure"
            ),
        ))


def _wire_crossing_verdict(cross, pool, detect_wire_body_lethal: bool):
    """Tier a DIFFERENT-net interior wire crossing: LETHAL under
    ``detect_wire_body_lethal`` (selection / emission frames), else SOFT. SR-1699:
    that promotion is an AVOIDANCE policy, not a claim the nets bond; readers opt
    into the junction rule via ``crossing_needs_junction`` (:mod:`.crossing_junction`
    says why it is a post-pass and not in here)."""
    if detect_wire_body_lethal and pool is not None and pool.has_junction_at(cross):
        return (
            Tier.LETHAL,
            ViolationKind.INTER_NET_WIRE_CROSSING,
            f"different-net wires cross at {cross} ON A JUNCTION (the dot bonds them)",
        )
    return (
        Tier.LETHAL if detect_wire_body_lethal else Tier.SOFT,
        ViolationKind.INTER_NET_WIRE_CROSSING,
        f"wires cross at {cross} (different nets — visually busy)",
    )


def _cosmetic_graze(
    a: Obstacle, b: Obstacle, overlap_area: float,
) -> tuple[Tier, ViolationKind, str]:
    """Return a COSMETIC SUB_THRESHOLD_GRAZE classification. Used by
    every kind-pair branch that wants to demote tiny overlaps."""
    return (
        Tier.COSMETIC,
        ViolationKind.SUB_THRESHOLD_GRAZE,
        f"{a.kind.value} '{a.name}' grazes {b.kind.value} '{b.name}' "
        f"({overlap_area:.3f} mm²)",
    )
