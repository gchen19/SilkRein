"""Route Guide compilation (guided "river" routing).

A designer draws a polyline along which selected nets should run. This module
turns that guide into :class:`silkrein.route.intent.RoutingIntent` corridor
regions, which :mod:`silkrein.route.intent_krt` compiles into KRT's
``--soft-costs``: a corridor is **owned** by ``nets`` and charges every other
net ``cost`` to enter while its owner nets pay nothing. KRT soft costs are
non-negative, so a soft guide **reserves** the corridor for the named nets; it
does not pull the owner nets into it. Name the nets -- with ``nets`` empty the
corridor has no owners and every net, the intended ones included, is charged.

Guide width follows the standard guided-routing rule:

    guide_width = ((W + C) / #layers) * 1.3

where ``W`` is the track width and ``C`` the clearance of the guided nets.
``hard=True`` builds a real keepin via :mod:`.hard_corridor` (keep-outs cover
the board outside the corridor as DSN keep-out geometry, with a hard-path
default width of ``track + 2*clearance + 2*0.005`` mm). KRT alone cannot
express a wall and reports it ignored rather than silently downgrading it.
"""
from __future__ import annotations

import itertools
import math

from ..intent import RegionIntent, RoutingIntent


def guide_width_mm(track_mm: float, clearance_mm: float, layers: int,
                   factor: float = 1.3) -> float:
    """Route Guide width formula, floored at one track width."""
    n = max(1, int(layers))
    return max(track_mm, ((track_mm + clearance_mm) / n) * factor)


def _buffer_segment(a, b, half_w):
    """Rectangular corridor polygon around segment ``a -> b`` (mm)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 1e-9:
        return ((a[0] - half_w, a[1] - half_w),
                (a[0] + half_w, a[1] - half_w),
                (a[0] + half_w, a[1] + half_w),
                (a[0] - half_w, a[1] + half_w))
    nx, ny = -dy / L * half_w, dx / L * half_w
    tx, ty = dx / L * half_w, dy / L * half_w
    return ((a[0] - nx - tx, a[1] - ny - ty),
            (b[0] - nx + tx, b[1] - ny + ty),
            (b[0] + nx + tx, b[1] + ny + ty),
            (a[0] + nx - tx, a[1] + ny - ty))


def compile_route_guide(
    waypoints_mm: list[tuple[float, float]] | list[dict],
    *,
    nets: tuple[str, ...] | list[str] = (),
    track_mm: float = 0.2,
    clearance_mm: float = 0.15,
    layers: int = 2,
    width_mm: float | None = None,
    hard: bool = False,
    cost: float = 1.0,
    layer: str = "*",
) -> tuple[RoutingIntent, dict]:
    """Return ``(RoutingIntent, report)`` for a drawn Route Guide.

    ``waypoints_mm`` is either ``[(x, y), ...]`` or ``[{"x": x, "y": y}, ...]``
    in KiCad board millimetres. ``nets`` are the nets the soft corridor is
    reserved for (KRT's owners: free inside it, every other net pays ``cost``
    to enter). With ``nets`` empty there are no owners, so every net is
    charged -- the report carries a warning saying so.
    """
    if hard:
        from .hard_corridor import compile_hard_corridor
        intent, report = compile_hard_corridor(
            waypoints_mm, nets=nets, track_mm=track_mm,
            clearance_mm=clearance_mm, layers=layers, width_mm=width_mm,
            wall_width_mm=3.0, layer=layer)
        if cost != 1.0:
            report["cost_note"] = "cost applies to soft corridors only"
        return intent, report

    pts = [(float(p["x"]), float(p["y"])) if isinstance(p, dict)
           else (float(p[0]), float(p[1])) for p in waypoints_mm]
    if len(pts) < 2:
        msg = "a Route Guide needs at least two waypoints"
        raise ValueError(msg)

    width = float(width_mm) if width_mm is not None else guide_width_mm(
        track_mm, clearance_mm, layers)
    half = width / 2.0
    regions = []
    for idx, (a, b) in enumerate(itertools.pairwise(pts)):
        if math.hypot(b[0] - a[0], b[1] - a[1]) < 1e-6:
            continue
        regions.append(RegionIntent(
            name=f"routeGuide_{idx}", layer=layer,
            polygon_mm=_buffer_segment(a, b, half),
            hard=hard, cost=cost, nets=tuple(nets)))
    if not regions:
        msg = "Route Guide has no non-zero segment"
        raise ValueError(msg)
    intent = RoutingIntent(corridors=tuple(regions))
    report = {
        "waypoints": len(pts), "corridors": len(regions),
        "width_mm": round(width, 4), "formula": "((W+C)/#layers)*1.3",
        "hard": hard, "nets": list(nets),
        "note": "soft corridor: reserves the corridor for its nets (other nets "
                "pay `cost` to enter; it does not pull the owner nets in)",
    }
    if not nets:
        report["warning"] = ("no nets named: a corridor is free only for its "
                             "owner nets, so with none every net pays to enter")
    return intent, report
