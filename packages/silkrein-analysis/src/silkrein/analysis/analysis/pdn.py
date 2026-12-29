"""Phase 7b — analytical DC voltage-drop analyzer for power nets.

Given a routed ``.kicad_pcb`` and a declaration of "this net carries I amps
from source S to sinks [(S1, I1), ...]", computes:

  * DC resistance of the copper path from source to each sink
  * Resulting I·R voltage drop at each sink
  * Total copper power dissipation
  * Whether each sink stays inside the caller's V_drop budget

Pairs naturally with Phase 12d's ``HighCurrent_Power`` classification — 12d
*chooses* a wider track class for rails we flagged as high-current; 7b
*verifies* that the chosen widths are actually sufficient for the real load.

**Scope**

* Tracks, vias, plated holes and copper pours. A pour is its filled copper as a
  resistor sheet (``pdn_mesh``); pads, vias and tracks join it at their own
  size, through their thermal spokes where they have them (``pdn_contacts``);
  ``pdn_build`` assembles the one graph every tool here solves.
* DC only — no skin effect, no temperature rise, no AC impedance.
* Caller supplies per-sink current. Auto-estimation from component
  annotations is a later slice (needs Phase 10/11 datasheet data).
* Blind / buried vias work — the via's declared layer span is honored.
  All-layers through-vias on a 4-layer board connect F.Cu↔In1.Cu↔In2.Cu↔
  B.Cu (four layers) through a single graph node at each via location.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import networkx as nx
import numpy as np
from silkrein.core import sexpr

# SR-1666: the implementation moved VERBATIM into sibling ``pdn_*`` modules, cut
# along this file's dependency seams (constants -> types -> parse -> graph ->
# reference_plane / solver -> analyze -> ampacity). Every name it used to
# define is re-exported so ``pdn.X`` keeps resolving for every import site.
# Rebinding a name HERE changes nothing the analyzer calls: each ``pdn_*``
# module binds what it uses at import, so a monkeypatch must target the module
# whose code makes the call (e.g. ``pdn_analyze._parse_pcb``).
# ruff: noqa: F401
from silkrein.core.analysis.pdn_constants import (
    _DEFAULT_BOARD_THICKNESS_MM,
    _DEFAULT_ZONE_RESOLUTION_MM,
    _IPC2152_AREA_EXP,
    _IPC2152_DT_EXP,
    _IPC2152_F_EXTERNAL,
    _IPC2152_F_INTERNAL,
    _IPC2152_K,
    _IPC2152_K_BOARD_REF_W_MK,
    _IPC2152_KBOARD_EXP,
    _IPC2221_AREA_EXP,
    _IPC2221_DT_EXP,
    _IPC2221_K_EXTERNAL,
    _IPC2221_K_INTERNAL,
    _MAX_MESH_NODES,
    _MM_PER_MIL,
    _PAD_SNAP_TOL_MM,
    _PLANE_STITCH_OHM,
    _POS_QUANTUM_MM,
    COPPER_ALPHA_PER_C,
    COPPER_RHO_OHM_M,
    COPPER_RHO_REF_TEMP_C,
    DEFAULT_ALLOWED_TEMP_RISE_C,
    DEFAULT_COPPER_THICKNESS_M,
    DEFAULT_VIA_PLATING_UM,
    DEFAULT_VIA_RESISTANCE_OHM,
    copper_rho_at,
)
from silkrein.core.analysis.pdn_parse import (
    _barred,
    _extract_net_id,
    _footprint_ref,
    _GraphicPoly,
    _KeepoutArea,
    _num,
    _Pad,
    _parse_at,
    _parse_graphic_polys,
    _parse_keepouts,
    _parse_pads,
    _parse_pcb,
    _parse_zones,
    _rotate,
    _Track,
    _Via,
    _Zone,
    zone_copper_polygons,
)

from .pdn_ampacity import (
    _ipc2152_allowed_current,
    _ipc2152_kboard_factor,
    _ipc2152_min_width_mm,
    _ipc2152_temp_rise,
    _ipc2221_min_width_mm,
    _ipc2221_temp_rise,
    _is_external_layer,
    _trace_min_width_mm,
    _trace_temp_rise,
    _via_barrel_temp_rise,
    _via_currents_topology,
    check_ampacity,
    check_via_ampacity,
    trace_min_width_mm,
    trace_temp_rise_c,
)
from .pdn_analyze import (
    _auto_resolve_source,
    _discover_kwargs,
    _discover_specs,
    _discovered_rails,
    _explain_path,
    _project_companion_path,
    analyze_all_power_rails,
    analyze_pdn,
    segment_currents,
)
from .pdn_build import (
    RailGraph,
    build_rail_graph,
    build_refined_rail,
)
from .pdn_graph import (
    _add_pad_barrels,
    _add_zones_to_graph,
    _build_graph,
    _node_xy,
    _point_in_poly,
    _qkey,
    _snap_pad_to_graph,
    _via_barrel_area_m2,
    _via_barrel_resistance_ohm,
)
from .pdn_reference_plane import (
    _SLOT_DELAY_COEFF_PS,
    _SLOT_DELAY_DETOUR_REF_MM,
    _SLOT_DELAY_WIDTH_EXP,
    _chain_detour_mm,
    _resolve_signal_ids,
    _seg_crossing,
    analyze_reference_plane_continuity,
    detect_stale_fills,
    find_reference_plane_crossings,
    stale_fill_text,
)
from .pdn_solver import (
    _effective_resistances,
    _nodal_analysis,
    _node_voltages,
    _reduced_laplacian,
)
from .pdn_types import (
    PDNLoad,
    PDNSink,
)
