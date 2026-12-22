"""Tier-based boundary-violation scoring for schematic emissions.

The schematic emitter has six places that ask "does X cross Y" (see the
2026-05-18 audit) and five different padding constants, none of which
encode the *severity* of a violation. As a result, dense designs
(solar_charger, 60-80 parts/sheet) accumulate inversions: the resolver
shifts a label out of a soft pin-text graze and into a hard wire-through-
body, because both look like "overlap" to the scorer. Toys pass because
density is low enough that every shift escapes every kind of overlap at
the same time — at density that's no longer true.

This module is the **unified ruler**. It's a measurement tool, not a
fixer: given a built schematic (or an :class:`ObstaclePool` parsed from
one), it walks every pairwise overlap and classifies into one of four
tiers:

- :attr:`Tier.LETHAL`   — electrically wrong; KiCad emits something
  incorrect. The user's circuit is broken even if ERC is clean.
- :attr:`Tier.HARD`     — visually catastrophic but ERC-clean. The
  schematic is unreadable for a human reviewer.
- :attr:`Tier.SOFT`     — degraded readability; circuit is still clear.
- :attr:`Tier.COSMETIC` — sub-threshold (<0.5 mm² overlap area) or
  same-net duplication. Below render-pixel.

A :class:`BoundaryScore` bundles per-tier :class:`Violation` lists plus
``lex_tuple()`` returning ``(n_lethal, n_hard, n_soft, n_cosmetic)``. The
lex tuple is what fixers should use as their accept criterion: a move is
accepted iff it strictly decreases the tuple lexicographically. That
naturally enforces "never trade up a tier" (reducing HARD by introducing
LETHAL is rejected because LETHAL is the higher-order tuple element).

This module deliberately does NOT do any fixing. The fixers
(``annotation_collisions.resolve_annotation_collisions``,
``cluster_optimizer.optimize_cluster_placements``,
``sch_writer._drc_place_labels``,
``sch_writer._replace_body_crossing_wires_with_labels``) keep doing
their thing; the score is the language they should eventually agree on.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from enum import Enum, IntEnum
from pathlib import Path
from typing import Iterator, Optional, Sequence

from .boundary_score_api import (
    OVERLAY_SHORT_KINDS,
    VISUAL_SHORT_KINDS,
    WIRE_BODY_KINDS,
    _clamp_pin_text_to_tip,
    _label_text_zone,
    _own_pin_pad_only_label_pairs,
    _trim_pin_text_overhang,
    score_schematic,
    visual_short_counts,
    visual_short_violations,
    wire_body_counts,
    wire_body_violations,
)
from .boundary_score_attach import (
    _DIVIDER_MAX_NET_NODES,
    _DIVIDER_MIN_TAP_LABELS,
    _GND_NAMES,
    _GND_NET_NAMES,
    _build_body_net_index,
    _dcdc_loop_nets_from_spec,
    _detect_critical_attach_far,
    _detect_divider_floaters,
    _is_gnd_net,
    _looks_bulk,
    _pin_nets_from_spec,
    _resolve_dcdc_loop_wires,
    _resolve_pin,
    _spec_get,
    build_critical_attach_plan,
    derive_critical_attachments,
    pin_xy_from_pool,
)
from .boundary_score_escalate import (
    _CROSS_CLUSTER_SHORT_MM,
    _DENSE_ANCHOR_CLUSTER_COUNT,
    _DENSE_ANCHOR_CLUSTER_RADIUS_MM,
    _EXCESSIVE_WIRE_OVERLAP_COUNT,
    _EXCESSIVE_WIRE_OVERLAP_RADIUS_MM,
    _cosmetic_graze,
    _detect_cluster_bbox_overlap,
    _detect_cross_cluster_wires,
    _escalate_dense_wire_clusters,
    _escalate_stacked_annotations,
    _point_in_bbox,
    _wire_crossing_verdict,
)
from .boundary_score_geometry import (
    _GLYPH_PIERCE_MIN_MM,
    _OVERLAY_COLLINEAR_MIN_MM,
    _PWR_GLYPH_DEPTH_MM,
    _PWR_GLYPH_HALF_WIDTH_MM,
    _both_in_dcdc_loop,
    _collinear_overlap_len,
    _glyph_pierce_run_pen,
    _pin_tip_net_via_coincidence,
    _power_glyph_box,
    _power_glyph_ink_box,
    _power_glyph_ink_rects,
    _power_name_text_zones,
    _seg_passes_through_point,
    _wire_crosses_pin_stub,
)

# SR-1978: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (model -> geometry -> escalate -> wires -> pins ->
# attach -> sheet -> pool -> api). Every moved name is re-exported so
# ``boundary_score.X`` keeps resolving for every import site. Rebinding a MOVED
# name HERE changes nothing the moved code calls: each sibling binds what it
# uses at import, so a monkeypatch must target the module whose code makes the
# call (e.g. ``boundary_score_pool.score_pool``).
# ruff: noqa: F401
from .boundary_score_model import (
    _ANNOTATION_OVERPRINT_HARD_MM2,
    _LABEL_KINDS,
    _OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2,
    _POWER_GLYPH_ON_ANNOTATION_GRAZE_MM2,
    _POWER_GLYPH_ON_LABEL_LETHAL_MM2,
    _STRIP_LABEL_OVERPRINT_HARD_MM2,
    _TEXT_ECLIPSE_LETHAL_FRACTION,
    _TEXT_ECLIPSE_PROMOTE_FRACTION,
    DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
    BoundaryScore,
    CriticalAttach,
    Tier,
    Violation,
    ViolationKind,
    _bbox_eclipse_fraction,
    _overlap_area,
    _overlap_center,
    _overlap_rect,
    _wire_endpoints,
)
from .boundary_score_pins import (
    _BODY_NEAR_PIN_TOL_MM,
    _CONNECTOR_BODY_ASPECT_THRESHOLD,
    _OWN_WIRING_MAX_RUN_MM,
    _PASSIVE_BODY_MAX_DIM_MM,
    _PIN_AXIS_STUB_TOL_MM,
    _PIN_TIP_MATCH_TOL_MM,
    _RAKE_EDGE_TOL_MM,
    _RAKE_SPAN_FRAC,
    _anchor_on_pin_axis,
    _anchor_on_segment,
    _axis_aligned_segments_cross_interior,
    _build_pin_effective_anchor_set,
    _build_pin_owning_body,
    _build_pin_tip_anchor_set,
    _glyph_on_own_net_pin_axis,
    _is_at_pin_tip,
    _is_connector_style_body,
    _iter_pins_on_body,
    _label_is_structural_for_body,
    _labels_share_wire_run,
    _power_glyph_bonded_to_label,
    _seg_run_inside_bbox,
    _wire_enters_bbox_interior,
    _wire_is_body_stub,
    _wire_rakes_compact_body_edge,
)
from .boundary_score_pool import (
    _TEXT_COLLISION_KINDS,
    _revoke_structural_demotion_for_colliding_labels,
    score_pool,
)
from .boundary_score_sheet import (
    _OUTSIDE_SHEET_TIER,
    SHEET_DIMS_MM,
    _detect_outside_sheet_impl,
    detect_outside_sheet,
    sheet_rect_from_sch,
)
from .boundary_score_wires import (
    _build_wire_connectivity,
    _detect_lethal_net_merge,
    _detect_lethal_wire_through_pin,
    _infer_wire_nets,
    _wire_components_by_uuid,
    _wire_terminates_at_pin,
)
from .cross_cluster import (
    CROSS_CLUSTER_SHORT_MM,
    is_short_clean_crossing,
    segment_enters_bbox_interior,
)
from .obstacle_pool import _PIN_STUB_HALF_MM, Kind, Obstacle, ObstaclePool
from .pwr_flag_glyph_ink import pwr_flag_ink_rects
from .stacked_gap import (
    _STACKED_MIN_GAP_MM,
    _STACKED_NARROW_AXIS_MM,
)
from .stacked_gap import (
    line_cluster_min_gap as _line_cluster_min_gap,
)
