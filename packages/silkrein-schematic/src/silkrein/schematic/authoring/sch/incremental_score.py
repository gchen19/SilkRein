"""Incremental honest-cost scoring for single-obstacle BBOX changes.

The refine oracles try hundreds of candidate label/power-glyph ROTATIONS, each a
full ``score_pool`` (O(N²) pairwise, ~7 ms) + ``area_weighted_legibility_cost``
(~1.6 ms).  But a rotation changes ONE obstacle's bbox and holds its ANCHOR — so
nothing else about the sheet moves.  This scorer exploits that:

  * The global precomputations (``_infer_wire_nets``, pin-effective-anchor set,
    pin→owning-body) and the global LETHAL/HARD detectors (wire-through-pin,
    net-merge, cross-cluster, cluster-bbox) read wires / anchors / regions — NOT a
    label/power glyph's bbox — so for a bbox-only change with a fixed anchor they
    are INVARIANT and computed once.
  * Pairwise violations NOT involving the moved obstacle are independent of its
    bbox, so they are cached once.
  * Only the O(N) pairs involving the moved obstacle are reclassified, then the
    two cheap aggregate passes (dense-wire-cluster, stacked-annotation) are re-run
    on the updated violation set.
  * The moved obstacle's bbox is set in the pool for the duration of the query, so
    ``area_weighted_legibility_cost``'s raw-overlap scan and the aggregate passes
    see a CONSISTENT new state.

The result is BYTE-IDENTICAL to ``score_pool`` + ``area_weighted_legibility_cost``
recomputed from scratch on the mutated pool — proven on the corpus by
``tests/test_incremental_score.py`` (every label/power obstacle × every rotation in
its ``bbox_at_rotation`` table).  VALID ONLY for a bbox-only change of a
non-pin/non-wire/non-body obstacle whose anchor is unchanged (i.e. a label or power
glyph rotated in place); other moves must use the full path.
"""
from __future__ import annotations

from typing import Optional

from ..sch_gd.layer0_invariants.legibility import (
    LegibilityWeights,
    area_weighted_legibility_cost,
)
from .boundary_score import (
    DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
    BoundaryScore,
    Violation,
    _build_pin_effective_anchor_set,
    _build_pin_owning_body,
    _build_wire_connectivity,
    _detect_cluster_bbox_overlap,
    _detect_cross_cluster_wires,
    _detect_lethal_net_merge,
    _detect_lethal_wire_through_pin,
    _escalate_dense_wire_clusters,
    _escalate_stacked_annotations,
    _infer_wire_nets,
    _wire_components_by_uuid,
)
from .boundary_score_model import _pair_overlap_area
from .pair_classify import PairContext, classify_pair

_BBox = tuple[float, float, float, float]


class IncrementalScorer:
    """Cache the bbox-invariant scoring state of a pool; answer
    ``score_with_bbox(uuid, new_bbox)`` in O(N) instead of O(N²).

    Construct once per pool snapshot. After committing a move (mutating an
    obstacle's bbox), build a fresh scorer (cheap relative to the candidate sweep
    it serves) or call :meth:`rebuild`.
    """

    def __init__(
        self,
        pool,
        *,
        detect_net_merge: bool = True,
        detect_annotation_stack: bool = False,
        detect_overlay_short: bool = False,  # SR-1536: refine_region turns it on
        detect_ink_overlaps: bool = False,   # SR-1534/SR-1535: likewise
        cosmetic_area_threshold_mm2: float = DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
        weights: Optional[LegibilityWeights] = None,
    ) -> None:
        self.pool = pool
        self._cos = cosmetic_area_threshold_mm2
        self._weights = weights if weights is not None else LegibilityWeights()
        self._detect_net_merge = detect_net_merge
        # Mirror score_pool's opt-in: default-off keeps the incremental score
        # byte-identical to the default full rescore (the documented contract).
        self._detect_annotation_stack = detect_annotation_stack
        self._detect_overlay_short = detect_overlay_short
        self._detect_ink_overlaps = detect_ink_overlaps
        self.rebuild()

    def rebuild(self) -> None:
        pool = self.pool
        self._obs = list(pool.iter_obstacles())
        # --- global, bbox-of-glyph-invariant indices (computed once) ----------
        _conn = _build_wire_connectivity(pool)
        self._wire_nets = _infer_wire_nets(pool, _conn)
        # SR-1458: same map score_pool builds, from the same connectivity.
        self._wire_comp = _wire_components_by_uuid(pool, conn=_conn)
        self._pin_anchors = _build_pin_effective_anchor_set(pool)
        self._pin_owner = _build_pin_owning_body(pool)
        self._pair_ctx = PairContext(
            cosmetic_area_threshold_mm2=self._cos,
            pin_tip_anchors=self._pin_anchors,
            pool=pool,
            pin_owning_body=self._pin_owner,
            wire_nets_by_uuid=self._wire_nets,
            wire_component_by_uuid=self._wire_comp,
            # Match score_pool's opt-in so the incremental score stays
            # byte-identical to a full rescore (the documented contract).
            detect_annotation_stack=self._detect_annotation_stack,
            # SR-1534-SR-1536: refine_region's accept gate prices the overlay-short
            # family and the ink rules (both OFF here by default, exactly like
            # score_pool); blind, it accepted two glyph rotations on
            # bq25622_charger that put a glyph on a coloured wire — a
            # wire_over_power_glyph its own after-lex could not see.
            detect_overlay_short=self._detect_overlay_short,
            detect_ink_overlaps=self._detect_ink_overlaps,
        )
        # --- global (non-pairwise) violations: invariant under a bbox-only move
        gv: list[Violation] = []
        gv.extend(_detect_lethal_wire_through_pin(pool))
        if self._detect_net_merge:
            gv.extend(_detect_lethal_net_merge(pool))
        gv.extend(_detect_cross_cluster_wires(pool))
        gv.extend(_detect_cluster_bbox_overlap(pool))
        self._global_viols = gv
        # --- base pairwise violations, keyed by the pair's uuid frozenset ------
        self._pair_viols: dict[frozenset, Violation] = {}
        obs = self._obs
        for i, a in enumerate(obs):
            for b in obs[i + 1:]:
                v = self._classify(a, a.bbox, b, b.bbox)
                if v is not None:
                    self._pair_viols[frozenset((a.uuid, b.uuid))] = v

    def _classify(self, a, a_bbox: _BBox, b, b_bbox: _BBox) -> Optional[Violation]:
        """Classify one pair given explicit bboxes (so a candidate bbox can be
        used without mutating the obstacle first). Mirrors score_pool's pairwise
        body, incl. the wire↔pin_text termination skip."""
        area = _pair_overlap_area(a_bbox, b_bbox)
        if area <= 0.0:
            return None
        from .boundary_score import Kind
        from .boundary_score_wires import _wire_terminates_at_own_pin
        if {a.kind, b.kind} == {Kind.WIRE_SEGMENT, Kind.PIN_TEXT}:
            wire = a if a.kind == Kind.WIRE_SEGMENT else b
            pin_text = b if a.kind == Kind.WIRE_SEGMENT else a
            if _wire_terminates_at_own_pin(wire, pin_text, self.pool):
                return None
        result = classify_pair(a, b, area, self._pair_ctx)
        if result is None:
            return None
        from .boundary_score import _overlap_center
        tier, kind, description = result
        return Violation(
            tier=tier, kind=kind, items=(a.uuid, b.uuid),
            overlap_area_mm2=area, location=_overlap_center(a_bbox, b_bbox),
            description=description,
        )

    def _assemble(self, moved_uuid: Optional[str], moved) -> BoundaryScore:
        score = BoundaryScore()
        for v in self._global_viols:
            score.append(v)
        for key, v in self._pair_viols.items():
            if moved_uuid is None or moved_uuid not in key:
                score.append(v)
        if moved is not None:
            for other in self._obs:
                if other.uuid == moved.uuid:
                    continue
                v = self._classify(moved, moved.bbox, other, other.bbox)
                if v is not None:
                    score.append(v)
        _escalate_dense_wire_clusters(score)
        _escalate_stacked_annotations(self.pool, score)
        return score

    def score_with_bbox(self, uuid: str, new_bbox: _BBox) -> tuple[tuple, float]:
        """Return ``(lex_tuple, honest_cost)`` as if the obstacle ``uuid`` had
        bbox ``new_bbox`` — byte-identical to a full rescore of the mutated pool,
        WITHOUT committing (the obstacle's bbox is restored before returning).

        Valid only for a bbox-only change with a fixed anchor (label/power
        rotation); see the module docstring.
        """
        moved = next((o for o in self._obs if o.uuid == uuid), None)
        if moved is None:
            raise KeyError(f"obstacle {uuid!r} not in pool")
        old = moved.bbox
        # Obstacle is a frozen dataclass; temp-mutate via object.__setattr__ so the
        # pool-reading passes (escalation, area-weighted raw scan) see a consistent
        # new state, then restore in finally. (bbox is not part of the pool's
        # uuid-keyed indexing, so this transient swap is safe.)
        object.__setattr__(moved, "bbox", new_bbox)
        try:
            score = self._assemble(uuid, moved)
            cost = area_weighted_legibility_cost(score, self.pool, self._weights)
            return score.lex_tuple(), cost.total
        finally:
            object.__setattr__(moved, "bbox", old)

    def current(self) -> tuple[tuple, float]:
        """The (lex, cost) of the pool as-is (no move)."""
        score = self._assemble(None, None)
        cost = area_weighted_legibility_cost(score, self.pool, self._weights)
        return score.lex_tuple(), cost.total
