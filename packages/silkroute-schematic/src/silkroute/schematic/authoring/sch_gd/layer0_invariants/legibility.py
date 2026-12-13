"""The taste score (migration Steps 1–2).

A *preference* over layouts that have already passed the correctness gate. This
is where the terms that should eventually fix over-compaction live — terms the
current ``(lex_tuple, HPWL)`` objective entirely lacks:

  - SOFT / COSMETIC boundary violations (from ``BoundaryScore``).  [ACTIVE]
  - whitespace      — penalize cramming of *unrelated* parts.       [implemented, GATED]
  - flow            — penalize supply-up / ground-down violations.  [implemented, GATED]
  - crossings, bends — graph-drawing aesthetics.                    [TODO step7]

HPWL does NOT appear here. In ``cluster_autoplacer`` it is the tiebreak among
equal-violation layouts and therefore the over-compaction lever (design doc
§2.1, Open Q 5). Replacing it with relatedness-aware whitespace + flow is the
point of Step 2.

WHY whitespace + flow are GATED (weight 0) for now — two findings from the
2026-05-25 corpus comparison (recorded; this is the honest result, not a
placeholder):

  1. A *global* anti-compaction term is the WRONG model. The hand-authored
     reference fixtures are intentionally ~4× tighter than the autoplacer —
     good schematics cluster net-related parts tightly (project memory
     "hand_wired vs autoplacer findings"). Penalizing tightness globally would
     penalize the references. So whitespace must be *relatedness-aware*: only
     cramming of parts that share no net is a defect.

  2. Relatedness-aware whitespace needs ref→body identity, which the existing
     ``ObstaclePool`` does NOT carry — it names bodies by lib_id ("Device:C"),
     not by ref ("C1"), so a net membership map can't be joined to bodies. The
     ref-keyed ``Geometry`` IR (Layer 1 output, ``part_poses`` keyed by ref) is
     what makes this term computable. Until Layer 1 feeds ref-tagged bodies,
     the pool path can only produce the (wrong) global value, so the weight is 0.

The flow term works off the pool but is a coarse global-centroid heuristic
(can't yet tell which consumer each rail serves), so it is likewise gated until
calibrated against the corpus. Both term *functions* are real and unit-tested;
flip the weights on once they earn it (Step-2 calibration, design doc Open Q 1).

Lower score = more legible. ``LegibilityScore`` is ordered so layouts rank
directly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Optional

from ...sch.boundary_score import (
    BoundaryScore,
    ViolationKind,
    _overlap_area,
    _overlap_center,
)
from ...sch.obstacle_pool import Kind, Obstacle, ObstaclePool

# --- tunable weights & thresholds ------------------------------------------
# ACTIVE today:
SOFT_WEIGHT = 1.0
COSMETIC_WEIGHT = 0.1
# GATED (weight 0) pending calibration — see module docstring. The terms are
# computed and reported in the breakdown either way; they just don't move
# `total` until enabled.
WHITESPACE_WEIGHT = 0.0
FLOW_WEIGHT = 0.0
CROSSING_WEIGHT = 0.0  # TODO(step7)
BEND_WEIGHT = 0.0      # TODO(step7)

# A body-to-body edge gap below this (mm) reads as cramped. 0.2 in ≈ 5.08 mm is
# a deliberately readable target — above the existing MIN_PART_CLEARANCE_MM
# (3.0 mm), which was tuned for *fit*, not legibility (design doc §2.2).
WHITESPACE_TARGET_MM = 5.08

# Power-symbol net names that mean ground.
_GND_NAMES = {"GND", "VSS", "AGND", "DGND", "GNDA", "GNDD", "VEE", "GNDPWR"}
# lib_ids to skip in the flow term: PWR_FLAG is positional (adopts whatever net
# it lands on) so its position carries no supply/ground intent.
_FLOW_SKIP_LIB_IDS = {"power:PWR_FLAG"}


@dataclass(order=True)
class LegibilityScore:
    """Sortable taste score. Lower is better. ``total`` is the sort key."""

    total: float
    soft: int = 0
    cosmetic: int = 0
    whitespace_penalty: float = 0.0
    flow_penalty: float = 0.0
    crossings: int = 0
    bends: int = 0

    def breakdown(self) -> dict:
        return {
            "total": self.total,
            "soft": self.soft,
            "cosmetic": self.cosmetic,
            "whitespace_penalty": self.whitespace_penalty,
            "flow_penalty": self.flow_penalty,
            "crossings": self.crossings,
            "bends": self.bends,
        }


def legibility_score(
    score: BoundaryScore,
    pool: Optional[ObstaclePool] = None,
    ref_nets: Optional[dict[str, set[str]]] = None,
) -> LegibilityScore:
    """Rank a *valid* layout by legibility. Lower is better.

    SOFT/COSMETIC always contribute. The geometry-derived terms are computed
    (and reported) when a ``pool`` is supplied, but contribute to ``total`` only
    via their (currently 0) weights — see module docstring for why they're gated.

    ``ref_nets`` (``{ref: {net}}`` from :func:`build_ref_nets`) makes whitespace
    relatedness-aware. NOTE the pool names bodies by lib_id, so on the pool path
    the join is empty and the value is the global heuristic; supply ref-tagged
    bodies (future Geometry path) for the real net-aware value.
    """
    soft = len(score.soft)
    cosmetic = len(score.cosmetic)

    if pool is not None:
        bodies = [(ob.name, ob.bbox) for ob in pool.iter_kind(Kind.BODY)]
        whitespace = whitespace_penalty(bodies, ref_nets)
        flow = flow_penalty(pool)
    else:
        whitespace = 0.0
        flow = 0.0
    crossings = 0  # TODO(step7)
    bends = 0      # TODO(step7)

    total = (
        SOFT_WEIGHT * soft
        + COSMETIC_WEIGHT * cosmetic
        + WHITESPACE_WEIGHT * whitespace
        + FLOW_WEIGHT * flow
        + CROSSING_WEIGHT * crossings
        + BEND_WEIGHT * bends
    )
    return LegibilityScore(
        total=total,
        soft=soft,
        cosmetic=cosmetic,
        whitespace_penalty=whitespace,
        flow_penalty=flow,
        crossings=crossings,
        bends=bends,
    )


# --- relatedness ------------------------------------------------------------

def build_ref_nets(spec) -> dict[str, set[str]]:
    """Map each part ref to the set of net names it touches, from a spec.

    Accepts a ``CircuitSpec``-like object or a ``{"nets": [...]}`` dict. Net
    nodes are ``[[ref, pin], ...]``; the ref is ``node[0]``.
    """
    nets = getattr(spec, "nets", None)
    if nets is None and isinstance(spec, dict):
        nets = spec.get("nets", [])
    nets = nets or []
    out: dict[str, set[str]] = {}
    for net in nets:
        name = net.get("name") if isinstance(net, dict) else getattr(net, "name", None)
        nodes = net.get("nodes") if isinstance(net, dict) else getattr(net, "nodes", None)
        for node in nodes or []:
            ref = node[0] if isinstance(node, (list, tuple)) else getattr(node, "ref", None)
            if ref is not None and name is not None:
                out.setdefault(ref, set()).add(name)
    return out


def _share_net(ra: str, rb: str, ref_nets: Optional[dict[str, set[str]]]) -> bool:
    if ref_nets is None:
        return False
    na = ref_nets.get(ra)
    nb = ref_nets.get(rb)
    return bool(na and nb and (na & nb))


# --- term implementations (Step 2) -----------------------------------------

def _bbox_edge_gap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> float:
    """Minimum edge-to-edge distance (mm) between two axis-aligned bboxes.

    0.0 when they overlap on both axes (touching/overlapping).
    """
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    dx = max(ax0 - bx1, bx0 - ax1, 0.0)
    dy = max(ay0 - by1, by0 - ay1, 0.0)
    return math.hypot(dx, dy)


def whitespace_penalty(
    bodies: Iterable[tuple[str, tuple[float, float, float, float]]],
    ref_nets: Optional[dict[str, set[str]]] = None,
) -> float:
    """Anti-compaction term: penalize *unrelated* body pairs cramped together.

    ``bodies`` is ``[(ref, bbox), ...]``. Each cramped pair contributes
    ``(target - gap) / target`` in [0, 1], summed over pairs closer than
    ``WHITESPACE_TARGET_MM`` — but pairs that share a net (per ``ref_nets``) are
    skipped, because net-related parts SHOULD be allowed to sit tight (the
    corpus finding). Without ``ref_nets`` this is the global heuristic.
    """
    bodies = list(bodies)
    if len(bodies) < 2:
        return 0.0
    target = WHITESPACE_TARGET_MM
    penalty = 0.0
    for i in range(len(bodies)):
        ra, ba = bodies[i]
        for j in range(i + 1, len(bodies)):
            rb, bb = bodies[j]
            if _share_net(ra, rb, ref_nets):
                continue  # related parts may be tight — not a defect
            gap = _bbox_edge_gap(ba, bb)
            if gap < target:
                penalty += (target - gap) / target
    return penalty


def _is_gnd_symbol(name: str, lib_id: str) -> bool:
    up = name.upper()
    if up in _GND_NAMES or up.startswith("GND"):
        return True
    return "GND" in lib_id.upper()


def flow_penalty(pool: ObstaclePool) -> float:
    """Penalize supply-up / ground-down convention violations (coarse).

    KiCad y increases downward, so "bottom of page" = larger y. Convention:
    ground symbols belong below, supply symbols above. Using the body centroid
    as the reference, count each power symbol on the wrong side.

    TODO(step2-flow-refine): replace the global-centroid heuristic with a
    per-consumer check (which pin/body each symbol serves) via
    ``boundary_score.derive_critical_attachments`` — needs the net graph.
    """
    body_ys = [ob.anchor[1] for ob in pool.iter_kind(Kind.BODY)]
    if not body_ys:
        return 0.0
    centroid_y = sum(body_ys) / len(body_ys)

    penalty = 0.0
    for sym in pool.iter_kind(Kind.POWER_SYMBOL):
        if sym.lib_id in _FLOW_SKIP_LIB_IDS:
            continue
        y = sym.anchor[1]
        if _is_gnd_symbol(sym.name, sym.lib_id):
            if y < centroid_y:      # ground drawn above the body mass
                penalty += 1.0
        else:                        # a supply rail
            if y > centroid_y:      # supply drawn below the body mass
                penalty += 1.0
    return penalty


# ===========================================================================
# EXP-A — Area-weighted legibility cost (additive measurement; NOT gated into
# any production output path). The lex tuple (Lethal, Hard, Soft, Cosmetic) is
# area-BLIND: it counts a 10 mm² collision the same as a 0.06 mm² hairline
# graze, and it demotes same-net overlaps to COSMETIC regardless of size. So a
# cap straddled by its own-net wire (crystal_rotated: 9.21 mm²
# same_net_power_symbol_overlap) — visually the worst thing on the page — is
# FREE in the lex. This metric is not blind to that.
#
#   cost = Σ over overlaps of (overlap_area_mm2 × kind_severity_weight)
#
# Two overlap sources, UNIONED so nothing visible is invisible:
#
#   (1) the production scorer's emitted Violations (each carries
#       overlap_area_mm2 + kind), re-weighted by REAL area — i.e. WITHOUT the
#       size-blind same-net cosmetic demotion. A large same-net overlap
#       contributes by its true area, not the flat COSMETIC_WEIGHT.
#   (2) a raw pool scan for solid-glyph (body / wire / power / label) overlaps
#       the production scorer EXEMPTS ENTIRELY (returns None / structural / body-
#       stub), keyed by the pair so it never double-counts source (1).
#
# Lower cost = more legible. This is the metric EXP-B should optimize for
# placement spreading (it rewards trading a big collision for tiny grazes,
# which the flat lex calls "worse").
# ===========================================================================

# Severity weights — ordered to match the eye. Calibrated against the
# hand-authored corpus (EXP-A validation, 2026-05-28) and aligned with the
# Occupancy.cost() placement-time weights (occupancy.py) so the placer's
# steering signal and this artifact metric agree on relative badness:
#
#   body/symbol collisions (mm²)  ≫  label overlaps  ≫  pin-text grazes
#
# A full body overlap (~3-5 mm² × 10 ≈ 30-50) dwarfs a wire graze
# (~0.15 mm² × 0.2 ≈ 0.03). A 9 mm² same-net cap-on-wire straddle
# (× 4 ≈ 37) lands in the same league as a body collision — which is exactly
# right: it reads as a body collision to the eye.
_KIND_SEVERITY: dict[ViolationKind, float] = {
    # --- LETHAL: electrical bugs. Heaviest so they always dominate. ---
    ViolationKind.WIRE_THROUGH_FOREIGN_PIN: 20.0,
    ViolationKind.NET_MERGE: 20.0,
    ViolationKind.LABEL_ANCHOR_ON_FOREIGN_WIRE: 20.0,
    # A cross-net power-symbol glyph overlap is a visual rail-to-rail short, not a
    # cosmetic label graze — weight it with the LETHAL family so the area metric
    # ranks a GND-on-+3V3 glyph stack as the defect it is (was 4.0 under the
    # INTER_NET_LABEL_OVERLAP bucket before the tier split).
    ViolationKind.INTER_NET_POWER_SYMBOL_OVERLAP: 20.0,
    # SR-1547: a rail glyph drawn on a foreign net's label — the same short, read
    # through the label.
    ViolationKind.POWER_GLYPH_ON_LABEL: 20.0,
    # --- HARD: visually catastrophic, big-glyph collisions. ---
    ViolationKind.WIRE_THROUGH_BODY: 10.0,
    ViolationKind.WIRE_THROUGH_OWN_POWER_BODY: 10.0,
    ViolationKind.BODY_OVERLAP: 10.0,
    ViolationKind.LABEL_INSIDE_BODY: 8.0,
    ViolationKind.POWER_SYMBOL_INSIDE_BODY: 8.0,
    ViolationKind.ANNOTATION_OVER_FOREIGN_BODY: 8.0,
    ViolationKind.LABEL_OVER_ANNOTATION: 6.0,
    ViolationKind.CLUSTER_BBOX_OVERLAP: 6.0,
    # Aggregate-density escalations carry overlap_area_mm2 == 0 (they're
    # anchor-proximity, not bbox-area), so an area-times-weight product is 0
    # for them. Give them a flat per-event floor instead (see below).
    ViolationKind.EXCESSIVE_WIRE_OVERLAP: 10.0,
    ViolationKind.DENSE_ANCHOR_CLUSTER: 10.0,
    ViolationKind.CROSS_CLUSTER_WIRE: 10.0,
    ViolationKind.CRITICAL_ATTACH_FAR: 8.0,
    # --- SOFT / same-net: label & wire overlaps. ---
    # These are the ones the lex under-counts. Same-net variants get the SAME
    # weight as their inter-net cousins here (the whole point: same-net is NOT
    # free — a 9 mm² same-net cap-on-wire is as ugly as an inter-net one).
    ViolationKind.SAME_NET_POWER_SYMBOL_OVERLAP: 4.0,
    ViolationKind.POWER_GLYPH_PILEUP: 4.0,  # SR-2155: re-tiered out of the row above
    ViolationKind.SAME_NET_LABEL_OVERLAP: 4.0,
    ViolationKind.INTER_NET_LABEL_OVERLAP: 4.0,
    ViolationKind.POWER_GLYPH_ON_OWN_NET_LABEL: 4.0,  # SR-1547: legibility, not a short
    ViolationKind.LABEL_ON_CONNECTOR_STRIP: 4.0,  # SR-1552: by ink — SOFT touch, HARD overprint
    ViolationKind.LABEL_OVER_BUS: 4.0,  # SR-3146: a struck word, the label-overlap weight
    ViolationKind.LABEL_OVER_PIN_TEXT: 2.0,
    ViolationKind.LABEL_OVER_FOREIGN_WIRE: 2.0,
    ViolationKind.STRUCTURAL_PIN_LABEL: 2.0,  # exempted by the lex; not free here
    # --- pin-text / wire grazes: thinnest, cheapest. ---
    ViolationKind.WIRE_OVER_PIN_TEXT: 0.5,
    ViolationKind.INTER_NET_WIRE_CROSSING: 0.5,
    ViolationKind.SAME_NET_WIRE_CROSSING: 0.5,
    ViolationKind.SPLIT_WIRE_CROSSING: 0.5,  # SR-3140: the crossing cousins' weight
    ViolationKind.WIRE_ACROSS_BUS: 0.5,  # SR-3146: same family
    ViolationKind.SUB_THRESHOLD_GRAZE: 0.2,
}
_DEFAULT_SEVERITY = 1.0

# --- EXP-B: tunable config ------------------------------------------------
# The severity weights + thresholds above are the VALIDATED EXP-A defaults.
# EXP-B factors them into a dataclass so a sweep can vary weights without code
# edits. Only the kinds the experiment sweeps are exposed as named fields; the
# rest fall back to the frozen ``_KIND_SEVERITY`` table (so the metric stays
# complete without enumerating all ~25 kinds in the dataclass).
#
# NOTE (2026-05-30): a no-config call is byte-identical to EXP-A only for the
# POOL-LESS path (source 1 only). With a pool, source (2b) now adds
# foreign-glyph-over-pin-text crowding (``pin_text_crowd_weight``) that EXP-A
# lacked — a deliberate correction of the metric-eyeball gap, not a regression.


@dataclass(frozen=True)
class LegibilityWeights:
    """Tunable severity weights + thresholds for
    :func:`area_weighted_legibility_cost`. Defaults are the validated EXP-A
    values; override fields to sweep. ``severity_overrides`` may override ANY
    :class:`ViolationKind` weight by name for kinds without an explicit field."""

    # --- the kinds the sweep varies (the under-counted, legibility-driving ones)
    same_net_power_symbol_overlap: float = 4.0
    same_net_label_overlap: float = 4.0
    inter_net_label_overlap: float = 4.0
    label_over_pin_text: float = 2.0
    structural_pin_label: float = 2.0
    label_over_annotation: float = 6.0
    body_overlap: float = 10.0
    # --- raw-scan glyph weights (by Kind), the fat-glyph severities
    raw_body_weight: float = 10.0
    raw_label_weight: float = 4.0
    raw_wire_weight: float = 0.5
    # --- foreign-glyph-over-pin-text crowding (source 2b). The scorer
    # classifies pin_text × {label, wire} but EXEMPTS pin_text × {body,
    # power_symbol, free_text}; those reads as a smear over an IC's pin
    # numbers/names. Weighted like LABEL_OVER_PIN_TEXT (2.0) — pin-text
    # legibility severity, area-scaled by how much of the pin text is covered.
    pin_text_crowd_weight: float = 2.0
    # --- thresholds
    aggregate_area_floor_mm2: float = 2.0
    raw_min_area_mm2: float = 0.5
    default_severity: float = 1.0
    # --- arbitrary per-kind overrides (ViolationKind -> weight), applied last
    severity_overrides: dict = field(default_factory=dict)

    def severity(self, kind: "ViolationKind") -> float:
        """Resolve the severity for a violation kind: explicit override first,
        then a named field if this kind has one, then the frozen table."""
        if kind in self.severity_overrides:
            return self.severity_overrides[kind]
        named = {
            ViolationKind.SAME_NET_POWER_SYMBOL_OVERLAP: self.same_net_power_symbol_overlap,
            ViolationKind.SAME_NET_LABEL_OVERLAP: self.same_net_label_overlap,
            ViolationKind.INTER_NET_LABEL_OVERLAP: self.inter_net_label_overlap,
            ViolationKind.LABEL_OVER_PIN_TEXT: self.label_over_pin_text,
            ViolationKind.STRUCTURAL_PIN_LABEL: self.structural_pin_label,
            ViolationKind.LABEL_OVER_ANNOTATION: self.label_over_annotation,
            ViolationKind.BODY_OVERLAP: self.body_overlap,
        }
        if kind in named:
            return named[kind]
        return _KIND_SEVERITY.get(kind, self.default_severity)

    def raw_kind_weight(self, kind: "Kind") -> float:
        """Resolve a raw-scan obstacle Kind weight (the fat-glyph severities)."""
        body_like = {Kind.BODY}
        wire_like = {Kind.WIRE_SEGMENT, Kind.PIN_TEXT}
        if kind in body_like:
            return self.raw_body_weight
        if kind in wire_like:
            return self.raw_wire_weight
        # power / labels / free-text all read as the "label" fat-glyph tier
        return _RAW_KIND_WEIGHT.get(kind, self.raw_label_weight)


_DEFAULT_WEIGHTS = LegibilityWeights()

# Per-event floor (mm²-equivalent) for aggregate-density kinds whose
# overlap_area_mm2 is 0 by construction. Keeps a real DENSE_ANCHOR_CLUSTER /
# EXCESSIVE_WIRE_OVERLAP from contributing literally nothing.
_AGGREGATE_AREA_FLOOR_MM2 = 2.0
_AGGREGATE_KINDS = frozenset({
    ViolationKind.EXCESSIVE_WIRE_OVERLAP,
    ViolationKind.DENSE_ANCHOR_CLUSTER,
    ViolationKind.CROSS_CLUSTER_WIRE,
})

# Source-(2) raw-scan weights — by obstacle Kind pair. Mirrors Occupancy.cost()
# so the placement-time steering and this measurement agree.
_RAW_KIND_WEIGHT: dict[Kind, float] = {
    Kind.BODY: 10.0,
    Kind.POWER_SYMBOL: 4.0,
    Kind.LABEL: 4.0,
    Kind.HIER_LABEL: 4.0,
    Kind.GLOBAL_LABEL: 4.0,
    Kind.FREE_TEXT: 4.0,
    Kind.WIRE_SEGMENT: 0.5,
    Kind.PIN_TEXT: 0.5,
}
# Kinds that count as "solid" glyphs for the raw exempt-overlap scan. Pin tips
# / no-connects / subsystem regions are deliberately excluded (regions are
# meant to be large; pin tips are points).
_RAW_SOLID_KINDS = frozenset({
    Kind.BODY, Kind.POWER_SYMBOL, Kind.LABEL, Kind.HIER_LABEL,
    Kind.GLOBAL_LABEL, Kind.FREE_TEXT, Kind.WIRE_SEGMENT,
})
# Only surface raw exempt overlaps above this area — sub-threshold grazes the
# scorer rightly ignores shouldn't pile up noise. The scorer's own cosmetic
# threshold is 0.5 mm²; use the same.
_RAW_MIN_AREA_MM2 = 0.5

# Source-(2b) — foreign-glyph-over-pin-text crowding. The production scorer
# classifies pin_text × {label, wire} (LABEL/WIRE_OVER_PIN_TEXT) but lets
# pin_text × {body, power_symbol, free_text} fall through to None (Unclassified)
# — and PIN_TEXT is not in _RAW_SOLID_KINDS either, so a VCC glyph, a "100nF"
# value annotation, or a foreign cap body landing on an IC's pin numbers/names
# is INVISIBLE to the metric. Measured 2026-05-30: that blindness — NOT a
# missing density/crowding axis — is the metric-eyeball gap. GOLD has ZERO of
# this across all 8 corpus fixtures; our default/refine output has 4–14 mm² the
# old metric scored ≈0 (so power_glyph_refine could clear counted power-symbol
# overlaps for a huge fake win while the visible pin-text smear stayed — and on
# mcu it rotated a VCC glyph ONTO pin text, 3.7→8.2 mm², and the blind metric
# rewarded it). Labels/wires are EXCLUDED here (already counted via source 1).
_PIN_TEXT_CROWD_KINDS = frozenset({
    Kind.BODY, Kind.POWER_SYMBOL, Kind.FREE_TEXT,
})


def _symbol_owner(ob: Obstacle) -> Optional[str]:
    """The uuid of the symbol that owns ``ob`` (for the same-symbol exemption).

    pin_text is ``{sym}/pin/{i}``; a property annotation (Reference/Value) is
    ``{sym}/prop/...``; a body's uuid is the bare symbol uuid. Standalone glyphs
    (power symbols, net labels) return ``None`` — they are their own symbols and
    never legitimately own a *foreign* part's pin text, so they always read as
    foreign crowding when they land on it."""
    if ob.kind is Kind.PIN_TEXT:
        return ob.uuid.rsplit("/pin/", 1)[0]
    if ob.kind is Kind.FREE_TEXT and "/prop/" in ob.uuid:
        return ob.uuid.rsplit("/prop/", 1)[0]
    if ob.kind is Kind.BODY:
        return ob.uuid
    return None


@dataclass(order=True)
class LegibilityCost:
    """Single area-weighted legibility scalar (lower = more legible) plus a
    per-contributor breakdown for diagnostics. ``total`` is the sort key."""

    total: float
    from_violations: float = field(default=0.0, compare=False)
    from_raw_scan: float = field(default=0.0, compare=False)
    contributors: list[dict] = field(default_factory=list, compare=False)

    def top(self, n: int = 5) -> list[dict]:
        return sorted(self.contributors, key=lambda c: -c["cost"])[:n]

    def breakdown(self) -> dict:
        return {
            "total": round(self.total, 3),
            "from_violations": round(self.from_violations, 3),
            "from_raw_scan": round(self.from_raw_scan, 3),
            "n_contributors": len(self.contributors),
            "top": [
                {
                    "kind": c["kind"],
                    "area_mm2": round(c["area_mm2"], 3),
                    "weight": c["weight"],
                    "cost": round(c["cost"], 3),
                    "source": c["source"],
                    "location": [round(c["location"][0], 1), round(c["location"][1], 1)],
                }
                for c in self.top(8)
            ],
        }


def _violation_severity(kind: ViolationKind) -> float:
    return _KIND_SEVERITY.get(kind, _DEFAULT_SEVERITY)


def area_weighted_legibility_cost(
    score: BoundaryScore,
    pool: Optional[ObstaclePool] = None,
    weights: Optional[LegibilityWeights] = None,
    pairs: list | None = None,
) -> LegibilityCost:
    """Area-weighted, NOT size-blind legibility cost for an emitted schematic.

    ``cost = Σ overlap_area_mm2 × kind_severity_weight``, unioned over:

      (1) every emitted :class:`BoundaryScore` violation — re-weighted by its
          REAL area regardless of tier, so the lex's same-net-→-COSMETIC and
          structural-pin-label demotions no longer hide a large overlap; and
      (2) (when ``pool`` is given) raw solid-glyph bbox overlaps the production
          scorer EXEMPTS ENTIRELY (e.g. an unclassified power-symbol-vs-label
          stack), keyed by the obstacle pair so source (1) is never double-
          counted; and
      (2b) (when ``pool`` is given) foreign-glyph-over-pin-text crowding — a
          body / power symbol / value annotation of a DIFFERENT symbol landing
          on an IC's pin numbers/names. The scorer classifies only pin_text ×
          {label, wire}; the rest fall through to None and PIN_TEXT isn't a raw
          solid kind, so this dominant visible smear was scored ≈0. Same-symbol
          overlaps (pin names in their own body) are exempt.

    Pass the SAME ``pool`` the score was computed from (parse the emitted
    .kicad_sch once, ``score_pool(pool)`` for the score, then this with that
    pool) to get all sources. Without a pool, only source (1) contributes —
    still area-aware, just missing the fully-exempt overlaps + pin-text crowd.

    Lower is better. The returned :class:`LegibilityCost` carries the scalar
    plus a per-contributor breakdown (``.top(n)`` / ``.breakdown()``).

    ``weights`` (a :class:`LegibilityWeights`) tunes the severities + thresholds.
    Defaults to the validated EXP-A values, so an omitted ``weights`` reproduces
    EXP-A exactly.

    ``pairs`` (SR-3044): the pool's overlapping obstacle pairs
    (``overlap_index.overlap_pairs`` of ``list(pool.iter_obstacles())``) when the
    caller already has them; the two pool scans read them instead of building
    their own grids. Same cost and breakdown to the bit.
    """
    w = weights if weights is not None else _DEFAULT_WEIGHTS
    contributors: list[dict] = []
    seen_pairs: set[frozenset[str]] = set()

    # --- source (1): emitted violations, re-weighted by real area ----------
    from_violations = 0.0
    for v in score.all():
        area = v.overlap_area_mm2
        if area <= 0.0 and v.kind in _AGGREGATE_KINDS:
            area = w.aggregate_area_floor_mm2
        if area <= 0.0:
            continue
        weight = w.severity(v.kind)
        cost = area * weight
        from_violations += cost
        if len(v.items) == 2:
            seen_pairs.add(frozenset(v.items))
        contributors.append({
            "kind": v.kind.value,
            "area_mm2": area,
            "weight": weight,
            "cost": cost,
            "source": "violation",
            "location": v.location,
            "tier": v.tier.name,
            "items": v.items,
        })

    # --- source (2): raw exempt solid-glyph overlaps -----------------------
    # S5.6 (SR-197): both pool scans below were unpruned quadratics — on interf_u
    # this function was 30 % of the refine wall (_overlap_area alone hit 1.08e9
    # calls/run). A uniform grid (same cell + same argument as Occupancy._grid)
    # restricts each loop to bbox-cell-sharing candidates: every pruned pair
    # has ZERO overlap area, which the `area < raw_min_area_mm2` guard already
    # skips today (incl. its contributor entry) — so with a positive threshold
    # the pruned scan is byte-identical, total AND breakdown. Iteration order
    # among survivors is preserved (ascending index). A non-positive
    # ``raw_min_area_mm2`` (no caller today) falls back to the full scan.
    _C = 5.08

    def _grid_of(items):
        g: dict = {}
        for idx, o in enumerate(items):
            x0, y0, x1, y1 = o.bbox
            for cx in range(int(min(x0, x1) // _C), int(max(x0, x1) // _C) + 1):
                for cy in range(int(min(y0, y1) // _C), int(max(y0, y1) // _C) + 1):
                    g.setdefault((cx, cy), []).append(idx)
        return g

    def _cands(g, bbox):
        x0, y0, x1, y1 = bbox
        seen: set = set()
        for cx in range(int(min(x0, x1) // _C), int(max(x0, x1) // _C) + 1):
            for cy in range(int(min(y0, y1) // _C), int(max(y0, y1) // _C) + 1):
                seen.update(g.get((cx, cy), ()))
        return sorted(seen)

    _prune = w.raw_min_area_mm2 > 0.0
    if pool is None or not _prune:
        pairs = None                  # the grid-free full scan needs every pair

    from_raw_scan = 0.0
    if pool is not None:
        if pairs is not None:
            # A solid-kind sublist keeps the pool's order, so the pool's ascending
            # pairs restricted to solid kinds ARE this scan's ascending pairs.
            all_obs = list(pool.iter_obstacles())
            solid = [o.kind in _RAW_SOLID_KINDS for o in all_obs]
            raw_pairs = ((all_obs[i], ((j, all_obs[j]),)) for i, j, area, _ in pairs
                         if area >= w.raw_min_area_mm2 and solid[i] and solid[j])
        else:
            obs = [o for o in pool.iter_obstacles() if o.kind in _RAW_SOLID_KINDS]
            obs_grid = _grid_of(obs) if _prune else None
            raw_pairs = (
                (a, [(j, obs[j]) for j in (_cands(obs_grid, a.bbox) if _prune
                                           else range(i + 1, len(obs))) if j > i])
                for i, a in enumerate(obs))
        for a, partners in raw_pairs:
            for _j, b in partners:
                if frozenset((a.uuid, b.uuid)) in seen_pairs:
                    continue  # already counted via an emitted violation
                area = _overlap_area(a.bbox, b.bbox)
                if area < w.raw_min_area_mm2:
                    continue
                # Same-component own-property annotation on its own body, or a
                # part's own Reference overlapping its own Value, is a legit
                # library default (the scorer skips it); skip here too.
                if _is_own_property(a, b) or _is_own_property(b, a):
                    continue
                if _same_symbol_properties(a, b):
                    continue
                wa = w.raw_kind_weight(a.kind)
                wb = w.raw_kind_weight(b.kind)
                weight = max(wa, wb)  # the fatter glyph sets the severity
                cost = area * weight
                from_raw_scan += cost
                contributors.append({
                    "kind": f"raw:{a.kind.value}x{b.kind.value}",
                    "area_mm2": area,
                    "weight": weight,
                    "cost": cost,
                    "source": "raw_scan",
                    "location": _overlap_center(a.bbox, b.bbox),
                    "tier": "EXEMPT",
                    "items": (a.uuid, b.uuid),
                })

        # --- source (2b): foreign glyph over pin-text -------------------
        # A body / power symbol / value annotation of a DIFFERENT symbol
        # landing on an IC's pin numbers/names — the scorer exempts these
        # (Unclassified→None) and they're not in _RAW_SOLID_KINDS, so the
        # metric was blind to the dominant visible smear. Count by area,
        # skipping same-symbol overlaps (pin names inside their own body, a
        # part's own value over its own pins — library defaults).
        pin_texts = list(pool.iter_kind(Kind.PIN_TEXT))
        if pin_texts:
            crowd = [o for o in pool.iter_obstacles()
                     if o.kind in _PIN_TEXT_CROWD_KINDS]
            # _symbol_owner is pure per obstacle — hoist it out of the pair
            # loop (it was recomputed per (pt, g) PAIR: 304M calls on one
            # interf_u run). Same S5.6 grid pruning as source (2).
            crowd_owner = [_symbol_owner(g) for g in crowd]
            if pairs is None:
                crowd_grid = _grid_of(crowd) if _prune else None
            else:
                near = _pin_text_crowd_pairs(all_obs, pairs, w.raw_min_area_mm2)
            cw = w.pin_text_crowd_weight
            for pt in pin_texts:
                pt_owner = _symbol_owner(pt)
                if pairs is not None:
                    gjs = near.get(pt.uuid, ())
                else:
                    gjs = (_cands(crowd_grid, pt.bbox) if _prune
                           else range(len(crowd)))
                for gj in gjs:
                    g = crowd[gj]
                    if frozenset((pt.uuid, g.uuid)) in seen_pairs:
                        continue  # already counted via an emitted violation
                    g_owner = crowd_owner[gj]
                    if g_owner is not None and g_owner == pt_owner:
                        continue  # same symbol — inherent, not a defect
                    area = _overlap_area(pt.bbox, g.bbox)
                    if area < w.raw_min_area_mm2:
                        continue
                    cost = area * cw
                    from_raw_scan += cost
                    contributors.append({
                        "kind": f"pin_text_crowd:{g.kind.value}",
                        "area_mm2": area,
                        "weight": cw,
                        "cost": cost,
                        "source": "pin_text_crowd",
                        "location": _overlap_center(pt.bbox, g.bbox),
                        "tier": "EXEMPT",
                        "items": (pt.uuid, g.uuid),
                    })

    total = from_violations + from_raw_scan
    return LegibilityCost(
        total=total,
        from_violations=from_violations,
        from_raw_scan=from_raw_scan,
        contributors=contributors,
    )


def _pin_text_crowd_pairs(obs, pairs, min_area: float) -> dict[str, list[int]]:
    """``pin text uuid → ascending indices into the crowd list`` of the crowd
    glyphs overlapping it by ``min_area`` or more, read off the frame's overlap
    pairs (the crowd list is the pool-ordered obstacles of the crowd kinds)."""
    pt_at = [o.kind is Kind.PIN_TEXT for o in obs]
    crowd_at: list[int] = []
    n = 0
    for o in obs:
        if o.kind in _PIN_TEXT_CROWD_KINDS:
            crowd_at.append(n)
            n += 1
        else:
            crowd_at.append(-1)
    out: dict[str, list[int]] = {}
    for i, j, area, _ in pairs:
        if area < min_area:
            continue
        if pt_at[i] and crowd_at[j] >= 0:
            out.setdefault(obs[i].uuid, []).append(crowd_at[j])
        elif pt_at[j] and crowd_at[i] >= 0:
            out.setdefault(obs[j].uuid, []).append(crowd_at[i])
    for idxs in out.values():
        idxs.sort()
    return out


def _is_own_property(free: Obstacle, body: Obstacle) -> bool:
    """True if ``free`` is ``body``'s own Reference/Value property annotation
    (uuid ``{body_uuid}/prop/...``). Mirrors the scorer's own-component skip."""
    if free.kind is not Kind.FREE_TEXT or body.kind is not Kind.BODY:
        return False
    return free.uuid.rsplit("/prop/", 1)[0] == body.uuid


def _same_symbol_properties(a: Obstacle, b: Obstacle) -> bool:
    """True if ``a`` and ``b`` are both property annotations of the SAME symbol
    (e.g. C3's own Reference overlapping C3's own Value). The symbol library
    places these relative to its body deliberately; their mutual overlap is a
    fixed library default, not a placement defect — the production scorer
    leaves the FREE_TEXT × FREE_TEXT pair unclassified for the same reason."""
    if a.kind is not Kind.FREE_TEXT or b.kind is not Kind.FREE_TEXT:
        return False
    if "/prop/" not in a.uuid or "/prop/" not in b.uuid:
        return False
    return a.uuid.rsplit("/prop/", 1)[0] == b.uuid.rsplit("/prop/", 1)[0]
