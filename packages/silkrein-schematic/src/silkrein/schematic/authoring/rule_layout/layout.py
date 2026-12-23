"""One spec to one drawing: read, model, search, paint, and check the result."""

from __future__ import annotations

import copy
import math
from collections import defaultdict

from silkrein.core.authoring.sch.net_roles import is_ground_net

from .align import align, over_wire
from .board_names import name_board_nets
from .box import box_id
from .builder import Builder
from .buses import draw_buses
from .connectivity import netcheck
from .cost import track_spread
from .counts import metrics
from .header_names import name_pins
from .model import Model
from .notes import notes
from .oscillator_near import draw_near
from .paint import captions, draw_bank, draw_solution, tidy
from .rails import rails
from .regions import regions
from .scene import Scene
from .search import DEADLINE, Stop, improve
from .shapes import half_bridges
from .sheet import Drawing
from .solver import Solver
from .split_nets import name_halves
from .underside import place_under

FATAL = ("body_overlap", "wire_on_foreign_pin", "unplaced")  # never handed out
HARD = (*FATAL, "wire_through_body")
TRIES = 5
MAX_EVALS = 14000
GAP = 5  # grid steps between two groups
BANK = 10  # a capacitor of the rail bank reaches so far from the middle line, its symbols included


class NoDrawing(RuntimeError):
    """The layout gives up on a spec; the message says why."""


def lay_out(reading, source, max_evals=MAX_EVALS, stop=None):
    """``(drawing, model, trace)``: draw, check the drawing against the spec, and join by name only
    the nets that came out wrong. Raises :class:`NoDrawing` when no try gives the circuit of the
    spec. Once ``stop`` (:class:`.search.Stop`) ends the search, the best arrangement so far is
    finished and checked like any other, and a try after it is a short one."""
    trace = {"evals": 0, "raised": []}
    stop = stop or Stop()
    cut, wide, plain, apart, tried = set(), 0, set(), set(), []
    for step in range(TRIES):
        effort = max_evals if not step else max_evals // 3
        try:
            d, m, said = _draw(reading, source, effort, stop, cut, wide, plain, apart)
        except (ValueError, LookupError, ArithmeticError, StopIteration) as e:
            trace["raised"].append(f"{type(e).__name__}: {e}")
            if wide:  # more room did not help: join the nets of the buses by name instead
                cut |= {n for nets in Model(source, reading).buses.values() for n in nets}
            wide = 2
            continue
        bad, faults = netcheck(d), metrics(d)
        hard = sum(len(faults.get(k, ())) for k in HARD)
        trace["evals"] += said["evals"]
        tried.append((len(bad), hard, len(cut), step, d, m, said))
        if not bad and not any(faults.get(k) for k in FATAL):
            break
        if step == 0:
            wide = 2  # first give the channels more room
            continue
        more = {n for n in bad if not is_ground_net(n)}
        more |= {n for n, _q in faults.get("wire_on_foreign_pin", ())}
        before = (set(cut), set(plain), set(apart))
        symbols = {n for n in bad if m.c(n) != "S" and n not in m.lane}  # a cut does not help them
        if more <= cut | symbols:  # the next try would be this one again: no rail for these nets,
            apart |= symbols & plain  # and then a symbol at each single pin
            plain |= bad
        cut |= more
        if (cut, plain, apart) == before:
            break
    if not tried:
        raise NoDrawing(_late(stop) + trace["raised"][-1])
    wrong, _hard, _cut, step, d, m, said = min(tried, key=lambda t: t[:4])
    faults = metrics(d)
    if wrong or any(faults.get(k) for k in FATAL):
        raise NoDrawing(_late(stop) + _fault(netcheck(d), faults))
    return d, m, {**said, **trace, "steps": step, "cut_short": stop.why}


def _late(stop):
    if not stop.why:
        return ""
    return "the time ran out; " if stop.why == DEADLINE else "it was asked to stop; "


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


def _draw(reading, source, max_evals, stop, cut, wide, plain=(), apart=()):
    """One try: ``(drawing, model, {what the report wants to know})``. The nets of ``cut`` are
    joined by name, those of ``plain`` get no rail, those of ``apart`` a symbol at each pin, and a
    channel is ``wide`` tracks wider."""
    m = Model(source, reading)
    if halves := half_bridges(m):
        pairs = " and ".join(f"{a} over {b}" for a, b in halves)
        msg = f"a bridge of transistors ({pairs}) has none here yet"
        raise NoDrawing(msg)
    b = Builder(m, cut | m.walled(), apart)
    svs = [Solver(m, b, c, wide) for c in _components(m, b)]
    sols = [improve(sv, max_evals, stop) for sv in svs]
    busy = defaultdict(list)  # bus -> strokes
    m.d = d = Drawing(_sheet_spec(m, sols), kinds=reading.kinds)
    x, mid, taken = 24.0, 34, []
    if sols:
        x, mid = _row(d, m, svs, sols, busy, taken)
    if m.bank:
        draw_bank(d, m, b, _clear_of(taken, x, [(0, mid - BANK, 1, mid + BANK)]), mid)
    _finish(d, m, b, busy, plain)
    said = {
        "notes_left": notes(d, m.source, m.reading, m.serves),
        "regions_left": regions(d, m.source),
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
    the ``wires`` beside them run into what is ``taken``. The boxes give their left edge only."""
    out = x
    for x0, y0, _x1, y1 in [*boxes, *wires]:
        for _a, b, c, e in taken:
            if y0 < e and b < y1 and x0 + x < c:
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
    captions(d, m)
