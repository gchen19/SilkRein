"""SR-3642: reroute the wire runs a lock re-pose left raking a pin stub.

``gd_bridge._gd_apply_lock_pins`` drags each wire END onto the moved part's new
pin tips; it does not move anything between the ends. A part moved toward its
own wiring therefore lands its pin stubs on the wires that used to run just
outside its pin tips. On opamp_inverter, U1 moved 2.54 mm left puts the NINV
riser that fed U1.2 (from the junction with Rin's wire) across U1.1's stub, and
U1.2's own wire now reaches its tip from the body side, along the stub. The
emit-block refuses the first (``strict_wire_on_pin``); the second only misleads.
25 of the 81 leftward U1 moves on a ±10.16 mm grid were refused this way.

:func:`reroute_stub_rakes` finds every wire run that rakes a pin stub, and every
run that reaches a moved part's pin from the body side, and redraws it with up
to four orthogonal legs: leaving the pin along the stub's outward direction,
entering no body, crossing no stub, touching no other net's pin, wire, label or
power glyph, and meeting its own net only where it starts and ends. When a run
ends on a junction, the new run may start anywhere on the copper on that side
of the junction (the junction moves). When no such route exists for the run
alone, each other run ending on a moved part's pins is ripped up with it and
both redrawn, in either order. When nothing is clean the run is left as it was,
so the emit-block still refuses a rake exactly as before.
"""

from __future__ import annotations

from dataclasses import replace
from itertools import pairwise

from .lock_wire_square import _boxes_meet, _leg_clear, _obstacles, _ortho

_EPS = 1e-6
_GRID = 1.27
_REACH = 16                 # grid pitches either side of the endpoints searched
_BEND = 2.54                # what one bend costs, in mm of wire
_ROUNDS = 6                 # x4: offender passes (each fixes or retires one)
_MIN_STUB_PINS = 3          # the emit-block's PIN_STUB exists for >=3-pin parts only


def _key(p) -> tuple:
    return (round(p[0], 3), round(p[1], 3))


def _same(p, q) -> bool:
    return abs(p[0] - q[0]) < 1e-4 and abs(p[1] - q[1]) < 1e-4


def _interior(p, a, b) -> bool:
    """``p`` strictly inside the orthogonal segment ``a``-``b``."""
    if not _ortho(a, b) or _same(p, a) or _same(p, b):
        return False
    return (min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
            and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS)


def _rakes(a, b, tip, u) -> bool:
    """The emit-block's test: ``a``-``b`` crosses the stub of the pin at ``tip``
    (outward ``u``) strictly inside both, and does not end on the tip."""
    if _same(a, tip) or _same(b, tip) or not _ortho(a, b):
        return False
    root = (tip[0] - u[0] * 2.54, tip[1] - u[1] * 2.54)
    if abs(u[0]) > abs(u[1]):                              # horizontal stub
        if abs(a[0] - b[0]) > _EPS:
            return False
        lo, hi = sorted((tip[0], root[0]))
        ylo, yhi = sorted((a[1], b[1]))
        return lo + _EPS < a[0] < hi - _EPS and ylo + _EPS < tip[1] < yhi - _EPS
    if abs(a[1] - b[1]) > _EPS:
        return False
    lo, hi = sorted((tip[1], root[1]))
    xlo, xhi = sorted((a[0], b[0]))
    return lo + _EPS < a[1] < hi - _EPS and xlo + _EPS < tip[0] < xhi - _EPS


def _inward(a, b, tip, u) -> bool:
    """``a``-``b`` ends on ``tip`` and runs from it back toward the body."""
    if _same(a, tip):
        other = b
    elif _same(b, tip):
        other = a
    else:
        return False
    d = (other[0] - tip[0], other[1] - tip[1])
    along = d[0] * u[0] + d[1] * u[1]
    return abs(d[0] * u[1] - d[1] * u[0]) < _EPS and along < -_EPS


class _Board:
    """What a new leg must stay clear of, measured once per pass."""

    def __init__(self, res, net_pins):
        from ..sch_gd.layer1_geometry.wire_cleanup import _power_stub_segments
        self.boxes, self.tips = _obstacles(res)
        self.net_pins = net_pins or {}
        count: dict[str, int] = {}
        for ref, _pad, _u in self.tips.values():
            count[ref] = count.get(ref, 0) + 1
        self.stub_tips = {k: v for k, v in self.tips.items() if count[v[0]] >= _MIN_STUB_PINS}
        g = res.geometry
        self.glyphs = []                        # (point, net): label / power anchors
        for lab in g.labels:
            self.glyphs.append((lab.at, lab.net))
        self.power = []                         # (a, b, net): power stubs
        for ps in g.power_symbols:
            self.glyphs.append((ps.at, ps.net))
            if ps.sym_at is not None:
                self.glyphs.append((ps.sym_at, ps.net))
        for ps in g.power_symbols:
            self.power.extend((a, b, ps.net) for a, b in _power_stub_segments([ps]))
        self.no_connects = list(g.no_connects)

    def own_tips(self, net) -> set:
        mine = self.net_pins.get(net, ())
        return {k for k, (r, p, _u) in self.tips.items() if (r, p) in mine}


def _seg_cross(a, b, c, d) -> bool:
    """Do the segments ``a``-``b`` and ``c``-``d`` meet at all (touching counts)?"""
    def orient(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return 0 if abs(v) < 1e-9 else (1 if v > 0 else -1)

    def on(p, q, r):
        return (min(p[0], r[0]) - _EPS <= q[0] <= max(p[0], r[0]) + _EPS
                and min(p[1], r[1]) - _EPS <= q[1] <= max(p[1], r[1]) + _EPS)

    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    if o1 != o2 and o3 != o4:
        return True
    return ((o1 == 0 and on(a, c, b)) or (o2 == 0 and on(a, d, b))
            or (o3 == 0 and on(c, a, d)) or (o4 == 0 and on(c, b, d)))


def _touch(a, b, c, d) -> list:
    """Where the orthogonal leg ``a``-``b`` meets the wire ``c``-``d``: ``[]``,
    one point, or ``None`` for more than a point (or a slanted wire it meets)."""
    if not _ortho(c, d):
        if not _seg_cross(a, b, c, d):
            return []
        for p in (c, d):
            if _interior(p, a, b) or _same(p, a) or _same(p, b):
                return [p] if not _seg_cross(a, b, *_shrink(c, d, p)) else None
        return None
    if not _boxes_meet(a, b, (min(c[0], d[0]), min(c[1], d[1]), max(c[0], d[0]), max(c[1], d[1]))):
        return []
    x0, x1 = max(min(a[0], b[0]), min(c[0], d[0])), min(max(a[0], b[0]), max(c[0], d[0]))
    y0, y1 = max(min(a[1], b[1]), min(c[1], d[1])), min(max(a[1], b[1]), max(c[1], d[1]))
    if x1 - x0 > _EPS or y1 - y0 > _EPS:
        return None
    return [((x0 + x1) / 2, (y0 + y1) / 2)]


def _shrink(c, d, p):
    """The slanted wire ``c``-``d`` minus a hair at its end ``p``."""
    q = d if _same(p, c) else c
    t = 0.01 / max(abs(q[0] - p[0]) + abs(q[1] - p[1]), _EPS)
    return ((p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t), q)


def _leg_ok(p, q, net, ends, board, others, own_tips) -> bool:
    from ..sch_gd.layer1_geometry.wire_cleanup import _seg_on_body
    if not _leg_clear(p, q, board.boxes, board.tips, own_tips):
        return False
    if any(_seg_on_body(p, q, bb) for bb in board.boxes):
        return False
    for c, d, n2 in others:
        hit = _touch(p, q, c, d)
        if hit is None or (hit and (n2 != net or not any(_same(hit[0], e) for e in ends))):
            return False
    for at, n2 in board.glyphs:
        if n2 != net and _on_leg(at, p, q):
            return False
    return not any(_on_leg(nc, p, q) for nc in board.no_connects)


def _on_leg(pt, p, q) -> bool:
    return (min(p[0], q[0]) - _EPS <= pt[0] <= max(p[0], q[0]) + _EPS
            and min(p[1], q[1]) - _EPS <= pt[1] <= max(p[1], q[1]) + _EPS)


def _axis_of(pt, board):
    v = board.tips.get(_key(pt))
    return None if v is None else v[2]


def _lines(u, v) -> list:
    """``u``, ``v`` and every 1.27 mm grid line from ``_REACH`` pitches below
    the lower to as far above the higher (pin tips sit on that grid)."""
    lo, hi = round(min(u, v) / _GRID) - _REACH, round(max(u, v) / _GRID) + _REACH
    return sorted({u, v, *(round(k * _GRID, 4) for k in range(lo, hi + 1))})


def _shapes(a, b):
    """Every orthogonal polyline of up to four legs from ``a`` to ``b`` whose
    bends lie on the 1.27 mm grid or on ``a``'s or ``b``'s own lines."""
    xs, ys = _lines(a[0], b[0]), _lines(a[1], b[1])
    yield [a, (b[0], a[1]), b]
    yield [a, (a[0], b[1]), b]
    for m in xs:
        yield [a, (m, a[1]), (m, b[1]), b]
    for m in ys:
        yield [a, (a[0], m), (b[0], m), b]
    for m1 in ys:
        for m2 in xs:
            yield [a, (a[0], m1), (m2, m1), (m2, b[1]), b]
    for m1 in xs:
        for m2 in ys:
            yield [a, (m1, a[1]), (m1, m2), (b[0], m2), b]


def _tidy(pts) -> list:
    out = [pts[0]]
    for p in pts[1:]:
        if _same(p, out[-1]):
            continue
        if len(out) >= 2 and _collinear(out[-2], out[-1], p):
            out[-1] = p
        else:
            out.append(p)
    return out


def _collinear(p, q, r) -> bool:
    return ((abs(p[0] - q[0]) < _EPS and abs(q[0] - r[0]) < _EPS)
            or (abs(p[1] - q[1]) < _EPS and abs(q[1] - r[1]) < _EPS))


def _leaves_outward(pts, end_index, axis) -> bool:
    """The leg at ``pts[end_index]`` (a pin tip) runs out of the pin along ``axis``."""
    tip = pts[end_index]
    nxt = pts[1] if end_index == 0 else pts[-2]
    d = (nxt[0] - tip[0], nxt[1] - tip[1])
    return abs(d[0] * axis[1] - d[1] * axis[0]) < _EPS and d[0] * axis[0] + d[1] * axis[1] > _EPS


def _cost(pts) -> float:
    return (sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) for p, q in pairwise(pts))
            + _BEND * (len(pts) - 2))


def _best_route(starts, ends, net, board, others):
    """The cheapest clean polyline from one of ``starts`` to one of ``ends``."""
    cands = []
    for a in starts:
        for b in ends:
            for shape in _shapes(a, b):
                pts = _tidy(shape)
                if len(pts) >= 2:
                    cands.append((_cost(pts), len(cands), pts, a, b))
    cands.sort(key=lambda c: (c[0], c[1]))
    memo: dict = {}
    for _c, _i, pts, a, b in cands:
        ax_a, ax_b = _axis_of(a, board), _axis_of(b, board)
        if ax_a is not None and not _leaves_outward(pts, 0, ax_a):
            continue
        if ax_b is not None and not _leaves_outward(pts, -1, ax_b):
            continue
        ends = (a, b)
        if all(_leg_memo(memo, p, q, net, ends, board, others)
               for p, q in pairwise(pts)):
            return pts
    return None


def _leg_memo(memo, p, q, net, ends, board, others) -> bool:
    k = (_key(p), _key(q), _key(ends[0]), _key(ends[1]))
    if k not in memo:
        # a new run touches a pin only where it ends: no own pin mid-leg either
        memo[k] = _leg_ok(p, q, net, ends, board, others, {_key(e) for e in ends})
    return memo[k]


class _Net:
    """One net's wires, split at every point something attaches to, as a graph."""

    def __init__(self, net, wires, board):
        self.net = net
        own = board.own_tips(net)
        stops = {_key(p) for w in wires for p in (w.a, w.b)} | own
        stops |= {_key(at) for at, n in board.glyphs if n == net}
        self.pieces = []                         # (a, b, wire index)
        for i, w in enumerate(wires):
            if not _ortho(w.a, w.b):
                self.pieces.append((w.a, w.b, i))
                continue
            cuts = sorted((s for s in stops if _interior(s, w.a, w.b)),
                          key=lambda s: abs(s[0] - w.a[0]) + abs(s[1] - w.a[1]))
            pts = [w.a, *cuts, w.b]
            self.pieces.extend((p, q, i) for p, q in pairwise(pts))
        self.degree: dict[tuple, int] = {}
        for a, b, _i in self.pieces:
            for p in (a, b):
                self.degree[_key(p)] = self.degree.get(_key(p), 0) + 1
        self.anchors = own | {_key(at) for at, n in board.glyphs if n == net}

    def run_of(self, j) -> list[int]:
        """Indices of the pieces chained with piece ``j`` through plain bends."""
        run, todo = {j}, [j]
        while todo:
            k = todo.pop()
            for p in self.pieces[k][:2]:
                kp = _key(p)
                if self.degree[kp] != 2 or kp in self.anchors:
                    continue
                for m, (c, d, _i) in enumerate(self.pieces):
                    if m not in run and (_key(c) == kp or _key(d) == kp):
                        run.add(m)
                        todo.append(m)
        return sorted(run)

    def ends_of(self, run) -> list:
        seen: dict[tuple, int] = {}
        pts = {}
        for m in run:
            for p in self.pieces[m][:2]:
                seen[_key(p)] = seen.get(_key(p), 0) + 1
                pts[_key(p)] = p
        return [pts[k] for k, n in seen.items() if n == 1]

    def side(self, end, run) -> list:
        """Grid points on the copper reached from the junction ``end`` without
        the ``run`` — where a new run may start instead of ``end``."""
        rest = [m for m in range(len(self.pieces)) if m not in set(run)]
        reach, todo, out = {_key(end)}, [_key(end)], []
        while todo:
            k = todo.pop()
            for m in rest:
                a, b, _i = self.pieces[m]
                if _key(a) == k or _key(b) == k:
                    for p in (a, b):
                        if _key(p) not in reach:
                            reach.add(_key(p))
                            todo.append(_key(p))
        for m in rest:
            a, b, _i = self.pieces[m]
            if _key(a) in reach and _ortho(a, b):
                out.extend(_grid_points(a, b))
        uniq = {_key(p): p for p in [end, *out]}
        return list(uniq.values())


def _grid_points(a, b) -> list:
    out = [a, b]
    i = 0 if abs(a[1] - b[1]) < _EPS else 1
    lo, hi = sorted((a[i], b[i]))
    k = int(lo / _GRID) + 1
    while k * _GRID < hi - _EPS:
        v = round(k * _GRID, 4)
        out.append((v, a[1]) if i == 0 else (a[0], v))
        k += 1
    return out


def _offending(a, b, board, moved) -> bool:
    """``a``-``b`` rakes a stub, reaches a moved part's pin from the body side, or
    is a drag's diagonal left on a moved part's pin."""
    if not _ortho(a, b):
        return any(board.tips.get(_key(p), ("",))[0] in moved for p in (a, b))
    return any((k in board.stub_tips and _rakes(a, b, k, u))
               or (ref in moved and _inward(a, b, k, u))
               for k, (ref, _pad, u) in board.tips.items())


def _offenders(res, board, moved) -> list[int]:
    """Index of every wire :func:`_offending` holds against."""
    return [i for i, w in enumerate(res.geometry.wires) if _offending(w.a, w.b, board, moved)]


def _plan(res, board, wire_index, pick=None):
    """The pieces of the wire's net to rip up — the run through its first piece
    ``pick`` accepts (any piece when ``None``) — and where a new run may start
    and end: ``(graph, run, starts, ends)``, or ``None``."""
    target = res.geometry.wires[wire_index]
    wires = [w for w in res.geometry.wires if w.net == target.net]
    g = _Net(target.net, wires, board)
    idx = next(i for i, w in enumerate(wires) if w is target)
    j = next((m for m, (a, b, i) in enumerate(g.pieces)
              if i == idx and (pick is None or pick(a, b))), None)
    if j is None:
        return None
    run = g.run_of(j)
    ends = g.ends_of(run)
    if len(ends) != 2:
        return None
    sides = []
    for e in ends:
        k = _key(e)
        if g.degree.get(k, 0) >= 3 and k not in g.anchors:
            sides.append(g.side(e, run))
        else:
            sides.append([e])
    return g, run, sides[0], sides[1]


def _apply(res, plan, route, net):
    g, run, _s, _e = plan
    wires = [w for w in res.geometry.wires if w.net == net]
    gone = set(run)
    by_wire: dict[int, list] = {}
    for m, (a, b, i) in enumerate(g.pieces):
        if m not in gone:
            by_wire.setdefault(i, []).append((a, b))
    template = wires[0]
    new = []
    for i, w in enumerate(wires):
        kept = by_wire.get(i, [])
        if len(kept) == 1 and {_key(kept[0][0]), _key(kept[0][1])} == {_key(w.a), _key(w.b)}:
            new.append(w)
            continue
        new.extend(replace(w, a=a, b=b) for a, b in _merge(kept))
    new.extend(replace(template, a=p, b=q) for p, q in pairwise(route))
    res.geometry.wires[:] = [w for w in res.geometry.wires if w.net != net] + new


def _merge(pieces) -> list:
    """Collinear touching pieces of one wire back into single segments."""
    out = [list(p) for p in pieces]
    merged = True
    while merged:
        merged = False
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                a, b = out[i]
                c, d = out[j]
                for p, q, r, s in ((a, b, c, d), (b, a, c, d), (a, b, d, c), (b, a, d, c)):
                    if _same(q, r) and _collinear(p, q, s):
                        out[i] = [p, s]
                        del out[j]
                        merged = True
                        break
                if merged:
                    break
            if merged:
                break
    return [tuple(p) for p in out]


def _ripped(plan, res, net) -> set:
    g, run, _s, _e = plan
    wires = [w for w in res.geometry.wires if w.net == net]
    return {id(wires[g.pieces[m][2]]) for m in run}


def _blocked_others(res, board, plan, net, extra_skip=()):
    skip = _ripped(plan, res, net) | set(extra_skip)
    others = [(w.a, w.b, w.net) for w in res.geometry.wires if id(w) not in skip]
    # the ripped wires' unaffected pieces still stand
    g, run, _s, _e = plan
    gone = set(run)
    wires = [w for w in res.geometry.wires if w.net == net]
    ripped_ids = _ripped(plan, res, net)
    for m, (a, b, i) in enumerate(g.pieces):
        if m not in gone and id(wires[i]) in ripped_ids:
            others.append((a, b, net))
    return others + list(board.power)


def _try_one(res, board, net, plan):
    if plan is None:
        return False
    route = _best_route(plan[2], plan[3], net, board, _blocked_others(res, board, plan, net))
    if route is None:
        return False
    _apply(res, plan, route, net)
    return True


def _partner_runs(res, board, moved, net, wi) -> list:
    """Wires of OTHER nets that end on a moved part's pin: each one's run is a
    candidate to rip up together with the offender's."""
    moved_tips = {k for k, (r, _p, _u) in board.tips.items() if r in moved}
    out = []
    for i, w in enumerate(res.geometry.wires):
        if i == wi or w.net == net or not _ortho(w.a, w.b):
            continue
        if _key(w.a) in moved_tips or _key(w.b) in moved_tips:
            out.append(i)
    return out


def _try_pair(res, board, moved, net, wi, plan) -> bool:
    if plan is None:
        return False
    for pi in _partner_runs(res, board, moved, net, wi):
        pnet = res.geometry.wires[pi].net
        pplan = _plan(res, board, pi)
        if pplan is None:
            continue
        both = _ripped(plan, res, net) | _ripped(pplan, res, pnet)
        for first, second in (((plan, net), (pplan, pnet)), ((pplan, pnet), (plan, net))):
            (p1, n1), (p2, n2) = first, second
            o1 = _blocked_others(res, board, p1, n1, both)
            o1 += _standing(p2, n2)
            r1 = _best_route(p1[2], p1[3], n1, board, o1)
            if r1 is None:
                continue
            o2 = _blocked_others(res, board, p2, n2, both) + _standing(p1, n1)
            o2 += [(p, q, n1) for p, q in pairwise(r1)]
            r2 = _best_route(p2[2], p2[3], n2, board, o2)
            if r2 is None:
                continue
            _apply(res, p1, r1, n1)
            # p2 was planned on the old wire list: still right, as n1 != n2
            # (_partner_runs takes other nets only) and _apply touches n1 only
            _apply(res, p2, r2, n2)
            return True
    return False


def _standing(plan, net) -> list:
    """The pieces of ``plan``'s ripped wires that are not in its run."""
    g, run, _s, _e = plan
    gone = set(run)
    ripped = {g.pieces[m][2] for m in run}
    return [(a, b, net) for m, (a, b, i) in enumerate(g.pieces)
            if m not in gone and i in ripped]


def reroute_stub_rakes(res, moved: list[str], net_pins=None) -> dict:
    """Redraw the runs a lock re-pose of ``moved`` left raking a pin stub or
    reaching a moved pin from its body side (see the module docstring). Returns
    ``{"rerouted": n, "left": n, "landed_on": [refs]}`` — ``left`` counts
    offenders with no clean route, which stay as they were. When a moved part's
    body or pins came to rest on another part's body (``landed_on``), nothing is
    redrawn: no route makes that sheet right, and its rakes keep the build
    refused as before (U1 dropped on Cvn / Cvp, 17 of the 25 grid refusals)."""
    report = {"rerouted": 0, "left": 0, "landed_on": []}
    if not moved:
        return report
    report["landed_on"] = _landed_on(res, moved)
    if report["landed_on"]:
        return report            # a part dropped on another: refuse as before
    failed: set = set()
    for _round in range(_ROUNDS * 4):
        board = _Board(res, net_pins)
        todo = [i for i in _offenders(res, board, moved)
                if _sig(res.geometry.wires[i]) not in failed]
        if not todo:
            break
        wi = todo[0]
        net = res.geometry.wires[wi].net
        plan = _plan(res, board, wi, lambda a, b, bd=board: _offending(a, b, bd, set(moved)))
        if _try_one(res, board, net, plan) or _try_pair(res, board, moved, net, wi, plan):
            report["rerouted"] += 1
        else:
            failed.add(_sig(res.geometry.wires[wi]))
    board = _Board(res, net_pins)
    report["left"] = len(_offenders(res, board, moved))
    return report


def _extent(part, catalog):
    """Body and pin tips of ``part`` as one bbox, or ``None`` if unresolvable."""
    from ..sch_gd._util import _lib_id
    from .geometry import body_world_bbox, pin_world_position
    try:
        x0, y0, x1, y1 = body_world_bbox(part, _lib_id(part), catalog)
        for pad in catalog.pin_numbers(_lib_id(part)):
            x, y = pin_world_position(part, str(pad), catalog)
            x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
    except (KeyError, ValueError, AttributeError, TypeError, IndexError):
        return None
    return x0, y0, x1, y1


def _landed_on(res, moved) -> list[str]:
    """Refs whose body overlaps a moved part's body-and-pins extent."""
    from ..sch_gd._util import _lib_id
    from .geometry import body_world_bbox
    out = []
    boxes = [b for b in (_extent(res.parts[r], res.catalog) for r in moved if r in res.parts) if b]
    for ref, part in res.parts.items():
        if ref in moved:
            continue
        try:
            bx0, by0, bx1, by1 = body_world_bbox(part, _lib_id(part), res.catalog)
        except (KeyError, ValueError, AttributeError, TypeError, IndexError):
            continue
        if any(bx0 < x1 and bx1 > x0 and by0 < y1 and by1 > y0 for x0, y0, x1, y1 in boxes):
            out.append(str(ref))
    return sorted(out)


def _sig(w) -> tuple:
    return (w.net, _key(w.a), _key(w.b))
