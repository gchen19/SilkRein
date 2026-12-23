"""MazeRouter + MST hop ordering (SR-1636) — opt-in, default OFF.

Split out of ``routing.py`` so that module stays under the size ratchet (SR-1663).
``make_router("maze")`` registers :class:`MazeRouter` lazily; ``glue`` reaches the
MST ordering and the tracks-aware hop call through :func:`route_net_hops`.
"""
from __future__ import annotations

import heapq
import math

from ..ir import WireSeg
from .routing import (
    _XY,
    BendMinRouter,
    Route,
    _BBox,
    _is_clear,
    _record,
    _route_of,
    segments_touch_foreign,
)

# --- MazeRouter (SR-1636) -------------------------------------------------------
#
# The 12-shape candidate fan in routing.py falls straight through to a ±15 mm detour the
# moment HV/VH are blocked, never sees other nets' wires, and cannot express a
# route with more than two bends. ``MazeRouter`` is a grid A* on the 1.27 mm
# schematic grid over a shared occupancy: body/pin-keepout bboxes are blocked
# cells, a foreign-net track is a hard NO for collinear travel (that is a visual
# short — SR-249) and a priced penalty for a perpendicular crossing, and every bend
# costs ``bend_cost`` cells. It returns the cheapest route, validated against the
# same ``_is_clear`` the other strategies use; when the search fails (no window
# path, off-grid endpoints) it falls back to ``BendMinRouter`` so a caller never
# sees a worse answer than before.

_MAZE_GRID_MM = 1.27
_MAZE_PAD_CELLS = 24          # search window: bbox(a, b) padded by ~30 mm each side
_MAZE_MAX_CELLS = 40_000      # (w × h) cap; beyond it, fall back to the fan
_MAZE_EDGE_TOL = 0.1          # matches segment_enters_bbox_interior's edge_tol_mm


def _maze_snap(v: float) -> int:
    return math.floor(v / _MAZE_GRID_MM + 0.5)


def _maze_blocked(obstacles: list[_BBox], ix0: int, iy0: int, ix1: int, iy1: int) -> set:
    """Cells (ix, iy) inside ``window`` whose CENTRE lies strictly inside an
    obstacle bbox (shrunk by ``_MAZE_EDGE_TOL`` so an edge graze stays legal, the
    way ``_is_clear`` reads it). A bbox thinner than one pitch in an axis is
    widened to a pitch so a wire cannot thread between two centres through it."""
    g = _MAZE_GRID_MM
    out: set = set()
    tol = _MAZE_EDGE_TOL
    for (bx0, by0, bx1, by1) in obstacles:
        x0, y0, x1, y1 = bx0 + tol, by0 + tol, bx1 - tol, by1 - tol
        if x1 <= x0 or y1 <= y0:
            continue
        if x1 - x0 < g:
            cx = (x0 + x1) / 2.0
            x0, x1 = cx - g / 2.0, cx + g / 2.0
        if y1 - y0 < g:
            cy = (y0 + y1) / 2.0
            y0, y1 = cy - g / 2.0, cy + g / 2.0
        jx0, jx1 = max(ix0, math.ceil(x0 / g)), min(ix1, math.floor(x1 / g))
        jy0, jy1 = max(iy0, math.ceil(y0 / g)), min(iy1, math.floor(y1 / g))
        for ix in range(jx0, jx1 + 1):
            for iy in range(jy0, jy1 + 1):
                out.add((ix, iy))
    return out


def _maze_tracks(foreign_segs, net, ix0, iy0, ix1, iy1) -> dict:
    """``{(ix, iy): axis_bits}`` — cells a DIFFERENT-net axis-aligned segment
    passes through, with bit 1 = the segment runs horizontally, bit 2 =
    vertically. Travelling along the same axis through such a cell would lay
    this wire on top of that one (a visual short); crossing it is priced."""
    g = _MAZE_GRID_MM
    occ: dict = {}
    for seg in foreign_segs or ():
        (ax, ay), (bx, by), snet = seg[0], seg[1], seg[2]
        if snet == net:
            continue
        for (ex, ey) in ((ax, ay), (bx, by)):            # its endpoints: no pass-through
            ie = (_maze_snap(ex), _maze_snap(ey))
            if ix0 <= ie[0] <= ix1 and iy0 <= ie[1] <= iy1:
                occ[ie] = occ.get(ie, 0) | 4
        if abs(ay - by) < 1e-6:                          # horizontal
            iy = _maze_snap(ay)
            if iy < iy0 or iy > iy1 or abs(iy * g - ay) > g / 2.0 - 1e-9:
                continue
            lo, hi = sorted((_maze_snap(ax), _maze_snap(bx)))
            for ix in range(max(lo, ix0), min(hi, ix1) + 1):
                occ[(ix, iy)] = occ.get((ix, iy), 0) | 1
        elif abs(ax - bx) < 1e-6:                        # vertical
            ix = _maze_snap(ax)
            if ix < ix0 or ix > ix1 or abs(ix * g - ax) > g / 2.0 - 1e-9:
                continue
            lo, hi = sorted((_maze_snap(ay), _maze_snap(by)))
            for iy in range(max(lo, iy0), min(hi, iy1) + 1):
                occ[(ix, iy)] = occ.get((ix, iy), 0) | 2
    return occ


_MAZE_DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1))


def _maze_search(start, goal, blocked: set, tracks: dict, window, *,
                 bend_cost: float, cross_cost: float, hug_cost: float):
    """A* over (ix, iy, dir). Returns the cell path or ``None``."""
    ix0, iy0, ix1, iy1 = window
    sx, sy = start
    gx, gy = goal

    def h(ix, iy):
        return abs(ix - gx) + abs(iy - gy)

    # Cells adjacent to a blocked cell: a wire hugging a body outline reads as
    # part of the symbol, so it is priced (not forbidden).
    best: dict = {}
    pq = [(h(sx, sy), 0.0, sx, sy, -1, None)]
    parents: dict = {}
    while pq:
        _f, gcost, ix, iy, d, prev = heapq.heappop(pq)
        key = (ix, iy, d)
        if key in best and best[key] <= gcost:
            continue
        best[key] = gcost
        parents[key] = prev
        if (ix, iy) == (gx, gy):
            path = []
            k = key
            while k is not None:
                path.append((k[0], k[1]))
                k = parents[k]
            path.reverse()
            return path
        for nd, (dx, dy) in enumerate(_MAZE_DIRS):
            nx, ny = ix + dx, iy + dy
            if nx < ix0 or nx > ix1 or ny < iy0 or ny > iy1:
                continue
            if (nx, ny) in blocked and (nx, ny) != (gx, gy):
                continue
            step = 1.0
            if d != -1 and nd != d:
                step += bend_cost
            bits = tracks.get((nx, ny), 0)
            if bits and (nx, ny) != (gx, gy):
                axis_bit = 1 if dy == 0 else 2
                if bits & axis_bit:
                    continue                     # collinear on a foreign wire
                if bits & 4:
                    continue                     # a foreign wire ENDS here: passing = touch
                step += cross_cost
            # A bend on a foreign track puts our vertex on its segment (a touch,
            # SR-249) — only allowed to enter a track cell straight through.
            if d != -1 and nd != d and tracks.get((ix, iy), 0) and (ix, iy) != (sx, sy):
                continue
            if hug_cost and ((nx + 1, ny) in blocked or (nx - 1, ny) in blocked
                             or (nx, ny + 1) in blocked or (nx, ny - 1) in blocked):
                step += hug_cost
            ng = gcost + step
            nkey = (nx, ny, nd)
            if nkey in best and best[nkey] <= ng:
                continue
            heapq.heappush(pq, (ng + h(nx, ny), ng, nx, ny, nd, key))
    return None


def _collinear3(p: _XY, q: _XY, r: _XY) -> bool:
    """``q`` continues the axis-aligned run ``p``→``q`` straight on to ``r``."""
    return ((abs(p[0] - q[0]) < 1e-9 and abs(q[0] - r[0]) < 1e-9)
            or (abs(p[1] - q[1]) < 1e-9 and abs(q[1] - r[1]) < 1e-9))


def _maze_polyline(cells) -> list[_XY]:
    g = _MAZE_GRID_MM
    pts = [(cells[0][0] * g, cells[0][1] * g)]
    for i in range(1, len(cells) - 1):
        (px, py), (cx, cy), (nx, ny) = cells[i - 1], cells[i], cells[i + 1]
        if (cx - px, cy - py) != (nx - cx, ny - cy):
            pts.append((cx * g, cy * g))
    pts.append((cells[-1][0] * g, cells[-1][1] * g))
    return pts


class MazeRouter:
    """Grid A* on the 1.27 mm grid over bodies + foreign tracks (SR-1636).

    ``route(a, b, obstacles, foreign_segs=...)`` — ``foreign_segs`` is the live
    track ledger ``[(p, q, net), …]``; pass ``net`` so own-net tracks are free.
    ``tracks_aware = True`` tells the caller this router wants the ledger."""

    name = "maze"
    tracks_aware = True

    def __init__(self, *, bend_cost: float = 3.0, cross_cost: float = 6.0,
                 hug_cost: float = 1.5):
        self.bend_cost = bend_cost
        self.cross_cost = cross_cost
        self.hug_cost = hug_cost
        self._fallback = BendMinRouter()

    def is_clean(self, points, obstacles, *, foreign_segs=None, net=None) -> bool:
        """SR-1638: the SAME verdict the router's own search uses — clear of every
        obstacle interior and not touching a different-net track. A hygiene pass
        that judges a route by this predicate cannot call a fresh maze route
        "dirty" and re-solve it with the candidate fan (timer_555_pwm came out
        byte-identical to control while this router drew all 18 hops)."""
        if not _is_clear(points, obstacles):
            return False
        return not (foreign_segs and segments_touch_foreign(points, foreign_segs, net=net))

    def route(self, a, b, obstacles, *, diag=None, subject="",
              foreign_segs=None, net=None, esc_a=None, esc_b=None):
        """``esc_a`` / ``esc_b``: axis unit vectors pointing AWAY from the pin's
        body at ``a`` / ``b``. When given, the search starts (ends) one grid
        step out along that direction, so the wire always leaves a pin
        outward instead of turning along the pin column onto a neighbour's
        stub (wire_over_pin_stub on i2c_bidir_ports U1.1/U1.2, measured)."""
        g = _MAZE_GRID_MM
        if esc_a is not None or esc_b is not None:
            a2 = a if esc_a is None else (a[0] + esc_a[0] * g, a[1] + esc_a[1] * g)
            b2 = b if esc_b is None else (b[0] + esc_b[0] * g, b[1] + esc_b[1] * g)
            inner = self.route(a2, b2, obstacles, diag=diag, subject=subject,
                               foreign_segs=foreign_segs, net=net)
            pts = list(inner.points)
            if esc_a is not None:
                pts = [a, *pts]
            if esc_b is not None:
                pts = [*pts, b]
            # merge collinear joins (escape leg continuing straight)
            out = [pts[0]]
            for p in pts[1:]:
                if len(out) >= 2 and _collinear3(out[-2], out[-1], p):
                    out[-1] = p
                else:
                    out.append(p)
            r = _route_of(out, obstacles)
            if not r.clear and inner.clear:
                # escape leg itself enters something: fall back to the unescaped route
                r = self.route(a, b, obstacles, diag=diag, subject=subject,
                               foreign_segs=foreign_segs, net=net)
            return r
        sa, sb = (_maze_snap(a[0]), _maze_snap(a[1])), (_maze_snap(b[0]), _maze_snap(b[1]))
        on_grid = (abs(sa[0] * g - a[0]) < 1e-6 and abs(sa[1] * g - a[1]) < 1e-6
                   and abs(sb[0] * g - b[0]) < 1e-6 and abs(sb[1] * g - b[1]) < 1e-6)
        if not on_grid:
            r = self._fallback.route(a, b, obstacles, diag=diag, subject=subject)
            _record_maze(diag, subject, "fallback_offgrid", r)
            return r
        ix0, ix1 = min(sa[0], sb[0]) - _MAZE_PAD_CELLS, max(sa[0], sb[0]) + _MAZE_PAD_CELLS
        iy0, iy1 = min(sa[1], sb[1]) - _MAZE_PAD_CELLS, max(sa[1], sb[1]) + _MAZE_PAD_CELLS
        if (ix1 - ix0 + 1) * (iy1 - iy0 + 1) > _MAZE_MAX_CELLS:
            r = self._fallback.route(a, b, obstacles, diag=diag, subject=subject)
            _record_maze(diag, subject, "fallback_window", r)
            return r
        window = (ix0, iy0, ix1, iy1)
        blocked = _maze_blocked(obstacles, *window)
        blocked.discard(sa)
        tracks = _maze_tracks(foreign_segs, net, *window)
        cells = _maze_search(sa, sb, blocked, tracks, window,
                             bend_cost=self.bend_cost, cross_cost=self.cross_cost,
                             hug_cost=self.hug_cost)
        if cells is None:
            r = self._fallback.route(a, b, obstacles, diag=diag, subject=subject)
            _record_maze(diag, subject, "fallback_nopath", r)
            return r
        pts = _maze_polyline(cells)
        pts[0], pts[-1] = a, b
        r = _route_of(pts, obstacles)
        if not r.clear:
            fb = self._fallback.route(a, b, obstacles, diag=diag, subject=subject)
            if fb.clear:
                _record_maze(diag, subject, "fallback_unclear", fb)
                return fb
        _record(diag, subject, self.name, r)
        return r


def _record_maze(diag, subject, why, r: Route) -> None:
    if diag is None:
        return
    diag.record(component="routing", subject=subject, decision=why, rule="maze",
                rationale=f"maze {why}: {r.bends} bends, {r.length:.1f}mm, "
                          f"{'clear' if r.clear else 'OVERLAPS'}",
                features={"bends": r.bends, "length": round(r.length, 2), "clear": r.clear})


def hop_pairs_mst(pins: list[_XY]) -> list[tuple[int, int]]:
    """Prim MST (Manhattan) over a net's pin points — the hops to route so a
    multi-pin net is a tree of short edges instead of a chain in spec order
    (SR-1636). Returns index pairs; a 2-pin net is ``[(0, 1)]``."""
    n = len(pins)
    if n < 2:
        return []
    in_tree = [False] * n
    dist = [math.inf] * n
    parent = [-1] * n
    dist[0] = 0.0
    pairs = []
    for _ in range(n):
        u = min((i for i in range(n) if not in_tree[i]), key=lambda i: dist[i])
        in_tree[u] = True
        if parent[u] >= 0:
            pairs.append((parent[u], u))
        for v in range(n):
            if not in_tree[v]:
                d = abs(pins[u][0] - pins[v][0]) + abs(pins[u][1] - pins[v][1])
                if d < dist[v]:
                    dist[v] = d
                    parent[v] = u
    return pairs


def maze_obstacles(bodies, foreign_tips=(), pin_outward=None, extra_boxes=()) -> list[_BBox]:
    """The obstacle set a hygiene reroute hands the maze (SR-1636/SR-1638): bodies, any
    extra boxes, and every foreign pin's DRAWN stub band (tip back toward the body,
    one pitch) — riding one is wire_over_pin_stub (measured on i2c_bidir_ports
    U1.1/2 when only the tip was boxed)."""
    obs = [*bodies, *extra_boxes]
    for (x, y) in (foreign_tips or ()):
        ow = (pin_outward or {}).get((round(x, 3), round(y, 3)))
        if ow is None:
            obs.append((x - 0.4, y - 0.4, x + 0.4, y + 0.4))
        else:
            bx, by = x - ow[0] * 2.54, y - ow[1] * 2.54
            obs.append((min(x, bx) - 0.5, min(y, by) - 0.5, max(x, bx) + 0.5, max(y, by) + 0.5))
    return obs


def maze_hook(router):
    """The router itself when it is tracks-aware (MazeRouter), else ``None`` — the
    ``maze_router=`` hook the wire-hygiene passes take (SR-1636). ``None`` keeps
    their candidate fan exactly as before."""
    return router if getattr(router, "tracks_aware", False) else None


def route_net_hops(router, pins: list[_XY], obstacles: list[_BBox], *, net, diag,
                   mst: bool, ledger, ref_bboxes, member, small_2pin, stub_keepout,
                   pin_xy, pin_outward):
    """Route one wire net's pin-pair hops (SR-1636). Returns ``(hop_ends, routes)``.

    Hop pairs are the spec-order chain (legacy) or, with ``mst``, a Manhattan MST
    of the pins. A non-tracks-aware router gets exactly the legacy call. A
    tracks-aware one (MazeRouter) additionally gets:

    * the live track ledger, so it can price crossings and refuse collinear rides
      on foreign wires;
    * every foreign pin's full drawn stub band (``stub_keepout``), not just its tip
      keepout — a cell search otherwise threads the pin column and manufactures
      wire_over_pin_stub LETHALs the fan never reached (adp5052 0 -> 8 measured);
    * its OWN members' bodies: the fan exempts them so a shape can reach the pin,
      but a cell search exploits the exemption to cut straight THROUGH the IC to a
      part on the far side (adp5052 wire_through_body, measured). The pin tip sits
      outside the body, so the start/goal cells stay reachable;
    * each pin's outward escape direction.
    """
    name = net.name
    pairs = hop_pairs_mst(pins) if mst else [(i, i + 1) for i in range(len(pins) - 1)]
    hop_ends = [(pins[i], pins[j]) for i, j in pairs]
    if maze_hook(router) is None:
        return hop_ends, [router.route(a, b, obstacles, diag=diag, subject=name)
                          for a, b in hop_ends]
    own_pins = {(r, pad) for r, pad in net.nodes}
    robs = (list(obstacles)
            + [bb for r, bb in ref_bboxes.items() if r in member and r not in small_2pin]
            + [kbb for key, kbb in stub_keepout.items() if key not in own_pins])
    esc = {}
    for (r, pad) in net.nodes:
        p = pin_xy(r, pad)
        if p is not None:
            esc[(round(p[0], 3), round(p[1], 3))] = pin_outward(r, pad)

    def _esc(p):
        return esc.get((round(p[0], 3), round(p[1], 3)))

    routes = [router.route(a, b, robs, diag=diag, subject=name, esc_a=_esc(a), esc_b=_esc(b),
                           foreign_segs=ledger, net=name)
              for a, b in hop_ends]
    return hop_ends, routes


def hop_wire_segs(routed_hops, *, dedup: bool) -> list[WireSeg]:
    """The routed hops as ``WireSeg``s, in order. With ``dedup`` (MST ordering,
    SR-1636) an edge two hops of one net share is emitted once."""
    out: list[WireSeg] = []
    seen: set = set()
    for hop in routed_hops:
        for p, q in zip(hop.points, hop.points[1:], strict=False):
            k = (hop.net, tuple(sorted((p, q))))
            if dedup and k in seen:
                continue
            seen.add(k)
            out.append(WireSeg(a=p, b=q, net=hop.net))
    return out
