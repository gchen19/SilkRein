"""SR-2124: repair a wire run still cut through a body of its OWN net's member part.

The main hop router leaves a net's own multi-pin members out of that net's
obstacle set (a hop must reach their pins), so its cheapest shape can run
straight across the IC when the other end of the hop sits on the far side.
Wire hygiene's :func:`wire_cleanup.reroute_dirty_hops` normally redraws such a
run around the body, but its candidate fan only reaches ±15 mm: round a tall
body (an ATmega328P, 71 mm) it finds nothing clean and keeps the cut —
``wire_through_body`` LETHAL.

This pass runs AFTER every wire-hygiene pass and touches only the runs that
still carry that defect, so a sheet without one is byte-identical:

1. a detour clear of every body, foreign pin and other wire, from a grid A*
   whose window covers the blocking body (the hygiene fan's window cannot). It
   keeps off each foreign pin's whole drawn line, however long (#913): nothing
   after this pass takes a wire off a pin, and ``score`` does not count one;
2. failing that, the RUN (not the whole net) becomes two net labels, one at
   each end, which rejoin the net by name — ERC-clean and netlist-exact.

Each repair is kept only if the caller's ``score`` says the sheet's LETHAL and
HARD counts did not rise; otherwise the run is restored.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable

from .. import work_bound
from ..ir import Geometry, LabelGlyph, WireSeg
from .foreign_pin_line import foreign_pin_lines, pin_line_boxes, touches_pin_line
from .maze_router import (
    _MAZE_GRID_MM,
    _maze_blocked,
    _maze_polyline,
    _maze_search,
    _maze_snap,
    _maze_tracks,
    maze_obstacles,
)
from .wire_cleanup import _build_runs, _polyline_clean

_XY = tuple[float, float]
_BBox = tuple[float, float, float, float]

# A wire that ends on a big part's pin may run inside that part's bbox for its
# pin-stub span (the scorer's own-wiring allowance, boundary_score_pins
# ``_OWN_WIRING_MAX_RUN_MM``). Anything longer TRAVERSES the body.
_OWN_WIRING_MAX_RUN_MM = 5.08
_EPS = 1e-3
_WINDOW_PAD_CELLS = 8
_MAX_WINDOW_CELLS = 60_000


def _k(p: _XY) -> tuple[float, float]:
    return (round(p[0], 3), round(p[1], 3))


def _strictly_inside(p: _XY, bb: _BBox) -> bool:
    return bb[0] + _EPS < p[0] < bb[2] - _EPS and bb[1] + _EPS < p[1] < bb[3] - _EPS


def _run_inside(a: _XY, b: _XY, bb: _BBox) -> float:
    """Length of axis-aligned segment ``a``-``b`` lying strictly inside ``bb``
    (a run along the outline is 0 — that is ``wire_on_body``, not this)."""
    x0, y0, x1, y1 = bb
    if abs(a[1] - b[1]) <= _EPS:
        if not (y0 + _EPS < a[1] < y1 - _EPS):
            return 0.0
        lo, hi = sorted((a[0], b[0]))
        return max(0.0, min(hi, x1) - max(lo, x0))
    if abs(a[0] - b[0]) <= _EPS:
        if not (x0 + _EPS < a[0] < x1 - _EPS):
            return 0.0
        lo, hi = sorted((a[1], b[1]))
        return max(0.0, min(hi, y1) - max(lo, y0))
    return 0.0


def own_body_cuts(run: list[_XY], member_boxes: dict[str, _BBox]) -> list[str]:
    """The member refs whose body ``run`` traverses: more than the pin-stub
    allowance inside the bbox, with neither run end strictly inside it (a pin
    that sits inside its own bbox — an interior leader, ltm4644's GND column —
    is legitimately reached from within)."""
    hit = []
    for ref, bb in sorted(member_boxes.items()):
        if _strictly_inside(run[0], bb) or _strictly_inside(run[-1], bb):
            continue
        inside = sum(_run_inside(run[i], run[i + 1], bb) for i in range(len(run) - 1))
        if inside > _OWN_WIRING_MAX_RUN_MM + _EPS:
            hit.append(ref)
    return hit


def _split_at(run: list[_XY], stops: set) -> list[list[_XY]]:
    """Split ``run`` at every interior vertex in ``stops`` (a member pin, a label
    or glyph anchor): removing a run must never orphan what hangs off it."""
    out, cur = [], [run[0]]
    for i, p in enumerate(run[1:], start=1):
        cur.append(p)
        if _k(p) in stops and i < len(run) - 1:
            out.append(cur)
            cur = [p]
    if len(cur) >= 2:
        out.append(cur)
    return out


def _detour(a: _XY, b: _XY, *, blocking: list[_BBox], obstacles: list[_BBox],
            foreign_segs, esc_a: _XY | None, esc_b: _XY | None) -> list[_XY] | None:
    """Grid A* from ``a`` to ``b`` over ``obstacles``, in a window that covers the
    two ends AND every blocking body (plus a margin), leaving each pin along its
    outward direction for one pitch. ``None`` when off-grid or no path."""
    g = _MAZE_GRID_MM
    a2 = a if esc_a is None else (a[0] + esc_a[0] * g, a[1] + esc_a[1] * g)
    b2 = b if esc_b is None else (b[0] + esc_b[0] * g, b[1] + esc_b[1] * g)
    sa, sb = (_maze_snap(a2[0]), _maze_snap(a2[1])), (_maze_snap(b2[0]), _maze_snap(b2[1]))
    for s, p in ((sa, a2), (sb, b2)):
        if abs(s[0] * g - p[0]) > 1e-6 or abs(s[1] * g - p[1]) > 1e-6:
            return None
    xs = [sa[0], sb[0]] + [_maze_snap(v) for bb in blocking for v in (bb[0], bb[2])]
    ys = [sa[1], sb[1]] + [_maze_snap(v) for bb in blocking for v in (bb[1], bb[3])]
    window = (min(xs) - _WINDOW_PAD_CELLS, min(ys) - _WINDOW_PAD_CELLS,
              max(xs) + _WINDOW_PAD_CELLS, max(ys) + _WINDOW_PAD_CELLS)
    if (window[2] - window[0] + 1) * (window[3] - window[1] + 1) > _MAX_WINDOW_CELLS:
        return None
    blocked = _maze_blocked(obstacles, *window)
    blocked.discard(sa)
    tracks = _maze_tracks(foreign_segs, "\x00self", *window)
    cells = _maze_search(sa, sb, blocked, tracks, window,
                         bend_cost=3.0, cross_cost=6.0, hug_cost=1.5)
    if cells is None:
        return None
    pts = _maze_polyline(cells)
    pts[0], pts[-1] = a2, b2
    if esc_a is not None:
        pts = [a, *pts]
    if esc_b is not None:
        pts = [*pts, b]
    out = [pts[0]]
    for p in pts[1:]:
        if abs(p[0] - out[-1][0]) <= _EPS and abs(p[1] - out[-1][1]) <= _EPS:
            continue
        if len(out) >= 2 and _collinear(out[-2], out[-1], p):
            out[-1] = p
        else:
            out.append(p)
    return out


def _collinear(p: _XY, q: _XY, r: _XY) -> bool:
    return ((abs(p[0] - q[0]) <= _EPS and abs(q[0] - r[0]) <= _EPS)
            or (abs(p[1] - q[1]) <= _EPS and abs(q[1] - r[1]) <= _EPS))


def _label_rotation(end: _XY, nxt: _XY) -> float:
    """A label at ``end`` reads along the leg the removed run left by."""
    from ..occupancy import rotation_for_label_outward
    dx, dy = nxt[0] - end[0], nxt[1] - end[1]
    horiz = abs(dx) >= abs(dy)
    ow = (1.0 if dx > 0 else -1.0, 0.0) if horiz else (0.0, 1.0 if dy > 0 else -1.0)
    return float(rotation_for_label_outward(ow))


def _collect_cuts(geometry: Geometry, ref_bboxes, net_members, pin_tips, net_pins,
                  skip_nets) -> list[tuple[str, list[_XY], list[str]]]:
    """``[(net, run, refs)]`` — every run (split at the net's pins, labels and
    glyph anchors) that traverses a body of one of its own net's members."""
    by_net: dict[str, list[WireSeg]] = defaultdict(list)
    for w in geometry.wires:
        by_net[w.net].append(w)
    work = []
    for net in sorted(by_net):
        if net in skip_nets:
            continue
        boxes = {r: ref_bboxes[r] for r in net_members.get(net, ()) if r in ref_bboxes}
        if not boxes:
            continue
        stops = {_k(xy) for key, xy in pin_tips.items() if key in net_pins.get(net, ())}
        stops |= {_k(lb.at) for lb in geometry.labels if lb.net == net}
        stops |= {_k(ps.at) for ps in geometry.power_symbols if ps.net == net}
        for run in _build_runs(by_net[net]):
            for sub in _split_at(run, stops):
                cut = own_body_cuts(sub, boxes)
                if cut:
                    work.append((net, sub, cut))
    return work


class _Gate:
    """Keeps a change only when the sheet's LETHAL and HARD counts did not rise
    (no ``score`` ⇒ every change is kept)."""

    def __init__(self, score: Callable[[], tuple] | None):
        self.score = score
        self.base = score() if score is not None else None

    def accept(self) -> bool:
        if self.score is None:
            return True
        now = self.score()
        if now[0] > self.base[0] or now[1] > self.base[1]:
            return False
        self.base = now
        return True


def _without_run(wires: list[WireSeg], net: str, run: list[_XY]) -> list[WireSeg] | None:
    """``wires`` minus the segments of ``run``; ``None`` if one is missing."""
    todo = [tuple(sorted((_k(run[i]), _k(run[i + 1])))) for i in range(len(run) - 1)]
    rest = []
    for w in wires:
        kk = tuple(sorted((_k(w.a), _k(w.b))))
        if w.net == net and kk in todo:
            todo.remove(kk)
            continue
        rest.append(w)
    return None if todo else rest


def _label_ends(geometry: Geometry, net: str, run: list[_XY], tip_owner: dict) -> None:
    for end, nxt in ((run[0], run[1]), (run[-1], run[-2])):
        if any(lb.net == net and _k(lb.at) == _k(end) for lb in geometry.labels):
            continue
        geometry.labels.append(LabelGlyph(
            at=end, net=net, rotation=_label_rotation(end, nxt),
            owner=tip_owner.get(_k(end))))


def _repair_run(geometry: Geometry, net: str, run: list[_XY], cut: list[str], *,
                ref_bboxes, pin_tips, own: set, pin_outward: dict, gate: _Gate,
                pin_tol: float) -> str | None:
    """Detour, else label, one run. Returns ``"detour"`` / ``"label"``, or
    ``None`` with the geometry restored."""
    rest = _without_run(geometry.wires, net, run)
    if rest is None:
        return None
    snap_wires, snap_labels = list(geometry.wires), list(geometry.labels)
    bodies = list(ref_bboxes.values())
    foreign_tips = [xy for key, xy in pin_tips.items() if key not in own]
    pin_lines = foreign_pin_lines(pin_tips, own, ref_bboxes, pin_outward)
    other = [(w.a, w.b) for w in rest]
    a, b = run[0], run[-1]
    pts = _detour(a, b, blocking=[ref_bboxes[r] for r in cut],
                  obstacles=[*maze_obstacles(bodies, foreign_tips, pin_outward),
                             *pin_line_boxes(pin_lines)],
                  foreign_segs=[(w.a, w.b, w.net) for w in rest],
                  esc_a=pin_outward.get(_k(a)), esc_b=pin_outward.get(_k(b)))
    if (pts is not None and _polyline_clean(pts, bodies, foreign_tips, pin_tol, other)
            and not touches_pin_line(pts, pin_lines)):
        geometry.wires[:] = rest + [WireSeg(a=pts[i], b=pts[i + 1], net=net)
                                    for i in range(len(pts) - 1)]
        if gate.accept():
            return "detour"
    geometry.wires[:] = rest
    _label_ends(geometry, net, run,
                {_k(xy): key for key, xy in pin_tips.items() if key in own})
    if gate.accept():
        return "label"
    geometry.wires[:] = snap_wires
    geometry.labels[:] = snap_labels
    return None


_WHY = {"detour": "redrawn round it", "label": "replaced by a label at each end",
        None: "no repair passed the gate; kept"}


def repair_own_member_body_runs(
    geometry: Geometry,
    *,
    ref_bboxes: dict[str, _BBox],
    net_members: dict[str, set[str]],
    pin_tips: dict[tuple[str, str], _XY],
    net_pins: dict[str, set[tuple[str, str]]],
    pin_outward: dict[tuple[float, float], _XY] | None = None,
    skip_nets: frozenset = frozenset(),
    score: Callable[[], tuple] | None = None,
    diag=None,
    pin_tol: float = 0.2,
    dry_run: bool = False,
) -> dict[str, int]:
    """Redraw (else label) each wire run that still traverses a body of one of
    its own net's member parts. ``score()`` is the sheet's lex tuple; a change
    that raises its LETHAL or HARD count is undone. Returns ``{"detour": n,
    "label": n, "kept": n, "pending": n}``. No defective run ⇒ geometry
    untouched and ``score`` never called.

    ``dry_run`` (every build but the shipped one): count the defective runs in
    ``pending`` and change nothing — no repair, no score, no diag record — so
    a candidate build the selector compares is byte-identical to one without
    this pass, and the ship path knows whether a repaired rebuild is due."""
    counts = {"detour": 0, "label": 0, "kept": 0, "pending": 0}
    work = _collect_cuts(geometry, ref_bboxes, net_members, pin_tips, net_pins, skip_nets)
    if not work or dry_run:
        counts["pending"] = len(work)
        return counts
    gate = _Gate(score)
    for net, run, cut in work_bound.within("member_body_repair", work):
        how = _repair_run(geometry, net, run, cut, ref_bboxes=ref_bboxes,
                          pin_tips=pin_tips, own=net_pins.get(net, set()),
                          pin_outward=pin_outward or {}, gate=gate, pin_tol=pin_tol)
        counts[how or "kept"] += 1
        why = f"run {run[0]}->{run[-1]} traverses own member body {','.join(cut)}"
        if how and net in geometry.posed_nets:
            # SR-1855: a posed run is redrawn only where it is dirty — say why.
            geometry.posed_dirty.setdefault(net, why)
        if diag is not None:
            diag.record(component="wire_hygiene", subject=net, decision=how or "kept",
                        rule="own_member_body_cut", rationale=f"{why}: {_WHY[how]}")
    return counts
