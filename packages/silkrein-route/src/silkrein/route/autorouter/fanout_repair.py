"""SR-3013 — the fanout stage re-plans a ball KRT's ``bga_fanout`` dropped.

On ``bga100_stm32f103`` KRT escapes 33 of 35 balls: the six signal vias
G2 G3 H2 H3 J2 J3 form a 3 x 2 block, and the order KRT lays their escapes in
spends PA0's only exit (the row F/G channel west) on PA4, which leaves PA1
enclosed. A DRC-clean escape of all six exists (SR-2995's ``hand_escape.py``);
it is an ORDER problem inside a block of adjacent signal vias, not a capacity
one.

What this does, per area array, after KRT's copper has been judged:

1. **Which balls.** A ball the report plans a via-in-pad for (consent given),
   on a net that is not a plane net, that KRT left with no escape
   (``fanout_tool_dropped``).
2. **First without rip-up**: a via on the ball's centre, then the shortest
   45-degree track on an escape layer (a non-plane copper layer other than
   the part's own) from it to 0.5 mm outside the field, on a grid of pitch / 8
   aligned to the ball centres, clear of every other net's via (copper and
   hole), track and pad on that layer at the class clearances. The new via
   goes through every layer, so it must itself be clear of the copper KRT
   kept (#908): KRT may have run a neighbour's escape under the ball it
   dropped. A ball whose via does not fit is not laid, and step 3 takes up
   the neighbour's track.
3. **Then with rip-up**: the escape tracks of the signal via-in-pad balls
   within ``ring`` pitches of a dropped ball are taken up, their vias kept,
   and the block is re-laid ball by ball — the ball with the fewest free
   exits first, then (SR-3039) that order with the balls that found no escape
   moved to the front, again until an order repeats. The ring starts at the
   eight neighbours and widens through ``RINGS`` until one escapes every
   ball of its block: on ``bga216_stm32f429_sdram`` with only F.Cu + B.Cu the
   escapes that box in M2 / N6 / N9 belong to balls two and three pitches
   away. Only when no ring does are the other orders of the first ring's
   block tried, up to ``MAX_ORDERS`` (SR-3013's search). The first complete
   block is taken; else the one that escapes the most dropped balls while
   re-escaping every ripped one, the narrower ring on a tie; else nothing
   changes.

The result is a proposal. :mod:`.fanout_stage` judges it with the same oracle
as KRT's copper (``report_bga_escape``'s site arithmetic, via spacing, the
track checks), and keeps it only when that judge escapes more balls than
KRT's copper did. A part with nothing dropped is never touched, so its copper
stays byte-identical.
"""
from __future__ import annotations

import heapq
import itertools
import math

import numpy as np
from silkrein.core.authoring.hole_room import pad_hole_need

MAX_ORDERS = 120
RINGS = (1, 2, 3)               # rip radii, in pitches (SR-3039)
EXIT_MARGIN_MM = 0.5            # KRT's BGA_EXIT_MARGIN: where a stub ends
_SAFETY = 2e-3                  # mm held back from every clearance on the grid
_DIRS = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]


# ---------------------------------------------------------------------------
# the grid
# ---------------------------------------------------------------------------

class _Grid:
    """Nodes on a pitch / 8 lattice in the footprint frame, aligned to the
    ball centres, covering the field plus the exit margin and a little."""

    def __init__(self, arr: dict, pitch: float):
        part = arr["part"]
        x0, y0, x1, y1 = arr["box"]
        self.step = pitch / 8.0
        self.h = pitch / 2.0
        self.box = (x0, y0, x1, y1)
        pad = self.h + EXIT_MARGIN_MM + 3 * self.step
        self.i0 = math.floor((x0 - pad - x0) / self.step)
        self.j0 = math.floor((y0 - pad - y0) / self.step)
        self.nx = math.ceil((x1 + pad - x0) / self.step) - self.i0 + 1
        self.ny = math.ceil((y1 + pad - y0) / self.step) - self.j0 + 1
        ii, jj = np.meshgrid(np.arange(self.nx), np.arange(self.ny), indexing="ij")
        self.lx = x0 + (ii + self.i0) * self.step
        self.ly = y0 + (jj + self.j0) * self.step
        # BoardPart.to_world, vectorised: its origin and its unit x axis
        wx, wy = part.to_world(0.0, 0.0)
        ax, ay = part.to_world(1.0, 0.0)
        c, s = ax - wx, ay - wy
        self.wx = wx + self.lx * c - self.ly * s
        self.wy = wy + self.lx * s + self.ly * c
        ex = EXIT_MARGIN_MM - 1e-6
        self.goal = ((self.lx < x0 - self.h - ex) | (self.lx > x1 + self.h + ex)
                     | (self.ly < y0 - self.h - ex) | (self.ly > y1 + self.h + ex))

    def node_of(self, lx: float, ly: float) -> tuple[int, int]:
        x0, y0 = self.box[0], self.box[1]
        return (round((lx - x0) / self.step) - self.i0, round((ly - y0) / self.step) - self.j0)

    def local(self, n: tuple[int, int]) -> tuple[float, float]:
        return (float(self.lx[n]), float(self.ly[n]))


def _seg_dist(gx, gy, a, b):
    """Distance from every node to segment ``a``-``b`` (world)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    if L2 == 0:
        return np.hypot(gx - a[0], gy - a[1])
    t = np.clip(((gx - a[0]) * dx + (gy - a[1]) * dy) / L2, 0.0, 1.0)
    return np.hypot(gx - a[0] - t * dx, gy - a[1] - t * dy)


def _pad_dist(gx, gy, pad):
    r = pad.core
    dx = np.maximum(np.maximum(r[0] - gx, 0.0), gx - r[2])
    dy = np.maximum(np.maximum(r[1] - gy, 0.0), gy - r[3])
    return np.hypot(dx, dy) - pad.radius


class _Field:
    """Per obstacle net, the least distance from every node to its copper
    (``cu``) and to its holes (``hole``) on one layer."""

    def __init__(self, grid: _Grid):
        self.g = grid
        self.cu: dict[str, np.ndarray] = {}
        self.hole: dict[str, np.ndarray] = {}

    def _min(self, store: dict, net: str, d) -> None:
        store[net] = d if net not in store else np.minimum(store[net], d)

    def add_via(self, v: dict) -> None:
        d = np.hypot(self.g.wx - v["at"][0], self.g.wy - v["at"][1])
        self._min(self.cu, v["net"], d - v["size"] / 2.0)
        self._min(self.hole, v["net"], d - v["drill"] / 2.0)

    def add_seg(self, s: dict) -> None:
        d = _seg_dist(self.g.wx, self.g.wy, s["start"], s["end"]) - s["width"] / 2.0
        self._min(self.cu, s["net"], d)

    def add_pad(self, p, hole_extra: float = 0.0) -> None:
        """``hole_extra``: what the pad's own hole needs beyond a via's."""
        self._min(self.cu, p.net or f"<nonet {p.name}>", _pad_dist(self.g.wx, self.g.wy, p))
        if p.drill_mm:
            d = np.hypot(self.g.wx - p.at[0], self.g.wy - p.at[1]) - p.drill_mm / 2.0 - hole_extra
            self._min(self.hole, p.net or f"<nonet {p.name}>", d)

    def copy(self) -> _Field:
        f = _Field(self.g)
        f.cu, f.hole = dict(self.cu), dict(self.hole)
        return f

    def free(self, net: str, half: float, need, hole_need: float) -> np.ndarray:
        ok = np.ones(self.g.lx.shape, dtype=bool)
        for m, d in self.cu.items():
            if m != net:
                ok &= d >= half + need(net, m) - _SAFETY
        for m, d in self.hole.items():
            if m != net:
                ok &= d >= half + hole_need - _SAFETY
        return ok


# ---------------------------------------------------------------------------
# the search
# ---------------------------------------------------------------------------

def _astar(free: np.ndarray, goal: np.ndarray, start: tuple[int, int]
           ) -> list[tuple[int, int]] | None:
    """Shortest 8-connected path over ``free`` nodes from ``start`` to any
    ``goal`` node (Dijkstra; a bend costs a little, so the path is few
    segments). Ties break on the node, so the path is deterministic."""
    nx, ny = free.shape
    if not (goal & free).any():
        return None
    best = {(start, None): 0.0}
    heap = [(0.0, 0.0, start, None)]
    prev: dict = {}
    diag = math.sqrt(2.0)
    while heap:
        _, cost, node, d = heapq.heappop(heap)
        if best.get((node, d), math.inf) < cost:
            continue
        if goal[node]:
            path = [node]
            key = (node, d)
            while key in prev:
                key = prev[key]
                path.append(key[0])
            return path[::-1]
        for k, (di, dj) in enumerate(_DIRS):
            n2 = (node[0] + di, node[1] + dj)
            if not (0 <= n2[0] < nx and 0 <= n2[1] < ny) or not free[n2]:
                continue
            c2 = cost + (diag if di and dj else 1.0) + (0.0 if d in (None, k) else 0.3)
            if c2 < best.get((n2, k), math.inf):
                best[(n2, k)] = c2
                prev[(n2, k)] = (node, d)
                heapq.heappush(heap, (c2, c2, n2, k))
    return None


def _corners(path: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out = [path[0]]
    for a, b, c in zip(path, path[1:], path[2:], strict=False):
        if (b[0] - a[0], b[1] - a[1]) != (c[0] - b[0], c[1] - b[1]):
            out.append(b)
    out.append(path[-1])
    return out


# ---------------------------------------------------------------------------
# the block
# ---------------------------------------------------------------------------

def _exits(ball, vias_at: dict, arr: dict, pitch: float) -> int:
    """Free neighbour sites of ``ball``: the eight around it with no via of
    another net, the ones beyond the field counted free."""
    x0, y0, x1, y1 = arr["box"]
    n = 0
    for di, dj in _DIRS:
        x, y = ball.local_at[0] + di * pitch, ball.local_at[1] + dj * pitch
        out = x < x0 - 1e-6 or x > x1 + 1e-6 or y < y0 - 1e-6 or y > y1 + 1e-6
        other = vias_at.get((round(x, 3), round(y, 3)))
        n += out or other is None or other == ball.net
    return n


def ball_via(arr: dict, ball, rules: dict) -> dict:
    """A through via of the board's ``Default`` size on ``ball``'s centre."""
    return {"net": ball.net, "at": arr["part"].to_world(*ball.local_at),
            "size": rules["via_size"], "drill": rules["via_drill"], "layers": ("F.Cu", "B.Cu")}


class Planner:
    """Lays escapes for a set of balls on the escape layers of one part."""

    def __init__(self, arr: dict, pitch: float, layers: list[str], rules: dict, check,
                 board, obstacles_s: list[dict], obstacles_v: list[dict]):
        self.arr, self.pitch, self.layers, self.rules = arr, pitch, layers, rules
        self.board, self.check = board, check
        self.grid = _Grid(arr, pitch)
        floors, classes = check.floors, check.classes
        self.hole_need = floors.get("via_hole_clearance", floors["min_hole_clearance"])
        self.half = rules["track_width"] / 2.0

        def cls(net: str) -> float:
            if net.startswith("<nonet"):
                return classes["Default"]["clearance"]
            name = str(board.net_class(net).get("name", "Default"))
            return (classes.get(name) or classes["Default"])["clearance"]

        self._cls = {}

        def need(a: str, b: str) -> float:
            for n in (a, b):
                if n not in self._cls:
                    self._cls[n] = cls(n)
            return max(self._cls[a], self._cls[b], floors["min_clearance"])

        self.need = need
        self.kept = (obstacles_s, obstacles_v)
        self._fits: dict[tuple, bool] = {}
        self.base = {}
        for ly in layers:
            f = _Field(self.grid)
            for v in obstacles_v:
                f.add_via(v)
            for s in obstacles_s:
                if s["layer"] == ly:
                    f.add_seg(s)
            for p in board.pads:
                if ("*.Cu" in p.layers or ly in p.layers) and self._near(p.at):
                    f.add_pad(p, pad_hole_need(floors, p.kind, p.drill_mm)[1] - self.hole_need)
            self.base[ly] = f

    def _near(self, at) -> bool:
        g = self.grid
        m = 1.0
        return (g.wx.min() - m <= at[0] <= g.wx.max() + m
                and g.wy.min() - m <= at[1] <= g.wy.max() + m)

    def lay(self, ball, fields: dict) -> tuple[list[dict], str] | None:
        """One escape for ``ball`` on the layer where it is shortest;
        ``(segments, layer)`` or ``None``. ``fields`` gets the track laid."""
        start = self.grid.node_of(*ball.local_at)
        best = None
        for ly in self.layers:
            free = fields[ly].free(ball.net, self.half, self.need, self.hole_need)
            free[start] = True
            path = _astar(free, self.grid.goal, start)
            if path and (best is None or len(path) < len(best[0])):
                best = (path, ly)
        if best is None:
            return None
        path, ly = best
        part = self.arr["part"]
        pts = [part.to_world(*ball.local_at)] + [
            part.to_world(*self.grid.local(n)) for n in _corners(path)[1:]]
        segs = [{"net": ball.net, "layer": ly, "width": self.rules["track_width"],
                 "start": a, "end": b} for a, b in itertools.pairwise(pts)]
        for s in segs:
            fields[ly].add_seg(s)
        return segs, ly

    def via(self, ball) -> dict:
        return ball_via(self.arr, ball, self.rules)

    def via_fits(self, v: dict) -> bool:
        """True when the new through via ``v`` is clear of every kept track on
        every layer and of every kept via (#908). The pads round the ball are
        the escape report's to judge; it planned a via here."""
        key = (v["net"], *v["at"])
        if key not in self._fits:
            self._fits[key] = self._via_clear(v)
        return self._fits[key]

    def _via_clear(self, v: dict) -> bool:
        segs, vias = self.kept
        for s in segs:
            if s["net"] == v["net"]:
                continue
            d = float(_seg_dist(*v["at"], s["start"], s["end"])) - s["width"] / 2.0
            if d < max(v["size"] / 2.0 + self.need(v["net"], s["net"]),
                       v["drill"] / 2.0 + self.hole_need) - 1e-6:
                return False
        hole_gap = self.check.floors["min_hole_to_hole"]
        for o in vias:
            d = math.dist(v["at"], o["at"])
            if d < (v["drill"] + o["drill"]) / 2.0 + hole_gap - 1e-6:
                return False
            if o["net"] != v["net"] and d < ((v["size"] + o["size"]) / 2.0
                                             + self.need(v["net"], o["net"]) - 1e-6):
                return False
        return True

    def run(self, order: list, new_vias: list[dict]) -> dict:
        """Lay ``order`` one ball at a time; ``{ball.num: [segments]}`` for the
        balls that got an escape. A ball whose own via, one of ``new_vias``,
        does not fit gets none."""
        blocked = {v["at"] for v in new_vias if not self.via_fits(v)}
        new_vias = [v for v in new_vias if v["at"] not in blocked]
        order = [b for b in order if self.via(b)["at"] not in blocked]
        fields = {ly: f.copy() for ly, f in self.base.items()}
        for f in fields.values():
            for v in new_vias:
                f.add_via(v)
        got = {}
        for b in order:
            r = self.lay(b, fields)
            if r is not None:
                got[b.num] = r[0]
        return got


def _neighbours(dropped: list, escaped_vip: list, pitch: float, ring: int = 1) -> list:
    """The escaped balls within ``ring`` pitches (Chebyshev) of any dropped
    ball; ``ring=1`` is the eight around it."""
    return [b for b in escaped_vip if any(
        max(abs(b.local_at[0] - d.local_at[0]), abs(b.local_at[1] - d.local_at[1]))
        <= pitch * ring + pitch * 0.01 for d in dropped)]


def _first(block: list, vias_at: dict, arr: dict, pitch: float) -> list:
    return sorted(block, key=lambda b: _exits(b, vias_at, arr, pitch))


def _orders(block: list, vias_at: dict, arr: dict, pitch: float):
    for perm in itertools.islice(itertools.permutations(_first(block, vias_at, arr, pitch)),
                                 MAX_ORDERS):
        yield list(perm)


class _Best:
    """The first complete block, else the most dropped balls escaped with
    every ripped ball re-escaped (the first such on a tie)."""

    def __init__(self, dropped: list, ripped: list):
        self.dropped, self.ripped = dropped, ripped
        self.want = {b.num for b in dropped + ripped}
        self.got, self.n = None, 0

    def take(self, got: dict) -> bool:
        """Record ``got``; True when it escapes the whole block."""
        if set(got) == self.want:
            self.got, self.n = got, len(self.dropped)
            return True
        if all(b.num in got for b in self.ripped):
            n = sum(b.num in got for b in self.dropped)
            if n > self.n:
                self.got, self.n = got, n
        return False


def _failing_first(planner: Planner, block: list, vias_at: dict, new_vias: list[dict],
                   best: _Best) -> set:
    """SR-3039: lay the block, move the balls that found no escape to the front,
    lay it again; until it is complete, an order repeats or ``MAX_ORDERS``.
    Returns the orders tried."""
    order = _first(block, vias_at, planner.arr, planner.pitch)
    seen: set = set()
    while len(seen) < MAX_ORDERS:
        key = tuple(b.num for b in order)
        if key in seen:
            break
        seen.add(key)
        got = planner.run(order, new_vias)
        if best.take(got):
            break
        order = [b for b in order if b.num not in got] + [b for b in order if b.num in got]
    return seen


def plan_block(planner: Planner, dropped: list, ripped: list, vias_at: dict,
               new_vias: list[dict], *, permute: bool = True) -> dict | None:
    """The best order for ``dropped`` + ``ripped`` (module docstring, step 3):
    ``{ball.num: [segments]}`` or ``None`` when no order re-escapes every
    ripped ball and escapes at least one dropped ball. Failing-first orders
    come first; ``permute`` adds SR-3013's permutations after them."""
    block = dropped + ripped
    best = _Best(dropped, ripped)
    seen = _failing_first(planner, block, vias_at, new_vias, best)
    if best.got is not None and set(best.got) == best.want:
        return best.got
    if permute:
        for order in _orders(block, vias_at, planner.arr, planner.pitch):
            if tuple(b.num for b in order) in seen:
                continue
            if best.take(planner.run(order, new_vias)):
                break
    return best.got


def repair(make_planner, dropped: list, escaped_vip: list, vias_at: dict
           ) -> tuple[dict, list[str]]:
    """``({ball.num: [segments]}, ripped ball nums)``: the escapes to lay for
    the dropped balls and, when a rip-up was needed, the re-laid escapes of
    the ripped balls. ``make_planner(ripped_nums)`` builds a
    :class:`Planner` whose obstacles leave out those balls' escape tracks."""
    planner = make_planner(set())
    new_vias = [planner.via(b) for b in dropped]
    got = planner.run(dropped, new_vias)
    if len(got) == len(dropped):
        return got, []
    best, best_ripped, best_n = got, [], len(got)
    rings: list[tuple[list, Planner]] = []
    for ring in RINGS:
        ripped = _neighbours(dropped, escaped_vip, planner.pitch, ring)
        if not ripped or (rings and len(ripped) == len(rings[-1][0])):
            continue
        rp = make_planner({b.num for b in ripped})
        rings.append((ripped, rp))
        block = plan_block(rp, dropped, ripped, vias_at, new_vias, permute=False)
        n = sum(b.num in (block or {}) for b in dropped)
        if block is not None and n > best_n:
            best, best_ripped, best_n = block, ripped, n
        if n == len(dropped):
            return best, [b.num for b in best_ripped]
    if rings:       # no ring is complete: SR-3013's permutations on the first
        ripped, rp = rings[0]
        block = plan_block(rp, dropped, ripped, vias_at, new_vias)
        n = sum(b.num in (block or {}) for b in dropped)
        if block is not None and n > best_n:
            best, best_ripped, best_n = block, ripped, n
    if not best_ripped:
        return got, []
    return best, [b.num for b in best_ripped]
