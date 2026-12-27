"""MCP tools — Route Guide and hard keepin corridor.

Importing this module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from pathlib import Path

from silkrein.server import design_record_writers as records
from silkrein.server.mcp_app import mcp


@mcp.tool()
@records.routes()
def route_guide(
    pcb_path: str,
    waypoints: list,
    nets: list[str] | None = None,
    track_mm: float = 0.2,
    clearance_mm: float = 0.15,
    layers: int = 2,
    width_mm: float | None = None,
    hard: bool = False,
    cost: float = 1.0,
    engine: str = "krt",
    out_pcb: str | None = None,
    timeout_s: float = 600.0,
    verify: bool = True,
) -> dict:
    """Route selected nets along a designer-drawn polyline (Route Guide).

    ``waypoints`` is ``[(x, y), ...]`` or ``[{"x": x, "y": y}, ...]`` in KiCad
    board millimetres. The guide is compiled into soft-corridor regions for KRT
    (``((track+clearance)/layers)*1.3`` wide by default) and routed through
    ``route_with_intent``; ``result["route_guide"]`` reports the compiled width
    and any target limitations. ``hard=True`` routes only ``nets`` inside a
    keepin: keep-outs cover the board outside the corridor as real DSN
    geometry (see :func:`route_in_corridor`); KRT alone is refused rather than
    silently downgraded.
    """
    if hard:
        if not nets:
            return {"ok": False, "error": "no_nets",
                    "reason": "a hard corridor needs at least one guided net"}
        return route_in_corridor(
            pcb_path, waypoints, nets, track_mm=track_mm,
            clearance_mm=clearance_mm, layers=layers, width_mm=width_mm,
            engine=engine, out_pcb=out_pcb, timeout_s=timeout_s, verify=verify)

    from silkrein.route.autorouter.guide import compile_route_guide
    from silkrein.server.tools.routing import route_with_intent

    intent, guide_report = compile_route_guide(
        waypoints, nets=nets or (), track_mm=track_mm,
        clearance_mm=clearance_mm, layers=layers, width_mm=width_mm,
        hard=False, cost=cost)
    res = route_with_intent(
        pcb_path, intent.to_dict(), engine=engine, out_pcb=out_pcb,
        timeout_s=timeout_s, verify=verify)
    if isinstance(res, dict):
        res["route_guide"] = guide_report
    return res


@mcp.tool()
@records.routes()
def route_in_corridor(
    pcb_path: str,
    waypoints: list,
    nets: list[str],
    track_mm: float = 0.2,
    clearance_mm: float = 0.15,
    layers: int = 2,
    width_mm: float | None = None,
    wall_width_mm: float = 3.0,
    end_extension_mm: float = 1.0,
    engine: str = "freerouting",
    out_pcb: str | None = None,
    timeout_s: float = 600.0,
    verify: bool = True,
) -> dict:
    """Route ``nets`` inside a hard keepin corridor (Cadence-style Route Guide).

    ``waypoints`` is ``[(x, y), ...]`` or ``[{"x": x, "y": y}, ...]`` in KiCad
    board millimetres. Net-blind keep-out polygons **cover the board outside
    the corridor** and are emitted as real DSN ``(keepout …)`` geometry for
    Freerouting; only ``nets`` are routed (``route_nets``), because a DSN
    keep-out is net-blind and would otherwise bar every other net too. Pads of
    a guided net outside the corridor are listed in
    ``hard_corridor['pads_outside_corridor']`` -- the keepin cannot reach them.
    ``end_extension_mm`` extends both open ends so pads sitting on the first
    and last waypoint stay inside the corridor. KRT's soft-cost field cannot be
    a wall, so ``engine='krt'`` is refused rather than downgraded.
    ``result['corridor_check']`` verifies the routed copper against the corridor
    from the real ``.kicad_pcb`` (track width/2 and via diameter/2 eroded from
    the boundary).
    """
    from silkrein.core.board_outline import board_outline_bbox
    from silkrein.route.autorouter.hard_corridor import (
        check_corridor_compliance,
        compile_hard_corridor,
        pads_outside_corridor,
    )
    from silkrein.server.tools.routing import route_with_intent

    if not nets:
        return {"ok": False, "error": "no_nets",
                "reason": "a hard corridor needs at least one guided net"}
    if engine not in ("freerouting", "best", "krt_then_fr"):
        return {"ok": False, "error": "hard_corridor_needs_dsn",
                "reason": ("KRT's soft-cost field cannot be a wall; use "
                           "engine='freerouting', 'best' or 'krt_then_fr'")}
    outline = None
    try:
        bbox = board_outline_bbox(pcb_path)
        if bbox:
            x0, y0, x1, y1 = bbox
            outline = {"x_mm": x0, "y_mm": y0,
                       "w_mm": x1 - x0, "h_mm": y1 - y0}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        outline = None  # route_with_intent reports the bad board
    try:
        intent, guide_report = compile_hard_corridor(
            waypoints, nets=tuple(nets), track_mm=track_mm,
            clearance_mm=clearance_mm, layers=layers, width_mm=width_mm,
            wall_width_mm=wall_width_mm, board_outline_mm=outline,
            end_extension_mm=end_extension_mm)
    except ValueError as exc:
        return {"ok": False, "error": "invalid_guide", "reason": str(exc)}
    corridor_polys = [c.polygon_mm for c in intent.corridors]
    try:
        guide_report["pads_outside_corridor"] = pads_outside_corridor(
            pcb_path, corridor_polys, nets)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        guide_report["pads_outside_corridor"] = None

    res = route_with_intent(
        pcb_path, intent.to_dict(), engine=engine, out_pcb=out_pcb,
        timeout_s=timeout_s, verify=verify, route_nets=list(nets))
    if not isinstance(res, dict):
        return res
    res["hard_corridor"] = guide_report
    routed = res.get("pcb_out") or res.get("out_pcb") or out_pcb
    if routed and Path(routed).is_file():
        res["corridor_check"] = check_corridor_compliance(
            routed, corridor_polys, nets)
    elif routed:
        res["corridor_check"] = {
            "status": "not_checked", "checked": 0,
            "reason": f"routed board not found at {routed}"}
    else:
        res["corridor_check"] = {
            "status": "not_checked", "checked": 0,
            "reason": "no routed board to inspect"}
    return res
