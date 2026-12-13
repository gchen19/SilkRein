"""Phase 14b: deterministic board (PCB) floorplan from a CircuitSpec.

The placement gap in the emitter is that ``build_pcb`` drops every footprint at
its *schematic* coordinate. This module generates a sensible *board* floorplan
instead, as a deterministic constraint cascade (no stochastic search — that is
the V2 hill-climb refine):

  A. anchors       — connectors to a board edge
  B. cluster       — group parts by ``subsystem`` (role/misc fallback)
  C. intra-pack    — shelf-pack each cluster's courtyards into a rectangle
  D. inter-arrange — order clusters by signal flow, lay them out left→right
  E. critical-snap — decouplers adjacent to their IC power pad
  F. legalize      — push apart until courtyards don't overlap; snap to grid

``place_board(circuit)`` is a pure function of its inputs (deterministic given
the same spec). The result feeds the PCB emitter via ``PartSpec.pcb_at_mm`` /
``pcb_rotation_deg`` (see :meth:`BoardPlacement.apply_to`), keeping the
schematic coordinates untouched.

It reuses the semantic metadata the spec already carries — ``role`` (connector
detection), ``subsystem`` (clustering), ``decouples`` (cap→pin snap), and net
``direction``/``driver`` (signal-flow ordering) — none of which the board side
consumed before. Footprint courtyards come from :mod:`footprint_geom`; the
placement is graded by :func:`board_score.score_board`.

A board-tuned shelf-packer lives here rather than reusing
``sch/cluster_placer.pack_clusters_by_dims`` because the latter bakes in
schematic-only spacing (≈30 mm label-escape margins + a title-block keepout)
that would waste board real estate.

V1 keeps each part's rotation as authored; rotation optimization + a
real-emit-real-score hill-climb refine are the V2 extension.
"""
from __future__ import annotations

import math
import random
import re
import warnings
from collections import Counter
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Optional

from ..pcb_writer import CircuitSpec, PartSpec
from ..recipes.schema import GROUND_ROLE_ALIASES
from . import footprint_geom as geom
from .board_score import BoardScore, score_board

if TYPE_CHECKING:
    from silkroute.core.constraints import Constraint, Constraints

# SR-604: the implementation moved VERBATIM into sibling ``placer_*`` modules,
# cut along this file's section seams. Every name it used to define is
# re-exported so ``board_placer.X`` keeps resolving for every import site.
# Rebinding a name HERE changes nothing the placer calls: each ``placer_*``
# module binds what it uses at import, so a monkeypatch must target the module
# whose code makes the call (e.g. ``placer_rel_anchor._lateral_tuck_bridge``).
from .placer_anchor_geom import (
    _BRIDGE_BALANCE_ROLES,
    _CARDINAL_NORMALS,
    _GROUND_NET_RE,
    _HINT_EDGE_TOL_FRAC,
    _ORIENT_BALANCE_TIE_MM,
    _RANK_ROLE_PRIORITY,
    _SWITCH_NET_RE,
    _TUCK_BARE_ROLES,
    _between_pins_decline,
    _between_pins_pose,
    _bridge_loop_metrics,
    _conn_edge_gap,
    _escape_normal,
    _hinted_escape_normal,
    _infer_decouples,
    _is_ground_net,
    _octant_name,
    _orient_between,
    _orient_min_trace,
    _orient_toward,
    _pack_row_bounded,
    _pad_rects_world,
    _perp_avoid,
    _pin_local_target,
    _RelAnchor,
    _relative_anchors,
    _separate_along_axis,
    _single_pin_seed_pose,
    _strip_systematic_side_hints,
    _trace_conns,
)
from .placer_bridge import (
    _BRIDGE_AXIS_TOL_DEG,
    _BRIDGE_MAX_SPAN_MM,
    _LOOP_ORIENT_PLC_TOL_PCT,
    _LOOP_ORIENT_ROLES,
    _TUCK_LATERAL_MAX_MM,
    _TUCK_LATERAL_STEP_MM,
    _lateral_tuck_bridge,
    _maybe_bridge_to_gnd,
    _quad_abs_area,
    _quad_perimeter,
)
from .placer_cascade import (
    _active_pad_gaps,
    _cluster_rot_candidates,
    _cluster_rotation_search,
    _loop_orient_candidates,
    _loop_orient_metrics,
    _loop_orient_requested,
    _loop_orient_search,
    place_board,
)
from .placer_cluster import (
    _arrange_clusters,
    _cluster_of,
    _cluster_order,
    _group_clusters,
    _pack_cluster,
    _pack_sort_key,
    _snap_decouplers,
)
from .placer_companions import (
    _CLUSTER_BACKOFF_MAX_MM,
    _CLUSTER_BACKOFF_STEP_MM,
    _FB_HINT_BIAS_MM,
    _HB_COMPANION_STANDOFF_MM,
    _HB_MAX_STANDOFF_MM,
    _HB_PAIR_GAP_MM,
    _OCTANT_VECTORS,
    _ORPHAN_TUCK_MAX_HALF_MM,
    _OUTWARD_MIN,
    _is_tuckable_orphan,
    _place_config_pullups,
    _place_fb_trip_dividers,
    _place_half_bridges,
    _place_input_cap_cluster,
    _place_output_cap_row,
    _placed_obstacle_aabbs,
    _pull_orphans_near_ic,
)
from .placer_constraints import (
    _EDGE_OUTWARD,
    _apply_keep_together,
    _edge_connector_constraints,
    _explicit_outline_rect,
    _orient_pads_outward,
    _part_half_extents,
    _resolve_constraints,
    _resolve_edge_anchor,
)
from .placer_global import (
    _count_courtyard_overlaps,
    _global_place_adaptive,
    _resolve_enclosure_heights,
    _total_courtyard_overlap_area,
)
from .placer_legalize import (
    _SILK_ROOM_MM,
    _clamp_to_region,
    _compute_outline,
    _courtyard_bbox,
    _escape_wedged,
    _legalize,
    _min_clear_slide,
    _penetration,
    _push_apart,
    _resolve_cluster_clearances,
    _resolve_pad_shorts,
    _resolve_routing_channel,
    _silk_room_inflation,
    _snap_to_grid_keeping_courtyards,
)
from .placer_refine import (
    REFINE_VERDICTS,
    _board_partners,
    _gen_board_move,
    _min_cross_net_pad_gap,
    _objective_key,
    _orient_facing_count,
    _pad_net_map,
    _refine,
    _refine_once,
    _reside_move,
    _seed_anchor_penalty,
    _sign_step,
    _undoes_forced_rotation,
    refine_verdict_histogram,
)
from .placer_rel_anchor import _apply_relative_anchors
from .placer_types import (
    _CONSIDERATIONS_ANCHOR_RELAX,
    _CONSIDERATIONS_ANNEAL_GAP_MM,
    _CONSIDERATIONS_GAP_FLOOR_MM,
    _CONSIDERATIONS_OUTLINE_PAD_MM,
    _DEFAULT_ROUTING_CHANNEL_MM,
    PACK_ORDERS,
    PLACEMENT_STRATEGIES,
    BoardPlacement,
    BoardPlacerConfig,
    placer_config,
)
