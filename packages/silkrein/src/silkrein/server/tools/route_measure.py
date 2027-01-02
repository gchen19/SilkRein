"""MCP tool — per-net routed copper measurements and revision comparison.

Importing this module REGISTERS its tool on the shared ``mcp`` instance.
"""
from __future__ import annotations

from pathlib import Path

from silkrein.core.analysis.route_measure import compare_routes as _compare_routes
from silkrein.core.analysis.route_measure import write_csv as _write_csv
from silkrein.server.mcp_app import mcp


@mcp.tool()
def compare_routes(
    pcb_path: str,
    before_pcb: str | None = None,
    nets: list[str] | None = None,
    out_csv: str | None = None,
) -> dict:
    """Measure per-net routed length, vias and layer/width breakdown; compare revisions.

    ``pcb_path`` is the current board; ``before_pcb``, when given, adds signed
    ``delta_mm`` / ``delta_vias`` (current minus before) and ``delta_total_mm`` /
    ``delta_total_vias``. ``nets`` filters full net names (``fnmatch`` patterns).
    ``out_csv`` writes a new semicolon CSV in ``measure.py`` format and refuses
    to overwrite an existing file. Measurements use routed centreline segments
    and arcs only: pours, pads, via barrels and package delays are excluded, so
    the numbers are geometry, not propagation delay. A net renamed between the
    two boards shows up as one removed (negative delta) and one added (positive
    delta), not matched across the rename.

    Returns ``{ok, pcb_path, total_mm, total_vias, nets:[{net, mm, vias, detail,
    delta_mm?, delta_vias?}], basis}``; rows are ordered by the largest length
    decrease first.
    """
    report = _compare_routes(pcb_path, before_pcb=before_pcb, nets=nets)
    if out_csv:
        _write_csv(report, Path(out_csv))
        report["csv_out"] = str(Path(out_csv))
    return report
