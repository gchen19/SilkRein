"""SR-1605 — a drawn net that leaves its subsystem frame, or detours far past the
shortest route around the part bodies between its terminals.

max38641's ``{}`` sheet is the case: R2 is placed outside ``subsystem_0``'s frame,
so the EN run from U1's bottom pin and the run from C1 both leave the frame to
reach it; the SW run laps C1 to reach U1. Every part is legible and nothing overlaps, so
no pairwise rule sees it and both lenses rated the sheet BETTER than the pick's
compact layout (cosmetic 6 vs 11). Two blind judges preferred the pick. Neither
defect is a pair of obstacles — it is the shape of a whole connected wire run.

Two kinds, both SOFT, one per wire COMPONENT (the wires KiCad bonds at shared
endpoints — the same union-find every global scorer pass uses):

* ``WIRE_LEAVES_SUBSYSTEM_FRAME`` — a run with a terminal (a pin tip, label or
  power-symbol anchor on one of its vertices) inside a subsystem frame draws
  more than :data:`FRAME_TOL_MM` outside EVERY frame. The frame is the drawing's
  own statement of what belongs together, and in an emitted sheet every part
  belongs to one, so ink in the no-man's land between frames is a run looping
  out of its subsystem — or reaching a terminal that was placed outside it, which
  is max38641's R2 (the description names which). A run whose terminals sit in
  two DIFFERENT frames is skipped: that is ``CROSS_CLUSTER_WIRE``'s, and a hop
  between adjacent frames legitimately crosses the gap.
* ``WIRE_DETOUR`` — a TWO-terminal run's drawn length against the shortest
  route between its terminals that goes around every part body (a BFS on the
  1.27 mm grid, :class:`_Maze`; the half-perimeter when none exists). Against the
  plain Manhattan distance the rule fired on 7 of 43 hand references — an
  op-amp's feedback run must go round the triangle; against the maze, 2. Fires
  when the length is both :data:`DETOUR_RATIO` times that and
  :data:`DETOUR_MIN_EXCESS_MM` longer.

REPORTER-ONLY. ``score_schematic(detect_wire_detours=True)`` runs it; that is ON
in the eyeball lens (``schematic_inspect.EYEBALL_SCORE_KWARGS`` and the default
``corpus_render.diagnose`` call) and OFF in ``score_schematic``'s own default and
in every ``diagnose(..., ink_overlaps=False)`` call — the frame each emission-
deciding gate pins — so selection, rescue and emission are untouched (SR-1817: the
ruler as defect reporter). The thresholds are calibrated in
``design/data/sch_1605/``.
"""
from __future__ import annotations

import math
from collections import defaultdict

from .obstacle_pool import Kind, ObstaclePool

#: A vertex this far outside the frame is outside it (a wire ON the frame line,
#: or a hair past it from rounding, is not a run leaving the subsystem).
FRAME_TOL_MM = 0.5
#: Drawn length / shortest route around the bodies at or above which a run is a
#: detour (max38641's two runs are 1.56x and 1.92x, both +30.5 mm).
DETOUR_RATIO = 1.5
#: ...and the absolute excess (mm) it must also carry.
DETOUR_MIN_EXCESS_MM = 20.0
#: Grid pitch of the body-avoiding reference route (KiCad's 50 mil wire grid).
MAZE_PITCH_MM = 1.27

_TERMINAL_KINDS = (Kind.PIN_TIP, Kind.LABEL, Kind.GLOBAL_LABEL, Kind.HIER_LABEL,
                   Kind.POWER_SYMBOL)


def _key(p) -> tuple[float, float]:
    return (round(p[0], 3), round(p[1], 3))


def shortest_route_mm(terminals: list) -> float:
    """Half-perimeter of the terminals: the obstacle-free rectilinear minimum for
    two (and three) of them. The fallback when the maze finds no route."""
    if len(terminals) < 2:
        return 0.0
    xs = [p[0] for p in terminals]
    ys = [p[1] for p in terminals]
    return (max(xs) - min(xs)) + (max(ys) - min(ys))


class _Maze:
    """A :data:`MAZE_PITCH_MM` grid over the sheet with every part BODY blocked,
    for the shortest route a wire COULD take between two terminals. An op-amp's
    feedback run has to go round the triangle — 2.8x its terminals' Manhattan
    distance on opamp_buffer's hand reference — and that is not a detour."""

    def __init__(self, pool: ObstaclePool):
        bodies = [b.bbox for b in pool.iter_kind(Kind.BODY)]
        boxes = [ob.bbox for ob in pool.iter_obstacles()] or [(0.0, 0.0, 1.0, 1.0)]
        m = 4 * MAZE_PITCH_MM
        self.x0 = min(b[0] for b in boxes) - m
        self.y0 = min(b[1] for b in boxes) - m
        self.nx = int((max(b[2] for b in boxes) + m - self.x0) / MAZE_PITCH_MM) + 1
        self.ny = int((max(b[3] for b in boxes) + m - self.y0) / MAZE_PITCH_MM) + 1
        self.blocked = set()
        e = 0.3   # a cell centre this far inside the outline is inside the body
        for x0, y0, x1, y1 in bodies:
            for i in range(self._i(x0 + e, self.x0, up=True), self._i(x1 - e, self.x0) + 1):
                for j in range(self._i(y0 + e, self.y0, up=True), self._i(y1 - e, self.y0) + 1):
                    self.blocked.add((i, j))

    @staticmethod
    def _i(v: float, o: float, up: bool = False) -> int:
        f = (v - o) / MAZE_PITCH_MM
        return math.ceil(f) if up else math.floor(f)

    def cell(self, p) -> tuple[int, int]:
        return (round((p[0] - self.x0) / MAZE_PITCH_MM), round((p[1] - self.y0) / MAZE_PITCH_MM))

    def route_mm(self, a, b) -> float | None:
        """Shortest 4-connected path length a -> b avoiding bodies, or ``None``."""
        from collections import deque
        s, t = self.cell(a), self.cell(b)
        if s == t:
            return 0.0
        seen = {s: 0}
        q = deque([s])
        while q:
            c = q.popleft()
            d = seen[c] + 1
            for n in ((c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)):
                if n in seen or not (0 <= n[0] < self.nx and 0 <= n[1] < self.ny):
                    continue
                if n == t:
                    return d * MAZE_PITCH_MM
                if n in self.blocked:
                    continue
                seen[n] = d
                q.append(n)
        return None


def _inside(p, r, tol: float) -> bool:
    return r[0] - tol <= p[0] <= r[2] + tol and r[1] - tol <= p[1] <= r[3] + tol


def wire_runs(pool: ObstaclePool) -> list[dict]:
    """Every wire component as ``{"wires", "vertices", "terminals", "length"}``."""
    from .boundary_score import _build_wire_connectivity
    _parent, find, wires = _build_wire_connectivity(pool)
    anchors = {_key(ob.anchor) for k in _TERMINAL_KINDS for ob in pool.iter_kind(k)}
    rails = {_key(ob.anchor) for ob in pool.iter_kind(Kind.POWER_SYMBOL)}
    runs: dict = defaultdict(lambda: {"wires": [], "vertices": set(), "length": 0.0})
    for w, ka, kb in wires:
        r = runs[find(ka)]
        r["wires"].append(w)
        r["vertices"] |= {ka, kb}
        r["length"] += math.hypot(ka[0] - kb[0], ka[1] - kb[1])
    out = []
    for r in runs.values():
        r["terminals"] = sorted(v for v in r["vertices"] if v in anchors)
        r["rails"] = {v for v in r["vertices"] if v in rails}
        out.append(r)
    return out


def _frame_leave(run: dict, regions: list):
    """``(stray vertices, farthest one, terminals outside every frame)`` when the
    run leaves its frame (see the module doc), else ``None``."""
    terms = run["terminals"]
    homes = [{i for i, r in enumerate(regions) if _inside(t, r, FRAME_TOL_MM)} for t in terms]
    framed = [h for h in homes if h]
    if not framed or not set.intersection(*framed):
        return None   # no framed terminal, or terminals in two different frames
    # A rail glyph whose anchor straddles the frame line is a glyph placement nit
    # (8 corpus picks and 2 hand references carry one, 0.5-1.4 mm out), not a run
    # leaving its subsystem; its anchor is not counted as a stray vertex.
    stray = [v for v in run["vertices"] if v not in run["rails"]
             and not any(_inside(v, r, FRAME_TOL_MM) for r in regions)]
    if not stray:
        return None

    def gap(v):
        return min(max(r[0] - v[0], v[0] - r[2], r[1] - v[1], v[1] - r[3]) for r in regions)
    return stray, max(stray, key=gap), sum(1 for h in homes if not h)


def detect_wire_detours(pool: ObstaclePool) -> list:
    """SOFT ``WIRE_LEAVES_SUBSYSTEM_FRAME`` / ``WIRE_DETOUR`` violations."""
    from .boundary_score import Tier, Violation, ViolationKind
    regions = [r.bbox for r in pool.iter_kind(Kind.SUBSYSTEM_REGION)]
    out = []
    maze = None
    for run in wire_runs(pool):
        terms = run["terminals"]
        if not terms:
            continue
        items = tuple(sorted(w.uuid for w in run["wires"]))
        v = _frame_leave(run, regions)
        if v is not None:
            stray, far, orphans = v
            out.append(Violation(
                tier=Tier.SOFT, kind=ViolationKind.WIRE_LEAVES_SUBSYSTEM_FRAME,
                items=items, overlap_area_mm2=0.0, location=far,
                description=(
                    f"wire run with a terminal inside a subsystem frame draws "
                    f"{len(stray)} vertices outside every frame (farthest at {far})"
                    + (f"; {orphans} of its {len(terms)} terminals sit outside every "
                       f"frame" if orphans else "")),
            ))
        if len(terms) != 2:
            continue
        if maze is None:
            maze = _Maze(pool)
        ref = maze.route_mm(*terms) or shortest_route_mm(terms)
        length = run["length"]
        if ref > 0 and length >= DETOUR_RATIO * ref and length - ref >= DETOUR_MIN_EXCESS_MM:
            xs = [v[0] for v in run["vertices"]]
            ys = [v[1] for v in run["vertices"]]
            out.append(Violation(
                tier=Tier.SOFT, kind=ViolationKind.WIRE_DETOUR,
                items=items, overlap_area_mm2=0.0,
                location=((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0),
                description=(
                    f"wire run drawn {length:.1f} mm between two terminals whose "
                    f"shortest route around the part bodies is {ref:.1f} mm "
                    f"({length / ref:.2f}x, +{length - ref:.1f} mm)"),
            ))
    return out
