"""Pipeline glue — run the sch_gd layers end-to-end on a real spec.

Wires the new layers to the EXISTING symbol catalog + geometry helpers (reuse,
not fork):

    parse spec → catalog → Step-6 placement (solve_layout) → pin world-coords
    → Step-4 wire/label classify → Step-7 route → Geometry
    → light Geometry→ObstaclePool adapter → boundary_score + Step-2 legibility

Everything threads an optional :class:`Diagnostics` so a whole run is explainable.

Scope (v1 glue): exercises Steps 4 / 6 / 7 + diagnostics + the net-aware Step-2
whitespace term (which finally works because the adapter names body obstacles by
*ref*, unlike the legacy pool). It does NOT yet do template motifs (Step 5),
Louvain grouping / flow constraints (Step 8 — so placement runs springs +
non-overlap only), or precise label/power glyph geometry (the adapter registers
bodies + wires + subsystem regions, so boundary_score sees the structural signals
— body overlap, wire-through-body, cross-cluster-wire — but not label/pin-text
collisions). Enough to run sample problems and find tuning needs.
"""

from __future__ import annotations

import math
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Optional

from silkrein.core.authoring.pcb.spec_model import PartSpec
from silkrein.core.authoring.sch.pose import schematic_view
from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
from silkrein.parts.authoring.symbol_text import symbol_snapshot

from ..sch.boundary_score import BoundaryScore, score_pool
from ..sch.emit import net_intent_properties as _net_intent_properties
from ..sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from ..sch.keepout import label_aware_half_extents
from ..sch.multi_unit_instances import (
    _expand_multi_unit_instances,
    bond_common_pin_renderings,
)
from ..sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_body_obstacle,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)
from ..sch.placement.decoupler_snap import _looks_like_decoupler
from ..sch.placement.sheet import sheet_geometry_for
from ..sch.power_symbols import power_symbol_for
from ..sch.pwr_flag_completeness import classify_pwr_flag_nets
from . import build_deadline as _build_deadline
from . import build_memo
from . import declared_motif_steer as _declared
from . import run_stats as _run_stats
from . import work_bound as _work_bound
from ._util import (
    _GRID_MM,
    _XY,
    _assign_extra_units,
    _BBox,
    _bbox_interior_hit,
    _bbox_overlap_area,
    _catalog_for,
    _emitted_pads,
    _half_extent,
    _is_transistor_ref,
    _is_unconnected_pseudo_net,
    _lib_id,
    _near_pt,
    _net_refs,
    _on_seg,
    _pad_on_net,
    _segs_cross,
    _segs_overlap_collinear,
    _snap_grid,
    anchor_inside_foreign_body,
    exterior_label_anchor,
    plain_label_bbox,
    seg_point_dist,
    segments_touch,
)
from .diagnostics import Diagnostics

# SR-604: everything but ``_maybe_synth_ic_symbols``, ``_run_once``,
# ``_ship_frame_lex_cost``, ``_gate_legibility_refine_final_frame``,
# ``_gate_connection_aware_orient``, ``run_on_spec``, ``select_best_levers``
# moved VERBATIM into sibling modules, cut along this file's dependency seams
# (result -> occupancy -> divider; _run_once, its two re-entrant gates and the
# entry points stay here). Every moved name is re-exported so ``glue.X`` keeps
# resolving for every import site. Rebinding a MOVED name HERE changes nothing
# the moved code calls: each sibling binds what it uses at import, so a
# monkeypatch must target the module whose code makes the call (e.g.
# ``glue_occupancy._declash_nudge``). Code that stayed here still looks its
# names up here.
# ruff: noqa: F401
from .glue_divider import (
    _find_floater_dividers,
    _pad_world_map,
    _pose_tap_at,
    _pt_near,
    _remap_part_rigid,
    _restack_divider,
    _stack_divider_floaters,
)
from .glue_occupancy import (
    _DECLASH_MAX_ROUNDS,
    _apply_dangling_label_gate,
    _apply_terminal_fuse_gate,
    _coincident_foreign_pin_tips,
    _collapse_label_run,
    _declash_nudge,
    _faithful_title_bboxes,
    _group_same_net_pin_labels,
    _nudge_pierced_hosts,
    _pinned_report,
    _power_out_pads,
    _title_bboxes,
    _to_pool,
)
from .glue_options import _RunOptions
from .glue_result import (
    _BLOCK_GAP_MM,
    RunResult,
    _pack_block_offsets,
)

# SR-1669: the frame and lever stages extracted from ``_run_once`` (the last
# ``_stage_*`` in glue.py) moved VERBATIM into sibling modules, cut along this
# file's dependency seams (frame, levers; the _run_once driver, its gates and
# entry points stay here). Every moved name is re-exported so ``glue.X`` keeps
# resolving for every import site. Rebinding a MOVED name HERE changes nothing
# the moved code calls: each sibling binds what it uses at import, so a
# monkeypatch must target the module whose code makes the call (e.g.
# ``glue_stages_frame._stage_prepare``). Code that stayed here still looks its
# names up here.
# ruff: noqa: F401
from .glue_stages_frame import (
    _maybe_synth_ic_symbols,
    _stage_pin_tip_declash,
    _stage_prepare,
    _stage_result,
    _stage_terminal_fuse_gate,
    _stage_terminal_open_gate,
)

# SR-1669: the actor stages extracted from ``_run_once`` (``_stage_*``, second
# half) moved VERBATIM into sibling modules, cut along this file's dependency
# seams (labels, hygiene, refine; the _run_once driver, its gates and entry
# points stay here). Every moved name is re-exported so ``glue.X`` keeps
# resolving for every import site. Rebinding a MOVED name HERE changes nothing
# the moved code calls: each sibling binds what it uses at import, so a
# monkeypatch must target the module whose code makes the call (e.g.
# ``glue_stages_hygiene.resolve_wire_crossings``). Code that stayed here still
# looks its names up here.
# ruff: noqa: F401
from .glue_stages_hygiene import (
    _stage_crossing_reroute,
    _stage_flag_need,
    _stage_flag_occupancy,
    _stage_flag_place,
    _stage_hygiene_first_pass,
    _stage_hygiene_pin_stub_pass,
    _stage_hygiene_pin_text_pass,
    _stage_hygiene_scorers,
    _stage_hygiene_uncross_pass,
    _stage_reroute_scorers,
    _stage_wire_hygiene,
)
from .glue_stages_labels import (
    _stage_bus_span_check,
    _stage_convert_label_rescue,
    _stage_dangling_label_gate,
    _stage_guarded_label_slide,
    _stage_interior_pin_leaders,
    _stage_ipll_targets,
    _stage_ipll_tools,
    _stage_label_column_tools,
    _stage_label_slide,
    _stage_port_labels,
    _stage_trunk_and_column_labels,
    _stage_trunk_label_tools,
    _stage_trunk_to_label,
)
from .glue_stages_levers import (
    _stage_divider_restack,
    _stage_group_pin_labels,
    _stage_host_nudge,
)

# SR-1669: the twelve construction stages extracted from ``_run_once``
# (``_stage_*``) moved VERBATIM into sibling modules, cut along this file's
# dependency seams (place -> wire; the _run_once driver, its gates and entry
# points stay here). Every moved name is re-exported so ``glue.X`` keeps
# resolving for every import site. Rebinding a MOVED name HERE changes nothing
# the moved code calls: each sibling binds what it uses at import, so a
# monkeypatch must target the module whose code makes the call (e.g.
# ``glue_stages_wire.segments_touch_foreign``). Code that stayed here still
# looks its names up here.
# ruff: noqa: F401
from .glue_stages_place import (
    _stage_center_on_sheet,
    _stage_layer2_templates,
    _stage_layout_plan,
    _stage_pack_blocks,
    _stage_pair_motifs,
    _stage_pin_geometry,
    _stage_place_parts,
    _stage_post_template_placement,
)
from .glue_stages_refine import (
    _stage_derake_convert,
    _stage_derake_diagnosis,
    _stage_derake_uncross,
    _stage_emit_obj_lex_scorer,
    _stage_glyph_label_refine,
    _stage_legibility_refine,
    _stage_legibility_score,
    _stage_power_glyph_pierce,
)
from .glue_stages_wire import (
    _stage_classify_nets,
    _stage_complete_geometry,
    _stage_declash_seed,
    _stage_route_wire_nets,
)
from .ir import Geometry, LabelGlyph, NetGraph, PowerSym, WireSeg

# Phase 2: shared leaf utilities moved to sch_gd/_util.py. Re-imported here so
# every glue call site + the test suite's `from ...glue import <_name>` paths
# keep working (the _XY/_BBox aliases, the grid snap, and the catalog/geom
# helpers are referenced module-wide).
from .label_justify_guard import lever_on as _lever_on
from .layer0_invariants import legibility_score
from .layer0_invariants.legibility import build_ref_nets, whitespace_penalty
from .layer1_geometry.crossing_wire_first import make_ctx as _wire_first_ctx
from .layer1_geometry.maze_router import hop_wire_segs, maze_hook, route_net_hops
from .layer1_geometry.orient import (
    _cap_supply_pads,
    # Phase 2: 2-pin orient helper + cap supply-pad map moved here (the
    # connection_aware_orient GATE stays in glue — it re-enters _run_once).
    _orient_two_pin,
)
from .layer1_geometry.placement import (
    PlaceNode,
    _fanout_indicator_motif,
    # Phase 2: band-seed + the pin_anchor / stat_fanout placement levers moved here.
    _seed_by_block,
    _snap_signal_resistors,
    settle_snapped_nonoverlap,
    solve_layout,
)
from .layer1_geometry.power_glyph_refine import (
    _place_flags,
    _place_power_keepout,
    # Phase 2: keepout-aware power-symbol placement + PWR_FLAG de-stack moved here.
    _pwr_footprint,
)
from .layer1_geometry.routing import (
    # Phase 2: power-rail grouping + connectivity repair moved here. Re-imported so
    # _run_once + the test suite's `from ...glue import <_name>` paths keep working.
    _PIN_KEEPOUT_MM,
    DEFAULT_ROUTER,
    _hop_rakes,
    _rail_power_net,
    _repair_floating_pins,
    _RoutedHop,
    make_router,
    pin_stub_keepout,
    resolve_inter_net_crossings,
    resolve_pin_stub_rakes,
    route_off_foreign_tracks,
    segments_touch_foreign,
    split_wires_at_own_pin_tips,
)
from .layer1_geometry.wire_label import (
    _SLIDE_GREEDY_CAP,
    _SLIDE_GREEDY_CAP_ECLIPSE,
    NetFeatures,
    NetRender,
    _greedy_keep_slides,
    # Phase 2: net-label geometry passes moved here (used by _run_once).
    _horizontalize_net_labels,
    _slide_labels_off_annotations,
    classify_net,
)
from .layer2_templates import TemplateContext, apply_templates

# Phase 2: comb planner (single-column decap-bank IC lane placement) moved to
# layer2_templates/comb.py. Re-imported so _run_once (comb_replace / emit_teeth
# call sites) + the test suite's `from ...glue import <_name>` paths keep working.
from .layer2_templates.comb import (
    _comb_replace_decaps,
    _decap_anchored_groups,
    _emit_comb_teeth,
)
from .layer2_templates.coupled_mirror import _apply_coupled_mirror
from .layer2_templates.current_mirror import _apply_current_mirror
from .layer2_templates.decoupler import (
    # Phase 2: decap de-collision (spread same-pin siblings + evict from pin field).
    _decoupler_outward_axes,
    _evict_decaps_from_pin_field,
    _spread_decoupler_caps,
)

# Phase 2: trigger detectors moved to layer3_judgment/detectors.py. Re-imported
# here so _run_once (port_labels / stat_fanout call sites), the selector cascade,
# and the test suite's `from ...glue import <_name>` paths keep working.
from .layer3_judgment.detectors import (
    _BUS_ALIGNED_CEIL_MM,
    _BUS_SCATTER_TRIGGER_MM,
    _coupled_pair_for_mirror,
    _coupled_pair_internal_nets,
    _detect_indicator_motif,
    _dropped_port_nets,
    _has_comb_bank,
    _has_fb_divider,
    _has_indicator_motif,
    _signal_bus_scatter,
)
from .layer3_judgment.grouping import build_layout_plan
from .occupancy import Occupancy as _Occupancy
from .occupancy import justify_for_label_outward as _justify_for_label_outward
from .occupancy import power_symbol_bbox as _power_symbol_bbox
from .occupancy import rotation_for_label_outward as _rotation_for_label_outward
from .occupancy import rotation_for_outward as _rotation_for_outward
from .pinned_sheet import hold as _hold_pinned_sheet
from .pwr_flag_naming import name_flag_only_nets

# Phase 2: serialized-artifact scoring helpers moved to sch_gd/scoring.py (the
# Phase-4 staging ground). Re-imported here so the selector cascade + the orient
# gate + the test suite's `from ...glue import <_name>` paths keep working.
from .scoring import (
    _honest_lex_area,
    _orient_metrics,
    _orient_override_metrics,
    _overlay_short_count,
    _serialized_caption_overlaps,
    _serialized_lex,
    _serialized_visual,
    selection_lens_kwargs,
)

# Phase 2: lever selection moved to sch_gd/selection.py; slice 6 deleted the
# cascade there — the registry (registry.py) is THE selector and these are the
# shared primitives it composes. selection imports _run_once from glue LAZILY
# (inside its candidate builders), so glue can import it here at module top
# without a cycle. Re-exported so run_on_spec / select_best_levers + the test
# suite's `from ...glue import <_name>` paths keep working.
from .selection import (
    _AUTO_LEVER_CANDIDATES,
    _AUTO_LEVER_MAX_PARTS,
    _AUTO_LEVER_MIN_AREA_GAIN,
    _DEFAULT_LEVER_CANDIDATES,
    _auto_select_levers,
    _design_is_small,
    _override_holds,
    _pick_best_lever_run,
    _spec_key,
    above_gate_levers,
    auto_lever_gate_report,
    pin_gate_report,
)
from .struck_label_flip import ship_label_flip as _ship_label_flip

# --- the run ----------------------------------------------------------------

#: SR-1472 — the ONLY parameters the connection_aware_orient gate may withhold
#: from its inner ``_run_once``, each for a structural reason. Module level on
#: purpose: as a local it would land in ``locals()`` and be forwarded as a
#: kwarg, which is a ``TypeError`` at the inner call.
_CAO_GATE_EXCLUDES = ("spec", "diag", "connection_aware_orient",
                      "_orient_overrides", "_declash_seed", "_declash_round")


def _counted_rerun(kind, spec, **kw):
    """SR-1865: count one pipeline re-run of ``kind`` (``build_work``), then run it.
    Kept out of ``_run_once`` so its statement budget (PLR0915) does not grow."""
    _run_stats.bump(kind)
    with _work_bound.rerun(kind):                       # SR-3114
        return _run_once(spec, **kw)


def _run_once(
    spec: dict,
    *,
    router_strategy: str = "bendmin",
    wire_mst_order: bool = False,
    synth_ic_symbols: bool | None = None,
    do_score: bool = True,
    pinned_refs: dict | None = None,
    hex_label_nets=(),
    use_plan: bool = True,
    use_templates: bool = True,
    align_rail_banks: bool = False,
    avoid_foreign_pins: bool = True,
    power_avoid_wires: bool = False,
    joint_power_annotation: bool = False,
    legibility_refine: bool = True,
    legibility_refine_guard: bool = False,
    power_glyph_refine: bool = False,
    power_glyph_avoid_pierce: bool = False,
    power_glyph_destack: bool = False,
    power_glyph_avoid_body_overlap: bool = False,
    wire_hygiene: bool = True,
    terminal_fuse_gate: bool = True,
    dangling_label_gate: bool = True,
    pin_tip_declash_gate: bool = True,
    _declash_seed: dict | None = None,
    _declash_round: int = 0,
    glyph_pierce_refine: bool = True,
    host_nudge: bool = False,
    group_same_net_pin_labels: bool = False,
    label_outward_justify: bool | None = None,
    label_eclipse_slides: bool = False,
    interior_pin_labels: bool = False,
    stack_divider_floaters: bool = False,
    derake_uncross: bool = False,
    derake_body_ride: bool = False,
    decap_anchor: bool = False,
    pin_anchor: bool = False,
    port_label_annotation_zones: bool = False,
    net_hyperedge_star: bool = False,
    coupled_mirror: bool = False,
    current_mirror: bool = False,
    stat_fanout: bool = False,
    legibility_weights=None,
    refine_cap_clearance_mm: float = 3.81,
    refine_spread_mm: float = 3.81,
    cap_caption_decrowd: bool = False,
    align_decaps: bool = False,
    use_bypass_rail: bool = True,
    bypass_rail_all_edges: bool = False,
    bypass_bank_multi_pin: bool = False,
    bootstrap_cap: bool = False,
    fb_divider: bool = False,
    compensation_network: bool = False,
    multi_channel_repeat: bool = False,
    timer_555: bool = True,
    quad_ic_carrier: bool = False,
    decap_power_hop: bool = False,
    lane_pairing: bool = False,
    comb_planner: bool = False,
    lane_arbiter: bool = False,
    pullup_column: bool = False,
    open_lanes: str | None = None,
    pin_pose: str | None = None,
    slide_salvage: bool = False,
    connector_ic_compact: bool = False,
    connection_aware_orient: bool = False,
    port_labels: bool = False,
    wire_net_names: bool = False,
    _orient_overrides: Optional[dict] = None,
    _decap_fan_out: bool = False,
    _ship_member_body_repair: bool = False,
    diag: Optional[Diagnostics] = None,
    # SR-1669: each keyword is documented on its ``_RunOptions`` field (glue_options.py).
) -> RunResult:
    """Run the new layers on a circuit spec dict and return a diagnosable result.

    This is the SINGLE-CANDIDATE primitive — one deterministic placement pass with
    exactly the levers the caller passes. The public ``run_on_spec`` is a thin
    wrapper that, on a BARE call for a SMALL design, auto-selects the best lever
    combo over this primitive (the R8 win); see ``run_on_spec`` /
    ``_auto_select_levers``. Mechanism A/B tests call this via the wrapper with an
    explicit kwarg, which bypasses selection, so they stay single-candidate.

    ``use_plan=True`` runs Step-8 grouping: parts are seeded into per-block bands
    and cross-block springs are down-weighted, so subsystems separate. With
    ``use_plan=False`` placement seeds from the spec positions with uniform
    springs (the pre-Step-8 baseline) — useful for A/B.

    ``power_avoid_wires`` adds the routed wires + net labels to the live
    occupancy the power-symbol placer queries, so a symbol prefers (as a SOFT
    tiebreaker, within its stub tier) a spot clear of a foreign net's wire — the
    "power symbol on a routed wire" defect. Default OFF: it perturbs anchor
    positions, and the production scorer's ``dense_anchor_cluster`` HARD is
    hypersensitive to that on dense GND banks (bq25622 / dual_ldo), so it is
    opt-in until the placer also models anchor-spread (see the occupancy plan).

    ``joint_power_annotation`` (default OFF) adds each part's DEFAULT
    Reference/Value text boxes to the power occupancy as SOFT obstacles, so a
    power glyph yields (within its stub tier) to where the annotation wants to be.
    Measured NET-NEGATIVE (same cascade as ``power_avoid_wires``): perturbing a
    power anchor shifts what the serializer's annotation placer then does, and on
    mcu that re-introduced a ``label_over_annotation`` (0→1 HARD). The productive
    direction is the ANNOTATION adapting to power (the tier-aware fallback in
    serialize, always on) — the last-stage, cascade-free actor — NOT moving power.
    Kept opt-in for experimentation; the real lever needs joint per-cluster
    placement, not a soft nudge that cascades. See the occupancy plan §11.
    """
    label_outward_justify = _lever_on(spec, {"label_outward_justify": label_outward_justify})
    # SR-217 wholesale final-frame guard: dispatch FIRST, before any other local
    # is created, so ``locals()`` is exactly the parameter dict (robust to future
    # lever additions — no hand-maintained passthru list to drift). The gate
    # re-enters _run_once once per arm with the guard flag stripped, so there is
    # no recursion. Guard OFF (the default) skips this block entirely ⇒
    # byte-identical behavior.
    if legibility_refine_guard and legibility_refine:
        _passthru = {k: v for k, v in locals().items()
                     if k not in ("spec", "diag", "legibility_refine_guard")}
        return _gate_legibility_refine_final_frame(spec, _passthru, diag=diag)

    # SR-1125: the same locals()-is-the-parameter-dict trick, captured for the
    # pin-tip declash gate's re-entry at the tail (see there). Taken HERE, before
    # any other local exists, so it can never drift as levers are added.
    _declash_passthru = {k: v for k, v in locals().items()
                         if k not in ("spec", "diag", "_declash_seed",
                                      "_declash_round")}

    # SR-1472: the connection_aware_orient gate's passthru, captured by the SAME
    # locals()-is-the-parameter-dict trick and for the same reason. It used to be
    # a hand-typed ``dict(...)`` of 48 keys against a 63-parameter signature, and
    # the 10 levers it missed — pinned_refs, hex_label_nets, align_rail_banks,
    # pin_tip_declash_gate, label_eclipse_slides, interior_pin_labels,
    # stat_fanout, cap_caption_decrowd, lane_arbiter, wire_net_names — were
    # SILENTLY reverted to the module default by the gate's inner _run_once.
    # That inner call is the frame that ships, so a caller's value was honoured
    # at depth 1 and discarded at depth 2, on the 14 corpus fixtures whose combo
    # carries this lever.
    #
    # The exclusions are the only hand-maintained part, and each has a reason:
    #   spec / diag                  — passed positionally / separately
    #   connection_aware_orient      — re-passing it would recurse into the gate
    #   _orient_overrides            — the gate sets it per candidate; that IS
    #                                  what makes the inner call a leaf
    #   _declash_seed/_declash_round — the declash gate's own re-entry markers,
    #                                  not this gate's to forward
    _cao_passthru = {k: v for k, v in locals().items()
                     if k not in _CAO_GATE_EXCLUDES
                     and k != "_declash_passthru"}
    # SR-1669: every keyword as one frozen value for the extracted stages — built AFTER the
    # three locals() captures above, which must see nothing but the parameters.
    opts = _hold_pinned_sheet(spec, _RunOptions(      # #839: pins do not move
        **_declash_passthru, _declash_seed=_declash_seed, _declash_round=_declash_round))

    # Canonicalize-at-entry (Phase 3 slice 3, E1d): the emit is a pure function
    # of spec CONTENT — parts/nets/node list order is the universal placement
    # tie-break (node order IS the spring-chain topology), so two orderings of
    # the same circuit must not produce different schematics. The SEMANTIC
    # canonical order reproduces the hand-authored hub-first convention (see
    # spec_canon). Idempotent; sch_gd-only (parse_spec / the PCB path untouched).
    from .spec_canon import canonicalize_spec_order
    spec = canonicalize_spec_order(spec)
    diag = diag if diag is not None else Diagnostics()
    _diag_mark = len(diag.records)   # SR-1556: a gated-place re-run drops this run's records
    # connection_aware_orient (EXPERIMENTAL) → emit-and-score gate, re-entering with concrete
    # _orient_overrides; the logic lives in _gate_connection_aware_orient + orient.py.
    if connection_aware_orient and _orient_overrides is None:
        _passthru = _cao_passthru
        return _gate_connection_aware_orient(spec, _passthru, diag=diag)
    (spec, circuit, catalog, _mu_alias, parts, _user_place, _places) = _stage_prepare(
        opts, spec=spec, diag=diag
    )

    plan, block_of = _stage_layout_plan(
        opts, circuit=circuit, diag=diag
    )

    (halves, nodes, pinned_poses, connector_ic_owned, power_glyph_refine,
     power_glyph_avoid_pierce, align, _snapped_rs) = _stage_place_parts(
        opts, parts=parts, catalog=catalog, plan=plan, block_of=block_of, circuit=circuit,
        diag=diag, _user_place=_user_place, _places=_places,
        power_glyph_avoid_pierce=power_glyph_avoid_pierce, power_glyph_refine=power_glyph_refine
    )

    _stage_pack_blocks(
        opts, plan=plan, parts=parts, halves=halves, diag=diag
    )

    (_l2_engaged, _l2_tried, _l2_fired, merged_coupled, coupled_decaps,
     power_glyph_refine, cm_moved, mcr_owned, mcr_merged) = _stage_pair_motifs(
        opts, parts=parts, circuit=circuit, catalog=catalog, diag=diag, halves=halves,
        power_glyph_refine=power_glyph_refine
    )

    pin_xy, pin_outward = _stage_pin_geometry(
        opts, parts=parts, catalog=catalog
    )

    _user_placed = _stage_center_on_sheet(
        opts, parts=parts, halves=halves, _places=_places, _user_place=_user_place,
        catalog=catalog, circuit=circuit, nodes=nodes, connector_ic_owned=connector_ic_owned,
        mcr_owned=mcr_owned, merged_coupled=merged_coupled, coupled_decaps=coupled_decaps,
        cm_moved=cm_moved, diag=diag
    )

    (template_wires, template_power_symbols, template_labels,
     template_label_nets, template_annotation_hints, handled_nets,
     handled_parts, bypass_owned, _user_posed, _l2_rerun_spec,
     _l2_tried, _l2_fired) = _stage_layer2_templates(
        opts, circuit=circuit, catalog=catalog, parts=parts, pin_xy=pin_xy,
        coupled_decaps=coupled_decaps, connector_ic_owned=connector_ic_owned, mcr_owned=mcr_owned,
        align=align, diag=diag, spec=spec, _user_placed=_user_placed, _l2_engaged=_l2_engaged,
        _l2_tried=_l2_tried, _l2_fired=_l2_fired, _diag_mark=_diag_mark
    )

    # SR-1669: the re-run itself happens HERE, in the driver, so the Layer-2 stage can end at a
    # value instead of returning from _run_once. Nothing ran between the old in-place
    # ``return`` (the last statement of ``if use_templates:``) and this line.
    if _l2_rerun_spec is not None:
        del diag.records[_diag_mark:]
        return _counted_rerun("place_reruns", _l2_rerun_spec, **_declash_passthru,
                              diag=diag, _declash_seed=_declash_seed,
                              _declash_round=_declash_round)

    (fanned_indicator_hints, _l2_tried, _l2_fired, lane_owned,
     lane_hints, comb_caps, comb_plan) = _stage_post_template_placement(
        opts, _l2_tried=_l2_tried, parts=parts, circuit=circuit, catalog=catalog, halves=halves,
        diag=diag, _l2_fired=_l2_fired, _l2_engaged=_l2_engaged, template_wires=template_wires,
        connector_ic_owned=connector_ic_owned, bypass_owned=bypass_owned, _places=_places,
        coupled_decaps=coupled_decaps, mcr_owned=mcr_owned, align=align, _snapped_rs=_snapped_rs,
        handled_parts=handled_parts, nodes=nodes, _user_posed=_user_posed
    )

    (ref_bboxes, part_sheet, part_sub, ref_nets, small_2pin, decap_refs,
     pin_tips, circuit) = _stage_declash_seed(
        opts, parts=parts, diag=diag, catalog=catalog, circuit=circuit, pin_xy=pin_xy,
        _mu_alias=_mu_alias
    )

    net_render, net_wire_pins = _stage_classify_nets(
        opts, circuit=circuit, handled_nets=handled_nets, part_sheet=part_sheet, part_sub=part_sub,
        merged_coupled=merged_coupled, cm_moved=cm_moved, mcr_merged=mcr_merged,
        ref_bboxes=ref_bboxes, pin_xy=pin_xy, diag=diag, template_label_nets=template_label_nets
    )

    (pin_keepout, router, geometry, routed_hops, _pre_hop_wires,
     _hop_wires_end, counts) = _stage_route_wire_nets(
        opts, pin_tips=pin_tips, pin_outward=pin_outward, parts=parts,
        template_wires=template_wires, template_power_symbols=template_power_symbols,
        template_labels=template_labels, template_annotation_hints=template_annotation_hints,
        fanned_indicator_hints=fanned_indicator_hints, lane_hints=lane_hints,
        net_wire_pins=net_wire_pins, circuit=circuit, ref_bboxes=ref_bboxes, small_2pin=small_2pin,
        diag=diag, pin_xy=pin_xy, net_render=net_render, _l2_engaged=_l2_engaged
    )

    _lab_justify, pwr_pin_owner, label_pin_owner, pin_count = _stage_complete_geometry(
        opts, geometry=geometry, parts=parts, catalog=catalog, comb_plan=comb_plan,
        circuit=circuit, router=router, ref_bboxes=ref_bboxes, pin_keepout=pin_keepout, diag=diag,
        net_render=net_render, pin_xy=pin_xy, pin_outward=pin_outward, small_2pin=small_2pin,
        decap_refs=decap_refs, pin_tips=pin_tips, cm_moved=cm_moved
    )

    (_build_label_slide_occ, locc, label_own_body, driven_power_nets,
     pwr_flag_need) = _stage_label_slide(
        opts, ref_bboxes=ref_bboxes, pin_tips=pin_tips, parts=parts, catalog=catalog,
        geometry=geometry, circuit=circuit, net_render=net_render
    )

    _stage_guarded_label_slide(
        opts, locc=locc, geometry=geometry, parts=parts, catalog=catalog,
        driven_power_nets=driven_power_nets, label_pin_owner=label_pin_owner,
        pin_outward=pin_outward, diag=diag, label_own_body=label_own_body
    )

    _stage_crossing_reroute(
        opts, routed_hops=routed_hops, spec=spec, geometry=geometry, _hop_wires_end=_hop_wires_end,
        _pre_hop_wires=_pre_hop_wires, parts=parts, catalog=catalog,
        driven_power_nets=driven_power_nets, circuit=circuit, pin_tips=pin_tips, router=router,
        diag=diag
    )

    _stage_legibility_refine(
        opts, geometry=geometry, parts=parts, catalog=catalog, circuit=circuit,
        driven_power_nets=driven_power_nets, bypass_owned=bypass_owned, comb_caps=comb_caps,
        lane_owned=lane_owned, _user_posed=_user_posed, mcr_owned=mcr_owned, align=align,
        diag=diag, ref_bboxes=ref_bboxes, pin_tips=pin_tips, pin_xy=pin_xy
    )

    _mbr_pending = _stage_wire_hygiene(
        opts, spec=spec, geometry=geometry, parts=parts, catalog=catalog,
        driven_power_nets=driven_power_nets, circuit=circuit, pin_tips=pin_tips,
        pin_outward=pin_outward, net_render=net_render, ref_bboxes=ref_bboxes, router=router,
        pwr_pin_owner=pwr_pin_owner, diag=diag, pin_xy=pin_xy, small_2pin=small_2pin,
        pwr_flag_need=pwr_flag_need
    )

    _stage_port_labels(
        opts, catalog=catalog, circuit=circuit, parts=parts, pin_xy=pin_xy,
        pin_outward=pin_outward, pin_count=pin_count, geometry=geometry, ref_bboxes=ref_bboxes,
        pin_tips=pin_tips, diag=diag
    )

    _wf = _wire_first_ctx(circuit, pin_tips, pin_outward, ref_bboxes, net_render, geometry,
                          maze_hook(router),  # SR-3245: wires before labels at a crossing
                          lanes_tried=opts.open_lanes is not None)  # SR-3166
    convert_label_owner, _convert_label_refs = _stage_power_glyph_pierce(
        opts, geometry=geometry, parts=parts, catalog=catalog, circuit=circuit, diag=diag,
        driven_power_nets=driven_power_nets, pin_xy=pin_xy, pin_outward=pin_outward,
        _lab_justify=_lab_justify, net_render=net_render, wire_first=_wf)  # SR-2857: L3 look-ahead

    _stage_trunk_and_column_labels(
        opts, circuit=circuit, geometry=geometry, parts=parts, catalog=catalog,
        driven_power_nets=driven_power_nets, pin_xy=pin_xy, pin_outward=pin_outward,
        _lab_justify=_lab_justify, net_render=net_render, convert_label_owner=convert_label_owner,
        _convert_label_refs=_convert_label_refs, diag=diag, spec=spec, pin_tips=pin_tips,
        wire_first=_wf
    )

    _stage_host_nudge(
        opts, spec=spec, geometry=geometry, parts=parts, catalog=catalog, circuit=circuit,
        driven_power_nets=driven_power_nets, diag=diag
    )

    _stage_glyph_label_refine(
        opts, power_glyph_refine=power_glyph_refine,
        power_glyph_avoid_pierce=power_glyph_avoid_pierce, connector_ic_owned=connector_ic_owned,
        geometry=geometry, parts=parts, catalog=catalog, driven_power_nets=driven_power_nets,
        circuit=circuit, diag=diag, ref_bboxes=ref_bboxes, pin_tips=pin_tips, pin_xy=pin_xy
    )

    _stage_group_pin_labels(
        opts, geometry=geometry, diag=diag
    )

    _stage_divider_restack(
        opts, geometry=geometry, spec=spec, parts=parts, catalog=catalog, circuit=circuit,
        driven_power_nets=driven_power_nets, diag=diag, ref_bboxes=ref_bboxes, pin_tips=pin_tips,
        pin_xy=pin_xy
    )

    _stage_derake_uncross(
        opts, circuit=circuit, pin_tips=pin_tips, ref_bboxes=ref_bboxes, geometry=geometry,
        catalog=catalog, parts=parts, spec=spec, driven_power_nets=driven_power_nets,
        pin_xy=pin_xy, pin_outward=pin_outward, _lab_justify=_lab_justify, net_render=net_render,
        convert_label_owner=convert_label_owner, _convert_label_refs=_convert_label_refs, diag=diag
    )

    _stage_convert_label_rescue(
        opts, convert_label_owner=convert_label_owner, geometry=geometry, parts=parts,
        catalog=catalog, driven_power_nets=driven_power_nets, circuit=circuit,
        _build_label_slide_occ=_build_label_slide_occ, pin_outward=pin_outward, diag=diag
    )

    _stage_interior_pin_leaders(
        opts, geometry=geometry, parts=parts, catalog=catalog, driven_power_nets=driven_power_nets,
        circuit=circuit, pin_tips=pin_tips, ref_bboxes=ref_bboxes,
        convert_label_owner=convert_label_owner, pin_xy=pin_xy, pin_outward=pin_outward, diag=diag
    )

    _stage_terminal_open_gate(
        opts, geometry=geometry, circuit=circuit, pin_tips=pin_tips, net_render=net_render,
        diag=diag, parts=parts, catalog=catalog, ref_bboxes=ref_bboxes  # #965: pins settle
    )

    _stage_terminal_fuse_gate(
        opts, geometry=geometry, circuit=circuit, net_render=net_render, pin_xy=pin_xy,
        pin_outward=pin_outward, pin_tips=pin_tips, diag=diag
    )

    _wnn_report = _stage_dangling_label_gate(
        opts, geometry=geometry, circuit=circuit, catalog=catalog, parts=parts, spec=spec,
        pin_tips=pin_tips, diag=diag, ref_bboxes=ref_bboxes
    )

    (whitespace_global, whitespace_netaware, score, legibility, layer2) = _stage_legibility_score(
        opts, ref_bboxes=ref_bboxes, ref_nets=ref_nets, geometry=geometry, parts=parts,
        catalog=catalog, driven_power_nets=driven_power_nets, part_sub=part_sub, pin_tips=pin_tips,
        _l2_engaged=_l2_engaged, _l2_tried=_l2_tried, _l2_fired=_l2_fired, circuit=circuit
    )

    _declash_rerun_seed, _declash_rerun_spec = _stage_pin_tip_declash(
        opts, parts=parts, circuit=circuit, catalog=catalog, handled_parts=handled_parts,
        _l2_engaged=_l2_engaged, diag=diag, spec=spec, _user_placed=_user_placed, geometry=geometry
    )
    # SR-1669: the re-entry happens HERE, in the driver, so the gate can end at a value.
    # Nothing ran between the old in-place ``return`` (the last statement of every branch
    # that encloses it) and this line.
    if _declash_rerun_seed is not None or _declash_rerun_spec is not None:  # or SR-1821's
        return _counted_rerun("declash_reruns", _declash_rerun_spec or spec,
                              **_declash_passthru, diag=diag,
                              _declash_seed=_declash_rerun_seed or _declash_seed,
                              _declash_round=_declash_round + 1)

    # SR-1565: a ``place`` is a TRADE — it shortens some nets by stretching
    # others — and nothing said so. The legibility lex cannot: it prices a long
    # label-connected net cheaply, so sonde_u shipped three pull-ups ~100 mm
    # from the part they decouple while still reading IMPROVED. Report it here,
    # on the FINAL frame (every mover has run), naming the net and the member
    # that ended furthest. Reports, never repairs: see ``span_report`` for why
    # "carry the satellites" does not survive its own carrier. No ``place``
    # entry ⇒ no records ⇒ byte-identical.
    return _stage_result(
        opts, _user_placed=_user_placed, _user_place=_user_place, parts=parts, circuit=circuit,
        diag=diag, ref_bboxes=ref_bboxes, net_render=net_render, counts=counts, geometry=geometry,
        whitespace_global=whitespace_global, whitespace_netaware=whitespace_netaware, score=score,
        legibility=legibility, catalog=catalog, spec=spec, driven_power_nets=driven_power_nets,
        coupled_decaps=coupled_decaps, lane_owned=lane_owned, layer2=layer2,
        pinned_poses=pinned_poses, _wnn_report=_wnn_report,
        member_body_repair_pending=_mbr_pending,  # SR-2124: see selection.ship_build
        _diag_mark=_diag_mark,  # SR-1062: build_memo replays this build's records
    )


# --- SR-217: wholesale final-frame guard for legibility_refine -----------------

_REFINE_GUARD_EPS = 1e-6


def _ship_frame_lex_cost(res, spec=None):
    """``(honest lex, aw_cost)`` of ``res``'s geometry serialized under the SHIP
    frame (``verification.golden.SERIALIZE_KW`` — the exact final-emit args
    build_project/build_sch ship). This is the artifact-that-ships signal the
    SR-217 guard compares — measured POST-downstream (wire_hygiene /
    glyph_pierce_refine already ran inside ``_run_once``), where the descent's
    in-memory frame is not honest (design/sch_gd_197_vlm_proxy_and_s5_2026-07-11.md
    §5b: hygiene+pierce trade ~+230 area-cost for lex drops at held-out scale,
    swamping the descent's −116).

    Lens (SR-217 enrollment fix, 2026-08-05): with ``spec`` given, the lex comes
    from the CANONICAL spec-aware ship scorer — ``score_schematic(f,
    spec=parse_spec(spec))`` — the same instrument ``shipped_lex`` and the corpus
    lethal/HARD floor assert on (SR-628: gates measure the spec-aware shipped
    artifact, never a spec-blind frame). The original spec-blind
    ``score_pool(detect_net_merge=True)`` pool lens (kept as the ``spec=None``
    fallback) can HALLUCINATE a lethal the artifact does not carry (deep-review
    EXP-B2; measured on max38641@{port_labels}: pool sees a phantom
    ``wire_through_foreign_pin`` on the refined arm and the guard then reverted
    to an artifact with a REAL 3.1 mm² body_overlap + 2 body_over_foreign_pin —
    (0,0,8,10) → (0,3,12,13) at the canonical lens, flipping the always-green
    corpus lethal floor red). ``aw_cost`` still weights the violations over the
    parsed pool areas, same instrument as before.

    Snapshot/restore power symbols around serialize (it runs
    ``_joint_relocate_boxed_ics``, which mutates sym_at/stub in place) so the
    RunResult the guard returns carries the PRISTINE geometry — the same guard
    ``_honest_lex_area`` uses. Returns ``(None, inf)`` on any failure so the
    caller treats an unscorable arm conservatively."""
    import tempfile as _tf
    from pathlib import Path as _Path

    from ..sch.boundary_score import score_schematic
    from ..sch.obstacle_pool_parser import build_pool_from_sch
    from .layer0_invariants.legibility import area_weighted_legibility_cost
    from .layer1_geometry.flag_riders import restore_glyphs, snap_glyphs
    from .serialize import serialize as _ser
    from .verification.golden import SERIALIZE_KW as _SHIP_KW
    try:
        snap = snap_glyphs(res.geometry)
        try:
            text = _ser(res.geometry, res.parts, res.catalog, **_SHIP_KW)
        finally:
            restore_glyphs(snap)
        with _tf.TemporaryDirectory() as td:
            f = _Path(td) / "ship.kicad_sch"
            f.write_text(text)
            # SR-1290: the cost pool must be the pool the score was taken on, or
            # the two branches disagree — score_schematic now drops hidden pin
            # names by default while a bare build_pool_from_sch still models
            # them, so the spec branch would price a subset of what the
            # spec-less branch prices.
            pool = build_pool_from_sch(f, drop_hidden_pin_names=True)
            if spec is not None:
                # SR-1534-SR-1536 (2026-09-08): the EMIT pipeline's frame is
                # pinned to the pre-SR-1534 pricing. ``score_schematic`` now
                # defaults ``detect_overlay_short`` and ``detect_ink_overlaps``
                # ON for the selector / floors / MCP tools; letting the
                # in-pipeline guards (this cost, the glue override lenses,
                # the wire-hygiene gate) inherit them re-emitted 17-21 of 101
                # corpus fixtures at their RECORDED combos, 13 worse on the
                # eyeball lens (six gaining crossing / body-cut LETHALs) — the
                # SR-1458 pattern. Adopting the ink pricing in emission is its
                # own adjudicated lane; until then every scorer call reachable
                # from _run_once passes both False explicitly.
                sc = score_schematic(f, spec=parse_spec(spec, strict=False),
                                     # SR-2188: SR-2156 emit frame, pinned like the rest
                                     detect_unconnected_wire_endpoints=False,
                                     **selection_lens_kwargs())  # SR-1548: one switch
            else:
                sc = score_pool(pool, detect_net_merge=True)
        return sc.lex_tuple(), area_weighted_legibility_cost(sc, pool).total
    except Exception:
        return None, float("inf")


def _gate_legibility_refine_final_frame(spec, passthru, *, diag=None):
    """SR-217: wholesale FINAL-FRAME guard for ``legibility_refine`` (the SR-183
    treatment ``power_glyph_refine`` got, adapted).

    WHY at the orchestration layer, not inside the descent: the descent's
    per-candidate gate is honest for ITS frame (destack=False, pre-hygiene),
    but the pass's VALUE must be judged on what SHIPS — after wire_hygiene +
    glyph_pierce_refine have traded area-cost for lethal/HARD/SOFT drops
    (sonde_u: descent −116 internal, shipped artifact +25.9 WORSE). And the
    downstream actors live inline in ``_run_once``'s closure-heavy tail, so the
    only byte-safe way to obtain "the artifact that would have shipped without
    the pass" is to re-run the pipeline: ``_run_once(spec, levers)`` is a pure
    function of its inputs. Per-candidate final-frame scoring is NOT viable —
    it would re-add the serialize round-trip ×~800 that SR-197 S3-c removed.

      1. ON arm: one ``_run_once`` with the caller's levers (guard stripped).
         If the descent accepted nothing the arms are byte-identical → return
         immediately (the guard is FREE on no-op boards, e.g. bq25622).
      2. OFF arm: one ``_run_once`` with ``legibility_refine=False`` — the
         cheap arm (no descent), everything downstream included.
      3. Score both SHIP-frame artifacts (``_ship_frame_lex_cost``) and KEEP
         the refine pass iff it held (lethal, HARD) AND strictly lowered the
         honest aw_cost — the pass's own acceptance contract ("cost strictly
         drops, lethal/HARD do not rise, SOFT/COSMETIC may rise") applied
         wholesale to the final frame. Deliberately NOT plain lex-first-then-
         cost: on sonde_u the ON artifact is lex-better ((4,7,78,64) vs
         (5,8,78,62)) yet +25.9 aw_cost worse — the exact regression SR-217
         exists to stop; under the pass's own contract it reverts.

    Cost: no-op boards pay nothing; otherwise one refine-OFF pipeline + 2
    ship-frame serialize+score passes (NOT a multiple of the descent — the OFF
    arm has no descent in it). A cheaper "compare against the recorded
    pre-refine frame" variant was considered and rejected: the pre-refine frame
    is PRE-hygiene, i.e. exactly the dishonest frame this guard exists to stop
    trusting (comparing it to the post-hygiene ON artifact re-opens the ~+230
    frame gap). Default OFF (``legibility_refine_guard``) ⇒ byte-identical;
    the 2026-08-05 default-ON enrollment was DECLINED for selection-frame
    drift — see the flag's comment on ``_run_once``."""
    diag = diag if diag is not None else Diagnostics()
    n0 = len(diag.records)
    # ``legibility_refine_guard=False`` on BOTH re-entries is deliberate: the
    # dispatch stripped the flag from ``passthru``, so the re-entry rides the
    # DEFAULT — harmless while the default is False, but the moment a future
    # enrollment flips it the ON arm would re-dispatch into this gate forever.
    # Pass it explicitly so the gate is recursion-safe under either default
    # (pinned by test_gate_reentries_pass_guard_false_no_recursion).
    res_on = _run_once(spec, **passthru, legibility_refine_guard=False, diag=diag)
    refined = any(r.component == "legibility_refine" and r.decision == "refined"
                  for r in diag.records[n0:])
    if not refined:
        return res_on  # descent no-op → both arms identical; guard is free
    on_lex, on_cost = _ship_frame_lex_cost(res_on, spec)
    res_off = _run_once(spec, **{**passthru, "legibility_refine": False},
                        legibility_refine_guard=False, diag=diag)
    off_lex, off_cost = _ship_frame_lex_cost(res_off, spec)
    if on_lex is None:
        keep = off_lex is None      # neither arm scorable → today's behavior
    elif off_lex is None:
        keep = True                 # OFF arm unscorable → keep the ON arm
    else:
        keep = ((on_lex[0], on_lex[1]) <= (off_lex[0], off_lex[1])
                and on_cost < off_cost - _REFINE_GUARD_EPS)
    if diag is not None:
        diag.record(
            component="legibility_refine_guard", subject="(sheet)",
            decision="kept" if keep else "reverted",
            rule="final_frame_honest_cost",
            rationale=(f"ship-frame lex {off_lex}->{on_lex} "
                       f"aw_cost {off_cost:.2f}->{on_cost:.2f}; "
                       + ("descent survives the pipeline" if keep else
                          "post-downstream artifact did not improve -> "
                          "whole refine pass reverted")),
            features={"off_lex": off_lex, "on_lex": on_lex,
                      "off_cost": off_cost, "on_cost": on_cost},
        )
    return res_on if keep else res_off


def _gate_connection_aware_orient(spec, passthru, *, diag=None):
    """Emit-and-score gate for the EXPERIMENTAL ``connection_aware_orient`` lever.

    1. Build the BASELINE (no orientation overrides).
    2. From the baseline placement, ask ``orient.choose_orientations`` for each
       decap's connection-aware rotation (supply pad faces its consumer pin).
    3. Try the FULL proposal; accept it iff its serialized ``(lethal, HARD)`` does
       not regress past the baseline AND different-net crossings don't rise AND the
       serial SOFT/cosmetic + honest area don't worsen (so a re-orient that helped
       routing wins, and one that merely churned is rejected). If the full proposal
       regresses, GREEDILY drop the worst-offending caps (re-score each subset) —
       the standard snapshot→apply→score→revert-if-worse discipline, applied per the
       set of changed parts.

    Returns a ``RunResult`` exactly like ``_run_once``; the bare-off path never
    reaches here (the dispatch only fires when the lever is on)."""
    from .layer1_geometry import orient as _orient
    circuit = parse_spec(spec, strict=False)

    # SR-1062: the baseline is the build the sweep already made under these exact
    # keywords (the ``{}`` candidate for the orient seed, the incumbent pick for
    # a fold candidate) — served pristine from ``build_memo`` when it is in hand.
    base = build_memo.baseline(spec, passthru, diag, _run_once)
    base_m = _orient_metrics(base, circuit)
    if base_m is None:
        return base
    base_slex, base_xnet, base_cdn, base_area, base_overlay = base_m

    # Re-derive the decap set + outward axes from the BASELINE placement (the same
    # way _run_once's de-collision did), then ask the chooser for proposals.
    parts = base.parts
    catalog = base.catalog
    # Scope E: skip caps the coupled-mirror pass placed (rot 270, below the mirrored
    # power band) — re-orienting one to rot 90 breaks its Reference/Value de-stack.
    coupled = getattr(base, "coupled_decaps", frozenset())
    cap_refs = [
        r for r, p in parts.items()
        if r not in coupled
        and (getattr(p, "role", None) == "decoupling"
            or (getattr(p, "role", None) is None and _looks_like_decoupler(r, circuit.nets)))
    ]
    if len(cap_refs) < 1:
        return base
    cap_outward = _decoupler_outward_axes(parts, cap_refs, circuit, catalog)
    cap_supply = _cap_supply_pads(parts, cap_outward, circuit)
    proposal = _orient.choose_orientations(
        parts, catalog, circuit, cap_outward=cap_outward, cap_supply_pad=cap_supply)
    if not proposal:
        return base  # nothing to re-orient → baseline (still the lever-on build)
    # SR-2352: a 6th metric, foreign wires across a re-oriented cap's leads (VETO).
    # SR-3138: a 7th, when the feedback column is on — captions over their own part (VETO).
    _own = _orient.own_body_metric(passthru)
    def _metrics(b):
        m = _orient_metrics(b, circuit)
        return None if m is None else (
            *m, _orient.foreign_wire_pin_crossings(b, circuit, list(proposal), cap_supply),
            *_own(b))
    base_m = (*base_m, _orient.foreign_wire_pin_crossings(base, circuit, list(proposal),
                                                         cap_supply), *_own(base))

    def _accept(cand_m) -> bool:
        if cand_m is None:
            return False
        cslex, cxnet, ccdn, carea, coverlay, cpinx = cand_m[:6]
        if cpinx > base_m[5] or cand_m[6:] > base_m[6:]:
            return False
        # SR-1536 VETO: never accept an orientation that ADDS an overlay short
        # (a glyph on a foreign body, a wire across a glyph) over the baseline
        # — see scoring._overlay_short_count.
        if coverlay > base_overlay:
            return False
        # lethal/HARD must never regress.
        if (cslex[0], cslex[1]) > (base_slex[0], base_slex[1]):
            return False
        # A STRICT lethal/HARD improvement is a correctness win — accept it
        # regardless of area/SOFT churn (mirrors the lever-selector churn guard:
        # "a correctness fix is never negligible"). opamp_inverter is the case —
        # the re-orient clears the 3 LETHAL wire-over-pin-stub rakes; the layout
        # spreads a little but a rake fix dominates.
        if (cslex[0], cslex[1]) < (base_slex[0], base_slex[1]):
            return True
        # lethal/HARD unchanged from here. A new DIFFERENT-net crossing is never an
        # acceptable trade (don't swap one wire-vs-wire defect for another).
        if cxnet > base_xnet:
            return False
        # A STRICT reduction in different-net collinear overlap is a legibility-
        # correctness win (two opposite-rail wires un-stacked — Phase B Finding A:
        # signal_bus's VCC/GND escapes drawn on top of each other read as a short,
        # which the serial lex tuple is BLIND to). Accept it regardless of the small
        # cosmetic/area churn the re-orient costs, mirroring the lethal/HARD-
        # improvement branch above — removing a wire-on-wire legibility-short
        # dominates a caption nudge. (xnet already held; lethal/HARD already held.)
        if ccdn < base_cdn:
            return True
        # A collinear-overlap REGRESSION fails even if everything else holds (a flip
        # that newly stacks two opposite-rail wires is rejected).
        if ccdn > base_cdn:
            return False
        # lethal/HARD, xnet, collinear all unchanged → reject pure churn: no
        # SOFT/cosmetic OR area regression (a routing win that lowers SOFT/cosmetic
        # without growing area is still kept).
        if (cslex[2], cslex[3]) > (base_slex[2], base_slex[3]):
            return False
        if carea > base_area + 1e-6:
            return False
        return True

    # Try the full proposal first.
    full = _run_once(spec, **passthru, _orient_overrides=proposal, diag=diag)
    full_m = _metrics(full)
    if _accept(full_m):
        if diag is not None:
            diag.record(component="orient", subject="(sheet)", decision="accepted",
                        rule="connection_aware_orient",
                        rationale=f"full proposal {proposal} kept (no score regression)")
        return full

    # Drop caps until the remaining subset is accepted (or nothing helpful is
    # left to drop → baseline).
    #
    # SR-2291: RANK ONCE, then drop in that order. The old loop re-scored every
    # remaining single-cap removal after each drop — ``1 + k(k+1)/2`` builds for
    # a proposal of k caps, 39 builds (~35 min) per call on solar-hier's 9-cap
    # sheet. Now each cap's removal is scored once, against ``full``; only the
    # removals that strictly improve on ``full`` are ranked (the old loop's
    # ``best_m = cand_m`` rule, applied once), and they are dropped best-first,
    # one build per step: worst case ``2 + 2k - 1``. A one-drop accept is the
    # same subset as before. A deeper one can differ, because the order is no
    # longer re-ranked after each drop — that is the price of the bound.
    #
    # SR-1062 carries are kept: the first dropped subset IS its ranking trial, and
    # the EMPTY subset IS ``base`` (``_orient_overrides`` has exactly one
    # consumer — ``if _orient_overrides:`` — so ``{}`` and ``None`` are the same
    # build). ``_orient_metrics`` is still called EXACTLY ONCE per build — it
    # serializes ``res.geometry`` in place. ``diag=None`` on the trial builds is
    # safe because ``diag`` is RECORD-ONLY (nothing branches on it, and
    # ``_run_once`` fills in a private ``Diagnostics()`` when handed None).
    ranked = []
    for ref in proposal:
        trial = {k: v for k, v in proposal.items() if k != ref}
        if not trial:
            tcand, tm = base, base_m
        else:
            tcand = _run_once(spec, **passthru, _orient_overrides=trial, diag=None)
            tm = _metrics(tcand)
        if tm is not None and (full_m is None or tm < full_m):
            ranked.append((tm, ref, tcand))
    ranked.sort(key=lambda t: t[0])  # stable: a tie keeps proposal order
    keep = dict(proposal)
    for i, (tm, ref, tcand) in enumerate(ranked):
        del keep[ref]
        if not keep:
            break  # the empty subset is the baseline — returned below
        if i == 0:
            cand, cand_m = tcand, tm
        else:
            cand = _run_once(spec, **passthru, _orient_overrides=keep, diag=None)
            cand_m = _metrics(cand)
        if _accept(cand_m):
            if diag is not None:
                diag.record(component="orient", subject="(sheet)", decision="accepted",
                            rule="connection_aware_orient",
                            rationale=f"subset {keep} kept ({len(proposal) - len(keep)} dropped)")
            return cand
    if diag is not None:
        diag.record(component="orient", subject="(sheet)", decision="rejected",
                    rule="connection_aware_orient",
                    rationale="no accepted orientation subset → baseline")
    return base


#: Kwargs ``run_on_spec`` treats as CONTEXT — a description of the caller's
#: situation rather than a placement lever. Everything else counts as an
#: override and BYPASSES auto-selection, so what is in this tuple is
#: load-bearing (see the reasoning inside ``run_on_spec``). Module-level so a
#: test can assert against the real set instead of restating it.
CONTEXT_KWARGS = ("diag", "pinned_refs", "lever_budget_seconds",
                  "hex_label_nets", "wire_net_names")


def run_on_spec(spec, **kwargs) -> RunResult:
    """Production default entry. On a BARE call — ``run_on_spec(spec)``, optionally
    with only ``diag=`` — for a SMALL design, auto-selects the best placement-lever
    combo (``_auto_select_levers``); otherwise runs a single deterministic pass
    (``_run_once``) with exactly the levers passed. Passing ANY other kwarg (a lever
    or a mechanism flag like ``use_plan=`` / ``legibility_refine=``) bypasses
    selection, so mechanism A/B tests stay single-candidate and byte-identical."""
    # SR-3064: not a decorator — a wrapper's globals would not be glue's.
    with symbol_snapshot():          # #404: the schematic view of a dict spec
        return _run_on_spec(schematic_view(spec), **kwargs)


def _run_on_spec(spec, **kwargs) -> RunResult:
    """:func:`run_on_spec` inside its symbol snapshot."""
    # SR-720: ``pinned_refs`` is CONTEXT (which parts the user placed), not a lever or
    # a mechanism flag, so — like ``diag`` — it must NOT count as an override.
    # Counting it would silently drop every locked design out of lever selection and
    # onto the single unselected pass, i.e. rebuilding with a lock would quietly emit
    # a worse layout than rebuilding without one.
    # SR-708 slice 3: ``lever_budget_seconds`` is CONTEXT (how much search the caller
    # can afford), not a lever or a mechanism flag — same reasoning as ``diag`` and
    # ``pinned_refs``. Counting it as an override would make asking for a budget
    # BYPASS the very selection the budget exists to enable.
    # SR-1001: ``wire_net_names`` is CONTEXT for the same reason. It is a caller
    # POLICY ("keep the net names I declared"), not a legibility lever the
    # selector should sweep — it is a last-actor over the finished geometry and
    # changes nothing the sweep is choosing between. Counting it as an override
    # would mean asking for your own net names silently drops the design out of
    # lever selection and onto the single unselected pass, which is exactly the
    # failure SR-720 called out for ``pinned_refs``.
    # SR-1293: ``hex_label_nets`` is CONTEXT for the same reason ``pinned_refs`` is —
    # it describes the caller's emit (which nets become global labels), not a
    # placement lever. Counting it as an override would mean every multi-sheet
    # build (SR-545 promotes sheet-LOCAL nets, so the set is non-empty on all of
    # them) silently drops out of lever selection onto a single unselected pass.
    _CONTEXT_KWARGS = CONTEXT_KWARGS
    overriding = [k for k in kwargs if k not in _CONTEXT_KWARGS]
    if _declared.declares_motif(spec):           # #406: refuse before any search
        _declared.refuse_inapplicable(spec)
    budget_s = kwargs.get("lever_budget_seconds")
    # A budget OPENS the gate: the size gate is a cost bound, and a caller who has
    # stated its cost ceiling has answered it. Under the ceiling nothing changes —
    # small designs take the same unbudgeted path and every golden holds.
    if not overriding and (_design_is_small(spec)
                           or (budget_s is not None
                               and auto_lever_gate_report(spec)[2] > 0)):
        res = _auto_select_levers(spec, diag=kwargs.get("diag"),
                                  pinned_refs=kwargs.get("pinned_refs"),
                                  lever_budget_seconds=budget_s,
                                  hex_label_nets=kwargs.get("hex_label_nets", ()),
                                  wire_net_names=kwargs.get("wire_net_names", False))
        return _declared.steer_result(spec, res, kwargs, explicit=False,
                                      combo=res.lever_selection.get("combo"))
    # SR-708: a skip used to be SILENT — the caller got a single unselected pass and
    # nothing in the result said the sweep never ran. Report it (report-only; the
    # emitted artifact is unchanged).
    _, reason, n_parts = auto_lever_gate_report(spec)
    # SR-2264: above the gate a bare build still gets the cheap levers measured
    # safe there (``ABOVE_GATE_LEVERS``); an explicit combo gets exactly itself.
    _above = {} if overriding else above_gate_levers(spec)
    # SR-2124: this single pass IS the shipped build (nothing is selected), so it
    # carries the own-member-body repair directly — one build, not two.
    res = _run_once(spec, **{**_above, **{k: v for k, v in kwargs.items()
                                          if k != "lever_budget_seconds"}},
                    _ship_member_body_repair=True)
    # SR-2209: and it is the build whose struck labels are turned (see ship_build).
    # #768: the passes over the written build end at a build deadline (``written``)
    _build_deadline.written(_ship_label_flip, spec, res, diag=kwargs.get("diag"))
    res.lever_selection = {
        "ran": False,
        "reason": "explicit_levers" if overriding else reason,
        # ``pinned_refs`` is context, not a lever (same exclusion as ``overriding``
        # above) — reporting it as part of the combo would misattribute a
        # size-gated skip to explicit levers the caller never passed.
        "parts": n_parts,
        "max_parts": _AUTO_LEVER_MAX_PARTS,
        **({} if overriding else pin_gate_report(spec)),   # SR-2573
        "combo": {k: v for k, v in kwargs.items()
                  if k not in _CONTEXT_KWARGS} or None,
        # SR-2264: the levers the size-gated pass ran with (absent when none).
        **({"above_gate_levers": _above} if _above else {}),
    }
    return _declared.steer_result(spec, res, kwargs, explicit=bool(overriding),
                                  combo=_above or res.lever_selection["combo"])


def select_best_levers(spec, *, candidates=None, diag=None, **kwargs):
    """Build ``spec`` under several lever combos; return the RunResult with the
    lowest HONEST area-weighted cost, subject to lethal/HARD not regressing past
    the default build.

    This is the EXPLICIT form of the same selection the bare ``run_on_spec`` default
    runs (``_auto_select_levers``) — use it to pass a custom ``candidates`` list, to
    select among combos that are each ALSO ``power_glyph_refine``'d (pass it in
    ``kwargs``), or to run the selection on a LARGE design the size gate would
    otherwise skip (it sweeps the exhaustive ``_DEFAULT_LEVER_CANDIDATES``, vs the
    curated ``_AUTO_LEVER_CANDIDATES`` the default path uses to bound cost). The
    opt-in placement levers each improve SOME layouts but cascade on others, so none
    is a safe GLOBAL flag; both the light pool (``res.score``) and the in-memory
    honest pool are BLIND to serialize-stage HARDs (``critical_attach_far``) and can
    HALLUCINATE a HARD (deep-review EXP-B2), so every candidate is scored on the
    SERIALIZED production artifact and gated by the shared ``_pick_best_lever_run``
    (serial lethal/HARD AND SOFT held vs default, then min honest area — rejects the
    crystal_load/bq serialize cascades, the bq SOFT-trade, and the mcu area mirage).

    Builds each candidate via ``_run_once`` (NOT the auto-selecting wrapper, so a
    ``{}`` candidate is the plain default, not a recursive re-selection). Cost: one
    full pass + serialize+score per candidate.
    """
    cands = list(candidates if candidates is not None else _DEFAULT_LEVER_CANDIDATES)
    circuit = parse_spec(spec, strict=False)
    runs = []  # (combo, RunResult, honest_area, serial_lex)
    for combo in cands:
        try:
            res = _run_once(spec, **{**kwargs, **combo})
            slex = _serialized_lex(res, circuit)
            if slex is None:
                continue
            _, area = _honest_lex_area(res)
        except Exception:  # a bad combo never sinks the search
            continue
        runs.append((combo, res, area, slex))
    if not runs:
        return _run_once(spec, **kwargs)
    best = _pick_best_lever_run(runs)
    if diag is not None:
        diag.record(component="lever_select", subject="(sheet)", decision="selected",
                    rule="serial_gated_honest_area",
                    rationale=f"combo={best[0] or 'default'} serial_lex={best[3]} "
                              f"honest_area={best[2]:.1f} (best of {len(runs)} candidates)")
    return best[1]
