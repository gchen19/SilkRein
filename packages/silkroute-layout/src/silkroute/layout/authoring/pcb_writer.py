"""JSON circuit spec → minimal ``.kicad_pcb`` file.

Strategy: bypass netlist import entirely (not scriptable in KiCad 10). Emit
the ``.kicad_pcb`` S-expression directly with footprints-and-nets, then let
``kicad-cli pcb drc`` verify. Unconnected nets are expected output until
routing — they're the signal the agent uses to decide what to route next.

Footprints are generated parametrically and namespaced as ``kicad_mcp:*`` so
they don't collide with KiCad's installed libraries (avoids the
``lib_footprint_mismatch`` warning).
"""
from __future__ import annotations

import math
import re
import uuid as _uuid
import warnings
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from silkroute.core.authoring.board_spec import (
    BoardSpec,
    Fiducial,
    assign_planes,
    copper_layer_names,
    get_fab_profile,
    resolve_stackup,
    solve_impedance_stackup,
)
from silkroute.core.authoring.isolation import (
    BarrierRating,
    IsolationSpec,
    parse_barrier_rating,
    parse_isolation,
)
from silkroute.parts.authoring import library_footprint as _library_footprint

if TYPE_CHECKING:
    # SR-601: both are named in build_pcb's string annotations (now in
    # `pcb/board_emit.py`), and re-exported here for the type-checking callers
    # that still name them off this module. Runtime imports would be circular
    # (board_placer imports pcb_writer; constraints is pulled in lazily by the
    # callers that pass one).
    from silkroute.core.constraints import Constraints

    from .pcb.board_placer import BoardPlacerConfig

# --- SR-604: this module is now a RE-EXPORT SURFACE ---------------------------
#
# `pcb_writer.py` had grown to 5,570 lines. The code moved VERBATIM into the
# cohesive submodules imported below (`kicad_mcp/authoring/pcb/`), split along
# the section comments the file already carried. Nothing was renamed, no
# signature changed, no logic was edited — so every existing
# `from kicad_mcp.authoring.pcb_writer import X` keeps resolving exactly as
# before, for private helpers as much as for the public API. The imports below
# look unused; they ARE the module's interface (see per-file-ignores).
#
# Import order here is isort's (alphabetical). The DEPENDENCY order between the
# submodules is: spec_model, footprint_catalog, footprint_registry, emit_geom,
# sexpr_emit, spec_parse, silk_labels, outline, zones, stitching,
# board_features, board_emit — each imports only from earlier ones, so the
# graph is a DAG and there are no import cycles to break.
from silkroute.core.authoring.pcb.spec_model import (
    CRITICALITY_ENUM,
    CRITICALITY_MEDIUM_WEIGHT_MULTIPLIER,
    DENSITY_ENUM,
    DIRECTION_TO_SHAPE,
    EDGE_ENUM,
    LENGTH_CLASS_ENUM,
    NET_DIRECTION_ENUM,
    NET_STYLE_ENUM,
    REVIEW_STRICTNESS_ENUM,
    ROLE_ENUM,
    SHAPE_TO_DIRECTION,
    Annotation,
    CircuitSpec,
    NetSpec,
    PartSpec,
    PlacementPrefs,
    ProjectMetadata,
)
from silkroute.parts.authoring.pcb.footprint_catalog import (
    _PASSIVE_FAMILIES,
    FOOTPRINT_CATALOG,
    STATIC_FOOTPRINT_FAMILIES,
    _build_multipin_catalog,
    _build_passive_catalog,
    _build_small_package_catalog,
    _dual_row_ep_pads,
    _lfcsp19_lt7826_pads,
    _lqfn40_rvf_pads,
    _qfn_pads,
    _soic_pads,
    _sot23_pads,
    _sot_dual_col_pads,
    supported_passive_packages,
)
from silkroute.parts.authoring.pcb.footprint_registry import (
    _PASSIVE_3D_LIB,
    _PASSIVE_3D_MISSING,
    _PASSIVE_3D_STEM,
    _PASSIVE_SYMBOL_BY_REF_PREFIX,
    DEFAULT_SYMBOL_FOR_FOOTPRINT,
    FOOTPRINT_3D_MODEL,
    FOOTPRINT_3D_OFFSET,
    FOOTPRINT_REGISTRATION_HINT,
    UnregisteredFootprintError,
    _passive_class_letter,
    catalog_entry,
    default_rotation_for_footprint,
    default_symbol_for,
    footprint_namespace_for,
    model_3d_for,
    register_footprint,
    unregistered_footprint_parts,
)
from silkroute.parts.authoring.pcb.spec_parse import (
    _SOURCING_PROP_MAP,
    PURPOSE_TEXT_HARD_LIMIT,
    PURPOSE_TEXT_SOFT_LIMIT,
    _parse_pin_labels,
    _parse_placement_prefs,
    _promote_sourcing_props,
    _validate_text_field,
    describe_circuit,
    describe_net,
    describe_part,
    footprint_parts,
    multi_unit_refs,
    parse_spec,
)

from .pcb.board_emit import build_pcb
from .pcb.board_features import (
    _FCU_LINE,
    _KEEPOUT_ALLOW_CORRIDOR_MM,
    _board_keepout_layers,
    _corridor_rect,
    _emit_board_keepout_zones,
    _emit_fiducial,
    _emit_fiducials,
    _emit_layers,
    _emit_mounting_hole,
    _emit_mounting_holes,
    _emit_setup_with_stackup,
    _emit_stackup_layer,
    _fiducial_obstacles,
    _inner_layer_lines,
    _keepout_allow_corridors,
    _keepout_orphaned_pad_warnings,
    _net_pad_centres,
    _pad_net_index,
    _resolve_fiducials,
)
from .pcb.emit_geom import (
    _copper_layer_names,
    _effective_pose,
    _rotate2,
)
from .pcb.outline import (
    _DEFAULT_OUTLINE_MARGIN_MM,
    _EDGE_CUTS_WIDTH_MM,
    _PAGE_MARGIN_MM,
    _PAPER_A4_MM,
    _TITLE_BLOCK_RESERVE_MM,
    _center_on_page,
    _compute_pad_bbox,
    _content_bbox,
    _emit_edge_cuts_explicit,
    _emit_edge_cuts_poly,
    _emit_edge_cuts_rect,
)
from .pcb.sexpr_emit import (
    _LAYER_BLOCK,
    _SETUP_BLOCK,
    GENERATOR_NAME,
    GENERATOR_VERSION,
    KICAD_FORMAT_VERSION,
    _deterministic_uuid,
    _emit_footprint,
    _emit_pad,
    _emit_th_pad,
    _escape,
)
from .pcb.silk_labels import (
    _PIN_LABEL_ADV_MM,
    _PIN_LABEL_GAP_MM,
    _PIN_LABEL_TEXT_SIZE_MM,
    _PIN_LABEL_TEXT_THICK_MM,
    _REF_CANDIDATE_OFFSETS,
    _REF_CLEAR_MARGIN_MM,
    _REF_DEFAULT_OFFSET,
    _REF_TEXT_ADV_MM,
    _REF_TEXT_SIZE_MM,
    _REF_TEXT_THICK_MM,
    SILK_LABEL_PINS_ENUM,
    _aabb_overlap,
    _emit_pin_silk_labels,
    _ref_candidate_offsets,
    _ref_prefix,
    _ref_text_box,
    _resolve_ref_silk_offsets,
    _silk_pin_label_selected,
)
from .pcb.stitching import (
    _STITCH_VIA_DRILL_MM,
    _STITCH_VIA_SIZE_MM,
    _emit_via,
    _emit_wide_net_vias,
    _generate_stitch_vias,
    _generate_switcher_keepout_zones,
)
from .pcb.zones import (
    _DEFAULT_ISLAND_MARGIN_MM,
    _DEFAULT_NECK_MM,
    _DEFAULT_POUR_STYLE,
    _DEFAULT_SLOT_WIDTH_MM,
    _DEFAULT_TIE_WIDTH_MM,
    _ISLAND_CLUSTER_GAP_MM,
    _KEEPOUT_FLAGS,
    _ZONE_MIN_THICKNESS_MM,
    _ZONE_THERMAL_BRIDGE_MM,
    _ZONE_THERMAL_GAP_MM,
    PourStyle,
    _axis_corridor,
    _bay_outlines_at,
    _cluster_points,
    _emit_keepout_zone,
    _emit_pour_specs,
    _emit_tie_segment,
    _emit_zone,
    _generate_pour_zones,
    _half_plane_outlines,
    _inset_rect,
    _island_outline,
    _island_outlines,
    _net_pad_world_positions,
    _one_pad_world,
    _pour_nets,
    _rect_of,
    _rect_point_toward,
    _rects_overlap,
    _slot_cut_coord,
    _slot_notch_outline,
    _slot_outlines,
    _split_net_pad_positions,
    _straight_cut_outlines,
)
