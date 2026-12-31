"""Rulers for a placement: its distance from written rules, its connection length and its crossings.
They know nothing of the placer's own cost. A board is ``{ref: (x, y, turn)}`` on a placer Problem."""

import math
from itertools import combinations, pairwise

SIDES = {"left": 0, "top": 1, "right": 2, "bottom": 3}
MET = 1e-9


def turned(x, y, degrees):
    a = math.radians(-degrees)
    return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)


def gap(a, b):
    return math.hypot(max(0, a[0] - b[2], b[0] - a[2]), max(0, a[1] - b[3], b[1] - a[3]))


class Board:
    def __init__(self, problem, poses, courtyards):
        self.problem, self.poses, self.courtyards = problem, poses, courtyards

    def pad_at(self, ref, pad):
        x, y, turn = self.poses[ref]
        dx, dy = turned(pad.x, pad.y, turn)
        return x + dx, y + dy

    def pads(self, ref, num=None, nets=None):
        return [
            self.pad_at(ref, p)
            for p in self.problem.by_ref[ref].pads
            if num in (None, p.num) and (nets is None or p.net in nets)
        ]

    def nets(self, ref, num=None):
        return {p.net for p in self.problem.by_ref[ref].pads if p.net and num in (None, p.num)}

    def box(self, ref):
        x, y, turn = self.poses[ref]
        x0, y0, x1, y1 = self.courtyards[ref]
        at = [turned(u, v, turn) for u in (x0, x1) for v in (y0, y1)]
        xs, ys = [p[0] for p in at], [p[1] for p in at]
        return x + min(xs), y + min(ys), x + max(xs), y + max(ys)


def near(board, rule):
    """The parts ``a`` have a pad within ``mm`` of the pin or part ``b``, ``count`` of them."""
    ref, _, num = rule["b"].partition(".")
    num, far = num or None, []
    for a in rule["a"]:
        shared = board.nets(a) & board.nets(ref, num)
        nets = {n for n in shared if "GND" not in n.upper()} or shared or None
        ours = board.pads(a, nets=nets) or board.pads(a)
        theirs = board.pads(ref, num, nets) or board.pads(ref, num)
        far.append(min(math.dist(u, v) for u in ours for v in theirs))
    return sorted(far)[rule.get("count", len(far)) - 1] - rule["mm"]


def apart(board, rule):
    """The courtyards of ``a`` keep ``mm`` from those of ``b``."""
    return rule["mm"] - min(gap(board.box(a), board.box(b)) for a in rule["a"] for b in rule["b"])


def edge(board, rule):
    """The parts are within 2.5 mm of their edge, or over it."""
    outline, worst = board.problem.rect, -math.inf
    for ref in rule["a"]:
        box = board.box(ref)
        off = [box[k] - outline[k] if k < 2 else outline[k] - box[k] for k in range(4)]
        worst = max(worst, min(off) if rule["edge"] == "any" else off[SIDES[rule["edge"]]])
    return worst - 2.5


def alike(board, rule):
    """The groups are copies of one layout, turned or not."""
    if len(rule["groups"][0]) == 1:
        return 0.0 if len({board.poses[g[0]][2] % 180 for g in rule["groups"]}) == 1 else 5.0

    def layout(group):
        x, y, turn = board.poses[group[0]]
        there = [board.poses[r] for r in group[1:]]
        return [(*turned(p[0] - x, p[1] - y, -turn), p[2] - turn) for p in there]

    first, *rest = map(layout, rule["groups"])
    worst = 0.0
    for other in rest:
        for a, b in zip(first, other, strict=True):
            worst = max(worst, math.dist(a[:2], b[:2]), 0 if (a[2] - b[2]) % 180 == 0 else 5)
    return worst - rule["mm"]


def flow(board, rule):
    """The parts follow one another along an axis, either way round."""
    boxes = [board.box(r) for r in rule["parts"]]
    at = [((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for b in boxes]
    axes = {"x": [0], "y": [1]}.get(rule["axis"], [0, 1])
    ways = [(k, s) for k in axes for s in (1, -1)]
    return min(sum(max(0, s * (a[k] - b[k])) for a, b in pairwise(at)) for k, s in ways) - 1.0


KINDS = {"near": near, "apart": apart, "edge": edge, "alike": alike, "flow": flow}


def tree(points):
    """The shortest tree over the points, as pairs of them."""
    done, left, out = points[:1], points[1:], []
    while left:
        ways = ((math.dist(u, v), i, j) for i, u in enumerate(left) for j, v in enumerate(done))
        _, i, j = min(ways)
        out.append((done[j], left[i]))
        done.append(left.pop(i))
    return out


def ratsnest(board):
    """``(net, end, end)`` for each connection but ground, which gets a plane."""
    by_ref, out = board.problem.by_ref, []
    for net, nodes in board.problem.nets().items():
        if "GND" not in net.upper():
            points = [board.pad_at(ref, by_ref[ref].pads[i]) for ref, i in nodes]
            out += [(net, a, b) for a, b in tree(points)]
    return out


def _side(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def crossing(one, two):
    (m, a, b), (n, c, d) = one, two
    return (
        m != n
        and _side(a, b, c) * _side(a, b, d) < -1e-6
        and _side(c, d, a) * _side(c, d, b) < -1e-6
    )


def named(rule):
    """The parts a rule is about."""
    b = rule.get("b", [])
    pins = [*rule.get("a", []), *([b] if isinstance(b, str) else b), *rule.get("parts", [])]
    return {p.partition(".")[0] for p in (*pins, *(r for g in rule.get("groups", []) for r in g))}


def score(board, rules):
    """Rules missed, by how many mm in all, the connections' length and their crossings. A rule
    about a part the spec does not have (a mounting hole) is left out."""
    parts = {p.ref for p in board.problem.parts}
    off = [(KINDS[r["kind"]](board, r), r) for r in rules if named(r) <= parts]
    lines = ratsnest(board)
    return {
        "rules": len(off),
        "missed": sum(mm > MET for mm, _ in off),
        "off_mm": round(sum(mm for mm, _ in off if mm > MET), 1),
        "length_mm": round(sum(math.dist(a, b) for _, a, b in lines), 1),
        "crossings": sum(crossing(a, b) for a, b in combinations(lines, 2)),
        "which": [f"{r['kind']} {sorted(named(r))}: {mm:.1f} mm" for mm, r in off if mm > MET],
    }
