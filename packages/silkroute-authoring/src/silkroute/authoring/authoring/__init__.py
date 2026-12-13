"""Phase 4 authoring — JSON spec → KiCad files.

Currently ships the 4a slice (``.kicad_pcb`` emission) and the 4b-1 slice
(``.kicad_sch`` + ``.kicad_pro`` emission, grid placement, labels-only). A
unified ``build_project`` emits the three files as a consistent bundle.
"""

# SR-604: this module used to BE the implementation — 2228 lines, including a
# 1064-line ``build_project``. The code moved VERBATIM into the sibling modules
# imported below; this file is now a re-export surface only, so every existing
# ``from kicad_mcp.authoring import X`` (public API and private helper alike)
# keeps resolving exactly as before.
from pathlib import Path
from typing import Optional, TYPE_CHECKING

from silkroute.layout.authoring import pcb_writer
from silkroute.layout.authoring.pcb_writer import (
    CircuitSpec, NetSpec, PartSpec,
    build_pcb, describe_circuit, describe_net, describe_part, parse_spec,
)
from silkroute.core.authoring.isolation import (
    BarrierRating, IsolationPair, IsolationSpec,
    check_isolation_topology, insulation_covers,
)
from silkroute.layout.authoring.isolation_rules import (
    IsolationRule, IsolationRuleSet, SpacingRequirement, SpacingStandard,
    SpacingTable, SpacingTableError, derive_isolation_rules, domain_netclass,
    isolation_dru_rules, register_standard, render_isolation_dru,
    required_spacing,
)
from silkroute.fab.authoring.spacing_evidence import (
    PairEvidence, SpacingEvidence, build_spacing_evidence,
    render_spacing_evidence_markdown, write_spacing_evidence,
)
from silkroute.authoring.authoring.circuit_to_spec import (
    ResolutionReport, circuit_to_spec, map_ic_footprint,
    passive_footprint, resolve_circuit_pins,
)
from silkroute.parts.authoring.footprint_resolver import (
    FootprintChoice, FootprintReport,
    footprint_to_catalog_entry, resolve_circuit_footprints,
)
from silkroute.fab.authoring.panelize import (
    BREAK_METHODS, RAIL_SIDES, PanelLayout, PanelSpec,
    panelize, parse_panel_spec, plan_panel, read_source_board,
)
from silkroute.core.authoring.project_writer import build_pro
from silkroute.schematic.authoring.sch.hierarchy import build_multi_sheet_project
from silkroute.schematic.authoring.sch.partition import (
    infer_and_partition_subsystems_to_sheets,
    partition_subsystems_to_sheets,
)
from silkroute.schematic.authoring.sch_writer import build_sch
from silkroute.schematic.authoring.role_inference import (
    MCU_LIB_ID_PATTERNS, POWER_MGMT_LIB_ID_PATTERNS,
    RoleInferenceResult, infer_roles_from_topology,
)
from silkroute.schematic.authoring.subsystem_inference import (
    InferenceResult, infer_subsystems_from_nets,
)
from silkroute.schematic.authoring.trace_solver import (
    MstSolution, PinAnchor, TraceEdge, WireSegment,
    emit_wire_segments, solve_mst_pairs,
)
# Phase 16 Thread C, slice 5 — opt-in post-route return-path stitch via. Not a
# build_pcb path (build_pcb emits unrouted boards); a standalone callable.
from silkroute.authoring.authoring.return_path import add_return_path_vias

if TYPE_CHECKING:
    # SR-601: both are named in build_project's string annotations below.
    # TYPE_CHECKING-only to keep the runtime import graph unchanged.
    from silkroute.layout.authoring.pcb.board_placer import BoardPlacerConfig
    from silkroute.layout.authoring.pcb_writer import PourStyle


# Default "wide" width when a wide_net gives no explicit ``width_mm`` — a modest
# multiple of the fab default track. Kept conservative (2×) so the fallback stays
# routable on dense fine-pitch escapes; a curated recipe should set ``width_mm``.

from silkroute.authoring.authoring.project_builder import build_project
from silkroute.authoring.authoring.build_warnings import (
    _backend_availability_warnings,
    _controlled_impedance_warnings,
    _part_has_sourcing_identity,
    _pin_pad_agreement_warnings,
)
from silkroute.authoring.authoring.emit_scans import (
    _scan_lethal_other,
    _scan_lethal_wire_on_body,
    _scan_lethal_wire_on_pin,
    _scan_net_merge,
    _scan_visual_shorts,
)
from silkroute.layout.authoring.net_settings import (
    _board_net_settings,
    _emit_routing_dru,
    _pad_neck_resolver,
)
from silkroute.authoring.authoring.recipe_stamps import (
    _mark_hdi_report,
    _maybe_route_feedback,
    _maybe_silk_ladder,
    _poured_layers,
    _poured_net_names,
    _resolve_half_bridge_enable,
    _stamp_recipe_gate_escapes,
    _stamp_recipe_hot_loop,
    _stamp_recipe_inner_links,
    _stamp_recipe_pin_escape_stubs,
    _stamp_recipe_return_vias,
    _stamp_recipe_sense_vias,
    _stamp_recipe_thermal_field,
    _stamp_recipe_via_in_pad_fanout,
    _stamp_recipe_wide_net_escapes,
    _stamp_recipe_wide_net_vias,
    _strip_orphan_gnd_vias,
)

__all__ = [
    "BarrierRating", "IsolationPair", "IsolationSpec",
    "check_isolation_topology", "insulation_covers",
    "IsolationRule", "IsolationRuleSet", "SpacingRequirement",
    "SpacingStandard", "SpacingTable", "SpacingTableError",
    "derive_isolation_rules", "domain_netclass", "isolation_dru_rules",
    "register_standard", "render_isolation_dru", "required_spacing",
    "PairEvidence", "SpacingEvidence", "build_spacing_evidence",
    "render_spacing_evidence_markdown", "write_spacing_evidence",
    "CircuitSpec", "NetSpec", "PartSpec",
    "build_multi_sheet_project",
    "build_pcb", "build_project", "build_pro", "build_sch",
    "describe_circuit", "describe_net", "describe_part",
    "emit_wire_segments",
    "FootprintChoice", "FootprintReport",
    "footprint_to_catalog_entry", "resolve_circuit_footprints",
    "infer_and_partition_subsystems_to_sheets",
    "infer_roles_from_topology",
    "infer_subsystems_from_nets",
    "InferenceResult",
    "MCU_LIB_ID_PATTERNS",
    "MstSolution",
    "parse_spec", "partition_subsystems_to_sheets",
    "PinAnchor",
    "POWER_MGMT_LIB_ID_PATTERNS",
    "RoleInferenceResult",
    "solve_mst_pairs",
    "TraceEdge",
    "WireSegment",
]
