"""The search for the cheapest arrangement of one connected set of nodes.

A hill climb over the columns, the orders and the options of the nodes, started again from
kicked copies of the best drawing so far. The random numbers have a fixed seed, and the effort
is counted in evaluated drawings: the same nodes always give the same drawing. The clock can
only stop the search with :class:`OutOfTime`; it never changes the result.
"""

from __future__ import annotations

import itertools
import random
import time

from .facing import astray, partners, turned_back, ways_to_face
from .moves import as_partner, moves
from .pairs import mirrored
from .shapes import stacked
from .solver import NEG, Solver
from .start import initial

LARGE = 30  # elements of one component up to which the whole budget is spent
KICKS = 120
HOPE = 1500  # a header in another place that costs so much more is not worth a climb
CROSSED = 4  # so many crossings, and the headers are tried in other places
EPS = 1e-6


class OutOfTime(RuntimeError):
    """The wall clock ran out before the search was done."""


def improve(sv: Solver, max_evals, deadline=None, start=None):
    """The best solution found. ``deadline`` is a :func:`time.monotonic` value. The search goes
    on from ``start``, ``({node: column}, {node: options})``, which may hold other nodes too."""
    return _Search(sv, max_evals, deadline, start).run()


def _columns(vals):
    """The columns a node may move to: a new one at either end, those there are, and a new one
    between two."""
    return [vals[0] - 1, *vals, vals[-1] + 1, *[(a + b) / 2 for a, b in itertools.pairwise(vals)]]


class _Search:
    def __init__(self, sv, max_evals, deadline, start=None):
        self.sv, self.deadline, self.again = sv, deadline, start is not None
        self.lay, self.opt = initial(sv)
        if start:
            self.lay = {n: start[0].get(n, v) for n, v in self.lay.items()}
            self.opt = {n: start[1].get(n, o) for n, o in self.opt.items()}
        self.best = sv.solve(self.lay, self.opt)
        # keeps the time of a big sheet in hand
        self.max_evals = round(max_evals * min(1, (LARGE / max(1, len(self.best.els))) ** 2))
        self.known = {}  # state -> cost: a climb asks for the same neighbours again and again
        self.top = None

    def run(self):
        self._descend(self.max_evals)
        self.top = (self.best, self.lay, self.opt)
        if not self.again:
            self._known_figures()
        self._kicks()
        if self.top[0].cross:  # last: does the order of a header's pins undo a crossing?
            self._partner_orders()
        self._face()
        return self.top[0]

    def _known_figures(self):
        """Climb from the arrangements that certain circuits are always drawn in."""
        sv, m = self.sv, self.sv.m
        if sv.facing and (seed := mirrored(m, sv.facing, sv.names)):
            opt = {n: {**o, **seed[1].get(n, {})} for n, o in initial(sv)[1].items()}
            self._from(seed[0], opt, self.max_evals, 0)
        for pair in m.pairs:  # the two like amplifiers one over the other
            if set(pair[:3]) <= set(sv.names):
                self._from(*stacked(m, pair, *initial(sv)), None, 0)

    def _from(self, lay, opt, limit, margin):
        """Climb from another start; keep the result when it is better than the best by more
        than ``margin``. Without a ``limit`` the climb gets half of the budget."""
        self.lay, self.opt = lay, opt
        self.best = self.sv.solve(lay, opt)
        self._descend(self.sv.evals + self.max_evals // 2 if limit is None else limit)
        if self.best.cost < self.top[0].cost - margin:
            self.top = (self.best, self.lay, self.opt)

    def _attempt(self, lay, opt, hint=None):
        """Take the neighbour when it is cheaper."""
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise OutOfTime
        k = self.sv.state(lay, opt, hint)
        if self.known.get(k, NEG) >= self.best.cost - EPS:
            self.sv.evals += 1
            return False
        s = self.sv.solve(lay, opt, hint)
        self.known[k] = s.cost
        if s.cost < self.best.cost - EPS:
            self.best, self.lay, self.opt = s, lay, opt
            return True
        return False

    def _swap_one(self):
        """Swap two neighbours inside one column, on the full routed cost."""
        best = self.best
        hint = {j: [best.key[i] for i in ly] for j, ly in enumerate(best.order)}
        for j, ks in hint.items():
            for a, (p, q) in enumerate(itertools.pairwise(ks)):
                if p[0] == q[0]:
                    continue
                if p[0][0] == "|" or q[0][0] == "|":
                    row = [*ks[:a], q, p, *ks[a + 2 :]]
                else:  # swap two whole nodes
                    pair = [k for k in ks if k[0] == q[0]] + [k for k in ks if k[0] == p[0]]
                    i0 = min(ks.index(k) for k in pair)
                    rest = [k for k in ks[i0:] if k not in pair]
                    row = [*ks[:i0], *pair, *rest]
                if self._attempt(self.lay, self.opt, {**hint, j: row}):
                    return True
        return False

    def _orders(self):
        got = False
        while self.sv.evals < self.max_evals and self._swap_one():
            got = True
        return got

    def _descend(self, limit):
        """Climb until nothing helps, for at most six rounds or ``limit`` evaluations."""
        for _round in range(6):
            got = self._orders()
            for change in (self._options, self._moves, self._exchanges):
                more = change(limit)
                if more is None:
                    return
                got |= more
            if not got:
                return

    def _options(self, limit):
        got = False
        for n in self.sv.names:
            if self.sv.evals > limit:
                return None
            for o in list(moves(self.sv, n, self.opt[n])):
                got |= self._attempt(self.lay, {**self.opt, n: o})
        return got

    def _moves(self, limit):
        got = False
        for n in self.sv.names:
            if self.sv.evals > limit:
                return None
            for v in _columns(sorted(set(self.lay.values()))):
                if v != self.lay[n]:
                    got |= self._attempt({**self.lay, n: v}, self.opt)
        return got

    def _exchanges(self, limit):
        got = False
        for a, b in itertools.combinations(self.sv.names, 2):
            if self.sv.evals > limit:
                return None
            if self.lay[a] != self.lay[b]:
                got |= self._attempt({**self.lay, a: self.lay[b], b: self.lay[a]}, self.opt)
        return got

    def _kicks(self):
        """Move a few nodes of the best drawing at random and climb again."""
        sv, rng = self.sv, random.Random(1)
        for _try in range(KICKS if len(sv.names) > 2 else 0):
            if sv.evals >= self.max_evals:
                return
            _best, lay, opt = self.top
            vals, lay, opt = sorted(set(lay.values())), dict(lay), dict(opt)
            for n in rng.sample(sv.names, min(len(sv.names), rng.choice((2, 2, 3, 4)))):
                if rng.random() < 0.3:
                    mv = list(moves(sv, n, self.top[2][n]))
                    if mv:
                        opt[n] = rng.choice(mv)
                else:
                    lo, *mid = _columns(vals)
                    hi = mid.pop(len(vals))
                    lay[n] = rng.choice([lo, hi, *mid]) + rng.choice((0, 0.01, -0.01))
            limit = min(self.max_evals, sv.evals + 1 + max(300, self.max_evals // 12))
            self._from(lay, opt, limit, EPS)

    def _face(self):
        """Headers whose wires go round something, or cross: beside their partner, facing it."""
        sv, m = self.sv, self.sv.m
        best, _lay, opt = self.top
        sv.most = best.cross * 6 // 5  # a few more do not matter where many wires cross
        back = turned_back(sv, best, opt)
        if best.cross < CROSSED and not back:
            return
        best.cost += back
        sv.fronts, self.known = True, {}
        sv.labs = {(n, k) for n, o in opt.items() for k in o.get("lab", ())}
        bundles = partners(m, sv.names)
        spare, end = self.max_evals // max(10, 3 * len(bundles)), sv.evals + self.max_evals // 2
        self.max_evals = sv.evals + spare
        self._from(self.top[1], self.top[2], self.max_evals, EPS)
        tried = set()  # the cost of a way tells it from the others
        for _round in range(2):
            before = self.top[0].cost
            for bundle in bundles:
                best, lay, opt = self.top
                if best.cross >= CROSSED or astray(m, best, opt, bundle):
                    self._turn_to(ways_to_face(m, lay, opt, bundle), spare, end, tried)
            if self.top[0].cost >= before - EPS:
                break

    def _turn_to(self, choices, spare, end, tried):
        """Climb from each of these ways to stand, the cheapest first."""
        sv = self.sv
        for ways in choices:
            found = {round(sv.solve(*way).cost, 3): way for way in ways}
            for cost, way in sorted(found.items(), key=lambda t: t[0]):
                if cost > self.top[0].cost + HOPE or sv.evals >= end:
                    break
                if cost not in tried:
                    tried.add(cost)
                    self.max_evals = sv.evals + spare
                    self._from(*way, self.max_evals, EPS)

    def _partner_orders(self):
        sv = self.sv
        for r in [r for r in sv.names if "plan" in self.top[2][r]]:
            chosen = self.top[2]

            def pose_of(q, chosen=chosen):
                return chosen.get(q, {}).get("mir"), chosen.get(q, {}).get("plan")

            for q in list(as_partner(sv.m, r, chosen[r]["plan"], pose_of)):
                _best, lay, opt = self.top
                limit = sv.evals + 1 + self.max_evals // 10
                self._from(lay, {**opt, r: {**opt[r], "plan": q}}, limit, EPS)
