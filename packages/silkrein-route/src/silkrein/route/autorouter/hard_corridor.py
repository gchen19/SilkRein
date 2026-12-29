"""Hard Route Guide / Keepin corridor (Cadence-style guided routing).

A soft Route Guide only prices copper outside the corridor: KRT's ``--soft-costs``
can still put a track anywhere, so ``hard=True`` was previously reported as
ignored. This module makes a hard corridor real for Freerouting by **covering
the board outside the corridor with net-blind keep-out polygons** (the DSN
compiler emits them as ``(keepout …)`` blocks, :mod:`silkrein.route.intent_dsn`)
and the caller switches the KRT finish off. DSN keep-outs are net-blind: no net can
be routed outside the corridor. Freerouting still routes the whole board, so another
net with two pads inside the corridor is routed there too.
A flank-only wall pair is not a keepin — the router simply goes around it — so
it is used only when no board outline is given, and the report says so.

The corridor is a union of rectangles along the waypoint polyline. The two open
ends are extended by ``end_extension_mm``; at a bend each rectangle runs half the
corridor width past the waypoint, which fills the outer corner. Cut square at the
waypoint, the corridor would be about half as wide there as anywhere else.
The outside is computed exactly by subtracting each rectangle from the board
outline rectangle with polygon half-plane splitting (no external geometry
library). Pads of a guided net that lie outside the corridor cannot be reached
through the keepin; :func:`pads_outside_corridor` lists them so the caller is
warned before routing instead of finding the board still open afterwards.

Freerouting enlarges a DSN keep-out by the clearance class on *every* side (see
:mod:`.edge_keepout`). A corridor narrower than ``track + 2*clearance``
therefore leaves no centreline room for the guided net; the hard path defaults
to that plus :data:`HARD_CORRIDOR_SAFETY_MM` a side and refuses an explicit narrower width
with the minimum named (:func:`min_hard_width_mm`).

:func:`check_corridor_compliance` verifies the routed copper afterwards: a track
or via is inside when its centreline is at least half its width away from the area
outside the corridor. That area is the same subtraction the keep-outs come from, so
a bend and a waypoint on a straight line need no special case. A track outside is
reported, never guessed.
"""
from __future__ import annotations

import itertools
import math
from pathlib import Path

from ..intent import RegionIntent, RoutingIntent

#: Maximum number of out-of-corridor items listed in a compliance report.
_MAX_VIOLATIONS = 20

#: Margin per corridor side on top of ``track + 2*clearance`` for the default
#: hard corridor width. With 5 um Freerouting laid a 0.2 mm track at the board's
#: minimum width on a straight guide, with 20 um still at a 90-degree bend (#999).
HARD_CORRIDOR_SAFETY_MM = 0.05

#: How far the chords standing in for an arc may lie inside it.
_ARC_SAGITTA_MM = 0.0005

#: Copper this close to the corridor's edge touches it and is still inside.
_TOUCH_MM = 1e-6


def min_hard_width_mm(track_mm: float, clearance_mm: float) -> float:
    """Narrowest corridor Freerouting's keep-out clearance can route.

    A DSN keep-out is enlarged by the clearance class on each side, so a track
    of ``track_mm`` with ``clearance_mm`` needs ``track + 2*clearance`` mm of
    corridor (measured to the track centreline) to stay off both walls.
    """
    return float(track_mm) + 2.0 * float(clearance_mm)


def _is_slanted(a, b) -> bool:
    """Is ``a -> b`` off the router's eight directions?"""
    dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
    return min(dx, dy, abs(dx - dy)) > 1e-6


def eight_way_waypoints(pts) -> list[tuple[float, float]]:
    """``pts`` with one waypoint added in each segment off the router's eight
    directions, so that every segment is horizontal, vertical or at 45 degrees."""
    out = [pts[0]]
    for a, b in itertools.pairwise(pts):
        if _is_slanted(a, b):
            dx, dy = b[0] - a[0], b[1] - a[1]
            diagonal = min(abs(dx), abs(dy))
            out.append((b[0] - math.copysign(diagonal, dx), b[1] - math.copysign(diagonal, dy)))
        out.append(b)
    return out


def default_hard_width_mm(track_mm: float, clearance_mm: float) -> float:
    """Default hard corridor width: the minimum plus a safety margin each side."""
    return min_hard_width_mm(track_mm, clearance_mm) + 2.0 * HARD_CORRIDOR_SAFETY_MM


def _segment_rect(a, b, half_w: float, ext_start: float = 0.0,
                  ext_end: float | None = None):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 1e-9:
        return None
    if ext_end is None:
        ext_end = ext_start
    ux, uy = dx / L, dy / L
    nx, ny = -uy, ux
    a0 = (a[0] - ux * ext_start, a[1] - uy * ext_start)
    b0 = (b[0] + ux * ext_end, b[1] + uy * ext_end)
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


def _waypoint_list(waypoints_mm) -> list[tuple[float, float]]:
    pts = [(float(p["x"]), float(p["y"])) if isinstance(p, dict)
           else (float(p[0]), float(p[1])) for p in waypoints_mm]
    if len(pts) < 2:
        msg = "a Route Guide needs at least two waypoints"
        raise ValueError(msg)
    return pts


def _corridor_rects(pts, width_mm: float, end_extension_mm: float) -> list:
    """One rectangle per non-zero segment of the polyline ``pts``: the open ends run
    ``end_extension_mm`` past the waypoint, the inner ends half the width."""
    half = width_mm / 2.0
    pairs = _segments(pts)
    return [_segment_rect(a, b, half,
                          ext_start=end_extension_mm if i == 0 else half,
                          ext_end=end_extension_mm if i == len(pairs) - 1 else half)
            for i, (a, b) in enumerate(pairs)]


def _segments(pts) -> list:
    return [(a, b) for a, b in itertools.pairwise(pts) if math.dist(a, b) >= 1e-6]


def _pad_world_corners(pad) -> list[tuple[float, float]]:
    """The corners of the pad's rectangle in board millimetres (``[]``: no size)."""
    from silkrein.core.analysis.pdn_parse import pad_rect_of

    rect = pad_rect_of(pad)
    return rect.corners() if rect.w > 0 and rect.h > 0 else []


def pad_fit_width_mm(pcb_path: str | Path, waypoints_mm, nets, *,
                     track_mm: float = 0.2, clearance_mm: float = 0.15,
                     end_extension_mm: float = 1.0) -> float | None:
    """Corridor width that keeps the guided pads it passes over out of the keep-out.

    Freerouting treats a keep-out over a pad as an unroutable pin (see
    :mod:`.edge_keepout`), so a hard corridor narrower than the guided pad
    copper it crosses cannot route that pad even when the track itself would
    fit. For every guided-net pad whose centre lies in the base corridor
    (``default_hard_width_mm``), this returns the width whose corridor contains
    the whole pad rectangle plus the safety margin; ``None`` when no such pad
    is found.
    """
    from silkrein.core.analysis.net_lookup import resolve_net
    from silkrein.core.analysis.pdn_parse import _parse_pcb

    pts = _waypoint_list(waypoints_mm)
    pcb = _parse_pcb(pcb_path)
    net_names = pcb["net_names"]
    board_nets = _board_net_names(pcb)
    wanted = {resolved for name in nets
              if (resolved := resolve_net(name, board_nets)) is not None}
    if not wanted:
        return None
    base_rects = [(rect, _rect_axes(rect)) for rect in _corridor_rects(
        pts, default_hard_width_mm(track_mm, clearance_mm), end_extension_mm)]
    base_polys = [rect for rect, _axes in base_rects]
    needed: float | None = None
    for pad in pcb["all_pads"]:
        if net_names.get(pad.net_id) not in wanted:
            continue
        pos = pad.world_at
        corners = _pad_world_corners(pad)
        if not pos or not corners:
            continue
        if not _fits_corridor(pos[0], pos[1], base_polys):
            continue
        pad_half = None
        for _rect, axes in base_rects:
            if axes is None:
                continue
            a0, ux, uy, nx, ny, L, half_w = axes
            along = (pos[0] - a0[0]) * ux + (pos[1] - a0[1]) * uy
            across = (pos[0] - a0[0]) * nx + (pos[1] - a0[1]) * ny
            if not (-1e-6 <= along <= L + 1e-6
                    and abs(across) <= half_w + 1e-6):
                continue
            half = max(abs((c[0] - a0[0]) * nx + (c[1] - a0[1]) * ny)
                       for c in corners)
            pad_half = half if pad_half is None else min(pad_half, half)
        if pad_half is not None:
            width = 2.0 * (pad_half + HARD_CORRIDOR_SAFETY_MM)
            needed = width if needed is None else max(needed, width)
    return needed


def compile_hard_corridor(
    waypoints_mm: list[tuple[float, float]] | list[dict],
    *,
    nets: tuple[str, ...] | list[str] = (),
    track_mm: float = 0.2,
    clearance_mm: float = 0.15,
    width_mm: float | None = None,
    wall_width_mm: float = 3.0,
    layer: str = "*",
    board_outline_mm: dict | tuple[float, float, float, float] | None = None,
    end_extension_mm: float = 1.0,
    pad_width_mm: float | None = None,
) -> tuple[RoutingIntent, dict]:
    """Return ``(RoutingIntent, report)`` for a hard guided corridor.

    With ``board_outline_mm`` (``{x_mm, y_mm, w_mm, h_mm}`` or a 4-tuple) the
    keep-outs cover the whole board outside the corridor. Without it, only the flank
    wall pair is produced and the report says ``keepin: flanks_only`` (not a
    keepin -- a router can go around it).

    The hard path has its own default width, ``track + 2*clearance`` plus
    :data:`HARD_CORRIDOR_SAFETY_MM` a side (Freerouting grows each keep-out by the
    clearance class), raised to ``pad_width_mm`` when the caller measured that the
    guided pads need more (see :func:`pad_fit_width_mm`); an explicit ``width_mm`` below
    ``track + 2*clearance`` is refused with that minimum named.
    ``end_extension_mm`` extends the two open ends of the polyline.
    """
    pts = _waypoint_list(waypoints_mm)
    wall_w = float(wall_width_mm)
    if wall_w <= 0:
        msg = "wall_width_mm must be positive"
        raise ValueError(msg)
    end_ext = float(end_extension_mm)
    if end_ext < 0:
        msg = "end_extension_mm must be zero or positive"
        raise ValueError(msg)
    min_width = min_hard_width_mm(track_mm, clearance_mm)
    if width_mm is None:
        width = default_hard_width_mm(track_mm, clearance_mm)
        if pad_width_mm is not None:
            width = max(width, float(pad_width_mm))
        width_source = "default"
    else:
        width = float(width_mm)
        if width < min_width - 1e-9:
            msg = (f"a {track_mm} mm track with {clearance_mm} mm clearance needs "
                   f"a corridor of at least {min_width:.3f} mm (Freerouting adds "
                   f"the keep-out clearance to both sides); got {width:.3f} mm")
            raise ValueError(msg)
        width_source = "explicit"
    half = width / 2.0
    segments = [(*a, *b) for a, b in _segments(pts)]
    corridors = [RegionIntent(name=f"routeGuide_{idx}", layer=layer, polygon_mm=rect,
                              hard=True, cost=None, nets=tuple(nets))
                 for idx, rect in enumerate(_corridor_rects(pts, width, end_ext))]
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
                "corridor; another net with two pads inside it is routed there too")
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
        "width_mm": round(width, 4), "min_width_mm": round(min_width, 4),
        "width_source": width_source,
        "pad_width_mm": (round(float(pad_width_mm), 4)
                         if pad_width_mm is not None else None),
        "wall_width_mm": wall_w,
        "end_extension_mm": round(end_ext, 3),
        "width_rule": ("track + 2*clearance + a margin "
                       "(raised to fit the guided pads)" if width_source == "default"
                       else "explicit width_mm"),
        "nets": list(nets),
        "engine_required": "freerouting_dsn",
        "note": note,
    }
    straightened = eight_way_waypoints(pts)
    if straightened != pts:
        report["warning"] = (
            "Freerouting lays track only at multiples of 45 degrees, so a segment at "
            "another angle needs a much wider corridor (1.0 to 3.5 mm measured for a "
            "0.2 mm track) and may stay unrouted. eight_way_waypoints is the same "
            "guide without such segments; it routes at the default width.")
        report["eight_way_waypoints"] = [[round(x, 4), round(y, 4)] for x, y in straightened]
    return intent, report


def pads_outside_corridor(pcb_path: str | Path, corridor_polygons_mm,
                          nets) -> list[dict]:
    """Guided-net pads not fully inside the corridor.

    A pad whose centre lies outside every corridor rectangle is reported with
    ``why: "centre outside"``. A pad whose centre is inside but whose copper
    (its rotated rectangle corners) reaches outside is reported with
    ``why: "copper outside"`` -- that part of the pad lies under the outside
    keep-out, which Freerouting treats as an unroutable pin.
    """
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
        why = None
        if not pos or not _fits_corridor(pos[0], pos[1], rects):
            why = "centre outside"
        else:
            corners = _pad_world_corners(pad)
            if any(not _fits_corridor(c[0], c[1], rects) for c in corners):
                why = "copper outside"
        if why:
            out.append({
                "ref": pad.ref,
                "pad": str(pad.number),
                "net": net,
                "at_mm": [round(float(v), 3) for v in pos] if pos else None,
                "why": why,
            })
    return out


def _rect_axes(rect):
    """``(origin, ux, uy, nx, ny, length, half_w)`` of a corridor rectangle.

    ``origin`` is the centre of the rectangle's start edge, ``(ux, uy)`` the
    axis from start to end and ``half_w`` half the width.
    """
    a, b, c, d = rect
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 1e-9:
        return None
    ux, uy = dx / L, dy / L
    a0 = ((a[0] + d[0]) / 2.0, (a[1] + d[1]) / 2.0)
    half_w = math.hypot(c[0] - b[0], c[1] - b[1]) / 2.0
    return a0, ux, uy, -uy, ux, L, half_w


def _fits_corridor(px: float, py: float,
                   rects: list[tuple[tuple[float, float], ...]]) -> bool:
    """Is the point in one of the corridor's rectangles?"""
    for rect in rects:
        axes = _rect_axes(rect)
        if axes is None:
            continue
        a0, ux, uy, nx, ny, L, half_w = axes
        rx, ry = px - a0[0], py - a0[1]
        along = rx * ux + ry * uy
        across = rx * nx + ry * ny
        if -_TOUCH_MM <= along <= L + _TOUCH_MM and abs(across) <= half_w + _TOUCH_MM:
            return True
    return False


def _segment_distance(p0, p1, q0, q1) -> float:
    """Distance between two straight segments, 0 where they cross."""
    def side(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def to_segment(c, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        square = dx * dx + dy * dy
        t = ((c[0] - a[0]) * dx + (c[1] - a[1]) * dy) / square if square else 0.0
        t = min(1.0, max(0.0, t))
        return math.dist(c, (a[0] + t * dx, a[1] + t * dy))

    if (side(p0, p1, q0) * side(p0, p1, q1) < 0
            and side(q0, q1, p0) * side(q0, q1, p1) < 0):
        return 0.0
    return min(to_segment(p0, q0, q1), to_segment(p1, q0, q1),
               to_segment(q0, p0, p1), to_segment(q1, p0, p1))


def _outside_near(path, half: float, rects) -> list:
    """The polygons outside the corridor within reach of a path's copper."""
    xs, ys = [p[0] for p in path], [p[1] for p in path]
    reach = half + 1.0
    x, y = min(xs) - reach, min(ys) - reach
    return outside_keepouts(rects, (x, y, max(xs) + reach - x, max(ys) + reach - y))


def _leaves_corridor(path, half: float, rects) -> tuple[float, float] | None:
    """Where copper ``half`` wide each side of ``path`` leaves the corridor, or ``None``.

    ``path`` is a list of points (one point: a via). Copper is inside when its
    centreline is at least ``half`` away from every polygon outside the corridor;
    the point returned is the middle of the first piece that is not.
    """
    pieces = list(itertools.pairwise(path)) or [(path[0], path[0])]
    if not _fits_corridor(*path[0], rects):
        return path[0]
    edges = [edge for poly in _outside_near(path, half, rects)
             for edge in itertools.pairwise([*poly, poly[0]])]
    for a, b in pieces:
        if any(_segment_distance(a, b, *edge) < half - _TOUCH_MM for edge in edges):
            return ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
    return None


def _arc_geometry(start, mid, end):
    """``(cx, cy, r, a1, sweep)`` of the circular arc through the three points.

    Returns ``None`` for collinear points (no circle). ``sweep`` is signed and
    runs from the start angle ``a1`` to the end angle through ``mid``.
    """
    (x1, y1), (x2, y2), (x3, y3) = start, mid, end
    d = 2.0 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-9:
        return None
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
        return None
    return cx, cy, r, a1, sweep


def _arc_samples(start, mid, end, sagitta_mm: float = _ARC_SAGITTA_MM,
                 max_samples: int = 4000):
    """Points along the circular arc through ``start -> mid -> end``.

    The count is chosen so the chord sagitta between consecutive samples stays
    under ``sagitta_mm``; a fixed count can miss a large arc's bulge between
    samples (a 90-degree arc of radius 100 mm sags ~0.9 mm at 9 points).
    """
    geom = _arc_geometry(start, mid, end)
    if geom is None:
        return [start, mid, end]
    cx, cy, r, a1, sweep = geom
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


def _track_path(track) -> list[tuple[float, float]]:
    if track.mid is not None:
        return _arc_samples(track.start, track.mid, track.end)
    return [track.start, track.end]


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
        p = _leaves_corridor(_track_path(track), half, rects)
        if p is not None:
            add_violation("segment" if track.mid is None else "arc", net, p,
                          "track copper reaches outside the corridor", idx)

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
        if _leaves_corridor([via.at], half, rects) is not None:
            add_violation("via", net, via.at,
                          "via copper reaches outside the corridor", idx)
    return checked, violations, not_checked


def check_corridor_compliance(
    pcb_path: str | Path,
    corridor_polygons_mm: list[tuple[tuple[float, float], ...]],
    nets: tuple[str, ...] | list[str],
) -> dict:
    """Check that every track and via of ``nets`` lies inside the corridor.

    Uses the real ``.kicad_pcb`` copper, not the router's report. A track's full
    width and a via's full diameter must lie in the corridor, along the whole
    track and at the corridor's ends too. Copper without a size is reported as
    not checked.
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
        "basis": ("real .kicad_pcb tracks, arcs and vias; each centreline at least "
                  "half the copper's width away from the area outside the corridor"),
    }
    if checked == 0 and not not_checked:
        out["reason"] = ("no routed copper of the guided nets on the board "
                         "(the corridor may exclude their pads)")
    return out
