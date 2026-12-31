"""MCP tool — the figures of a placed board that a router's design turns on (#1054).

Importing this module REGISTERS its tool on the shared ``mcp`` instance. The work is in
:mod:`silkrein.layout.authoring.pcb.router_brief`.
"""
from __future__ import annotations

from silkrein.server.mcp_app import mcp


@mcp.tool()
def export_router_brief(pcb_path: str, sets: list[str] | None = None,
                        out_dir: str | None = None) -> dict:
    """Measure what an agent needs to know of a placed board to write a router for it, or to
    choose one: one information set per design decision. The board is left as it is. Tracks and
    vias already on it are counted and listed, and change no other figure.

    ``sets`` picks from (default all):

    - ``features``: what the program must support: keepouts, pad shapes, copper already there;
    - ``rules``: width, clearance and via of each net, the board's minimums, custom rules;
    - ``planes``: the role of each layer and why, pours, and the pads that lie outside their pour;
    - ``nets``: size of the job, longest nets, pairs, crystal and control nets;
    - ``escape``: per dense part, the pads that need a via, a narrower track, or have no way out;
    - ``grid``: what each grid step costs in pads off grid, lost room and cells;
    - ``congestion``: the fullest cuts across the board, and a map of demand against room;
    - ``order``: how often the nets cross, and which parts face each other with pins reversed.

    With ``out_dir`` it also writes ``<board>.router_brief.json`` and
    ``<board>.router_problem.json``: the pads, nets, layers, zones, keepouts and rules as plain
    numbers, with one ready distance (``keep``) at each pad, hole and net, so that the router
    needs no reader for ``.kicad_pcb`` files. ``files`` names them.

    The figures say what a board asks for. They do not promise that it can be routed: each pad
    is judged with no other track laid, and a cut that holds its nets on paper can still fail.
    To route with the routers that are here, use ``autoroute``."""
    from silkrein.layout.authoring.pcb.router_brief import export_router_brief as impl
    return impl(pcb_path, sets or "all", out_dir)
