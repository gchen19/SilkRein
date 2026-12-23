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
from .captions import captions, crowded, text_fault_list, text_faults
from .connectivity import netcheck
from .counts import metrics
from .header_names import name_pins
from .model import Model
from .net_names import name_author_nets
from .notes import notes
from .oscillator_near import draw_near
from .paint import draw_bank, draw_solution, tidy
from .rails import rails
from .regions import regions
from .scene import Scene
from .search import improve
from .shapes import half_bridges
from .sheet import Drawing
from .solver import Solver
from .split_nets import name_halves

FATAL = ("body_overlap", "wire_on_foreign_pin", "unplaced")  # never handed out
HARD = (*FATAL, "wire_through_body")
TRIES = 5
ROOMIER = 2  # of these, how many may go to a right drawing whose texts collide
MAX_EVALS = 14000
GAP = 5  # grid steps between two groups


class NoDrawing(RuntimeError):
    """The layout gives up on a spec; the message says why."""


def lay_out(reading, source, max_evals=MAX_EVALS, deadline=None):
    """``(drawing, model, trace)``: draw, check the drawing against the spec, and join by name only
    the nets that came out wrong. A right drawing with a text on something is drawn again with
    more room, and the better one is kept. Raises :class:`NoDrawing` when no try gives the
    circuit of the spec, and :class:`.search.OutOfTime` when there is no right drawing by
    ``deadline``. What is drawn again after that is bounded by its work and not by the clock: at
    most :data:`ROOMIER` times a third of ``max_evals``, so a slow machine gives the same sheet."""
    trace = {"evals": 0, "raised": []}
    cut, wide, plain, tried = set(), 0, set(), []
    roomy, again = set(), 0  # chips whose name gets its own room; how often that was tried
    before = None  # the text faults of the last right drawing
    for step in range(TRIES):
        effort = max_evals if not step else max_evals // 3
        try:
            d, m, said = _draw(reading, source, effort, deadline, cut, wide, plain, roomy)
        except (ValueError, LookupError, ArithmeticError, StopIteration) as e:
            trace["raised"].append(f"{type(e).__name__}: {e}")
            if again:  # the same try would fail the same way
                break
            if wide:  # more room did not help: join the nets of the buses by name instead
                cut |= {n for nets in Model(source, reading).buses.values() for n in nets}
            wide = 2
            continue
        bad, faults = netcheck(d), metrics(d)
        trace["evals"] += said["evals"]
        tried.append((_rank(bad, faults, cut, step), d, m, said))
        right = not bad and not any(faults.get(k) for k in FATAL)
        if right or again:  # from the first right drawing on, the texts are all that is wrong
            left = text_fault_list(faults)
            healed = right and not text_faults(faults)
            if healed or (right and left == before) or again == ROOMIER:
                break  # more room did nothing to the same faults, or it was given often enough
            before, deadline = left if right else before, None
            again, wide = again + 1, wide + 2
            roomy = roomy | crowded(d) if right else roomy
            continue
        if step == 0:
            wide = 2  # first give the channels more room
            continue
        more = {n for n in bad if not is_ground_net(n)}
        more |= {n for n, _q in faults.get("wire_on_foreign_pin", ())}
        if more <= cut:  # the next try would be this one again: a glyph at every pin instead
            plain |= bad
        cut |= more
    if not tried:
        raise NoDrawing(trace["raised"][-1])
    rank, d, m, said = min(tried, key=lambda t: t[0])
    faults = metrics(d)
    if rank[0] or any(faults.get(k) for k in FATAL):
        raise NoDrawing(_fault(netcheck(d), faults))
    return d, m, {**said, **trace, "steps": rank[-1]}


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


def _draw(reading, source, max_evals, deadline, cut, wide, plain=(), roomy=()):
    """One try: ``(drawing, model, {what the report wants to know})``. The nets of ``cut`` are
    joined by name, those of ``plain`` get no rail, a channel is ``wide`` tracks wider, and the
    name of a ``roomy`` chip has a column of its own."""
    m = Model(source, reading)
    if halves := half_bridges(m):
        pairs = " and ".join(f"{a} over {b}" for a, b in halves)
        msg = f"a bridge of transistors ({pairs}) has none here yet"
        raise NoDrawing(msg)
    b = Builder(m, cut | m.walled(), roomy)
    svs = [Solver(m, b, c, wide) for c in _components(m, b)]
    sols = [improve(sv, max_evals, deadline) for sv in svs]
    busy = defaultdict(list)  # bus -> strokes
    m.d = d = Drawing(_sheet_spec(m, sols), kinds=reading.kinds)
    x, mid = 24.0, 34
    if sols:
        x, mid = _row(d, m, svs, sols, busy)
    if m.bank:
        draw_bank(d, m, b, x, mid)
    _finish(d, m, busy, plain)
    left = {
        "notes_left": notes(d, m.source, m.reading, m.serves),
        "regions_left": regions(d, m.source),
    }
    name_author_nets(d, m)  # last: a name takes no room from anything
    said = {
        **left,
        "evals": sum(sv.evals for sv in svs),
        "cut": sorted(cut),
    }
    return d, m, said


def _row(d, m, svs, sols, busy):
    """Draw the groups side by side, the largest first but for a lone supply connector, which is
    an input and stands far left. ``(where the next one would start, the middle line)``."""
    main, *rest = _channels(d, sols)
    x, oy = 24.0, 30.0
    mid = round(oy + _tall(main) / 2)
    first = [c for c in rest if set(c[0].at) <= set(m.conn)]
    for c in [*first, main, *[c for c in rest if c not in first]]:
        step = math.ceil(_tall(c[:1])) + GAP
        y0, y1 = c[0].box[1], c[0].box[3] + step * (len(c) - 1)
        y = round(oy - y0) if c is main else round(mid - (y0 + y1) / 2)
        for s in c:
            draw_solution(d, svs[sols.index(s)], s, x, y, busy)
            y += step
        x = math.ceil(max(x + s.box[2] - s.box[0] for s in c)) + GAP
    return x, mid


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


def _finish(d, m, busy, plain):
    """What is drawn once every part has its place: buses, names, rails, and straight rows."""
    tidy(d)
    name_halves(d, Scene)
    draw_buses(d, busy, m, Scene)
    name_pins(d, m, Scene)
    draw_near(d, m)
    name_board_nets(d, m, Scene)
    rails(d, m.source, plain)
    tidy(d)
    align(d, m.cls)
    tidy(d)
    if over_wire(d):
        tidy(d)
    captions(d, m)
