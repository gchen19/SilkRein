"""MCP tools — Route Guide and hard keepin corridor.

Importing this module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from silkrein.server import design_record_writers as records
from silkrein.server.mcp_app import mcp


def _rules_report(rules) -> dict:
    return {"track_mm": rules.track_mm, "clearance_mm": rules.clearance_mm,
            "wall_clearance_mm": rules.wall_clearance_mm, "from": rules.source}


@mcp.tool()
@records.routes()
def route_guide(
    pcb_path: str,
    waypoints: list,
    nets: list[str] | None = None,
    track_mm: float | None = None,
    clearance_mm: float | None = None,
    layers: int = 2,
    width_mm: float | None = None,
    hard: bool = False,
    cost: float = 1.0,
    engine: str | None = None,
    out_pcb: str | None = None,
    timeout_s: float = 600.0,
    verify: bool = True,
) -> dict:
    """Route selected nets along a designer-drawn polyline (Route Guide).

    ``waypoints`` is ``[(x, y), ...]`` or ``[{"x": x, "y": y}, ...]`` in KiCad
    board millimetres. A soft guide compiles to corridor regions
    (``((track+clearance)/layers)*1.3`` wide by default) routed through
    ``route_with_intent``; KRT charges every other net ``cost`` to enter a
    corridor and is free for its owner ``nets``, so the corridor reserves
    space for them rather than pulling them in (name ``nets``: with none every
    net is charged). ``track_mm`` and ``clearance_mm`` come from the net class of
    ``nets`` unless given; a figure given here is also what the router lays
    ``nets`` at. ``result["route_guide"]`` reports the compiled width and
    any target limitations. ``engine=None`` picks ``"krt"`` for a soft guide
    and ``"freerouting"`` for ``hard=True``. ``hard=True`` routes ``nets``
    inside a keepin: keep-outs cover the board outside the corridor as real
    DSN geometry, only ``freerouting`` is accepted and its KRT finish is off
    (see ``route_in_corridor``).
    """
    if hard:
        if not nets:
            return {"ok": False, "error": "no_nets",
                    "reason": "a hard corridor needs at least one guided net"}
        return route_in_corridor(
            pcb_path, waypoints, nets, track_mm=track_mm,
            clearance_mm=clearance_mm, width_mm=width_mm,
            engine="freerouting" if engine is None else engine,
            out_pcb=out_pcb, timeout_s=timeout_s, verify=verify)

    from silkrein.route.autorouter.guide import compile_route_guide
    from silkrein.route.autorouter.guide_rules import guide_rules
    from silkrein.server.tools.routing import route_with_intent

    try:
        rules = guide_rules(pcb_path, nets or (), track_mm=track_mm,
                            clearance_mm=clearance_mm)
        intent, guide_report = compile_route_guide(
            waypoints, nets=rules.nets, track_mm=rules.track_mm,
            clearance_mm=rules.clearance_mm, layers=layers, width_mm=width_mm,
            hard=False, cost=cost)
    except ValueError as exc:
        return {"ok": False, "error": "invalid_guide", "reason": str(exc)}
    intent = replace(intent, net_classes=rules.net_classes)
    guide_report["rules"] = _rules_report(rules)
    res = route_with_intent(
        pcb_path, intent.to_dict(), engine="krt" if engine is None else engine,
        out_pcb=out_pcb, timeout_s=timeout_s, verify=verify)
    if isinstance(res, dict):
        res["route_guide"] = guide_report
    return res


@mcp.tool()
@records.routes()
def route_in_corridor(
    pcb_path: str,
    waypoints: list,
    nets: list[str],
    track_mm: float | None = None,
    clearance_mm: float | None = None,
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
    Freerouting. A DSN keep-out is net-blind: no other net can be routed outside
    the corridor either, and one with two pads inside it is routed there. Only
    ``engine='freerouting'`` is accepted: KRT's soft costs, ``best`` and
    ``krt_then_fr`` contain KRT stages that cannot hold a wall. The run is
    called with ``cooperative=False`` so no KRT finish lays copper outside the
    corridor afterwards. ``track_mm`` and ``clearance_mm`` come from the net class
    of ``nets`` unless given; a figure given here is also what the router lays
    ``nets`` at. The default ``width_mm`` is ``track + 2*clearance`` plus a small
    margin, raised when the guided pads it passes over need more room to
    stay out of the keep-out (``hard_corridor['pad_width_mm']``); a corridor
    narrower than that minimum is refused with ``corridor_too_narrow`` naming
    it. ``end_extension_mm`` extends the two open ends. Draw the
    guide at multiples of 45 degrees, as Freerouting lays track: for any other
    angle ``hard_corridor['eight_way_waypoints']`` is a guide that fits. Guided-net pads
    whose centre or copper is outside the corridor are listed in
    ``hard_corridor['pads_outside_corridor']``. ``corridor_check`` verifies
    the routed copper from the real ``.kicad_pcb``: the full width of every track
    and via of ``nets`` must lie in the corridor. A track the router laid thinner
    than its class is named in ``warnings`` and ``netclass_floor_check``.
    ``return_path_check`` reports whether each transition via of ``nets`` has a
    GND stitching via within 5.08 mm (200 mil, TI SPRAAR7J) and any reference
    plane split crossings — geometry only, no field solve.
    """
    from silkrein.core.board_outline import board_outline_bbox
    from silkrein.route.autorouter.guide_rules import guide_rules
    from silkrein.route.autorouter.hard_corridor import (
        check_corridor_compliance,
        compile_hard_corridor,
        min_hard_width_mm,
        pad_fit_width_mm,
        pads_outside_corridor,
    )
    from silkrein.server.tools.routing import route_with_intent

    if not nets:
        return {"ok": False, "error": "no_nets",
                "reason": "a hard corridor needs at least one guided net"}
    if engine != "freerouting":
        return {"ok": False, "error": "hard_corridor_needs_dsn",
                "reason": ("a hard keepin needs the DSN keep-outs and no KRT "
                           "stage; use engine='freerouting'")}
    try:
        rules = guide_rules(pcb_path, nets, track_mm=track_mm, clearance_mm=clearance_mm)
    except ValueError as exc:
        return {"ok": False, "error": "invalid_guide", "reason": str(exc)}
    nets, track_mm, clearance_mm = list(rules.nets), rules.track_mm, rules.wall_clearance_mm
    pad_width = None
    try:
        pad_width = pad_fit_width_mm(
            pcb_path, waypoints, nets, track_mm=track_mm,
            clearance_mm=clearance_mm, end_extension_mm=end_extension_mm)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pad_width = None  # route_with_intent reports the bad board
    track_min = min_hard_width_mm(track_mm, clearance_mm)
    min_w = max(track_min, pad_width or 0.0)
    if width_mm is not None and float(width_mm) < min_w - 1e-9:
        why = ("the guided pads need this much corridor to stay out of the "
               "keep-out" if pad_width and pad_width > track_min else
               "Freerouting adds the keep-out clearance to both sides")
        return {"ok": False, "error": "corridor_too_narrow",
                "min_width_mm": round(min_w, 4),
                "reason": (f"a {track_mm} mm track with {clearance_mm} mm "
                           f"clearance needs a corridor of at least "
                           f"{min_w:.3f} mm ({why}); got "
                           f"{float(width_mm):.3f} mm")}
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
            clearance_mm=clearance_mm, width_mm=width_mm,
            wall_width_mm=wall_width_mm, board_outline_mm=outline,
            end_extension_mm=end_extension_mm, pad_width_mm=pad_width)
    except ValueError as exc:
        return {"ok": False, "error": "invalid_guide", "reason": str(exc)}
    intent = replace(intent, net_classes=rules.net_classes)
    guide_report["rules"] = _rules_report(rules)
    corridor_polys = [c.polygon_mm for c in intent.corridors]
    try:
        guide_report["pads_outside_corridor"] = pads_outside_corridor(
            pcb_path, corridor_polys, nets)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        guide_report["pads_outside_corridor"] = None

    res = route_with_intent(
        pcb_path, intent.to_dict(), engine=engine, out_pcb=out_pcb,
        timeout_s=timeout_s, verify=verify, cooperative=False,
        route_nets=list(nets))
    res["hard_corridor"] = guide_report
    _stamp_route_checks(
        res, res.get("pcb_out") or res.get("out_pcb") or out_pcb,
        corridor_polys, nets)
    return res


def _stamp_route_checks(res: dict, routed, corridor_polys, nets) -> None:
    """Attach ``corridor_check`` and ``return_path_check`` to the routed result."""
    from silkrein.route.autorouter.hard_corridor import check_corridor_compliance
    from silkrein.route.autorouter.return_path import check_return_path

    if routed and Path(routed).is_file():
        res["corridor_check"] = check_corridor_compliance(
            routed, corridor_polys, nets)
        try:
            try:
                from silkrein.analysis.analysis.pdn_reference_plane import (
                    find_reference_plane_crossings,
                )
                grader = find_reference_plane_crossings
            except ImportError:
                grader = None
            res["return_path_check"] = check_return_path(
                routed, nets, plane_grader=grader)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            res["return_path_check"] = {
                "status": "not_checked", "checked": 0,
                "not_checked": [{"why": f"could not read routed board: {exc}"}]}
        return
    why = f"routed board not found at {routed}" if routed else "no routed board to inspect"
    res["corridor_check"] = {"status": "not_checked", "checked": 0, "reason": why}
    res["return_path_check"] = {
        "status": "not_checked", "checked": 0,
        "not_checked": [{"why": why}]}
