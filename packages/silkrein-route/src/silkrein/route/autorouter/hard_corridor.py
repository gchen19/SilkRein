"""Hard Route Guide / Keepin corridor (Cadence-style guided routing).

A soft Route Guide only prices copper outside the corridor: KRT's ``--soft-costs``
can still put a track anywhere, so ``hard=True`` was previously reported as
ignored. This module makes a hard corridor real for Freerouting by **covering
the board outside the corridor with net-blind keep-out polygons** (the DSN
compiler emits them as ``(keepout …)`` blocks, :mod:`silkrein.route.intent_dsn`)
and the caller routes **only the guided nets** (``route_nets``). DSN keep-outs
are net-blind, so the two go together: with the area outside the corridor walled
off, the guided nets cannot leave it, while other nets are not routed at all.
A flank-only wall pair is not a keepin — the router simply goes around it — so
it is used only when no board outline is given, and the report says so.

The corridor is a union of rectangles along the waypoint polyline; the outside
is computed exactly by subtracting each rectangle from the board outline
rectangle with polygon half-plane splitting (no external geometry library).
Pads of a guided net that lie outside the corridor cannot be reached through
the keepin; :func:`pads_outside_corridor` lists them so the caller is warned
before routing instead of finding the board still open afterwards.

:func:`check_corridor_compliance` verifies the routed copper afterwards: a
track is inside only when its *whole width* fits inside a corridor rectangle
(eroded by ``width/2``), sampled along segment and arc centerlines, plus via
centers eroded by ``diameter/2``. A track outside is reported, never guessed.
"""
from __future__ import annotations

import itertools
import math
from pathlib import Path

from ..intent import RegionIntent, RoutingIntent
from .guide import guide_width_mm

#: Maximum number of out-of-corridor items listed in a compliance report.
_MAX_VIOLATIONS = 20


def _segment_rect(a, b, half_w: float, extend: float = 0.0):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 1e-9:
        return None
    ux, uy = dx / L, dy / L
    nx, ny = -uy, ux
    a0 = (a[0] - ux * extend, a[1] - uy * extend)
    b0 = (b[0] + ux * extend, b[1] + uy * extend)
    return ((a0[0] - nx * half_w, a0[1] - ny * half_w),
            (b0[0] - nx * half_w, b0[1] - ny * half_w),
            (b0[0] + nx * half_w, b0[1] + ny * half_w),
            (a0[0] + nx * half_w, a0[1] + ny * half_w))


def _flank_rects(a, b, half_w: float, wall_width_mm: float):
    """Two keep-out rectangles flanking ``a -> b``, overlapped at the ends."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 1e-9:
        return []
    ux, uy = dx / L, dy / L
    nx, ny = -uy, ux
    # Extend by a full wall width so walls of consecutive segments overlap
    # around a bend (including the outer corner), leaving no escape gap.
    extend = min(wall_width_mm, L / 2.0)
    out = []
    for sign in (-1.0, 1.0):
        off = sign * (half_w + wall_width_mm / 2.0)
        wa = (a[0] + nx * off, a[1] + ny * off)
        wb = (b[0] + nx * off, b[1] + ny * off)
        rect = _segment_rect(wa, wb, wall_width_mm / 2.0, extend)
        if rect is not None:
            out.append(rect)
    return out


def _poly_area(poly) -> float:
    return 0.5 * sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(
        poly, [*poly[1:], poly[0]], strict=True))


def _ensure_ccw(poly) -> list[tuple[float, float]]:
    ring = [(float(p[0]), float(p[1])) for p in poly]
    return ring if _poly_area(ring) >= 0 else list(reversed(ring))


def _cut_positive(poly, side):
    """Pieces of a simple polygon where ``side > 0``.

    The topology logic follows a line cut of a ring: crossings are paired in
    order along the line, so a concave ring yields its separate pieces.
    """
    eps = 1e-12
    if not any(d > eps for d in side):
        return []
    if not any(d < -eps for d in side):
        return [list(poly)]
    out: list[tuple[float, float]] = []
    along: dict[int, tuple[float, float]] = {}

    def cross(i: int, k: int) -> int:
        di, dk = side[i], side[k]
        t = di / (di - dk) if di != dk else 0.0
        a, b = poly[i], poly[k]
        q = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
        along[len(out)] = q
        out.append(q)
        return len(out) - 1

    enters: list[int] = []
    leaves: list[int] = []
    n = len(poly)
    for i in range(n):
        k = (i + 1) % n
        if side[i] > eps:
            out.append(poly[i])
            if side[k] <= eps:
                leaves.append(cross(i, k))
        elif side[k] > eps:
            enters.append(cross(k, i))
    if not leaves:
        return [out] if out else []
    if len(leaves) == 1 and len(enters) == 1:
        return [out]
    if len(leaves) != len(enters):
        return [out] if out else []
    back_at = dict(zip(sorted(leaves, key=along.__getitem__),
                       sorted(enters, key=along.__getitem__), strict=True))
    runs: dict[int, list[int]] = {}
    for i in enters:
        steps = next(k for k in range(len(out)) if (i + k) % len(out) in back_at)
        runs[i] = [(i + k) % len(out) for k in range(steps + 1)]
    pieces = []
    while runs:
        first = here = next(iter(runs))
        piece: list[tuple[float, float]] = []
        while True:
            run = runs.pop(here)
            piece += [out[i] for i in run]
            here = back_at[run[-1]]
            if here == first:
                break
        pieces.append(piece)
    return [p for p in pieces if abs(_poly_area(p)) > 1e-9]


def _split_polygon(poly, a, b):
    """``(inside, outside)`` pieces of ``poly`` split by the line ``a -> b``."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length < 1e-12:
        return [list(poly)], []
    side = [(dx * (p[1] - a[1]) - dy * (p[0] - a[0])) / length for p in poly]
    return _cut_positive(poly, side), _cut_positive(poly, [-s for s in side])


def _subtract_convex(polys, clipper):
    """Subtract the convex ``clipper`` from every polygon in ``polys``."""
    c = _ensure_ccw(clipper)
    free = list(polys)
    out: list[list[tuple[float, float]]] = []
    for i in range(len(c)):
        a, b = c[i], c[(i + 1) % len(c)]
        nxt = []
        for poly in free:
            inside, outside = _split_polygon(poly, a, b)
            out.extend(outside)
            nxt.extend(inside)
        free = nxt
        if not free:
            break
    return [p for p in out if abs(_poly_area(p)) > 1e-9]


def _outline_rect(outline) -> tuple[float, float, float, float] | None:
    """``(x, y, w, h)`` from a board outline dict or 4-tuple, else ``None``."""
    if outline is None:
        return None
    if isinstance(outline, dict):
        try:
            x, y, w, h = (float(outline["x_mm"]), float(outline["y_mm"]),
                          float(outline["w_mm"]), float(outline["h_mm"]))
        except (KeyError, TypeError, ValueError):
            return None
    else:
        try:
            x, y, w, h = (float(v) for v in outline)
        except (TypeError, ValueError):
            return None
    return (x, y, w, h) if w > 0 and h > 0 else None


def outside_keepouts(corridor_polygons_mm, board_outline_mm) -> list:
    """Polygons covering the board rectangle outside the corridor union."""
    rect = _outline_rect(board_outline_mm)
    if rect is None:
        return []
    x, y, w, h = rect
    free: list[list[tuple[float, float]]] = [
        [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]]
    for poly in corridor_polygons_mm:
        free = _subtract_convex(free, poly)
    return [tuple(poly) for poly in free]


def compile_hard_corridor(
    waypoints_mm: list[tuple[float, float]] | list[dict],
    *,
    nets: tuple[str, ...] | list[str] = (),
    track_mm: float = 0.2,
    clearance_mm: float = 0.15,
    layers: int = 2,
    width_mm: float | None = None,
    wall_width_mm: float = 3.0,
    layer: str = "*",
    board_outline_mm: dict | tuple[float, float, float, float] | None = None,
    end_extension_mm: float = 1.0,
) -> tuple[RoutingIntent, dict]:
    """Return ``(RoutingIntent, report)`` for a hard guided corridor.

    With ``board_outline_mm`` (``{x_mm, y_mm, w_mm, h_mm}`` or a 4-tuple) the
    keep-outs cover the whole board outside the corridor; route only ``nets`` so
    the net-blind keep-outs do not bar other nets. Without it, only the flank
    wall pair is produced and the report says ``keepin: flanks_only`` (not a
    keepin -- a router can go around it).
    """
    pts = [(float(p["x"]), float(p["y"])) if isinstance(p, dict)
           else (float(p[0]), float(p[1])) for p in waypoints_mm]
    if len(pts) < 2:
        msg = "a Route Guide needs at least two waypoints"
        raise ValueError(msg)
    wall_w = float(wall_width_mm)
    if wall_w <= 0:
        msg = "wall_width_mm must be positive"
        raise ValueError(msg)
    end_ext = float(end_extension_mm)
    if end_ext < 0:
        msg = "end_extension_mm must be zero or positive"
        raise ValueError(msg)
    width = float(width_mm) if width_mm is not None else guide_width_mm(
        track_mm, clearance_mm, layers)
    half = width / 2.0
    corridors: list[RegionIntent] = []
    segments: list[tuple[float, float, float, float]] = []
    pairs = [(a, b) for a, b in itertools.pairwise(pts)
             if math.hypot(b[0] - a[0], b[1] - a[1]) >= 1e-6]
    for idx, (a, b) in enumerate(pairs):
        # Extend the two open ends so pads sitting on the first/last waypoint
        # stay fully inside the corridor (and out of the outside keep-outs).
        ext = end_ext if idx in (0, len(pairs) - 1) else 0.0
        rect = _segment_rect(a, b, half, extend=ext)
        if rect is None:
            continue
        corridors.append(RegionIntent(
            name=f"routeGuide_{idx}", layer=layer, polygon_mm=rect,
            hard=True, cost=None, nets=tuple(nets)))
        segments.append((a[0], a[1], b[0], b[1]))
    if not corridors:
        msg = "Route Guide has no non-zero segment"
        raise ValueError(msg)

    keepouts: list[RegionIntent] = []
    outside = outside_keepouts([c.polygon_mm for c in corridors],
                               board_outline_mm)
    if outside:
        for i, poly in enumerate(outside):
            keepouts.append(RegionIntent(
                name=f"routeKeepin_{i}", layer=layer, polygon_mm=poly,
                hard=True, cost=None, nets=()))
        keepin = "outside_keepouts"
        note = ("hard keepin: net-blind keep-outs cover the board outside the "
                "corridor; route only the guided nets (route_nets), because "
                "DSN keep-outs are net-blind")
    else:
        for idx, (x0, y0, x1, y1) in enumerate(segments):
            for side, flank in zip(("L", "R"), _flank_rects(
                    (x0, y0), (x1, y1), half, wall_w), strict=True):
                keepouts.append(RegionIntent(
                    name=f"routeWall_{idx}_{side}", layer=layer,
                    polygon_mm=flank, hard=True, cost=None, nets=()))
        keepin = "flanks_only"
        note = ("flank walls only (no board outline given): a router can go "
                "around them; not a keepin")
    intent = RoutingIntent(corridors=tuple(corridors),
                           keepouts=tuple(keepouts))
    report = {
        "waypoints": len(pts), "corridors": len(corridors),
        "walls": len(keepouts), "hard": True,
        "keepin": keepin,
        "width_mm": round(width, 4), "wall_width_mm": wall_w,
        "end_extension_mm": round(end_ext, 3),
        "formula": "((W+C)/#layers)*1.3",
        "nets": list(nets),
        "engine_required": "freerouting_dsn",
        "note": note,
    }
    return intent, report


def pads_outside_corridor(pcb_path: str | Path, corridor_polygons_mm,
                          nets) -> list[dict]:
    """Guided-net pads whose centre lies outside every corridor rectangle."""
    from silkrein.core.analysis.net_lookup import resolve_net
    from silkrein.core.analysis.pdn_parse import _parse_pcb

    pcb = _parse_pcb(pcb_path)
    net_names = pcb["net_names"]
    board_nets = _board_net_names(pcb)
    wanted = {resolved for name in nets
              if (resolved := resolve_net(name, board_nets)) is not None}
    rects = list(corridor_polygons_mm)
    out: list[dict] = []
    for pad in pcb["all_pads"]:
        net = net_names.get(pad.net_id)
        if net not in wanted:
            continue
        pos = pad.world_at
        if not pos or not _fits_corridor(pos[0], pos[1], 0.0, rects):
            out.append({
                "ref": pad.ref,
                "pad": str(pad.number),
                "net": net,
                "at_mm": [round(float(v), 3) for v in pos] if pos else None,
            })
    return out


def _fits_corridor(px: float, py: float, half_item: float,
                   rects: list[tuple[tuple[float, float], ...]]) -> bool:
    for rect in rects:
        a, b, c, d = rect
        # Rect vertices are the four corners; recover the rectangle's axes
        # from its corner-to-corner edges, measuring from the centerline.
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dy)
        if L < 1e-9:
            continue
        ux, uy = dx / L, dy / L
        nx, ny = -uy, ux
        a0 = ((a[0] + d[0]) / 2.0, (a[1] + d[1]) / 2.0)
        rx, ry = px - a0[0], py - a0[1]
        along = rx * ux + ry * uy
        across = rx * nx + ry * ny
        half_w = math.hypot(c[0] - b[0], c[1] - b[1]) / 2.0
        if (-1e-6 <= along <= L + 1e-6
                and abs(across) + half_item <= half_w + 1e-6):
            return True
    return False


def _arc_samples(start, mid, end, sagitta_mm: float = 0.005,
                 max_samples: int = 4000):
    """Points along the circular arc through ``start -> mid -> end``.

    The count is chosen so the chord sagitta between consecutive samples stays
    under ``sagitta_mm``; a fixed count can miss a large arc's bulge between
    samples (a 90-degree arc of radius 100 mm sags ~0.9 mm at 9 points).
    """
    (x1, y1), (x2, y2), (x3, y3) = start, mid, end
    d = 2.0 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-9:
        return [start, mid, end]
    s1 = x1 * x1 + y1 * y1
    s2 = x2 * x2 + y2 * y2
    s3 = x3 * x3 + y3 * y3
    cx = (s1 * (y2 - y3) + s2 * (y3 - y1) + s3 * (y1 - y2)) / d
    cy = (s1 * (x3 - x2) + s2 * (x1 - x3) + s3 * (x2 - x1)) / d
    a1 = math.atan2(y1 - cy, x1 - cx)
    am = math.atan2(y2 - cy, x2 - cx)
    a3 = math.atan2(y3 - cy, x3 - cx)
    # Unwrap the mid angle onto the sweep from a1 to a3.
    while am < a1:
        am += 2.0 * math.pi
    sweep = a3 - a1
    while sweep < 0:
        sweep += 2.0 * math.pi
    if am - a1 > sweep + 1e-6:
        sweep -= 2.0 * math.pi
    r = math.hypot(x1 - cx, y1 - cy)
    if r <= 0:
        return [start, mid, end]
    cos_step = max(-1.0, min(1.0, 1.0 - sagitta_mm / r))
    step = 2.0 * math.acos(cos_step) if sagitta_mm > 0 else math.pi / 2.0
    count = 3
    if step > 1e-9:
        count = max(3, min(max_samples, math.ceil(abs(sweep) / step) + 1))
    return [(cx + r * math.cos(a1 + sweep * i / (count - 1)),
             cy + r * math.sin(a1 + sweep * i / (count - 1)))
            for i in range(count)]


def _board_net_names(pcb: dict) -> set[str]:
    """Every net name on the parsed board (net table, tracks, vias, pads)."""
    names = {n for n in pcb.get("net_names", {}).values() if n}
    for pad in pcb.get("all_pads", ()):
        name = pcb["net_names"].get(getattr(pad, "net_id", None))
        if name:
            names.add(name)
    return names


def _check_copper(pcb: dict, net_names: dict, wanted: set[str],
                  rects: list) -> tuple[int, list[dict], list[dict]]:
    """``(checked, violations, not_checked)`` of the parsed tracks and vias."""
    violations: list[dict] = []
    not_checked: list[dict] = []
    checked = 0

    def add_violation(kind: str, net: str, where, why: str, item_id=None):
        if len(violations) < _MAX_VIOLATIONS:
            violations.append({"kind": kind, "net": net, "at_mm":
                               [round(float(where[0]), 3), round(float(where[1]), 3)],
                               "reason": why, "id": item_id})

    for idx, track in enumerate(pcb["tracks"]):
        net = net_names.get(track.net_id)
        if net not in wanted:
            continue
        half = float(track.width_mm) / 2.0
        if half <= 0:
            not_checked.append({"net": net, "id": idx,
                                "why": "track has no width"})
            continue
        checked += 1
        if track.mid is not None:
            kind = "arc"
            pts = _arc_samples(track.start, track.mid, track.end)
        else:
            kind = "segment"
            pts = [track.start, track.end,
                   [(track.start[0] + track.end[0]) / 2.0,
                    (track.start[1] + track.end[1]) / 2.0]]
        for p in pts:
            if not _fits_corridor(p[0], p[1], half, rects):
                add_violation(kind, net, p,
                              "track copper reaches outside the corridor", idx)
                break

    for idx, via in enumerate(pcb["vias"]):
        net = net_names.get(via.net_id)
        if net not in wanted:
            continue
        half = float(via.size_mm) / 2.0
        if half <= 0:
            not_checked.append({"net": net, "id": idx,
                                "why": "via has no size"})
            continue
        checked += 1
        p = via.at
        if not _fits_corridor(p[0], p[1], half, rects):
            add_violation("via", net, p,
                          "via copper reaches outside the corridor", idx)
    return checked, violations, not_checked


def check_corridor_compliance(
    pcb_path: str | Path,
    corridor_polygons_mm: list[tuple[tuple[float, float], ...]],
    nets: tuple[str, ...] | list[str],
) -> dict:
    """Check that every track and via of ``nets`` lies inside the corridor.

    Uses the real ``.kicad_pcb`` copper, not the router's report. A track's
    full width (``width/2``) and a via's full diameter are eroded from the
    corridor boundary; undersized input geometry is reported as not checked.
    """
    from silkrein.core.analysis.net_lookup import resolve_net
    from silkrein.core.analysis.pdn_parse import _parse_pcb

    pcb = _parse_pcb(pcb_path)
    net_names = pcb["net_names"]
    board_nets = _board_net_names(pcb)
    wanted: set[str] = set()
    not_checked: list[dict] = []
    for name in nets:
        found = resolve_net(name, board_nets)
        if found is None:
            not_checked.append({"net": name,
                                "why": f"net {name!r} not found on the board"})
        else:
            wanted.add(found)
    checked, violations, copper_not_checked = _check_copper(
        pcb, net_names, wanted, list(corridor_polygons_mm))
    not_checked += copper_not_checked
    all_inside = checked > 0 and not violations and not not_checked
    out = {
        "status": ("not_checked" if checked == 0
                   else "pass" if all_inside else "findings"),
        "checked": checked,
        "violations": len(violations),
        "items": violations,
        "all_inside": all_inside,
        "not_checked": not_checked,
        "nets": sorted(wanted),
        "basis": ("real .kicad_pcb tracks/arcs/vias; track width/2 and via "
                  "diameter/2 eroded from every corridor rectangle"),
    }
    if checked == 0 and not not_checked:
        out["reason"] = ("no routed copper of the guided nets on the board "
                         "(the corridor may exclude their pads)")
    return out
