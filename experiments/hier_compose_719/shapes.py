"""Shapes a reader knows at a glance (#719, the owner's notes on projects not seen before): called by ``motifs.py``.

* ``arrays``: parts that are alike and share their nets (the LEDs of a matrix) stand in one column, and
  each shared net is one upright rail beside it;
* ``chained``: a filter stands on one straight wire, its parts to ground below;
* ``mirrored_groups``: a part, or a small chain of parts, that looks away from what it goes to is mirrored;
* ``brought_near``: small parts that only a name joins to a pin of the block are wired to it;
* ``short_tails``: the name of a net does not stand at the end of a long wire that carries nothing else;
* ``symbols_off_wires``: a supply symbol does not lie on a wire of its own net;
* ``small_first``: in a row of capacitors at a supply pin the smallest value is nearest to the pin;
* ``folded``: sections of a block that no wire joins stand in as many rows as the smallest paper wants,
  each with its title.

Each works on a copy that ``motifs`` keeps only when the engine's counts find no new fault.
"""
from __future__ import annotations

import collections
import itertools
import math
import re
from dataclasses import replace

TURNS = 8               # what a mirrored part has to save, in the router's price
TAIL, BENT = 40, 18     # a wire to a name: too long when straight, and when it bends twice
ALIKE = 4               # parts that are alike make an array
SECTION = 8             # pins of a part that makes a section of its own


def _key(text):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(text))]


def _pieces(d) -> dict:
    """``{(net, first point): (points, [pins])}`` of the whole drawing."""
    from motifs import _pins
    from tidy import _graph, _reach
    by, out = collections.defaultdict(list), {}
    for q in _pins(d):
        if q.net:
            by[q.net].append(q)
    for net, pins in by.items():
        near = _graph(d, net)
        while pins:
            reach = _reach(near, pins[0].at) | {pins[0].at}
            out[net, min(reach)] = reach, [q for q in pins if q.at in reach]
            pins = [q for q in pins if q.at not in reach]
    return out


def _flood(d, start, stop=(), pieces=None) -> set:
    """The parts that wires join to this one, not going through the pieces ``stop``."""
    pieces = {k: {q.ref for q in on} for k, (_r, on) in (pieces or _pieces(d)).items() if k not in stop}
    seen, todo = {start}, [start]
    while todo:
        ref = todo.pop()
        for refs in pieces.values():
            if ref in refs:
                todo += refs - seen
                seen |= refs
    return seen


def _carried(d, group, to, flip="", keep_text=False):
    """A copy with the parts of ``group``, and the wires, names and symbols only they use, put through
    ``to``; and the pins whose wire to the others is still to be drawn."""
    from motifs import _copy, _drop, _flip, _free_end, _piece
    from silkrein.schematic.authoring.rule_layout.grid import point
    new, outer, inner = _copy(d), [], {}
    for r in sorted(group):
        for q in d.pins(r):
            if not q.net:
                continue
            reach, on = _piece(d, q.net, q.at)
            if {o.ref for o in on} <= group:
                inner[q.net, min(reach)] = reach
            else:
                outer.append(q)
    moved = []
    for (net, _at), reach in sorted(inner.items()):
        moved.append((net, [w for w in d.wires if w[0] == net and w[1] in reach],
                      [g for g in d.powers if g[0] == net and g[1] in reach],
                      [x for x in d.labels if x[0] == net and x[1] in reach]))
        _drop(new, net, reach)
    for q in outer:
        _free_end(new, q, group)
    turned = {"left": "right", "right": "left"} if flip else {}
    for r in sorted(group):
        spots = {q.num: to(q.at) for q in d.pins(r)}
        p = d.parts[r]
        poses = [(p.rotation_deg, p.mirror)] if not flip else [_flip(p, flip), *itertools.product((0, 90, 180, 270), (None, "x", "y"))]
        for rot, mirror in poses:
            new.place(r, to(p.at_mm), rot, mirror)
            first = new.pins(r)[0]
            ex, ey = spots[first.num][0] - first.at[0], spots[first.num][1] - first.at[1]
            new.parts[r] = replace(new.parts[r], at_mm=point((new.parts[r].at_mm[0] + ex, new.parts[r].at_mm[1] + ey)))
            if all(math.dist(q.at, spots[q.num]) < 0.01 for q in new.pins(r)):
                break
        else:
            return None
        if keep_text or r in d.text or flip:
            new.text[r] = tuple((*to((c[0], c[1])), turned.get(c[2], c[2])) for c in d.captions(r))
    for net, wires, glyphs, names in moved:
        new.wires += [(net, *sorted((to(a), to(b)))) for _n, a, b in wires]
        new.powers += [(net, to(at), {90: 270, 270: 90}.get(t, t) if flip else t) for _n, at, t in glyphs]
        new.labels += [(net, to(at), turned.get(s, s)) for _n, at, s in names]
    return new, outer


def _joined(new, outer) -> bool:
    from motifs import _join
    for q in sorted(outer, key=lambda q: (q.net, q.ref, q.num)):
        end = next(o for o in new.pins(q.ref) if o.num == q.num)
        if not _join(new, q.net, [end]):
            return False
    return True


# --- parts that look away ---------------------------------------------------------------------------
def mirrored_groups(d, done):
    from motifs import _cost, _faults, _take, _worse
    from silkrein.schematic.authoring.rule_layout.grid import point, snap
    for _ in range(6):
        pieces, found = _pieces(d), []
        for (net, at), (_reach, on) in sorted(pieces.items()):
            if any(n == net for n, *_ in d.powers) or len(on) < 2:
                continue
            for r in sorted({q.ref for q in on if len(d.pins(q.ref)) == 2}):
                group = _flood(d, r, {(net, at)}, pieces)
                others = {q.ref for q in on} - {r}
                found.append(frozenset(group if not group & others else {r}))
        best, old = None, _faults(d)
        for group in sorted(set(found), key=sorted):
            if len(group) > 6 or any(len(d.pins(r)) > 2 for r in group):
                continue
            nets = {q.net for r in group for q in d.pins(r) if q.net}
            was = sum(_cost(d, n) for n in nets)
            xs, ys = zip(*(q.at for r in group for q in d.pins(r)), strict=True)
            if was < TURNS or max(xs) - min(xs) < 0.1:
                continue
            cx = snap((min(xs) + max(xs)) / 2)
            got = _carried(d, set(group), lambda p, cx=cx: point((2 * cx - p[0], p[1])), "y")
            if got is None or not got[1] or not _joined(*got):
                continue
            now = sum(_cost(got[0], n) for n in nets)
            if now < was - TURNS and (best is None or now - was < best[0]) and not _worse(old, _faults(got[0])):
                best = now - was, got[0]
        if best is None:
            return
        _take(d, best[1])
        done["parts mirrored"] += 1


# --- small parts at the pin that only a name joins them to --------------------------------------------
def brought_near(d, done):
    from motifs import _faults, _join, _on_wires, _price, _roomy, _take, _worse
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    ports = getattr(d, "port_names", {})
    rails = {n for n, *_ in d.powers}
    names = collections.Counter(n for n, *_ in d.labels)
    for net in sorted({n for n, k in names.items() if k > 1} - rails):
        for _ in range(4):
            pieces = _pieces(d)
            mine = [(on, reach) for (n, _a), (reach, on) in sorted(pieces.items()) if n == net]
            if len(mine) < 2:
                break
            home = max(mine, key=lambda t: max(len(d.pins(q.ref)) for q in t[0]))
            loose = []
            for on, reach in mine:
                group = _flood(d, on[0].ref, (), pieces)
                if on is not home[0] and len(group) < 4 and all(len(d.pins(r)) == 2 for r in group) and not any(
                        x[0] != net and x[1] in _reach_of(d, group) for x in d.labels):
                    loose.append((len(group), min(reach), group, on, reach))
            old, best = _faults(d), None
            for _n, _p, group, on, reach in sorted(loose, key=lambda t: t[:2]):
                bare = _without_name(d, net, reach)
                start = on[0]
                goals = sorted(home[1])
                spots = []
                for gx, gy in goals:
                    for dx, dy in itertools.product(range(-24, 26, 2), range(-10, 26, 2)):
                        spots.append((abs(dx) + abs(dy), point((gx + dx * G, gy + dy * G))))
                tried = 0
                for _c, spot in sorted(set(spots)):
                    ex, ey = spot[0] - start.at[0], spot[1] - start.at[1]
                    got = _carried(bare, group, lambda p, ex=ex, ey=ey: point((p[0] + ex, p[1] + ey)), keep_text=True)
                    if got is None or not all(_roomy(got[0], r, 0.6) for r in group):
                        continue
                    new = got[0]
                    before = len(new.wires)
                    end = next(o for o in new.pins(start.ref) if o.num == start.num)
                    if not _join(new, net, [end], _on_wires(new, net, home[1]) | set(home[1])):
                        continue
                    price = _price([(a, b) for _n2, a, b in new.wires[before - 1:]])
                    named = _one_name(new, net, bool(ports.get(net)) or net in ports)
                    if (best is None or price < best[0]) and not _worse(old, _faults(named)):
                        best = price, named
                    tried += 1
                    if tried > 24:
                        break
                if best:
                    break
            if best is None:
                break
            _take(d, best[1])
            done["small parts wired to their pin"] += 1


def _reach_of(d, group):
    return {p for reach, on in _pieces(d).values() if {q.ref for q in on} <= group for p in reach}


def _without_name(d, net, reach):
    """The drawing without the name of one piece and the wire that only led to it."""
    from motifs import _copy
    new = _copy(d)
    new.labels = [x for x in new.labels if x[0] != net or x[1] not in reach]
    _trim(new, net)
    return new


def _trim(d, net):
    """Take off the ends of wires that hold neither a pin nor a name nor a symbol."""
    from tidy import _graph, _pins, _rewired
    near = _graph(d, net)
    held = {q.at for q in _pins(d) if q.net == net} | {at for n, at, *_ in (*d.powers, *d.labels) if n == net}
    todo = [p for p in near if len(near[p]) == 1 and p not in held]
    while todo:
        p = todo.pop()
        if p in held or len(near[p]) != 1:
            continue
        q = next(iter(near[p]))
        near[p].discard(q)
        near[q].discard(p)
        todo.append(q)
    d.wires = _rewired(d, net, near)


def _one_name(d, net, wanted):
    """Once wires join all pins of the net, one name is enough, and an unnamed net needs none."""
    from motifs import _copy
    mine = [on for (n, _a), (_r, on) in _pieces(d).items() if n == net]
    if len(mine) > 1 or wanted or not net.startswith("Net-("):
        return d
    new = _copy(d)
    new.labels = [x for x in new.labels if x[0] != net]
    _trim(new, net)
    return new


# --- names at the end of a long wire ---------------------------------------------------------------------
def short_tails(d, done):
    from motifs import _copy, _cost, _faults, _take, _worse
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    from tidy import _graph
    rails = {n for n, *_ in d.powers}
    for net, at, side in sorted(d.labels):
        if net in rails or side not in ("left", "right"):
            continue
        near = _graph(d, net)
        held = {q.at for r in d.parts for q in d.pins(r) if q.net == net}
        if len(near.get(at, ())) != 1 or at in held:
            continue
        run = [at, next(iter(near[at]))]
        while run[-1] not in held and len(near[run[-1]]) == 2:
            run.append(next(p for p in near[run[-1]] if p != run[-2]))
        size = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in itertools.pairwise(run)) / G
        bends = sum((a[0] == b[0]) != (b[0] == c[0]) for a, b, c in zip(run, run[1:], run[2:], strict=False))
        if size < TAIL and not (bends > 1 and size > BENT):
            continue
        bare = _copy(d)
        bare.labels.remove((net, at, side))
        _trim(bare, net)
        points = set(_graph(bare, net)) | held
        old, was, best = _faults(d), _cost(d, net), None
        for p, way, k in itertools.product(sorted(points), (-1, 1), range(7)):
            new, tip = _copy(bare), point((p[0] + way * k * G, p[1]))
            if k:
                new.wires.append((net, *sorted((p, tip))))
            new.labels.append((net, tip, "right" if way > 0 else "left"))
            now = _cost(new, net) + k
            if (best is None or now < best[0]) and now < was - BENT and not _worse(old, _faults(new)):
                best = now, new
        if best:
            _take(d, best[1])
            done["names brought to their wire"] += 1


def symbols_off_wires(d, done):
    from motifs import _piece
    from tidy import _in_wires, _put
    for g in sorted(d.powers):
        if not _in_wires(d, g):
            continue
        old = list(d.wires), list(d.powers)
        d.powers.remove(g)
        reach, _on = _piece(d, g[0], g[1])
        if any(x[0] == g[0] and x[1] in reach for x in d.powers):
            continue                                    # the piece has another one
        if _put(d, g[0], sorted(reach), getattr(d, "port_names", {})):
            _trim(d, g[0])
            done["symbols off a wire"] += 1
        else:
            d.wires, d.powers = old


ROOM = 1.2              # mm between a symbol that points sideways and the body of a part


def symbols_apart(d, done):
    """A supply symbol that points sideways stands clear of the part it belongs to."""
    from motifs import _copy, _faults, _take, _worse
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    from tidy import _in_wires, _over

    def close(d, g):
        return any(_over(x, b, -ROOM) for x in d.glyph_boxes(*g) for r in d.parts for b in d.bodies(r).values())
    for g in sorted(d.powers):
        if not g[2] % 180 or not close(d, g):
            continue
        old = _faults(d)
        ways = [(k, way) for k in (1, 2, 3) for way in ((0, -1), (0, 1), (1, 0), (-1, 0))]
        for k, way in ways:
            new, to = _copy(d), point((g[1][0] + way[0] * k * G, g[1][1] + way[1] * k * G))
            glyph = (g[0], to, g[2])
            new.powers = [x for x in new.powers if x != g]
            off = (g[1][0] + way[0] * 0.3, g[1][1] + way[1] * 0.3)      # the pin may lie on the edge of the body
            if not Scene(new).free(g[0], off, to, touch=(g[1],), mine=lambda _p: True):
                continue
            new.wires = [*new.wires, (g[0], *sorted((g[1], to)))]
            if close(new, glyph) or not Scene(new).glyph_ok(glyph) or _in_wires(new, glyph) or any(
                    _over(x, b, -0.3) for x in new.glyph_boxes(*glyph) for b in Scene(new).numbers):
                continue
            new.powers = [*new.powers, glyph]
            if not _worse(old, _faults(new)):
                _take(d, new)
                done["symbols given room at a part"] += 1
                break


def sources_struck(d, by=0.3) -> list:
    """The nets that nothing drives and whose mark at the open wire end another wire or name runs through."""
    from silkrein.schematic.authoring.rule_layout.grid import segment_in_box
    from silkrein.schematic.authoring.rule_layout.sources import source_boxes
    from tidy import _over
    return sorted(net for net, (x0, y0, x1, y1) in source_boxes(d)
                  if any(n != net and segment_in_box(a, b, (x0 - by, y0, x1 + by, y1)) for n, a, b in d.wires)
                  or any(n != net and _over(d.label_box(n, at, side), (x0, y0, x1, y1), 0.1) for n, at, side in d.labels))


def sources_off_wires(d, done):
    """Such a wire ends before the other one, or beyond it; the name goes with its end."""
    from motifs import _copy, _faults, _take, _worse
    from silkrein.schematic.authoring.rule_layout.grid import G, drawn_width, point
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    from silkrein.schematic.authoring.rule_layout.sources import source_spot

    def dark(d):
        """Names whose bar a wire of the row above covers, by the letters that KiCad draws."""
        out = 0
        for n, (x, y), side in d.labels:
            if n.startswith("~{") and side in ("left", "right"):
                wide = drawn_width(re.sub(r"~\{|\}", "", n)) * (1 if side == "right" else -1)
                x0, x1 = sorted((x, x + wide))
                out += any(m != n and a[1] == b[1] and abs(a[1] - y + 2.54) < 0.4 and min(a[0], b[0]) < x1
                           and max(a[0], b[0]) > x0 for m, a, b in d.wires)
        return out
    for net in sources_struck(d):
        at, rot = source_spot(d, net)
        way = 1 if rot == 0 else -1                 # towards the rest of the wire
        i, (_n, a, b) = next((i, w) for i, w in enumerate(d.wires) if w[0] == net and at in w[1:])
        foot, old = b if at == a else a, _faults(d)
        long = round(abs(foot[0] - at[0]) / G)
        for k in sorted((k for k in range(-12, long)), key=lambda k: (abs(k), k)):
            tip = point((at[0] + way * k * G, at[1]))
            if not k or (k < 0 and not Scene(d).free(net, at, tip, touch=(at,))):
                continue
            new = _copy(d)
            new.wires[i] = (net, *sorted((foot, tip)))
            new.labels = [(n, tip if n == net and p[1] == at[1] and (p == at or (p[0] - tip[0]) * way < 0) else p, s) for n, p, s in new.labels]
            if net not in sources_struck(new, 1.0) and dark(new) <= dark(d) and not _worse(old, _faults(new)):
                _take(d, new)
                done["marks of undriven nets off a wire"] += 1
                break


def said_once(d, done):
    """One wire with its name twice in the same row, side by side, says it once."""
    from motifs import _piece
    kept = []
    for net, at, side in d.labels:              # the first name of a net is its port: it stays
        near = [p for n, p, _s in kept if n == net and p[1] == at[1] and abs(p[0] - at[0]) < 12]
        if near and any(p in _piece(d, net, at)[0] for p in near):
            done["names said twice taken off"] += 1
        else:
            kept.append((net, at, side))
    gone = {x[0] for x in d.labels if x not in kept}
    d.labels = kept
    for net in sorted(gone):
        _trim(d, net)


# --- small parts at the end of a detour ---------------------------------------------------------------------
DETOUR = 8              # steps of wire and bends a part must lose to be moved


def off_detours(d, done):
    """A small part between a signal and a supply or ground hangs on the straight wire of the signal, not at
    the end of a wire of its own that goes round other parts."""
    from motifs import _cost, _faults, _piece, _take, _worse
    for ref in sorted(d.parts, key=_key):
        pins = d.pins(ref)
        if len(pins) != 2 or not re.match("capacitor|resistor", str(d.kinds.get(ref))):
            continue
        foot = [q for q in pins if any(g[:2] == (q.net, q.at) for g in d.powers) and len(_piece(d, q.net, q.at)[1]) == 1]
        if len(foot) != 1:
            continue
        head = next(q for q in pins if q is not foot[0])
        if not head.net or any(g[0] == head.net for g in d.powers):
            continue
        old, cost = _faults(d), _cost(d, head.net)
        for new in _hangings(d, ref, head, foot[0]):
            if _cost(new, head.net) <= cost - DETOUR and not _worse(old, _faults(new)):
                _take(d, new)
                done["parts taken off a detour"] += 1
                break


def _hangings(d, ref, head, foot):
    """The drawing with the part at each place of the level wires it could hang on or stand on, the middle
    of a long wire first."""
    from motifs import _copy, _free_end, _under_name
    from silkrein.schematic.authoring.rule_layout.emission import _split
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    bare = _copy(d)
    _free_end(bare, head, {ref})
    bare.powers = [g for g in bare.powers if g[:2] != (foot.net, foot.at)]
    bare.parts.pop(ref)
    bare.text.pop(ref, None)
    down = d.is_ground(foot.net)
    runs = [(n, a, b) for n, a, b in bare.wires if n == head.net and a[1] == b[1] and abs(a[0] - b[0]) > 3 * G]
    for _n, a, b in sorted(runs, key=lambda w: (-abs(w[1][0] - w[2][0]), w)):
        x0, x1 = sorted((a[0], b[0]))
        mid = (x0 + x1) / 2
        for k in sorted(range(1, round((x1 - x0) / G)), key=lambda k, x0=x0, mid=mid: abs(x0 + k * G - mid)):
            at = point((x0 + k * G, a[1]))
            if _under_name(bare, head.net, at):
                continue
            new = _copy(bare)
            new.parts[ref] = d.parts[ref]
            for rot in (0, 180, 90, 270):
                new.place(ref, at, rot)
                q = next(q for q in new.pins(ref) if q.num == head.num)
                if q.out == ((0, -1) if down else (0, 1)):
                    c = new.parts[ref].at_mm
                    new.place(ref, (c[0] + at[0] - q.at[0], c[1] + at[1] - q.at[1]), rot)
                    break
            end = next(q for q in new.pins(ref) if q.num == foot.num).at
            glyph = (foot.net, end, 0)
            boxes = [new.body(ref), *new.glyph_boxes(*glyph), *(new.text_box(t, x, y, j) for t, (x, y, j) in zip(
                (ref, new.parts[ref].value), new.captions(ref), strict=False))]
            room = Scene(bare)
            if all(room.clear(b, 0.3) for b in boxes):
                new.powers.append(glyph)
                new.wires = _split(new.wires, head.net, at)
                yield new


# --- the name of a port on its own wire -----------------------------------------------------------------------
def struck(d, ports) -> list:
    """The ports whose name one of their own wires runs through: ``[place in the list of names]``."""
    from silkrein.schematic.authoring.rule_layout.grid import segment_in_box
    from tidy import _name_boxes
    return [i for i, (net, _at, _side, flag, (x0, y0, x1, y1)) in enumerate(_name_boxes(d, ports))
            if flag and any(n == net and segment_in_box(a, b, (x0 + 0.5, y0 + 0.2, x1 - 0.5, y1 - 0.2)) for n, a, b in d.wires)]


def ports_off_wires(d, done):
    """Such a name goes to the end of the wire, or to a short wire that leaves it."""
    from motifs import _copy, _faults, _on_wires, _take, _worse
    from silkrein.schematic.authoring.rule_layout.emission import _split
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    from tidy import _name_boxes
    ports = d.port_names
    for net in [d.labels[i][0] for i in struck(d, ports)]:
        i = next(k for k, x in enumerate(d.labels) if x[0] == net)
        old, was = _faults(d), d.labels[i][1]
        away = {"right": (1, 0), "left": (-1, 0), "up": (0, -1), "down": (0, 1)}
        ways = sorted(((abs(p[0] - was[0]) + abs(p[1] - was[1])) / G + 3 * k + (12 if side in ("up", "down") else 0), k, p, side)
                      for p in _on_wires(d, net) for side in away for k in (0, 1, 2, 4))
        for _price, k, p, side in ways:
            tip = point((p[0] + away[side][0] * k * G, p[1] + away[side][1] * k * G))
            new = _copy(d)
            new.labels[i] = (net, tip, side)
            if k:
                if not Scene(d).free(net, p, tip, touch=(p,)):
                    continue
                new.wires = [*_split(new.wires, net, p), (net, *sorted((p, tip)))]
            box = _name_boxes(new, ports)[i][-1]
            inner = {"right": (box[0] + 0.3, *box[1:]), "left": (*box[:2], box[2] - 0.3, box[3]),
                     "up": (*box[:3], box[3] - 0.3), "down": (box[0], box[1] + 0.3, *box[2:])}[side]
            bare = _copy(new)
            bare.labels.pop(i)
            if Scene(bare).clear(inner, 0.1) and not _worse(old, _faults(new)):
                _take(d, new)
                done["port names taken off their wire"] += 1
                break


# --- rows of capacitors -------------------------------------------------------------------------------------
_SIZE = re.compile(r"\s*(\d+(?:\.\d+)?)\s*([pnuµm]?)F?\b(\d*)", re.I)
_UNIT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1.0}


def farads(value):
    """What the value says, or nothing: a part number says nothing."""
    m = _SIZE.match(str(value))
    if not m or not (m[2] or "." in m[1]):
        return None
    return float(m[1] + ("." + m[3] if m[3] else "")) * _UNIT[m[2].lower()]


def banked(d, done):
    """Capacitors side by side on one supply share its wire and one symbol: with a symbol each they look as if
    each were for something else."""
    from motifs import _copy, _faults, _piece, _take, _worse
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    rails = {n for n, *_ in d.powers}
    caps = sorted(((q.at[1], q.at[0], q.net, r) for r in d.parts if "capacitor" in str(d.kinds.get(r)) and len(d.pins(r)) == 2
                   for q in d.pins(r) if q.net in rails and q.out == (0, -1)), key=lambda t: t[:2])
    for a, b in itertools.pairwise(caps):
        if a[0] != b[0] or a[2] != b[2] or b[1] - a[1] > 45:
            continue
        net, one, two = a[2], (a[1], a[0]), (b[1], b[0])
        left, right = _piece(d, net, one), _piece(d, net, two)
        if two in left[0] or any(len(d.pins(q.ref)) != 2 for q in (*left[1], *right[1])):
            continue
        new = _copy(d)
        kept = [g for g in d.powers if g[0] == net and g[1] in left[0]]
        new.powers = [g for g in d.powers if g[0] != net or g[1] not in left[0] | right[0]]
        if not kept or not Scene(new).free(net, one, two, touch=(one, two)):
            continue
        new.powers += kept
        new.wires.append((net, one, two))
        _trim(new, net)
        if not _worse(_faults(d), _faults(new)):
            _take(d, new)
            done["capacitors put on one wire"] += 1


def small_first(d, done):
    from motifs import _piece
    rows = collections.defaultdict(list)
    for r, p in sorted(d.parts.items()):
        pins = d.pins(r)
        if "capacitor" not in str(d.kinds.get(r)) or len(pins) != 2 or not all(q.net for q in pins):
            continue
        top = next((q for q in pins if not d.is_ground(q.net)), None)
        if top is None or not any(d.is_ground(q.net) for q in pins) or farads(p.value) is None:
            continue
        reach, on = _piece(d, top.net, top.at)
        rows[top.net, min(reach), p.symbol, p.rotation_deg, p.mirror, top.num, top.at[1]].append((r, top, on))
    for (net, *_), row in sorted(rows.items(), key=lambda t: str(t[0])):
        chips = [q for q in row[0][2] if len(d.pins(q.ref)) > 2 and d.kinds.get(q.ref) != "connector"]
        if len(row) < 2 or not chips:
            continue
        pin = min(chips, key=lambda q: min(math.dist(q.at, t.at) for _r, t, _o in row))
        places = sorted((r for r, *_ in row), key=lambda r: math.dist(next(t.at for s, t, _o in row if s == r), pin.at))
        want = sorted(places, key=lambda r: (farads(d.parts[r].value), places.index(r)))
        told = len({farads(d.parts[r].value) for r in want}) > 1
        if want == places:
            if told:
                _tell(d, f"{want[0]} closest to {pin.ref} pin {pin.num}", {want[0]}, done, "capacitors told where")
            continue
        at = {r: d.parts[r].at_mm for r in places}
        text = {r: d.captions(r) for r in places}
        for new, old in zip(want, places, strict=True):
            d.parts[new] = replace(d.parts[new], at_mm=at[old])
            d.text[new] = tuple(text[old])
        done["small capacitors nearest to the pin"] += 1
        if told:
            _tell(d, f"{want[0]} closest to {pin.ref} pin {pin.num}", {want[0]}, done, "capacitors told where")


def _tell(d, text, group, done, why):
    """A short comment beside these parts, where there is room for it."""
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    x0, y0, x1, y1 = _extent(d, group)
    for x, y in ((x0, y1 + 2 * G), (x0, y1 + 4 * G), (x0, y0 - 2 * G), (x0, y0 - 4 * G), (x1 + G, (y0 + y1) / 2), (x0, y1 + 7 * G)):
        spot = point((round(x / G) * G, round(y / G) * G))
        if Scene(d).clear(d.note_box(text, spot), 0.4):
            d.note(text, spot)
            done[why] += 1
            return


def told(d, done, feeds, decouples):
    """Capacitors that stand apart from every chip: whom their supply feeds, or what the circuit says."""
    said = set()
    for (net, _at), (_reach, on) in sorted(_pieces(d).items()):
        caps = sorted({q.ref for q in on if "capacitor" in str(d.kinds.get(q.ref))}, key=_key)
        if not caps or d.is_ground(net):
            continue
        if net in feeds and net not in said and all(len(d.pins(q.ref)) == 2 for q in on) and len(caps) == len({q.ref for q in on}):
            said.add(net)
            served = any("bypass" in t and re.match(r"\w+", t)[0] in caps for t, _at in d.notes if re.match(r"\w", t))
            if " from " in feeds[net] or not served:            # the comment there names the pins already
                _tell(d, feeds[net], set(caps[:1]), done, "supplies told whom they feed")
        for r in caps:
            if decouples.get(r):
                _tell(d, f"{r} is for {decouples[r]}", {r}, done, "capacitors told for whom")


# --- parts that are alike --------------------------------------------------------------------------------------
def arrays(d, done):
    by = collections.defaultdict(list)
    for r, p in sorted(d.parts.items(), key=lambda t: _key(t[0])):
        by[p.symbol].append(r)
    for _symbol, refs in sorted(by.items()):
        if len(refs) < ALIKE or d.buses:
            continue
        nets = {r: {q.num: q.net for q in d.pins(r)} for r in refs}
        shared = [n for n in nets[refs[0]] if nets[refs[0]][n] and all(nets[r].get(n) == nets[refs[0]][n] for r in refs)]
        shared = [n for n in shared if not d.is_ground(nets[refs[0]][n]) and not any(x[0] == nets[refs[0]][n] for x in d.powers)]
        if len(shared) > 1 and len({nets[refs[0]][n] for n in shared}) == len(shared):
            new = _column(d, refs, shared, {n: nets[refs[0]][n] for n in shared})
            if new is not None:
                from motifs import _faults, _take, _worse
                if not _worse(_faults(d), _faults(new), crossings=len(refs) * len(shared) * (len(shared) - 1) // 2 + 8):
                    _take(d, new)
                    done["arrays in a column"] += 1


def _column(d, refs, shared, nets):
    from motifs import _copy, _drop, _piece
    from silkrein.schematic.authoring.rule_layout.grid import G, drawn_width, point
    refs = sorted(refs, key=lambda r: _key(next((q.net for q in d.pins(r) if q.net and q.num not in shared), r)))
    pose = collections.Counter((d.parts[r].rotation_deg, d.parts[r].mirror) for r in refs
                               if {q.out for q in d.pins(r) if q.num in shared} in ({(1, 0)}, {(-1, 0)}))
    own = {q.net for r in refs for q in d.pins(r) if q.net and q.num not in shared}
    many = collections.Counter(q.net for r in d.parts for q in d.pins(r) if q.net in own)
    if not pose or any(v > 1 for v in many.values()):
        return None
    (rot, mirror), _n = pose.most_common(1)[0]
    way = next(q.out[0] for r in refs if (d.parts[r].rotation_deg, d.parts[r].mirror) == (rot, mirror)
               for q in d.pins(r) if q.num in shared)
    stop = {(n, min(reach)) for (n, _a), (reach, _on) in _pieces(d).items() if n in nets.values()}
    groups, seen = [], set(refs)
    for r in sorted(d.parts, key=_key):
        if r not in seen:
            group = _flood(d, r, stop)
            if group & set(refs) or len(group) > 8:
                return None
            groups.append(group)
            seen |= group
    new = _copy(d)
    for n in nets.values():                                 # the shared nets are drawn anew
        new.wires = [w for w in new.wires if w[0] != n]
        new.labels = [x for x in new.labels if x[0] != n]
    named = {x[0] for x in d.labels}
    for r in refs:
        for q in d.pins(r):
            if q.net and q.num not in shared:
                _drop(new, q.net, _piece(new, q.net, q.at)[0])
    box, x0, y0 = d.body(refs[0]), *d.parts[refs[0]].at_mm
    tall = max(box[3] - box[1], box[2] - box[0])
    step = (math.ceil(tall / G / 2) * 2 + 4) * G            # two lines of text between two parts
    others = _copy(new)
    for r in refs:
        others.parts.pop(r)
    rows, ends = {n: [] for n in shared}, []
    for i, r in enumerate(refs):
        new.place(r, point((x0, y0 + i * step)), rot, mirror)
        new.text.pop(r, None)
        for q in new.pins(r):
            if q.num in shared:
                rows[q.num].append(q.at)
            elif q.net:
                wide = math.ceil(drawn_width(q.net) / G) + 1
                tip = point((q.at[0] + q.out[0] * wide * G, q.at[1]))
                new.wires.append((q.net, *sorted((q.at, tip))))
                new.labels.append((q.net, tip, "left" if q.out[0] > 0 else "right"))
        ends.append(new.body(r))
    order = sorted(shared, key=lambda n: rows[n][0][1])
    place = {nets[n]: k for k, n in enumerate(order)}       # what drives the first rail stands first
    groups.sort(key=lambda g: min((place[q.net] for r in g for q in d.pins(r) if q.net in place), default=len(order)))
    top = math.floor(min(b[1] for b in ends) / G) * G       # a body may end between two lines of the grid
    rail = {}
    for j, n in enumerate(order):
        x = rows[n][0][0] + way * (4 + 4 * j) * G
        rail[n] = x
        high = point((x, top - (1 + 2 * (len(order) - j)) * G)) if nets[n] in named else (x, rows[n][0][1])
        stops = [high, *((x, p[1]) for p in rows[n])]
        new.wires += [(nets[n], point(a), point(b)) for a, b in itertools.pairwise(stops) if a != b]
        new.wires += [(nets[n], *sorted((p, point((x, p[1]))))) for p in rows[n]]
        if nets[n] in named:
            new.labels.append((nets[n], high, "right" if way > 0 else "left"))
    return _beside(new, groups, set(nets.values()), max(rail.values()) if way > 0 else min(rail.values()), way, top)


def _beside(new, groups, shared, edge, way, top):
    """The other parts of the block, each group as it was drawn, one below the other beside the rails."""
    from motifs import _join
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    y = top
    for group in groups:
        x0, y0, x1, y1 = _extent(new, group)
        ex = edge + way * 10 * G - (x0 if way > 0 else x1)
        ey = y - y0
        ex, ey = round(ex / G) * G, round(ey / G) * G

        def to(p, ex=ex, ey=ey):
            return point((p[0] + ex, p[1] + ey))
        got = _carried(new, group, to, keep_text=True)
        if got is None:
            return None
        moved = got[0]
        new.wires, new.labels, new.powers, new.parts, new.text = moved.wires, moved.labels, moved.powers, moved.parts, moved.text
        y += y1 - y0 + 6 * G
    for group in groups:
        for r in sorted(group):
            for q in new.pins(r):
                if q.net in shared and not _join(new, q.net, [q]):
                    return None
    return new


def chained(d, done):
    """A block that is one chain (a filter between a chip and an antenna) stands on one straight wire: its name at
    the left, the parts to ground below their place on it, the part it leads to at its end."""
    from motifs import _cost, _faults, _take, _worse
    way = None if d.buses else _chain(d)
    new = way and _in_line(d, *way)
    if not new or _worse(_faults(d), _faults(new)):
        return
    if sum(_cost(d, n) - _cost(new, n) for n in {w[0] for w in (*d.wires, *new.wires)}) > TURNS:
        _take(d, new)
        done["chains on a straight wire"] += 1


def _chain(d):
    """``(nets, parts between them, {net: parts to ground}, the part at the end)``, or nothing."""
    from motifs import _is_rail
    steps, feet, last, on = {}, collections.defaultdict(list), [], collections.defaultdict(list)
    for r in sorted(d.parts, key=_key):
        pins = d.pins(r)
        nets = [q.net for q in pins if q.net and not d.is_ground(q.net)]
        if any(_is_rail(d, n) for n in nets) or not nets:
            return None
        if len(pins) == 2 and len(set(nets)) == 2:
            steps[r] = nets
            for n in nets:
                on[n].append(r)
        elif len(pins) == 2 and len(nets) == 1 and all(q.net for q in pins):
            feet[nets[0]].append(r)
        else:
            last.append((r, nets))
    ends = [n for n, refs in on.items() if len(refs) == 1]
    named = {x[0] for x in d.labels}
    if len(steps) < 2 or not feet or len(ends) != 2 or len(last) != 1 or len(last[0][1]) != 1 or last[0][1][0] not in ends:
        return None
    goal = last[0][1][0]
    path, parts = [next(n for n in ends if n != goal)], []
    while path[-1] != goal:
        r = next((r for r in on[path[-1]] if r not in parts), None)
        if r is None:
            return None
        parts.append(r)
        path.append(next(n for n in steps[r] if n != path[-1]))
    if len(parts) < len(steps) or set(feet) - set(path) or named != {path[0]}:
        return None
    return path, parts, feet, last[0][0]


def _in_line(d, path, parts, feet, last):
    from motifs import _copy, _stand
    from silkrein.schematic.authoring.rule_layout.grid import G, drawn_width, point
    from tidy import _put
    new = _copy(d)
    new.wires, new.labels, new.powers, new.text = [], [], [], {}
    x, y = (round(v / G) * G for v in _extent(d, set(d.parts))[:2])
    at = [point((x, y))]
    new.labels.append((path[0], at[0], "right"))
    x += (math.ceil(drawn_width(path[0]) / G) + 1) * G
    for i, net in enumerate(path):
        for r in feet.get(net, ()):
            top = next(q for q in new.pins(r) if q.net == net)
            x += 0 if len(at) == 1 and not i else 3 * G
            if not _stand(new, r, top.num, point((x, y))):
                return None
            at.append(point((x, y)))
            foot = next(q for q in new.pins(r) if q.num != top.num)
            new.powers.append((foot.net, foot.at, 0))
            x += math.ceil(max(drawn_width(r), drawn_width(str(d.parts[r].value or ""))) / G) * G      # its texts
        if i < len(parts):
            x += 0 if len(at) == 1 else 3 * G
            far = _lying(new, parts[i], net, point((x, y)))
            if far is None:
                return None
            at.append(point((x, y)))
        else:
            q = next(q for q in new.pins(last) if q.net == net)
            if q.out == (1, 0):
                return None
            x += 4 * G
            tip = point((x, y - 2 * G * q.out[1]))
            home = new.parts[last].at_mm
            new.place(last, point((home[0] + tip[0] - q.at[0], home[1] + tip[1] - q.at[1])),
                      new.parts[last].rotation_deg, new.parts[last].mirror)
            at += [point((x, y)), tip]
        new.wires += [(net, *sorted(w)) for w in itertools.pairwise(at) if w[0] != w[1]]
        if i < len(parts):
            at, x = [far], far[0]
    for q in new.pins(last):
        if q.net and d.is_ground(q.net) and not _put(new, q.net, [q.at], getattr(d, "port_names", {})):
            return None
    return new


def _lying(d, ref, net, at):
    """Lay a part with two pins down with its pin on ``net`` at this point, looking left; where the other pin is."""
    from silkrein.schematic.authoring.rule_layout.grid import point
    for turn in (0, 90, 180, 270):
        d.place(ref, d.parts[ref].at_mm, turn, None)
        q = next(q for q in d.pins(ref) if q.net == net)
        if q.out == (-1, 0):
            home = d.parts[ref].at_mm
            d.place(ref, point((home[0] + at[0] - q.at[0], home[1] + at[1] - q.at[1])), turn, None)
            return next(q.at for q in d.pins(ref) if q.net != net)
    return None


def _extent(d, group):
    """What the parts of the group and their own wires, names and symbols cover."""
    from tidy import _name_boxes
    boxes = [b for r in group for b in d.bodies(r).values()]
    boxes += [d.text_box(t, x, y, j) for r in group for t, (x, y, j) in zip((r, d.parts[r].value), d.captions(r), strict=False)]
    reach = _reach_of(d, group)
    boxes += [(*p, *p) for p in reach] + [(*q.at, *q.at) for r in group for q in d.pins(r)]
    own = {(q.net, p) for r in group for q in d.pins(r) if q.net for p in reach}
    boxes += [b for g in d.powers if (g[0], g[1]) in own for b in d.glyph_boxes(*g)]
    boxes += [b for n, at, _s, _f, b in _name_boxes(d, getattr(d, "port_names", {})) if (n, at) in own]
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


# --- sections in rows -------------------------------------------------------------------------------------------
NEAR = 0.5              # mm between the words of a part and the name of a symbol
UNTITLED: list = []     # sections of a chip that the plan gives no title


def paper_for(w, h, papers) -> int:
    """The place in ``papers`` of the smallest that takes this much, clear of the title block."""
    return next((i for i, (_n, pw, ph) in enumerate(papers) if w <= pw - 45 and h <= ph - 45
                 and not (w > pw - 125 and h > ph - 60)), len(papers))


def on_its_paper(d, papers):
    """``(the drawing in the middle, the paper)``: the layout chose a paper before the passes here changed
    the size of the drawing."""
    from silkrein.schematic.authoring.rule_layout.document import _ink, on_page
    ink = _ink(d)
    w, h = (max(b[i + 2] for b in ink) - min(b[i] for b in ink) for i in (0, 1))
    k = paper_for(w, h, papers)
    return on_page(d, papers[k][0]) if k < len(papers) else None


def ends_off(d, done):
    """A wire that runs on past its last name, pin or symbol is cut there; what underlines a name stays."""
    from silkrein.schematic.authoring.rule_layout.sources import fed_nets
    from tidy import _dangling, _graph, _pins, _rewired
    for net in sorted({n for n, *_ in d.wires} - set(fed_nets(d))):
        if not _dangling(d, net):
            continue
        near = _graph(d, net)
        held = {q.at for q in _pins(d) if q.net == net} | {at for n, at, *_ in d.powers if n == net}
        todo = sorted(p for p in near if len(near[p]) == 1 and p not in held)
        while todo:
            p = todo.pop()
            if p in held or len(near[p]) != 1:
                continue
            run = [p, next(iter(near[p]))]
            i = 0 if run[1][1] == p[1] else 1
            while run[-1] not in held and len(near[run[-1]]) == 2:
                new = next(q for q in near[run[-1]] if q != run[-2])
                if new[1 - i] != p[1 - i]:
                    break
                run.append(new)
            end = _under_name(d, net, p, run[-1], i)
            for a, b in itertools.pairwise(run):
                near[a].discard(b)
                near[b].discard(a)
            if end != run[-1]:
                near.setdefault(end, set()).add(run[-1])
                near[run[-1]].add(end)
            elif all(at != end for n, at, *_ in d.labels if n == net):
                todo.append(end)
            if end != p:
                done["loose wire ends cut"] += 1
        d.wires = _rewired(d, net, near)


def _under_name(d, net, p, q, i):
    """How far from ``q`` towards its loose end ``p`` a wire is needed for the names of the net on it."""
    from silkrein.schematic.authoring.rule_layout.grid import G
    way, need = 1 if p[i] > q[i] else -1, 0.0
    for n, at, side in d.labels:
        if n == net and at[1 - i] == p[1 - i] and min(p[i], q[i]) - 0.01 <= at[i] <= max(p[i], q[i]) + 0.01:
            box = d.label_box(n, at, side)
            level = (side in ("left", "right")) == (i == 0)
            need = max(need, (at[i] - q[i]) * way, (box[i + 2 if way > 0 else i] - q[i]) * way if level else 0)
    size = min(math.ceil(need / G - 0.01) * G, abs(p[i] - q[i]))
    end = [q[0], q[1]]
    end[i] = round(q[i] + way * size, 4)
    return tuple(end) if size > 0.01 else q


def notes_apart(d, done):
    """A comment that touches a symbol or the words of a part moves a little."""
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    from tidy import _over
    for i, (text, at) in enumerate(list(d.notes)):
        near = [b for g in d.powers for b in d.glyph_boxes(*g)]
        near += [d.text_box(s, *c) for r in d.parts for s, c in zip((r, d.parts[r].value), d.captions(r), strict=False)]
        if not any(_over(d.note_box(text, at), b, -0.2) for b in near):
            continue
        d.notes.pop(i)
        rest = Scene(d)
        for x, y in sorted(itertools.product(range(-6, 7), repeat=2), key=lambda s: (abs(s[0]) + abs(s[1]), s)):
            spot = point((at[0] + x * G, at[1] + y * G))
            if rest.clear(d.note_box(text, spot), 0.4) and not any(_over(d.note_box(text, spot), b, -0.4) for b in near):
                at = spot
                done["comments moved off a symbol"] += 1
                break
        d.notes.insert(i, (text, at))


def captions_apart(d, done):
    """The words of a small part stand clear of the names beside them."""
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    from tidy import _name_boxes, _over
    for r in sorted(d.parts):
        was = d.captions(r)
        words = (r, d.parts[r].value)
        names = [b for g in d.powers for b in d.glyph_boxes(*g)[1:]]
        nets = [b for *_x, b in _name_boxes(d, getattr(d, "port_names", {}))]
        if len(d.pins(r)) > 3 or not any(_over(d.text_box(s, *c), b, -by) for s, c in zip(words, was, strict=True)
                                         for by, bs in ((NEAR, names), (0.1, nets)) for b in bs):
            continue
        d.text[r] = ((-1e4, -1e4, ""), (-1e4, -1e4, ""))
        rest = Scene(d)
        x0, y0, x1, y1 = d.body(r)
        tries = [tuple((x, round(y + k * NEAR, 4), j) for x, y, j in was) for k in (0.5, 1, 2, -0.5, -1, -2, 3, -3)]
        if all(not q.out[1] for q in d.pins(r)):            # a part that lies: its words on the other side
            tries += [(((x0 + x1) / 2, y1 + 1.5, ""), ((x0 + x1) / 2, y1 + 3.4, "")), (((x0 + x1) / 2, y0 - 3.4, ""), ((x0 + x1) / 2, y0 - 1.5, ""))]
        for to in tries:
            boxes = [d.text_box(s, *c) for s, c in zip(words, to, strict=True)]
            if all(rest.clear(b) and not any(_over(b, n, -by) for by, ns in ((NEAR, names), (0.1, nets)) for n in ns) for b in boxes):
                d.text[r] = to
                done["words moved off a name"] += 1
                break
        else:
            d.text[r] = was


def folded(d, done, papers, titles):
    """Sections that no wire joins, in rows on the smallest paper that takes them."""
    from motifs import _copy, _faults, _take, _worse
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    if d.buses or sum(len(d.pins(r)) > SECTION for r in d.parts) < 2:
        return
    base = _copy(d)
    _parted(base)
    pieces, groups, seen = _pieces(base), [], set()
    for r in sorted(base.parts, key=lambda r: base.parts[r].at_mm):
        if r not in seen:
            groups.append(_flood(base, r, (), pieces))
            seen |= groups[-1]
    boxes = [_extent(base, g) for g in groups]
    if len(groups) < 2:
        return
    heads = [next((r for r in sorted(g) if r in titles), None) for g in groups]
    UNTITLED.extend(r for g, h in zip(groups, heads, strict=True) if not h for r in sorted(g)
                    if re.fullmatch(r"[A-Z]+\d+[A-Z]+", r) and len(d.pins(r)) > SECTION)
    sizes = [(b[2] - b[0], b[3] - b[1] + (5 if h else 0)) for b, h in zip(boxes, heads, strict=True)]

    whole = _extent(base, set(base.parts))
    now = paper_for(whole[2] - whole[0], whole[3] - whole[1], papers)
    best = None
    for wide in sorted({sum(s[0] + 12 for s in sizes[i:j]) for i in range(len(sizes)) for j in range(i + 1, len(sizes) + 1)}):
        rows, spots = [[0.0, 0.0, 0.0]], []
        for w, h in sizes:
            if rows[-1][0] and rows[-1][0] + w > wide:
                rows.append([0.0, rows[-1][1] + rows[-1][2] + 10, 0.0])
            spots.append((rows[-1][0], rows[-1][1]))
            rows[-1][0] += w + 12
            rows[-1][2] = max(rows[-1][2], h)
        w, h = max(r[0] for r in rows) - 12, rows[-1][1] + rows[-1][2]
        rank = paper_for(w, h, papers), len(rows), w
        if best is None or rank < best[0]:
            best = rank, spots
    if best is None or best[0][0] >= now and not any(heads):
        return
    new = base
    x0, y0 = whole[:2]
    fold = best[0][0] < now
    for g, b, h, spot in zip(groups, boxes, heads, best[1], strict=True):
        ex, ey = (round((x0 + spot[0] - b[0]) / G) * G, round((y0 + spot[1] - b[1] + (5 if h else 0)) / G) * G) if fold else (0, 0)
        if fold:
            got = _carried(new, g, lambda p, ex=ex, ey=ey: point((p[0] + ex, p[1] + ey)), keep_text=True)
            if got is None or got[1]:
                return
            new.notes, new = [*new.notes], got[0]
        if h:
            new.notes.append((titles[h], point((b[0] + ex, b[1] + ey - 2.5))))
    if not _worse(_faults(d), _faults(new)):
        _take(d, new)
        done["sections in rows"] += fold
        done["sections with a title"] += sum(h is not None for h in heads)


def _parted(d):
    """A supply wire between two sections is cut; both sides keep a symbol."""
    from tidy import _chains, _cut
    for net in sorted({n for n, *_ in d.powers}):
        for _ in range(4):
            for run in _chains(d, net):
                if _cut(d, net, run, getattr(d, "port_names", {})):
                    break
            else:
                break
