"""MCP tools — antennas in products (#612): matching to a measurement, coexistence,
link budget, a plan from the product's limits, an antenna of the caller's own drawing,
ceramics compared on a board, a quick estimate, a second solver's check of a verdict, an
NFC coil, what sits too near an antenna, and the RF front end of a board spec.

The ``openems_*`` antenna tools are the openEMS server's
(``silkrein.em.openems.server._TOOLS``). Importing this module
REGISTERS the tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from silkrein.analysis.analysis.rf_link_budget import rf_link_budget
from silkrein.analysis.analysis.rf_system import check_rf_coexistence
from silkrein.analysis.authoring.nfc_coil import design_nfc_coil
from silkrein.authoring.authoring.rf_frontend import plan_rf_frontend
from silkrein.authoring.authoring.rf_frontend_route import route_rf_chain
from silkrein.em.openems.antenna_cross_check import antenna_cross_check
from silkrein.em.openems.antenna_estimate import antenna_estimate
from silkrein.em.openems.antenna_kit_tool import construct_antenna
from silkrein.em.openems.antenna_plan import plan_antenna
from silkrein.em.openems.antenna_proximity import check_antenna_proximity
from silkrein.em.openems.chip_compare import compare_ceramic_antennas
from silkrein.em.openems.dual_band_tool import synthesize_dual_band_antenna
from silkrein.em.openems.frame_antenna_tool import frame_antenna_states
from silkrein.em.openems.match_compare import compare_antenna_match
from silkrein.em.openems.match_tool import (
    antenna_to_touchstone,
    apply_antenna_match,
    find_match_network,
    tune_antenna_match,
)
from silkrein.em.openems.solve_lock import one_solve_at_a_time
from silkrein.server.mcp_app import mcp

#: Registered as they are, like the openEMS server's: each function's own
#: signature and docstring are the schema the client reads.
_TOOLS = (
    one_solve_at_a_time(antenna_estimate),
    one_solve_at_a_time(antenna_cross_check),
    one_solve_at_a_time(synthesize_dual_band_antenna),
    plan_antenna,
    one_solve_at_a_time(construct_antenna),
    one_solve_at_a_time(compare_ceramic_antennas),
    design_nfc_coil, frame_antenna_states,
    find_match_network, tune_antenna_match, compare_antenna_match, apply_antenna_match,
    antenna_to_touchstone,
    check_antenna_proximity,
    check_rf_coexistence, rf_link_budget,
    plan_rf_frontend, route_rf_chain,
)

for _fn in _TOOLS:
    mcp.tool()(_fn)
