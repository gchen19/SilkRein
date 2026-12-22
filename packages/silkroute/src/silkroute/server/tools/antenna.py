"""MCP tools — antennas in products (#612): matching to a measurement, coexistence,
link budget, a quick estimate, an NFC coil, what sits too near an antenna, and the RF
front end of a board spec.

The ``openems_*`` antenna tools are the openEMS server's
(``silkroute.em.openems.server._TOOLS``). Importing this module
REGISTERS the tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from silkroute.analysis.analysis.rf_link_budget import rf_link_budget
from silkroute.analysis.analysis.rf_system import check_rf_coexistence
from silkroute.analysis.authoring.nfc_coil import design_nfc_coil
from silkroute.authoring.authoring.rf_frontend import plan_rf_frontend
from silkroute.authoring.authoring.rf_frontend_route import route_rf_chain
from silkroute.em.openems.antenna_estimate import antenna_estimate
from silkroute.em.openems.antenna_proximity import check_antenna_proximity
from silkroute.em.openems.frame_antenna_tool import frame_antenna_states
from silkroute.em.openems.match_tool import (
    antenna_to_touchstone,
    apply_antenna_match,
    find_match_network,
    tune_antenna_match,
)
from silkroute.em.openems.solve_lock import one_solve_at_a_time
from silkroute.server.mcp_app import mcp

#: Registered as they are, like the openEMS server's: each function's own
#: signature and docstring are the schema the client reads.
_TOOLS = (
    one_solve_at_a_time(antenna_estimate),
    design_nfc_coil, frame_antenna_states,
    find_match_network, tune_antenna_match, apply_antenna_match, antenna_to_touchstone,
    check_antenna_proximity,
    check_rf_coexistence, rf_link_budget,
    plan_rf_frontend, route_rf_chain,
)

for _fn in _TOOLS:
    mcp.tool()(_fn)
