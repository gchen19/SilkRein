"""The search for the cheapest arrangement of one connected set of nodes.

A hill climb over the columns, the orders and the options of the nodes, started again from
kicked copies of the best drawing so far. The random numbers have a fixed seed, and the effort
is counted in evaluated drawings: the same nodes always give the same drawing. The clock, and a
caller who asks for the sheet now, can only end the search (:class:`Stop`): it then hands out the
best arrangement it has, and the report says so.
"""

from __future__ import annotations

import itertools
import random
import time
from collections.abc import Callable
from copy import copy

from .at_pin import pin_groups
from .channels import repeated
from .cost import inward, made_up
from .facing import (
    astray,
    back_price,
    faces_away,
    partners,
    turned_back,
    ways_to_face,
    ways_to_turn,
    ways_to_unwind,
    wound,
)
from .ladder import in_line
from .likeness import Alike
from .moves import as_partner, moves
from .pairs import mirrored
from .shapes import stacked
from .solver import NEG, Solver
from .start import initial

WISH = 12  # this fraction of the effort so far goes into what is drawn alike
LARGE = 30  # elements of one component up to which the whole budget is spent
KICKS = 120
HOPE = 1500  # a header in another place that costs so much more is not worth a climb
CROSSED = 4  # so many crossings, and the headers are tried in other places
EPS = 1e-6
# shares of the effort for the two searches after a sheet with a name that KiCad made up
ONWARD, ANEW = 0.25, 0.5


FLOOR = 50  # this fraction of the effort every search gets, however late it starts
ASK_EVERY = 0.2  # seconds between two looks for a request to stop
GRACE = 20.0  # seconds a search goes on after a request when its sheet does not pass the checks
WHOLE = 45.0  # seconds from the request to the end of the second finishing, or there is no second
WORTH = 2.0  # less than this is no time to go on in

DEADLINE = "deadline"
REQUESTED = "stop_requested"


class SettledError(Exception):
    """Not a fault: ``got``, the drawing made when the caller asked for one, is the last. The
    caller has accepted it, or there is no time to better it."""

    def __init__(self, got):
        super().__init__("this drawing is the last")
        self.got = got


class Stop:
    """Whether to end early: at ``deadline``, a :func:`time.monotonic` value, or once ``asked()``
    is true. ``why`` says what ended a search (``DEADLINE``, ``REQUESTED``), and is empty as long
    as none was ended.

    With a ``trial`` a request does not end the search at once. ``trial(start)`` finishes the
    sheet from the arrangement ``start`` and returns ``(sheet or the error, good?)``. When it is no
    good the search goes on where it was, for :data:`GRACE` seconds at most, and only when another
    finishing that takes as long would be done :data:`WHOLE` seconds after the request."""

    def __init__(self, deadline: float | None = None, asked: Callable[[], bool] | None = None):
        self.deadline, self.asked, self.why = deadline, asked, ""
        self.trial: Callable | None = None
        self._next, self._ends_as = float("-inf"), DEADLINE
        self._since = 0.0  # when the request was seen

    def __call__(self) -> bool:
        if self.why:
            return True
        now = time.monotonic()
        if self.asked is not None and now >= self._next:
            self._next = now + ASK_EVERY
            if self.asked():
                self.why, self._since = REQUESTED, now
        return self.late()

    def late(self) -> bool:
        """Has the search ended, or its deadline passed? A request is not looked for."""
        if not self.why and self.deadline is not None and time.monotonic() > self.deadline:
            self.why = self._ends_as
        return bool(self.why)

    def ended(self) -> Stop:
        """One that has ended already, for the same reason."""
        out = Stop(self.deadline)
        out.why = self.why
        return out

    def goes_on(self, start) -> bool:
        """A search was told to end: may it go on, because the sheet as it is now is no good?
        Raises :class:`SettledError` with a good one, and with a bad one when no time is left (or
        the error there was instead of one)."""
        if self.why != REQUESTED or self.trial is None:
            return False
        trial, self.trial = self.trial, None
        begun = time.monotonic()
        got, good = trial(start)
        now = time.monotonic()
        room = self._since + WHOLE - now - (now - begun)
        if good or room < WORTH:
            raise got if isinstance(got, Exception) else SettledError(got)
        end = now + min(GRACE, room)
        self.deadline = end if self.deadline is None else min(end, self.deadline)
        self.asked, self.why, self._ends_as = None, "", REQUESTED
        return True


class _EndedError(Exception):
    """The search was told to end."""


def improve(sv: Solver, max_evals, stop: Stop | None = None, start=None):
    """The best solution found, by the time ``stop`` ends the search if it does. The search goes
    on from ``start``, ``({node: column}, {node: options})``, which may hold other nodes too.

    A signal that only KiCad named stays a wire (O7), but the way to the best sheet of wires can
    lead over such a name. So in the first search the name is cheap (``sv.lenient``). A sheet
    without one has the same price either way and is the result. In one that kept a name wires take
    its place, and two shorter searches pay the full price: one goes on from there, one begins anew.
    The cheapest of the three is kept.

    The name of an output stands behind its driver (#1217), and that has its price only once a sheet
    is found that has it elsewhere: neither could pass the other in the first search. Then a shorter
    search goes on from there."""
    stop, sv.outward = stop or Stop(), False
    try:
        found = _by_wires(sv, max_evals, stop, start)
    finally:
        sv.outward = True
    if not inward(sv, found.at):
        return found
    done = sv.evals
    sv.afresh()
    best = redo(sv, start_of(found))
    if not stop.why:
        more = _Search(sv, round(max_evals * ONWARD), stop, start_of(best)[:2], best).run()
        done += sv.evals
        sv.afresh()
        more = redo(sv, start_of(more))
        best = more if more.cost < best.cost - EPS else best
    sv.evals += done
    return best


def _by_wires(sv, max_evals, stop, start):
    """The best solution at the price that the names of outputs have now."""
    sv.lenient = True
    try:
        found = _Search(sv, max_evals, stop, start).run()
    finally:
        sv.lenient = False
    if not _made_up_names(found.opt):
        return _apart(sv, found)
    done = sv.evals
    sv.afresh()
    best = wired = _with_wires(sv, found)
    for share, begin in ((ONWARD, (wired.at, wired.opt)), (ANEW, start)):
        if stop.why:
            break
        more = _Search(sv, round(max_evals * share), stop, begin, best).run()
        done += sv.evals
        sv.afresh()
        more = redo(sv, start_of(more))
        if more.cost < best.cost - EPS:
            best = more
    sv.evals += done
    return best


def _with_wires(sv, s):
    """The solution with a wire for every name that KiCad made up, at the full price: in the order
    it had, or in the one the solver finds when that costs less."""
    at, opt, order = start_of(s)
    wires = {
        n: {**o, "lab": tuple(k for k in o["lab"] if not made_up(k))} if "lab" in o else o
        for n, o in opt.items()
    }
    lenient, sv.lenient = sv.lenient, False
    out = [redo(sv, (at, wires, hint)) for hint in (order, None)]
    sv.lenient = lenient
    return min(out, key=lambda s: s.cost)


def _made_up_names(opt):
    """Does a node of these options take a net by a name that KiCad made up?"""
    return any(made_up(k) for o in opt.values() for k in o.get("lab", ()))


def start_of(s):
    """What :meth:`.solver.Solver.solve` needs to arrive at this solution again."""
    return s.at, s.opt, {j: [s.key[i] for i in column] for j, column in enumerate(s.order)}


def redo(sv, start):
    """The solution at ``start``, priced like one whose search ended there, and its wires apart."""
    sv.apart = True
    try:
        return _with_backs(sv, sv.solve(*start))
    finally:
        sv.apart = False


def _apart(sv, s):
    """The solution without two wires on one row, if another order of its tracks does that."""
    better = redo(sv, start_of(s)) if s.clash else s
    return better if better.cost < s.cost - EPS else s


def _with_backs(sv, s):
    """The solution with the price of headers that turn their back, which only the last step of
    the search adds: a search that ended before it is compared with whole ones."""
    if not sv.fronts:
        sv.most = _bearable(s.cross)
        s.cost += turned_back(sv, s, s.opt)
    if not sv.backs:
        s.cost += back_price(sv, s, s.opt)
    return s


def _bearable(cross):
    """So many crossings a turned header may leave: a few more do not matter where many wires
    cross."""
    return cross * 6 // 5


def _columns(vals):
    """The columns a node may move to: a new one at either end, those there are, and a new one
    between two."""
    return [vals[0] - 1, *vals, vals[-1] + 1, *[(a + b) / 2 for a, b in itertools.pairwise(vals)]]


def wishes(sv):
    """What a reader expects of this circuit besides a short drawing."""
    names = set(sv.names)
    like = [w for w in map(Alike, sv.m.figures) if w.nodes <= names]
    done = {n for w in like for n in w.nodes}
    return like + [w for w in pin_groups(sv) if not done & set(w.nodes)]


class _Search:
    def __init__(self, sv, max_evals, stop, start=None, rival=None):
        self.sv, self.stop, self.again = sv, stop, start is not None
        self.rival = rival  # what an earlier search found
        self.lay, self.opt = initial(sv)
        if start:
            self.lay = {n: start[0].get(n, v) for n, v in self.lay.items()}
            self.opt = {n: start[1].get(n, o) for n, o in self.opt.items()}
        self.best = sv.solve(self.lay, self.opt)
        # keeps the time of a big sheet in hand
        self.max_evals = round(max_evals * min(1, (LARGE / max(1, len(self.best.els))) ** 2))
        self.known = {}  # state -> cost: a climb asks for the same neighbours again and again
        self.top = None
        self.held = None  # the best arrangement, while a climb tries out a wish
        self.front = None  # the best with the price of the headers that turn their back

    def run(self):
        """The best arrangement of the whole search, or of what was done of it when it ended."""
        try:
            return self._run()
        except _EndedError:
            return _with_backs(self.sv, self._so_far())

    def _so_far(self):
        if self.held is not None:
            return self.held[0]
        if self.top is None or self.best.cost < self.top[0].cost - EPS:
            return self.best
        return self.top[0]

    def _now(self):
        """What the sheet would be drawn from if the search ended here."""
        s = self._so_far()
        if self.sv.lenient:
            s = _with_wires(self.sv, s)
        if self.rival and self.rival.cost < s.cost:
            s = self.rival
        return start_of(s)

    def _run(self):
        self._descend(self.max_evals)
        self.top = (self.best, self.lay, self.opt)
        self._note_front()
        if not self.again:
            self._known_figures()
        self._kicks()
        self._wishes()
        if self.top[0].cross:  # last: does the order of a header's pins undo a crossing?
            self._partner_orders()
        self._face()
        self._about()
        self._unwind()
        self._from_front()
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
        for taps in m.ladders:
            if set(taps) <= {k for n in sv.names for k in getattr(m.nodes[n], "nets", ())}:
                self._from(*in_line(m, taps, *initial(sv)), None, 0)
        for group in m.channels:
            if {n for c in group for n in c.nodes} <= set(sv.names):
                _best, lay, opt = self.top
                for start in list(repeated(m, group, lay, opt)):
                    self._from(*start, sv.evals + 1 + self.max_evals // 8, 0)

    def _wishes(self):
        """Draw like channels alike, and small groups at their pin, where that costs no crossing:
        a short climb for each wish that the best arrangement leaves open."""
        sv, m = self.sv, self.sv.m
        open_ = [w for w in wishes(sv) if w.miss(m, self.top[0]) and w.worth(m, self.top[0])]
        spare = sv.evals // (WISH * max(1, len(open_)))
        for wish in open_:
            old, budget = self.top, self.max_evals
            sv.wishes, self.known = [*sv.wishes, wish], {}
            starts = [(sv.solve(*way).cost, i, way) for i, way in
                      enumerate(wish.starts(m, *old[1:]))]  # fmt: skip
            self.top, self.held = None, old
            for _cost, _i, way in sorted(starts, key=lambda t: t[:2])[:2]:
                self.max_evals = sv.evals + spare // min(2, len(starts))
                self.lay, self.opt = way
                self.best = sv.solve(*way)
                self._descend(self.max_evals)
                if self.top is None or self.best.cost < self.top[0].cost - EPS:
                    self.top = (self.best, self.lay, self.opt)
            self.max_evals, self.held = budget, None
            new = self.top
            if new is None or any(w.miss(m, new[0]) for w in sv.wishes) \
                    or new[0].cross > old[0].cross \
                    or new[0].cost > old[0].cost + wish.worth(m, old[0]):
                self.top, self.known = old, {}
                sv.wishes = sv.wishes[:-1]

    def _from(self, lay, opt, limit, margin):
        """Climb from another start; keep the result when it is better than the best by more
        than ``margin``. Without a ``limit`` the climb gets half of the budget."""
        self.lay, self.opt = lay, opt
        self.best = self.sv.solve(lay, opt)
        self._descend(self.sv.evals + self.max_evals // 2 if limit is None else limit)
        self._note_front()
        if self.best.cost < self.top[0].cost - margin:
            self.top = (self.best, self.lay, self.opt)

    def _attempt(self, lay, opt, hint=None):
        """Take the neighbour when it is cheaper."""
        if self.sv.evals > self.max_evals // FLOOR and self.stop() \
                and not self.stop.goes_on(self._now()):
            raise _EndedError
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
        sv.most = _bearable(best.cross)
        back = turned_back(sv, best, opt)
        if best.cross < CROSSED and not back:
            return
        best.cost += back
        self._no_new_names()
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

    def _no_new_names(self):
        """From here on wires round a header cost extra, and no further name hides one."""
        self.sv.fronts, self.known = True, {}
        self.sv.labs = {(n, k) for n, o in self.top[2].items() for k in o.get("lab", ())}

    def _about(self):
        """Headers that still face away from their circuit (O14): on either side, facing it."""
        sv, m = self.sv, self.sv.m
        best, _lay, opt = self.top
        back = back_price(sv, best, opt)
        if not back:
            return
        if not sv.fronts:
            sv.most = _bearable(best.cross)
            best.cost += turned_back(sv, best, opt)
            self._no_new_names()
        best.cost += back
        sv.backs, self.known, tried = True, {}, set()
        most = max(self.max_evals, sv.evals)
        spare, end = most // 10, sv.evals + most // 2
        self.max_evals = sv.evals + spare
        self._from(self.top[1], self.top[2], self.max_evals, EPS)
        for h in [n for n in sv.names if n in m.conn and n not in m.turn]:
            best, lay, opt = self.top
            if faces_away(sv, best, opt, h):
                self._turn_to([ways_to_turn(sv, lay, opt, h)], spare, end, tried)

    def _unwind(self):
        """Wires that still go round their own header: the part each leads to in front of it. The
        way there changes the column of the part and the order of the pins in one step, and a header
        with a part in every line has no partner for :meth:`_face`. Only what leaves fewer such
        wires counts: another arrangement that is a little cheaper is not what this looks for."""
        sv, tried, most = self.sv, set(), max(self.max_evals, self.sv.evals)
        spare, end = most // 10, sv.evals + most // 4
        for h in [n for n in sv.names if sv.fronts and n in sv.m.conn and n not in sv.m.turn]:
            old = self.top
            self._turn_to([ways_to_unwind(sv, *old, h)], spare, end, tried)
            if wound(sv, self.top[0], self.top[2]) >= wound(sv, old[0], old[2]):
                self.top = old

    def _note_front(self):
        """Keep the end of this climb if it is the best so far with the price of its headers that
        turn their back, which the climbs themselves do not know."""
        sv = self.sv
        if not sv.fronts:
            s = copy(self.best)
            sv.most = _bearable(s.cross)
            s.cost += turned_back(sv, s, self.opt) + back_price(sv, s, self.opt)
            if self.front is None or s.cost < self.front[0].cost - EPS:
                self.front = (s, self.lay, self.opt)

    def _from_front(self):
        """Headers cost extra now: climb from the arrangement that was best with that price too."""
        sv, (_best, lay, opt) = self.sv, self.front
        if sv.fronts and opt is not self.top[2]:
            sv.backs, self.known = True, {}
            sv.labs = {(n, k) for n, o in opt.items() for k in o.get("lab", ())}
            self.max_evals = sv.evals + max(self.max_evals, sv.evals) // 10
            self._from(lay, opt, self.max_evals, EPS)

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
        for r in [r for r in sv.names if "plan" in self.top[2][r] and r not in sv.m.settled]:
            chosen = self.top[2]

            def pose_of(q, chosen=chosen):
                return chosen.get(q, {}).get("mir"), chosen.get(q, {}).get("plan")

            for q in list(as_partner(sv.m, r, chosen[r]["plan"], pose_of)):
                _best, lay, opt = self.top
                limit = sv.evals + 1 + self.max_evals // 10
                self._from(lay, {**opt, r: {**opt[r], "plan": q}}, limit, EPS)
