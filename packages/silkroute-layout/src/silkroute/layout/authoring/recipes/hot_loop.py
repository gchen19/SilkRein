"""Phase 17 D4 — generate fixed hot-loop wiring from the placed board.

The datasheet's high-di/dt commutation loop (VBUS → PMID cap → IC PMID pin → …
→ PGND) is the trace the layout guidelines most want minimised. This module
turns a :class:`~.binder.BoundRecipe`'s ``hot_loop`` + the **emitted** board's
pad coordinates into :class:`~...autorouter.dsn_si.FixedWire` /
:class:`~...autorouter.dsn_si.FixedVia` objects that
:func:`...autorouter.dsn_si.augment_dsn_text` injects as ``(type fix)`` wiring,
so the autorouter keeps the short hot-loop trace and routes the rest around it.

V1 is intentionally minimal — it is **not** a router. For each companion
(decap / inductor) on a hot-loop net it lays one straight fixed trace from the
companion's pad on that net to the IC's pad on that net (the connection that,
routed long, inflates loop inductance), plus a fixed return via at each
``gnd_stitch`` companion's ground pad. The "shorten the critical commutation
connections and pin them" lever — the rest of the routing is left to Freerouting.

**Coordinate frame.** Pad coordinates are read from the emitted ``.kicad_pcb``
(the same board the DSN is exported from) via the analysis pad parser, so the
fixed wiring lands in the DSN's frame. The DSN injector applies the same mm→unit
scale + y-negation the (live-verified) keep-out injection uses.
"""
from __future__ import annotations

import itertools
import math
from pathlib import Path
from typing import Any

from silkroute.analysis.analysis.pdn import _parse_at, _parse_pads
from silkroute.analysis.analysis.thermal_geometry import exposed_pad_extent
from silkroute.core import sexpr
from silkroute.core.drc import stage_design_rules
from silkroute.route.autorouter.dsn_si import FixedVia, FixedWire

# SR-1685: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (drc -> wiring -> escape -> thermal -> return_vias ->
# gate -> wide_vias -> stitch -> stubs -> inner_link). Every name it used to
# define is re-exported so ``hot_loop.X`` keeps resolving for every import
# site. Rebinding a name HERE changes nothing the code calls: each sibling
# binds what it uses at import, so a monkeypatch must target the module whose
# code makes the call (e.g. ``hot_loop_drc._probe_drc_report``).
# ruff: noqa: F401
from .hot_loop_drc import (
    _DRC_BLOCKING_KINDS,
    _VIA_SAME_HOLE_MM,
    _board_min_clearance_mm,
    _drc_filter_return_vias,
    _drop_vias_already_on_board,
    _net_key,
    _pad_net_name,
    _pad_short_filter,
    _probe_drc_report,
)
from .hot_loop_escape import (
    _clear_escape_route,
    _ground_via_ring,
    generate_sw_escape,
    generate_wide_net_escapes,
)
from .hot_loop_gate import (
    _half_bridge_gate_nets,
    generate_gate_escape_vias,
)
from .hot_loop_inner_link import (
    _boxes_overlap,
    _dedistinct_overlap_priorities,
    _errors_near,
    _existing_zone_boxes,
    _inner_link_rungs,
    _outline_bbox,
    generate_inner_links,
    local_power_pour_specs,
    planned_pour_outline,
)
from .hot_loop_return_vias import (
    generate_return_vias,
    generate_sense_vias,
    generate_via_in_pad_fanout,
)
from .hot_loop_stitch import (
    _floating_islands,
    _measure_stitch,
    _net_filled_islands,
    _net_via_positions,
    _point_in_poly,
    _poly_interior_point,
    _stitch_candidates,
    pour_fragmentation,
    stitch_floating_power_islands,
)
from .hot_loop_stubs import (
    _ic_pad_geometry,
    generate_island_spines,
    generate_pin_escape_stubs,
)
from .hot_loop_thermal import (
    _ic_ground_net,
    generate_thermal_via_field,
    thermal_via_pitch_mm,
    via_field_window,
)
from .hot_loop_wide_vias import (
    _net_pad_positions,
    _via_array_positions,
    generate_wide_net_vias,
)
from .hot_loop_wiring import (
    _HOT_LOOP_VIOLATIONS,
    _hot_loop_pin_targets,
    _ref_ground_pad,
    _ref_pad_on_net,
    generate_hot_loop_escape_wiring,
    generate_hot_loop_wiring,
)
from .schema import GROUND_ROLE_ALIASES
