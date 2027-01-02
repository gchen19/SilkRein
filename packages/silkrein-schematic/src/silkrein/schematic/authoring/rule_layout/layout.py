"""One spec to one drawing: read, model, search, paint, and check the result."""

from __future__ import annotations

import functools
import itertools
import math
import time
from collections import defaultdict

from .align import align, over_wire
from .arrange import Found, NoDrawing, Task, sheet_spec
from .board_names import name_board_nets
from .bus_names import name_buses
from .buses import draw_buses, own_names
from .by_name import areas, of_connectors, on_names
from .captions import captions, crowded, text_fault_list, text_faults
from .clock import OutOfTimeError, share_of_rest
from .compact import compact
from .connectivity import netcheck
from .copies import as_copies, stage_of
from .cost import track_spread
from .counts import metrics
from .digital import NamesWantedError, at_once, short_search, stay_named
from .folds import folds, in_one_column, shifts
from .hanging import hang
from .header_names import join_facing, name_pins
from .kinks import straighten
from .legend import legend, remarks_of
from .long_rails import split_long_rails
from .loops import drop_idle, idle_nets
from .model import Model
from .near_misses import clear_of_their_wires, off_the_names, straight_pulls
from .net_names import name_author_nets
from .notes import notes
from .open_back import step_back
from .oscillator_near import draw_near
from .own_ground import SHARED, bypass
from .page_rows import GAP, LEFT, ROW_GAP, TOP, clear_of, in_rows, room_of
from .paint import draw_bank, draw_solution, drop_loose, tidy
from .rails import rails
from .regions import regions
from .rewire import in_pieces, wire_named
from .rules import check_rules
from .scene import Scene
from .search import DEADLINE, REQUESTED, SettledError, Stop
from .sheet import Drawing
from .short_pins import lead_out
from .sources import clear_sources
from .split_nets import name_halves, real
from .tangles import untangle
from .underside import place_under

FATAL = ("body_overlap", "wire_on_foreign_pin", "unplaced")  # never handed out
TANGLE = 150  # crossings from which on a sheet is none: the worst that can be read has about 100
_TANGLED = "{} wires cross, which nobody can follow"
HARD = (*FATAL, "wire_through_body")
# each a small thing to read past
SOFT = ("crossing", "wire_turns_back", "wire_beside_name", "wire_behind_header")
RAISED = (ValueError, LookupError, ArithmeticError, StopIteration)  # an arrangement not to be drawn
TRIES = 5
NICER = 0.4  # the part of the time to finish a sheet that making it compact may take
ROOMIER = 2  # of these, how many may go to a right drawing whose texts collide
MAX_EVALS = 14000
BANK = 10  # a capacitor of the rail bank reaches so far from the middle line, its symbols included
BANK_STEP = 7  # from one capacitor of it to the next, its value included


def lay_out(reading, source, max_evals=MAX_EVALS, stop=None, accept=None):
    """``(drawing, model, trace)``: draw, check the drawing against the spec, and join by name only
    the nets that came out wrong. A right drawing with a text on something is drawn again with
    more room, and the better one is kept. Raises :class:`NoDrawing` when no try gives the circuit
    of the spec. Once ``stop`` (:class:`.search.Stop`) ends the search, the best arrangement so far
    is finished and checked like any other, and a try after it is a short one. With ``accept`` a
    request to stop first asks ``accept((drawing, model, trace))`` about that drawing, and the
    search goes on for a while when the answer is no. Signals without a name that are to go by name
    (:mod:`.digital`) get one, and the spec is read again."""
    stop = stop or Stop()
    names, told, bare = as_copies(Model(source, reading))
    if not told <= reading.told or not bare <= reading.bare:
        reading = reading.with_names(names, told, bare)
        source = reading.source
    nets, names, turns, raised = _first_look(
        Task(reading, source, max_evals, stop, frozenset(reading.told)))  # fmt: skip
    if turns:
        reading = reading.with_names({}, folds=turns)
        source = reading.source
    while True:
        if nets:
            reading, nets = on_names(reading, nets, names, Model)
            source = reading.source
        try:
            return _tried(_Tries(reading, source, max_evals, stop, nets, raised), stop, accept)
        except NamesWantedError as e:  # each round there are fewer signals without a name
            nets, names = e.nets, e.names


def _first_look(task):
    """``(nets, names, folds, errors)``: what a short search shows to go by name and to fold. One
    that fails shows nothing, and the tries begin as they would without it."""
    try:
        short = short_search(task)
        return *at_once(task, short), folds(short) if short else (), []
    except RAISED as e:
        return frozenset(), {}, (), [f"{type(e).__name__}: {e}"]


def _tried(tries, stop, accept):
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
    """The tries of one sheet: what the next one does differently, and how each came out. The
    signals of ``named`` go by name in each of them."""

    def __init__(self, reading, source, max_evals, stop, named=frozenset(), raised=()):
        self.named = named
        self.reading, self.source, self.max_evals, self.stop = reading, source, max_evals, stop
        self.trace = {"evals": 0, "raised": [*raised]}
        self.cut, self.wide, self.plain, self.apart, self.tried = \
            set(reading.told), 0, set(), set(), []
        self.bare = set()
        self.roomy, self.again = set(), 0  # chips whose name gets its own room; how often tried
        self.before = None  # the text faults of the last right drawing
        self.step, self.task = 0, None  # the task of this try, which knows what is found

    def now(self, start):
        """The result if every search ended here, the one of the current group at ``start``."""
        end = _Tries(self.reading, self.source, self.max_evals, self.stop.ended(), self.named)
        end.trace = {**self.trace, "raised": list(self.trace["raised"])}
        end.cut, end.plain, end.apart = set(self.cut), set(self.plain), set(self.apart)
        end.bare, end.wide, end.tried, end.step = set(self.bare), self.wide, list(self.tried), \
            self.step  # fmt: skip
        end.roomy, end.again, end.before = set(self.roomy), self.again, self.before
        return end.run(*self.task.now(start))

    def run(self, found=None, rival=None):
        """Draw until a drawing is right; the first try takes what is ``found`` already, and the
        ``rival`` that a further search had."""
        for step in range(self.step, TRIES):
            self.step = step
            try:
                drawn = self._one(found or self._anew(), rival)
            except OutOfTimeError:
                if not self.again:
                    raise
                self.stop.late()  # the right drawing there is stays
                break
            found = rival = None
            if drawn is None and self.again:  # the same try would fail the same way
                break
            if drawn is None:
                continue
            bad, faults, d, m = drawn
            right = not bad and not any(faults.get(k) for k in FATAL)
            if right or self.again:  # from the first right one on, the texts are all that is wrong
                if not self._roomier(right, faults, d):
                    break
            elif not self._change(bad, faults, m):
                break
        return self._best()

    def _anew(self):
        """What a try begins with: the names there are, but once the search has ended all of the
        last try, and after a right one its names."""
        if self.task is None:
            return Found(self.named)
        if self.again:
            return self.task.found.with_more_room(bool(self.stop.why))
        return self.task.found.once_more() if self.stop.why else Found(self.named)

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

    def _one(self, found, rival):
        """One try: ``(wrong nets, faults, drawing, model)``, or ``None`` when it raised."""
        # with the names there from the start the sheet is an easy one, and so is every later try
        effort = self.max_evals // (3 if self.step or self.named else 1)
        self.task = Task(self.reading, self.source, effort, self.stop, frozenset(self.cut),
                         self.wide, frozenset(self.apart), found, rival,
                         frozenset(self.bare), frozenset(self.roomy))  # fmt: skip
        try:
            d, m, said = _draw(self.reading, self.source, effort, self.stop, self.cut, self.wide,
                               self.plain, self.apart, self.roomy, self.task)  # fmt: skip
        except RAISED as e:
            self.trace["raised"].append(f"{type(e).__name__}: {e}")
            if self.wide and not self.again:  # more room did not help: join the buses by name
                buses = Model(self.source, self.reading).buses
                self.cut |= {n for nets in buses.values() for n in nets}
            self.wide = 2
            return None
        bad, faults = netcheck(d), metrics(d)
        self.trace["evals"] += said["evals"]
        self.cut |= said.pop("told")  # the next try need not find out again
        self.tried.append((_rank(bad, faults, said["cut"], self.step), d, m, said, faults))
        return bad, faults, d, m

    def _change(self, bad, faults, m):
        """Change what the next try does. False when it would be the last one again."""
        if self.step == 0:
            self.wide = 2  # first give the channels more room
            return True
        more = {n for n in bad if m.c(n) != "G"}
        more |= {n for n, _q in faults.get("wire_on_foreign_pin", ())}
        stuck = more & set(m.kept)  # their resistors are joined by name as well
        before = (set(self.cut), set(self.plain), set(self.apart), set(self.bare))
        symbols = {n for n in bad if m.c(n) != "S" and n not in m.lane}  # a cut does not help them
        if more <= self.cut | symbols and not stuck:  # it would be this one again: no rail for it,
            self.apart |= symbols & self.plain  # and then a symbol at each single pin
            self.plain |= bad
        self.cut |= more
        self.bare |= stuck
        return (self.cut, self.plain, self.apart, self.bare) != before

    def _best(self):
        """The best try, as it was measured then: the time may be over by now."""
        if not self.tried:
            raise NoDrawing(_late(self.stop) + self.trace["raised"][-1])
        rank, d, m, said, faults = min(self.tried, key=lambda t: t[0])
        if rank[0] or any(faults.get(k) for k in FATAL):
            raise NoDrawing(_late(self.stop) + _fault(netcheck(d), faults))
        crossed = len(faults.get("crossing", ()))
        if crossed > TANGLE and self.stop.why != REQUESTED:  # who asks to stop wants what there is
            raise NoDrawing(_late(self.stop) + _TANGLED.format(crossed))
        return d, m, {**said, **self.trace, "steps": rank[-1], "cut_short": self.stop.why}


def _late(stop):
    if not stop.why:
        return ""
    return "the time ran out; " if stop.why == DEADLINE else "it was asked to stop; "


def _rank(bad, faults, cut, step):
    """Sort key of a try: wrong nets, hard faults, wires turned into names, then what a reader
    stumbles over (a text on something counts as three crossings), then the earlier one."""
    hard = sum(len(faults.get(k, ())) for k in HARD)
    soft = 3 * text_faults(faults) + sum(len(faults.get(k, ())) for k in SOFT)
    return len(bad), hard, len(cut), soft, step


def marks_down(d, m):
    """What speaks against a drawing: its faults, what the owner's rules find, and the capacitors
    that do not show which chip they serve. A ground wire of two chips does not count: a supply is
    cut before the ground under it, and what they share shows only then."""
    faults = metrics(d)
    rules = check_rules(d, m, faults=faults)
    unsaid = sum(len(said.split(", ")) for r in rules for said in r.undecided)
    marks = sum(faults["counts"].values()) + 2 * text_faults(faults)  # a text counts as in `_rank`
    return marks, unsaid, *(sum(SHARED not in f for f in r.findings) for r in rules)


def _fault_count(d):
    return sum(metrics(d)["counts"].values())


def _fault(bad, faults):
    said = [f"nets {', '.join(sorted(bad))} came out wrong"] if bad else []
    return "; ".join(said + [f"{k.replace('_', ' ')} {faults[k]}" for k in FATAL if faults.get(k)])


def _draw(reading, source, max_evals, stop, cut, wide, plain=(), apart=(), roomy=(), task=None):
    """One try: ``(drawing, model, {what the report wants to know})``. The nets of ``cut`` are
    joined by name, those of ``plain`` get no rail, those of ``apart`` a symbol at each pin, a
    channel is ``wide`` tracks wider, and the name of a ``roomy`` chip has a column of its own.
    ``task`` says the same to the search, and what is found already."""
    task = task or Task(reading, source, max_evals, stop, frozenset(cut), wide, frozenset(apart),
                        roomy=frozenset(roomy))  # fmt: skip
    a = untangle(task)
    m, b, svs, sols = a.m, a.b, a.svs, a.sols
    for sv, s in zip(svs, sols, strict=True):
        step_back(sv, s)
    busy = defaultdict(list)  # bus -> strokes
    m.d = d = Drawing(sheet_spec(m, sols), kinds=reading.kinds)
    row_of = _place(d, m, b, svs, sols, busy)
    _finish(d, m, b, busy, plain, a.named, row_of)
    told = stay_named(m, cut | a.named)
    wired = wire_named(d, m, told)
    if m.reading.alone is not None:  # a rail is as long as the groups stood apart
        split_long_rails(d, m, Scene, lambda d: marks_down(d, m))
        tidy(d)
        if compact(d, m, Scene, lambda d: marks_down(d, m), _enough(stop)):
            tidy(d)
    beside, under = remarks_of(d, m.reading.given)
    left = {
        "notes_left": notes(d, m.source, m.reading, beside),
        "regions_left": regions(d, m.source, beside),
    }
    if split_long_rails(d, m, Scene, lambda d: marks_down(d, m)):
        tidy(d)
    if clear_of_their_wires(d, Scene, _fault_count):
        tidy(d)
    d.own = own_names(m)
    name_author_nets(d, m)  # last: a name takes no room from anything
    clear_sources(d, Scene)
    if off_the_names(d, Scene, _fault_count):
        tidy(d)
    homeless = {t for t, _refs in beside} & {*left["notes_left"]}  # no room beside their parts
    left["notes_left"] = [t for t in left["notes_left"] if t not in homeless]
    under += sorted(homeless)
    legend(d, m.source, under)
    said = {
        **left,
        "evals": a.evals,
        "cut": sorted((cut | reading.folds | set(map(real, a.named))) - wired),
        "told": told,
        "at_pins": in_pieces(d, set(map(real, m.at_pins))),
    }
    return d, m, said


def _enough(stop):
    """For a pass that makes a whole sheet nicer: is a part of the time to finish it over, or is the
    sheet asked for?"""
    until = share_of_rest(NICER)
    return lambda: time.monotonic() > until or (stop() and stop.why == REQUESTED)


def _place(d, m, b, svs, sols, busy):
    """Draw the groups side by side, the largest first but for a lone supply connector, which is
    an input and stands far left; the bank of capacitors comes last. Where one row of them would
    need a larger page they stand in several (:mod:`.page_rows`). ``{part: its row}``."""
    items, rows = _on_rows(d, m, svs, sols)
    apart = 1 if m.reading.alone is None else GAP
    taken, top, row_of = [], TOP, {}
    for k, row in enumerate(rows):
        groups = [items[i] for i in row if items[i]]
        lead = sols[0] if len(rows) == 1 and sols else None  # its row is the one of the drawing
        tall = max((_tall(c) for c in groups if lead in (None, c[0])), default=2 * BANK)
        x, mid = LEFT, round(top + tall / 2)
        for c in groups:
            placed, boxes = _at_middle(c, svs, sols, mid, top if c[0] is lead else None)
            x = clear_of(taken, x, boxes[:1], boxes[1:], apart)
            for (sv, s, at), dx in zip(placed, shifts(m, c), strict=True):
                draw_solution(d, sv, s, x + dx, at, busy)
            taken += _moved(boxes, x)
            x = math.ceil(max(x + s.box[2] - s.box[0] for s in c)) + GAP
        if items[row[-1]] is None:
            draw_bank(d, m, b, clear_of(taken, x, [(0, mid - BANK, 1, mid + BANK)]), mid)
            tall = max(tall, 2 * BANK)
        top = math.ceil(top + tall) + ROW_GAP
        row_of |= {r: k for r in d.placed if r not in row_of}
    return row_of


def _on_rows(d, m, svs, sols):
    """``(columns, [[index, ...], ...])``: what stands in each row. The areas of a sheet that goes
    by name have their groups below or beside each other, whichever takes the smaller page."""
    best = None
    for how in itertools.product((True, False), repeat=2 if m.reading.alone is not None else 0):
        columns, side = _in_order(m, _channels(d, m, sols), *how) if sols else ([], set())
        items = [*columns, None] if m.bank else columns
        quiet = [c is not None and _only_supplies(m, c) for c in items]
        stage = [c is not None and _stage(m, c) for c in items]
        tied = {i for i in range(1, len(items))
                if (quiet[i] and quiet[i - 1]) or (stage[i] and stage[i] == stage[i - 1])
                or i in side}  # fmt: skip
        sizes = [_size(c, m, svs, sols) for c in items]
        rows = in_rows(sizes, tied)
        if best is None or room_of(sizes, rows) < best[0]:
            best = room_of(sizes, rows), items, rows
    return best[1:]


def _only_supplies(m, column):
    """Is there no signal on this group: the supply unit of a gate, a regulator, a mounting
    hole? Several of them in a row belong together."""
    refs = {r for s in column for n in s.at for r in n.strip("~^").split("+")}
    return all(m.c(n) in ("P", "G") for (r, _pad), n in m.d.net_of.items() if r in refs)


def _brings_power(m, column):
    """Does the power come in here: a connector with a regulator or filter behind it, and no
    signal? It stands left of what it feeds (O14)."""
    return _only_supplies(m, column) and any(n in m.conn for s in column for n in s.at)


def _in_order(m, columns, plugs_below=True, switches_below=True):
    """``(columns, those that belong beside the one before)``: the connectors that stand alone and
    the supply behind a connector, the main group, the others, and last the copied stages.
    On a sheet that goes by name all connectors and all switches have an area each
    (:func:`.by_name.areas`)."""
    tallest = max(map(_tall, columns))
    plugs, switches, columns = areas(
        m, columns, lambda c, kind: _tall(c) <= tallest
        and (plugs_below if kind == "plug" else switches_below))  # fmt: skip
    if not columns:
        columns, plugs, switches = [*plugs, *switches], [], []
    copies = [c for c in columns if _stage(m, c)]
    main, *rest = [c for c in columns if c not in copies] or copies
    first = [c for c in rest if set(c[0].at) <= set(m.conn) or _brings_power(m, c)]
    others = [c for c in rest if c not in first]
    rest = [*first, main, *others, *(copies if main not in copies else ())]
    side = {*range(1, len(plugs)), *range(len(plugs) + len(rest) + 1,
                                          len(plugs) + len(rest) + len(switches))}  # fmt: skip
    return [*plugs, *rest, *switches], side


def _stage(m, column):
    """The stage that the column has copies of: ``(its number, ...)``, or nothing."""
    of = stage_of(m)
    return tuple(sorted({of[n][0] for s in column for n in s.at if n in of}))


def _at_middle(c, svs, sols, mid, top=None):
    """``([(solver, solution, row)], boxes)`` of a column of groups round the line ``mid``, or from
    ``top`` down: first the box of the column, then the ones of its outer wires."""
    y0 = c[0].box[1]
    y1 = y0 + _tall(c)
    y = round(mid - (y0 + y1) / 2 if top is None else top - y0)
    placed, below = [], 0
    for s in c:  # their boxes begin at different heights
        placed.append((svs[sols.index(s)], s, y + below + math.ceil(y0 - s.box[1])))
        below += math.ceil(_tall([s])) + GAP
    return placed, [(0, y + y0, max(s.box[2] for s in c), y + y1), *_outer(placed)]


def _size(c, m, svs, sols):
    """``(width, height)`` of a column in the row, its outer wires included; of the bank for
    None."""
    if c is None:
        return BANK_STEP * len(m.bank), 2 * BANK
    boxes = _at_middle(c, svs, sols, 0)[1]
    return max(b[2] for b in boxes) - min(b[0] for b in boxes), _tall(c)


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


def _tall(column):
    """The height of groups one below the other. Each stands on a whole grid step."""
    *above, last = [s.box[3] - s.box[1] for s in column]
    return sum(math.ceil(tall) + GAP for tall in above) + last


def _channels(d, m, sols):
    """The groups in columns. Alike circuits around the gates of one package, the channels of a
    dual op-amp for instance, go one below the other, and so do the copies of a stage, as many as
    are no taller together than the tallest group; every other group is a column of its own."""
    out, known = [], {}
    stage = {r: k for r, (k, _i) in stage_of(m).items()}
    room = max(_tall([s]) for s in sols)
    for s in sols:
        refs = [r for n in s.at for r in n.split("+") if r in d.parts]
        size = tuple(round(b - a, 3) for a, b in zip(s.box[:2], s.box[2:], strict=True))
        alike = (size, tuple(sorted((d.parts[r].symbol, d.parts[r].value or "") for r in refs)))
        figures = sorted({d.units[r] for r in refs if r in d.units}) or sorted(
            {stage[n] for n in s.at if n in stage})  # fmt: skip
        column = next((known[k, alike] for k in figures if (k, alike) in known), None)
        if column is not None and figures[0] in stage.values() and _tall([*column, s]) > room:
            column = None
        if column is None:
            out.append(column := [])
        column.append(s)
        known |= {(k, alike): column for k in figures}
    return in_one_column(m, out)


def _finish(d, m, b, busy, plain, named, row_of):
    """What is drawn once every part has its place: buses, names, rails, and straight rows."""
    drop_loose(d)
    join_facing(d, {n for n in named if n not in of_connectors(m)}, Scene)
    tidy(d)
    name_halves(d, Scene)
    draw_buses(d, busy, m)
    name_pins(d, m, Scene)
    draw_near(d, m)
    name_board_nets(d, m, Scene)
    place_under(d, m, b, Scene)
    where = {r: (row_of.get(r, 0), m.block.get(r, "")) for r in d.parts}
    for c, chip in m.serves.items():  # it stands with its chip, in no stage that is drawn alike
        if c in where and chip in where and not where[c][1]:
            where[c] = where[chip]
    where |= {c: (where[c][0], "=bank") for c, *_ in m.bank}  # a group of its own
    rails(d, m.source, plain, where, bypass(m))
    tidy(d)
    align(d, m.cls)
    tidy(d)
    if over_wire(d):
        tidy(d)
    if idle_nets(d):
        drop_idle(d)
        tidy(d)
    if straighten(d):
        tidy(d)
    if straight_pulls(d, Scene, _fault_count):
        tidy(d)
    captions(d, m)  # first: a symbol that turns goes round a name, never into its place
    hang(d, m.neg)
    tidy(d)
    if lead_out(d, lambda d: metrics(d)["counts"]):
        tidy(d)
    name_buses(d)
    captions(d, m)
