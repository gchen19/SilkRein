"""One spec to one drawing: read, model, search, paint, and check the result."""

from __future__ import annotations

import copy
import functools
import itertools
import math
from collections import defaultdict

from .align import align, over_wire
from .board_names import name_board_nets
from .box import box_id
from .builder import Builder
from .buses import draw_buses
from .captions import captions, crowded, text_fault_list, text_faults
from .clock import OutOfTimeError
from .connectivity import netcheck
from .cost import track_spread
from .counts import metrics
from .header_names import name_pins
from .loops import drop_idle, idle_nets
from .model import Model
from .net_names import name_author_nets
from .notes import notes
from .oscillator_near import draw_near
from .paint import draw_bank, draw_solution, tidy
from .rails import rails
from .regions import regions
from .scene import Scene
from .search import DEADLINE, REQUESTED, SettledError, Stop, improve, start_of
from .shapes import half_bridges
from .sheet import Drawing
from .solver import Solver
from .split_nets import name_halves
from .underside import place_under

FATAL = ("body_overlap", "wire_on_foreign_pin", "unplaced")  # never handed out
HARD = (*FATAL, "wire_through_body")
TRIES = 5
ROOMIER = 2  # of these, how many may go to a right drawing whose texts collide
MAX_EVALS = 14000
GAP = 5  # grid steps between two groups
BANK = 10  # a capacitor of the rail bank reaches so far from the middle line, its symbols included


class NoDrawing(RuntimeError):
    """The layout gives up on a spec; the message says why."""


def lay_out(reading, source, max_evals=MAX_EVALS, stop=None, accept=None):
    """``(drawing, model, trace)``: draw, check the drawing against the spec, and join by name only
    the nets that came out wrong. A right drawing with a text on something is drawn again with
    more room, and the better one is kept. Raises :class:`NoDrawing` when no try gives the circuit
    of the spec. Once ``stop`` (:class:`.search.Stop`) ends the search, the best arrangement so far
    is finished and checked like any other, and a try after it is a short one. With ``accept`` a
    request to stop first asks ``accept((drawing, model, trace))`` about that drawing, and the
    search goes on for a while when the answer is no."""
    stop = stop or Stop()
    tries = _Tries(reading, source, max_evals, stop)
    if accept is not None:
        stop.trial = functools.partial(_trial, tries, accept)
    try:
        return tries.run()
    except SettledError as e:
        return e.got


def _trial(tries, accept, start):
    """``(the sheet as it would be handed over now, or why there is none, is it good?)``."""
    try:
        got = tries.now(start)
    except NoDrawing as e:
        return e, False
    return got, bool(accept(got))


class _Tries:
    """The tries of one sheet: what the next one does differently, and how each came out."""

    def __init__(self, reading, source, max_evals, stop):
        self.reading, self.source, self.max_evals, self.stop = reading, source, max_evals, stop
        self.trace = {"evals": 0, "raised": []}
        self.cut, self.wide, self.plain, self.apart, self.tried = set(), 0, set(), set(), []
        self.roomy, self.again = set(), 0  # chips whose name gets its own room; how often tried
        self.before = None  # the text faults of the last right drawing
        self.step, self.done = 0, []  # done: the starts of the groups this try has searched

    def now(self, start):
        """The result if every search ended here, the one of the current group at ``start``."""
        end = _Tries(self.reading, self.source, self.max_evals, self.stop.ended())
        end.trace = {**self.trace, "raised": list(self.trace["raised"])}
        end.cut, end.plain, end.apart = set(self.cut), set(self.plain), set(self.apart)
        end.wide, end.tried, end.step = self.wide, list(self.tried), self.step
        end.roomy, end.again, end.before = set(self.roomy), self.again, self.before
        return end.run([*self.done, start])

    def run(self, starts=()):
        """Draw until a drawing is right; the first try takes the arrangements of ``starts``."""
        for step in range(self.step, TRIES):
            self.step, self.done = step, []
            try:
                drawn = self._one(starts)
            except OutOfTimeError:
                if not self.again:
                    raise
                self.stop.late()  # the right drawing there is stays
                break
            starts = ()
            if drawn is None and self.again:  # the same try would fail the same way
                break
            if drawn is None:
                continue
            bad, faults, d, m = drawn
            right = not bad and not any(faults.get(k) for k in FATAL)
            if right or self.again:  # from the first right one on, the texts are all that is wrong
                if not self._roomier(right, faults, d):
                    break
                starts = self.done if self.stop.why else ()  # no time to search: the same places
            elif not self._change(bad, faults, m):
                break
        return self._best()

    def _roomier(self, right, faults, d):
        """Give the texts of a right drawing more room in the next try. False when they need none,
        when more room did nothing to the same faults or was given often enough, and after a
        request to stop, which wants the sheet soon."""
        left = text_fault_list(faults)
        healed = right and not text_faults(faults)
        if healed or (right and left == self.before) or self.again == ROOMIER \
                or (self.stop.late() and self.stop.why == REQUESTED):
            return False
        self.again, self.wide = self.again + 1, self.wide + 2
        if right:
            self.before, self.roomy = left, self.roomy | crowded(d)
        return True

    def _one(self, starts):
        """One try: ``(wrong nets, faults, drawing, model)``, or ``None`` when it raised."""
        effort = self.max_evals if not self.step else self.max_evals // 3
        try:
            d, m, said = _draw(self.reading, self.source, effort, self.stop, self.cut, self.wide,
                               self.plain, self.apart, self.roomy, starts, self.done)  # fmt: skip
        except (ValueError, LookupError, ArithmeticError, StopIteration) as e:
            self.trace["raised"].append(f"{type(e).__name__}: {e}")
            if self.wide and not self.again:  # more room did not help: join the buses by name
                buses = Model(self.source, self.reading).buses
                self.cut |= {n for nets in buses.values() for n in nets}
            self.wide = 2
            return None
        bad, faults = netcheck(d), metrics(d)
        self.trace["evals"] += said["evals"]
        self.tried.append((_rank(bad, faults, self.cut, self.step), d, m, said))
        return bad, faults, d, m

    def _change(self, bad, faults, m):
        """Change what the next try does. False when it would be the last one again."""
        if self.step == 0:
            self.wide = 2  # first give the channels more room
            return True
        more = {n for n in bad if m.c(n) != "G"}
        more |= {n for n, _q in faults.get("wire_on_foreign_pin", ())}
        before = (set(self.cut), set(self.plain), set(self.apart))
        symbols = {n for n in bad if m.c(n) != "S" and n not in m.lane}  # a cut does not help them
        if more <= self.cut | symbols:  # it would be this one again: no rail for these nets,
            self.apart |= symbols & self.plain  # and then a symbol at each single pin
            self.plain |= bad
        self.cut |= more
        return (self.cut, self.plain, self.apart) != before

    def _best(self):
        if not self.tried:
            raise NoDrawing(_late(self.stop) + self.trace["raised"][-1])
        rank, d, m, said = min(self.tried, key=lambda t: t[0])
        faults = metrics(d)
        if rank[0] or any(faults.get(k) for k in FATAL):
            raise NoDrawing(_late(self.stop) + _fault(netcheck(d), faults))
        return d, m, {**said, **self.trace, "steps": rank[-1], "cut_short": self.stop.why}


def _late(stop):
    if not stop.why:
        return ""
    return "the time ran out; " if stop.why == DEADLINE else "it was asked to stop; "


def _rank(bad, faults, cut, step):
    """Sort key of a try: wrong nets, hard faults, wires turned into names, then what a reader
    stumbles over (a text on something counts as three crossings), then the earlier one."""
    hard = sum(len(faults.get(k, ())) for k in HARD)
    soft = 3 * text_faults(faults) + len(faults.get("crossing", ()))
    return len(bad), hard, len(cut), soft, step


def _fault(bad, faults):
    said = [f"nets {', '.join(sorted(bad))} came out wrong"] if bad else []
    return "; ".join(said + [f"{k.replace('_', ' ')} {faults[k]}" for k in FATAL if faults.get(k)])


def _components(m, b):
    """The nodes in groups that no drawn net joins."""
    sv = Solver(m, b, [])
    nets = {n: sv.node_nets(n) for n in m.nodes}
    seen, out = set(), []
    for n in m.nodes:
        if n in seen:
            continue
        comp, todo = [], [n]
        seen.add(n)
        while todo:
            q = todo.pop()
            comp.append(q)
            for k in m.nodes:
                if k not in seen and (
                    nets[k] & nets[q] or m.beside.get(k) == q or m.beside.get(q) == k
                ):
                    seen.add(k)
                    todo.append(k)
        out.append([k for k in m.nodes if k in set(comp)])
    return sorted(out, key=lambda c: -len(c))


def _sheet_spec(m, sols):
    """The spec of the finished sheet, with the boxes the search settled on as its symbols."""
    sp = copy.deepcopy({**m.spec, "nets": m.whole})
    if m.strip:
        libs = dict(sp.get("_lib_symbols") or {})
        plan = {n: s.opt[n]["plan"] for s in sols for n in s.opt if "plan" in s.opt[n]}
        for p in sp["parts"]:
            if p["ref"] in plan:
                p["symbol"] = box_id(p.get("value"), p["ref"])
                libs[p["symbol"]] = plan[p["ref"]].block(p["symbol"])
        sp["_lib_symbols"] = libs
    return sp


def _draw(
    reading, source, max_evals, stop, cut, wide, plain=(), apart=(), roomy=(), starts=(), done=None
):
    """One try: ``(drawing, model, {what the report wants to know})``. The nets of ``cut`` are
    joined by name, those of ``plain`` get no rail, those of ``apart`` a symbol at each pin, a
    channel is ``wide`` tracks wider, and the name of a ``roomy`` chip has a column of its own.
    The first groups take the arrangements of ``starts``; ``done`` gets that of each group that
    has one."""
    m = Model(source, reading)
    if halves := half_bridges(m):
        pairs = " and ".join(f"{a} over {b}" for a, b in halves)
        msg = f"a bridge of transistors ({pairs}) has none here yet"
        raise NoDrawing(msg)
    b = Builder(m, cut | m.walled(), roomy, apart)
    svs = [Solver(m, b, c, wide) for c in _components(m, b)]
    sols, done = [], [] if done is None else done
    for sv, start in itertools.zip_longest(svs, starts):
        sols.append(sv.solve(*start) if start else improve(sv, max_evals, stop))
        done.append(start_of(sols[-1]))
    busy = defaultdict(list)  # bus -> strokes
    m.d = d = Drawing(_sheet_spec(m, sols), kinds=reading.kinds)
    x, mid, taken = 24.0, 34, []
    if sols:
        x, mid = _row(d, m, svs, sols, busy, taken)
    if m.bank:
        draw_bank(d, m, b, _clear_of(taken, x, [(0, mid - BANK, 1, mid + BANK)]), mid)
    _finish(d, m, b, busy, plain)
    left = {
        "notes_left": notes(d, m.source, m.reading),
        "regions_left": regions(d, m.source),
    }
    name_author_nets(d, m)  # last: a name takes no room from anything
    said = {
        **left,
        "evals": sum(sv.evals for sv in svs),
        "cut": sorted(cut),
    }
    return d, m, said


def _row(d, m, svs, sols, busy, taken):
    """Draw the groups side by side, the largest first but for a lone supply connector, which is
    an input and stands far left. ``(where the next one would start, the middle line)``. ``taken``
    gets the rectangles that each group and its outer wires fill."""
    main, *rest = _channels(d, sols)
    x, oy = 24.0, 30.0
    mid = round(oy + _tall(main) / 2)
    first = [c for c in rest if set(c[0].at) <= set(m.conn)]
    for c in [*first, main, *[c for c in rest if c not in first]]:
        step = math.ceil(_tall(c[:1])) + GAP
        y0, y1 = c[0].box[1], c[0].box[3] + step * (len(c) - 1)
        y = round(oy - y0) if c is main else round(mid - (y0 + y1) / 2)
        placed = [(svs[sols.index(s)], s, y + k * step) for k, s in enumerate(c)]
        x = _clear_of(taken, x, [(0, y + y0, 0, y + y1)], _outer(placed))
        for sv, s, at in placed:
            draw_solution(d, sv, s, x, at, busy)
        taken += _moved([(0, y + y0, max(s.box[2] for s in c), y + y1), *_outer(placed)], x)
        x = math.ceil(max(x + s.box[2] - s.box[0] for s in c)) + GAP
    return x, mid


def _outer(placed):
    """The rectangles that the wires left and right of each group fill: its box leaves them
    out. After a try that went wrong they get a step more."""
    out = []
    for sv, s, y in placed:
        for c in (0, s.L):
            rows = [
                s.y[i] + dy + y
                for n in s.tracks.get(c, ())
                for side in s.chan[c][n]
                for i, dy in side
            ]
            if rows:
                w = track_spread(sv, s, c)[1] + bool(sv.wide)
                x0, x1 = (-2 - w, 0) if c == 0 else (s.box[2], math.ceil(s.box[2] + 1) + w)
                out.append((x0, min(rows), x1, max(rows)))
    return out


def _moved(boxes, x):
    return [(x0 + x, y0, x1 + x, y1) for x0, y0, x1, y1 in boxes]


def _clear_of(taken, x, boxes, wires=()):
    """``x``, or how much further right something has to start so that neither its ``boxes`` nor
    the ``wires`` beside them run into what is ``taken`` or touch it: the edge of a box may be the
    end of a name, and that of what is taken a wire. The boxes give their left edge only."""
    out = x
    for x0, y0, _x1, y1 in [*boxes, *wires]:
        for _a, b, c, e in taken:
            if y0 < e and b < y1 and x0 + x <= c:
                out = max(out, math.ceil(c - x0) + 1)
    return out


def _tall(column):
    """The height of alike groups, one below the other."""
    tall = column[0].box[3] - column[0].box[1]
    return (math.ceil(tall) + GAP) * (len(column) - 1) + tall


def _channels(d, sols):
    """The groups in columns. Alike circuits around the gates of one package, the channels of a
    dual op-amp for instance, go one below the other; every other group is a column of its own."""
    out, known = [], {}
    for s in sols:
        refs = [r for n in s.at for r in n.split("+") if r in d.parts]
        size = tuple(round(b - a, 3) for a, b in zip(s.box[:2], s.box[2:], strict=True))
        alike = (size, tuple(sorted((d.parts[r].symbol, d.parts[r].value or "") for r in refs)))
        column = next((known[r, alike] for r in _packages(d, refs) if (r, alike) in known), None)
        if column is None:
            out.append(column := [])
        column.append(s)
        known |= {(r, alike): column for r in _packages(d, refs)}
    return out


def _packages(d, refs):
    return sorted({d.units[r] for r in refs if r in d.units})


def _finish(d, m, b, busy, plain):
    """What is drawn once every part has its place: buses, names, rails, and straight rows."""
    tidy(d)
    name_halves(d, Scene)
    draw_buses(d, busy, m, Scene)
    name_pins(d, m, Scene)
    draw_near(d, m)
    name_board_nets(d, m, Scene)
    place_under(d, m, b, Scene)
    rails(d, m.source, plain)
    tidy(d)
    align(d, m.cls)
    tidy(d)
    if over_wire(d):
        tidy(d)
    if idle_nets(d):
        drop_idle(d)
        tidy(d)
    captions(d, m)
