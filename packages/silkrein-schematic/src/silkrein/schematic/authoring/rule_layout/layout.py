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
from .counts import metrics
from .header_names import name_pins
from .model import Model
from .notes import notes
from .paint import captions, draw_bank, draw_solution, tidy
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
MAX_EVALS = 14000


class NoDrawing(RuntimeError):
    """The layout gives up on a spec; the message says why."""


def lay_out(reading, source, max_evals=MAX_EVALS, deadline=None):
    """``(drawing, model, trace)``: draw, check the drawing against the spec, and join by name only
    the nets that came out wrong. Raises :class:`NoDrawing` when no try gives the circuit of the
    spec, and :class:`.search.OutOfTime` at ``deadline``."""
    trace = {"evals": 0, "raised": []}
    cut, wide, tried = set(), 0, []
    for step in range(TRIES):
        effort = max_evals if not step else max_evals // 3
        try:
            d, m, said = _draw(reading, source, effort, deadline, cut, wide)
        except (ValueError, LookupError, ArithmeticError, StopIteration) as e:
            trace["raised"].append(f"{type(e).__name__}: {e}")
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
        else:
            cut |= {n for n in bad if not is_ground_net(n)}
            cut |= {n for n, _q in faults.get("wire_on_foreign_pin", ())}
    if not tried:
        raise NoDrawing(trace["raised"][-1])
    wrong, _hard, _cut, step, d, m, said = min(tried, key=lambda t: t[:4])
    faults = metrics(d)
    if wrong or any(faults.get(k) for k in FATAL):
        raise NoDrawing(_fault(netcheck(d), faults))
    return d, m, {**said, **trace, "steps": step}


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


def _draw(reading, source, max_evals, deadline, cut, wide):
    """One try: ``(drawing, model, {what the report wants to know})``."""
    m = Model(source, reading)
    if halves := half_bridges(m):
        pairs = " and ".join(f"{a} over {b}" for a, b in halves)
        msg = f"a bridge of transistors ({pairs}) has none here yet"
        raise NoDrawing(msg)
    b = Builder(m, cut | m.walled())
    svs = [Solver(m, b, c, wide) for c in _components(m, b)]
    sols = [improve(sv, max_evals, deadline) for sv in svs]
    busy = defaultdict(list)  # bus -> strokes
    m.d = d = Drawing(_sheet_spec(m, sols), kinds=reading.kinds)
    x, mid = 24.0, 34
    if sols:
        x, mid = _row(d, m, svs, sols, busy)
    if m.bank:
        draw_bank(d, m, b, x, mid)
    _finish(d, m, busy)
    said = {
        "notes_left": notes(d, m.source, m.reading, m.serves),
        "regions_left": regions(d, m.source),
        "evals": sum(sv.evals for sv in svs),
        "cut": sorted(cut),
    }
    return d, m, said


def _row(d, m, svs, sols, busy):
    """Draw the groups side by side, the largest first but for a lone supply connector, which is
    an input and stands far left. ``(where the next one would start, the middle line)``."""
    main = sols[0].box
    x, oy = 24.0, 30.0
    mid = round(oy + (main[3] - main[1]) / 2)
    first = [s for s in sols[1:] if set(s.at) <= set(m.conn)]
    for s in [*first, sols[0], *[s for s in sols[1:] if s not in first]]:
        x0, y0, x1, y1 = s.box
        y = round(oy - y0) if s is sols[0] else round(mid - (y0 + y1) / 2)
        draw_solution(d, svs[sols.index(s)], s, x, y, busy)
        x = math.ceil(x + x1 - x0) + 5
    return x, mid


def _finish(d, m, busy):
    """What is drawn once every part has its place: buses, names, rails, and straight rows."""
    tidy(d)
    name_halves(d, Scene)
    draw_buses(d, busy, m, Scene)
    name_pins(d, m, Scene)
    name_board_nets(d, m, Scene)
    rails(d, m.source)
    tidy(d)
    align(d, m.cls)
    tidy(d)
    if over_wire(d):
        tidy(d)
    captions(d, m)
