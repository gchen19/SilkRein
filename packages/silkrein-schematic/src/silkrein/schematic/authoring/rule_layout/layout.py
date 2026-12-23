"""One spec to one drawing: read, model, search, paint, and check the result."""

from __future__ import annotations

import math
from collections import defaultdict

from silkrein.core.authoring.sch.net_roles import is_ground_net

from .align import align, over_wire
from .arrange import Task, sheet_spec
from .board_names import name_board_nets
from .bus_names import name_buses
from .buses import draw_buses
from .connectivity import netcheck
from .cost import track_spread
from .counts import metrics
from .hanging import hang
from .header_names import join_facing, name_pins
from .model import Model
from .notes import notes
from .oscillator_near import draw_near
from .paint import captions, draw_bank, draw_solution, drop_loose, tidy
from .rails import rails
from .regions import regions
from .scene import Scene
from .sheet import Drawing
from .split_nets import name_halves
from .tangles import untangle

FATAL = ("body_overlap", "wire_on_foreign_pin", "unplaced")  # never handed out
HARD = (*FATAL, "wire_through_body")
TRIES = 5
MAX_EVALS = 14000
GAP = 5  # grid steps between two groups


class NoDrawing(RuntimeError):
    """The layout gives up on a spec; the message says why."""


def lay_out(reading, source, max_evals=MAX_EVALS, deadline=None):
    """``(drawing, model, trace)``: draw, check the drawing against the spec, and join by name only
    the nets that came out wrong. Raises :class:`NoDrawing` when no try gives the circuit of the
    spec, and :class:`.search.OutOfTime` at ``deadline``."""
    trace = {"evals": 0, "raised": []}
    cut, wide, plain, tried = set(), 0, set(), []
    for step in range(TRIES):
        effort = max_evals if not step else max_evals // 3
        try:
            d, m, said = _draw(reading, source, effort, deadline, cut, wide, plain)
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
        if more <= cut:  # the next try would be this one again: a glyph at every pin instead
            plain |= bad
        cut |= more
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


def _draw(reading, source, max_evals, deadline, cut, wide, plain=()):
    """One try: ``(drawing, model, {what the report wants to know})``. The nets of ``cut`` are
    joined by name, those of ``plain`` get no rail, and a channel is ``wide`` tracks wider."""
    a = untangle(Task(reading, source, max_evals, deadline, frozenset(cut), wide))
    m, b, svs, sols = a.m, a.b, a.svs, a.sols
    busy = defaultdict(list)  # bus -> strokes
    m.d = d = Drawing(sheet_spec(m, sols), kinds=reading.kinds)
    x, mid = 24.0, 34
    if sols:
        x, mid = _row(d, m, svs, sols, busy)
    if m.bank:
        draw_bank(d, m, b, x, mid)
    _finish(d, m, busy, plain, a.named)
    said = {
        "notes_left": notes(d, m.source, m.reading),
        "regions_left": regions(d, m.source),
        "evals": a.evals,
        "cut": sorted(cut | a.named),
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
        beside = [_beside(svs[sols.index(s)], s) for s in c]
        left = max(one for one, _other in beside)
        x = x + left if d.placed else max(x, left + 4)  # the first has a margin already
        for s in c:
            draw_solution(d, svs[sols.index(s)], s, x, y, busy)
            y += step
        wide = [s.box[2] - s.box[0] + r for s, (_l, r) in zip(c, beside, strict=True)]
        x = math.ceil(x + max(wide)) + GAP
    return x, mid


def _beside(sv, s):
    """Room that the wires around the outside of a group take on its left and on its right."""
    return tuple(
        math.ceil(track_spread(sv, s, c)[1]) + 1 if s.tracks.get(c) else 0 for c in (0, s.L)
    )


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


def _finish(d, m, busy, plain, named):
    """What is drawn once every part has its place: buses, names, rails, and straight rows."""
    drop_loose(d)
    join_facing(d, named, Scene)
    tidy(d)
    name_halves(d, Scene)
    draw_buses(d, busy, m)
    name_pins(d, m, Scene)
    draw_near(d, m)
    name_board_nets(d, m, Scene)
    rails(d, m.source, plain)
    tidy(d)
    align(d, m.cls)
    tidy(d)
    if over_wire(d):
        tidy(d)
    captions(d, m)  # first: a symbol that turns goes round a name, never into its place
    hang(d, m.neg)
    tidy(d)
    name_buses(d)
    captions(d, m)
