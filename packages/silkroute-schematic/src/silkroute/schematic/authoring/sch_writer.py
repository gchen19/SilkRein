"""Circuit spec → ``.kicad_sch`` (Phase 4b-2: legible layout).

Upgrades over 4b-1
------------------
* **Generic pin-position resolver.** Parses pin coordinates from each spliced
  lib_symbol's own body (via :func:`symbol_lib.parse_pins_from_symbol_block`).
  Works for any library symbol, not just two-pin passives.
* **Power symbols** (``power:GND``, ``power:VCC``, ``power:VDD``, ``power:+5V``,
  ``power:+3V3``) are inserted at power-net pins instead of text labels. The
  net name is matched against :data:`POWER_NET_REGEXES`; matching names emit
  a power-symbol instance, everything else stays as a label.
* **Wire routing** for nets with exactly 2 pads. An L-shaped Manhattan wire
  connects the two pin tips with at most one bend. Nets with >2 pads stay on
  labels (multi-endpoint routing is a future slice).
* **Net-aware placement.** Parts that share a net are pulled together via a
  light force-directed simulation, then snapped to the 2.54 mm symbol grid.
  Parts with no net relationships fall back to a column placement like 4b-1.

The output remains deterministic: UUIDv5 seeding from part/pad refs, and the
placer is seeded with stable positions sorted by ref.

Layout conventions
------------------
* Wire grid: 1.27 mm (50 mil).
* Symbol placement grid: 2.54 mm (100 mil).
* Default symbol rotation: 0° (vertical resistors; pin 1 on top).
* Power symbols hang off the pin they protect, 5.08 mm away along the pin's
  outward direction.
"""
from __future__ import annotations

import dataclasses
import itertools
import math
import random
import re
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from silkroute.core.authoring.pcb.spec_model import CircuitSpec, NetSpec, PartSpec
from silkroute.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG
from silkroute.parts.authoring.pcb.footprint_registry import (
    DEFAULT_SYMBOL_FOR_FOOTPRINT,
    default_rotation_for_footprint,
    default_symbol_for,
)
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog as _SymbolCatalog
from silkroute.parts.authoring.symbol_lib import (
    extract_symbol_block,
    parse_body_bbox,
    parse_pins_from_symbol_block,
)

from .lockfile import (
    Lock,
    LockEntry,
    extract_part_positions,
    load_lock,
    lock_path_for,
    position_hash,
    save_lock,
)
from .sch.annotation_collisions import (
    _bboxes_for_power_symbol_rotations,
)
from .sch.annotation_collisions import (
    dedup_annotations_in_lines as _dedup_annotations_in_lines,
)
from .sch.annotation_collisions import (
    split_all_wires_through_pin_tips as _split_all_wires_through_pin_tips,
)
from .sch.body_crossing_repair import (
    _replace_body_crossing_wires_with_labels,
)
from .sch.constants import (
    KICAD_SCH_FORMAT_VERSION,
    MIN_SYMBOL_SPACING,
    PIN_STUB_LENGTH,
    PLACEMENT_GRID,
    SHEET_UUID_NAMESPACE_TAG,
    WIRE_GRID,
)
from .sch.emit import (
    SUBSYSTEM_BOX_MARGIN,
    SUBSYSTEM_PIN_ALLOWANCE,
    SUBSYSTEM_TITLE_HEIGHT,
)
from .sch.emit import (
    compute_subsystem_bboxes as _compute_subsystem_bboxes,
)
from .sch.emit import (
    effective_part_bbox as _effective_part_bbox,
)
from .sch.emit import (
    emit_annotation as _emit_annotation,
)
from .sch.emit import (
    emit_custom_properties as _emit_custom_properties,
)
from .sch.emit import (
    emit_dnp_callout as _emit_dnp_callout,
)
from .sch.emit import (
    emit_global_label as _emit_global_label,
)
from .sch.emit import (
    emit_hierarchical_label as _emit_hierarchical_label,
)
from .sch.emit import (
    emit_junction as _emit_junction,
)
from .sch.emit import (
    emit_label as _emit_label,
)
from .sch.emit import (
    emit_no_connect as _emit_no_connect,
)
from .sch.emit import (
    emit_part_symbol as _emit_part_symbol,
)
from .sch.emit import (
    emit_subsystem_box as _emit_subsystem_box,
)
from .sch.emit import (
    emit_title_block as _emit_title_block,
)
from .sch.emit import (
    emit_wire_segment as _emit_wire_segment,
)
from .sch.emit import (
    escape as _escape,
)
from .sch.entry import (
    build_sch,
)
from .sch.gd_bridge import (
    _build_sch_via_sch_gd,
    _gd_apply_lock_pins,
    _gd_backfill_cross_sheet_labels,
    _gd_lock_pins,
)
from .sch.geometry import (
    bbox_overlap as _bbox_overlap,
)
from .sch.geometry import (
    body_world_bbox as _body_world_bbox,
)
from .sch.geometry import (
    body_world_y_extent as _body_world_y_extent,
)
from .sch.geometry import (
    pin_outward_unit as _pin_outward_unit,
)
from .sch.geometry import (
    pin_world_position as _pin_world_position,
)
from .sch.geometry import (
    rotate_2d as _rotate_2d,
)
from .sch.geometry import (
    snap as _snap,
)
from .sch.keepout import (
    MIN_PART_CLEARANCE_MM,
)
from .sch.keepout import (
    keepout_half_extents as _keepout_half_extents,
)
from .sch.label_detour import (
    _DETOUR_EXTEND_MAX_MM,
    _pick_detour_x,
    _segment_crosses_other_net,
)
from .sch.label_direction import resolve_label_dir as _resolve_label_dir_impl
from .sch.label_drc import (
    _drc_place_labels,
    _iterative_refine_labels,
)
from .sch.label_endpoint import (
    _LABEL_DETOUR_MAX_MM,
    _label_clear_endpoint,
    _label_orientation_from_outward,
)

# --- symbol catalog (lifted to sch.symbol_catalog; re-exported above) ---
# --- wire routing lives in sch.routing (l_wire_points imported at top) ---
# --- S-expr emission lives in sch.emit (imported above) ---
# --- top-level writer ---
# --- SR-604: the emitter moved into ``authoring/sch/*.py``. This module
# --- is now a re-export surface; every name it used to define resolves
# --- from here unchanged (an "unused" import below IS the interface).
from .sch.multi_unit_instances import (
    _expand_multi_unit_instances,
    _instance_pin_numbers,
)
from .sch.net_emission import (
    NetEmitContext as _NetEmitContext,
)
from .sch.net_emission import (
    emit_per_pin_label_stub as _emit_per_pin_label_stub,
)
from .sch.net_label_reconcile import (
    _reconcile_net_labels,
)
from .sch.oscillator_template import (
    detect_oscillator_motifs as _detect_oscillator_motifs,
)
from .sch.oscillator_template import (
    emit_oscillator as _emit_oscillator,
)
from .sch.pin_text_obstacles import (
    _pin_text_obstacles,
    _pin_text_obstacles_by_part,
)
from .sch.placement import (
    place_parts as _place_parts,
)
from .sch.placement import (
    role_zone_bounds as _role_zone_bounds,
)
from .sch.placement import (
    role_zone_center as _role_zone_center,
)
from .sch.placement_hint import (
    HARD_CONSTRAINT_KINDS,
    SOFT_CONSTRAINT_KINDS,
    PlacementConstraint,
)
from .sch.placement_hint import (
    parse_placement_hint as _parse_placement_hint,
)
from .sch.post_emit_cleanup import (
    _post_emit_cleanup_pipeline,
)
from .sch.power_symbols import (
    POWER_SYMBOLS,
)
from .sch.power_symbols import (
    emit_power_symbol as _emit_power_symbol,
)
from .sch.power_symbols import (
    find_pwr_flag_position as _find_pwr_flag_position,
)
from .sch.power_symbols import (
    power_symbol_for as _power_symbol_for,
)
from .sch.routing import (
    l_wire_points as _l_wire_points,
)
from .sch.routing import (
    route_2node_wire as _route_2node_wire,
)
from .sch.text_layout import (
    CHAR_WIDTH_RATIO,
    MAX_ANNOTATION_DETOUR_MM,
    PROP_CLEARANCE,
    PROP_SEPARATION,
)
from .sch.text_layout import (
    annotation_text_bbox as _annotation_text_bbox,
)
from .sch.text_layout import (
    collision_shift_annotation as _collision_shift_annotation,
)
from .sch.text_layout import (
    property_offsets as _property_offsets,
)
from .sch.uuids import (
    SHEET_FILE_UUID_TAG,
    SHEET_INSTANCE_UUID_TAG,
)
from .sch.uuids import (
    deterministic_uuid as _deterministic_uuid,
)
from .sch.uuids import (
    sheet_file_uuid as _sheet_file_uuid,
)
from .sch.uuids import (
    sheet_instance_uuid as _sheet_instance_uuid,
)
from .sch.uuids import (
    sheet_uuid_for as _sheet_uuid_for,
)
from .trace_solver import (
    WireSegment as _WireSegment,
)
from .trace_solver import (
    perpendicular_crosses as _perpendicular_crosses,
)
