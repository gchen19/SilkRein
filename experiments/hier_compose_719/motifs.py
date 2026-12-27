"""Small groups of parts put where the owner expects them (#719, second critique): called by ``tidy.py``.

``tidy`` moves wires, names and symbols; these passes move parts too, and draw the wires again with a
router on the drawing grid. Each works on a copy, and the copy is kept only when the engine's own
counts (``metrics``) find no new fault in it.

* ``at_their_pin``: a capacitor that stands alone hangs on the wire of the supply pin it is for, and
  so does the resistor that holds a gate;
* ``mirrored``: a small part that looks away from what it is wired to is turned over, and a diode
  pair whose common pin is a supply has that pin up;
* ``guards_wired``: a protection part stands below the rows of its connector, wired to them;
* ``one_pattern``: a wire that wanders is drawn again, with its name on the row of its pin;
* ``bars_shown``: the bar over the name of an active-low signal does not lie under the next wire: the
  name moves along its wire, or its stub grows, so that such names stand in steps.
"""
from __future__ import annotations

import collections
import copy
import heapq
import itertools
import math
from dataclasses import replace

BEND, CROSS = 5, 9      # what a bend and a crossing cost the router, in grid steps
STEPS = 60000           # and how far it looks
PAPERS = (("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594))
TITLES: dict = {}       # {unit of a chip: what its section is}; these three are set for each block
FEEDS: dict = {}        # {supply: whom it feeds, in words}
DECOUPLES: dict = {}    # {capacitor: the part it is for}


def _copy(d):
    d = copy.copy(d)
    d.wires, d.labels, d.powers, d.notes = list(d.wires), list(d.labels), list(d.powers), list(d.notes)
    d.parts, d.text = dict(d.parts), dict(d.text)
    return d


def _take(d, new):
    for k in ("wires", "labels", "powers", "notes", "parts", "text"):
        setattr(d, k, getattr(new, k))


def _faults(d) -> collections.Counter:
    """The engine's counts, texts and symbols on the shape of a port, and pins that lost their net."""
    from silkrein.schematic.authoring.rule_layout.counts import metrics
    from silkrein.schematic.authoring.rule_layout.grid import segment_in_box
    from tidy import _name_boxes, _over, text_faults, wrong_nets
    import shapes
    ports = getattr(d, "port_names", {})
    out = collections.Counter(metrics(d)["counts"])
    out["texts"] = len(text_faults(d, ports))
    out["apart"] = len(_apart(d))
    out["wrong nets"] = len(wrong_nets(d))
    flags = [(n, b) for n, _at, _s, flag, b in _name_boxes(d, ports) if flag]
    solid = [b for g in d.powers for b in d.glyph_boxes(*g)] + [b for x in d.parts for b in d.bodies(x).values()]
    out["on_port"] = sum(_over(f, b, 0.1) for _n, f in flags for b in solid) + sum(
        n != net and segment_in_box(a, b, f) for n, f in flags for net, a, b in d.wires)
    out["struck"] = len(shapes.struck(d, ports))
    return out


def _apart(d) -> list:
    """Nets in pieces of which one has no name and no symbol, and wires that hold no pin."""
    pins, out = collections.defaultdict(set), []
    for q in _pins(d):
        if q.net:
            pins[q.net].add(q.at)
    said = collections.defaultdict(set)
    for n, at, *_ in (*d.powers, *d.labels):
        said[n].add(at)
    for ms, *_ in d.buses:
        for n in ms:
            pins.pop(n, None)               # a bus holds these together
    for n, own in pins.items():
        left, pieces = own | said[n], []
        while left:
            piece = _piece(d, n, min(left))[0]
            pieces.append(piece)
            left = left - piece
        if len(pieces) > 1:
            out += [n for piece in pieces if not piece & said[n]]
        out += [n for piece in pieces if not piece & own]
    return out


def _worse(old, new, crossings=0) -> bool:
    return any(n > old[k] + (crossings if k == "crossing" else 0) for k, n in new.items())


# --- the router -------------------------------------------------------------------------------
class Router:
    """The shortest quiet way over the grid between what is on the sheet."""

    def __init__(self, d, net):
        from silkrein.schematic.authoring.rule_layout.grid import G
        from silkrein.schematic.authoring.rule_layout.scene import Scene
        from tidy import _name_boxes
        self.g, self.net = G, net
        sc = Scene(d)
        self.solid = [(b, 0.3) for b in sc.bodies] + [(b, 0.15) for b in sc.texts] + [
            (b, -0.4 if g[0] == net else 0.4) for g in d.powers for b in d.glyph_boxes(*g)] + [(b, 0.1) for b in sc.crosses]
        own = [d.label_box(*x) for x in d.labels if x[0] == net]
        self.solid += [(b, 0.1) for n, _at, _s, flag, b in _name_boxes(d, getattr(d, "port_names", {}))
                       if flag and n != net]
        self.solid = [(b, p) for b, p in self.solid if b not in own]
        self.points, self.level, self.upright = set(), {}, {}
        self.taken = set()                      # edges that run on a foreign wire or pin
        for n, a, b in [*d.wires, *((n, a, b) for a, b, n in sc.stubs)]:
            if n == net and n is not None:
                continue
            (x0, x1), (y0, y1) = (sorted(v) for v in zip(self.of(a), self.of(b), strict=True))
            line = [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
            self.points |= {line[0], line[-1]}
            for p in line[1:-1]:
                (self.level if y0 == y1 else self.upright)[p] = n
            self.taken |= {frozenset(e) for e in itertools.pairwise(line)}
        self.points |= {self.of(at) for at, n, _r, _o in sc.pins if n != net}
        self.points |= {self.of(at) for n, at, *_ in d.powers if n != net}
        xs = [v for b, _p in self.solid for v in (b[0], b[2])]
        ys = [v for b, _p in self.solid for v in (b[1], b[3])]
        self.box = (*self.of((min(xs) - 8, min(ys) - 8)), *self.of((max(xs) + 8, max(ys) + 8)))
        self.known = {}

    def of(self, p):
        return round(p[0] / self.g), round(p[1] / self.g)

    def mm(self, p):
        return round(p[0] * self.g, 4), round(p[1] * self.g, 4)

    def hit(self, p, q):
        from silkrein.schematic.authoring.rule_layout.scene import _box_hit
        k = frozenset((p, q))
        if k not in self.known:
            a, b = self.mm(p), self.mm(q)
            self.known[k] = k in self.taken or any(_box_hit(a, b, bx, pad) for bx, pad in self.solid)
        return self.known[k]

    def way(self, start, goals, out=None):
        """``[point, ...]`` in mm from ``start`` (leaving along ``out``) to one of ``goals``."""
        start, goals = self.of(start), {self.of(p) for p in goals}
        if start in goals or not goals:
            return []
        gx0, gx1 = min(p[0] for p in goals), max(p[0] for p in goals)
        gy0, gy1 = min(p[1] for p in goals), max(p[1] for p in goals)

        def left(p):
            return max(gx0 - p[0], 0, p[0] - gx1) + max(gy0 - p[1], 0, p[1] - gy1)
        best, todo = {(start, out): (0, None)}, [(left(start), 0, start, out)]
        for _ in range(STEPS):
            if not todo:
                return None
            _f, cost, p, way = heapq.heappop(todo)
            if best[p, way][0] < cost:
                continue
            if p in goals:
                path, at = [p], (p, way)
                while at := best[at][1]:
                    path.append(at[0])
                return self._straight(path[::-1])
            for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if way and (step == (-way[0], -way[1]) or (p == start and out and step != out)):
                    continue
                q = (p[0] + step[0], p[1] + step[1])
                if not (self.box[0] <= q[0] <= self.box[2] and self.box[1] <= q[1] <= self.box[3]):
                    continue
                if q in self.points or self.hit(p, q):
                    continue
                across = self.upright if step[1] == 0 else self.level
                along = self.level if step[1] == 0 else self.upright
                if q in along or (p in self.level or p in self.upright) and way != step:
                    continue            # no turn on a foreign wire
                more = cost + 1 + BEND * (way is not None and way != step) + CROSS * (q in across)
                if q in goals and q in across:
                    continue
                if more < best.get((q, step), (math.inf,))[0]:
                    best[q, step] = more, (p, way)
                    heapq.heappush(todo, (more + left(q), more, q, step))
        return None

    def _straight(self, path):
        keep = [path[0], *(q for p, q, r in zip(path, path[1:], path[2:], strict=False)
                           if (q[0] - p[0], q[1] - p[1]) != (r[0] - q[0], r[1] - q[1])), path[-1]]
        return [self.mm(p) for p in keep]


def _on_wires(d, net, reach=None):
    """Every grid point of the net's wires, with its pins and symbols."""
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    out = set()
    for n, a, b in d.wires:
        if n == net and (reach is None or a in reach):
            k = round((abs(a[0] - b[0]) + abs(a[1] - b[1])) / G)
            out |= {point((a[0] + (b[0] - a[0]) * i / k, a[1] + (b[1] - a[1]) * i / k)) for i in range(k + 1)}
    return out


def _join(d, net, pins, have=()) -> bool:
    """Wire these pins of the net to one another and to its wires (or to the points ``have``), one
    after the other."""
    from silkrein.schematic.authoring.rule_layout.emission import _split
    todo = sorted(pins, key=lambda q: (q.at, q.ref, q.num))
    mine = {q.at for q in todo}
    have = set(have) or _on_wires(d, net) or {q.at for q in _pins(d) if q.net == net} - mine
    if not have:
        have = {todo.pop(0).at}
    while todo:
        router, ways = Router(d, net), []
        for q in todo:
            if q.at in have:
                ways = [(0, q, [])]
                break
            way = router.way(q.at, have, q.out)
            if way is None:
                return False
            ways.append((_price([way]), q, way))
        _c, q, way = min(ways, key=lambda t: (t[0], t[1].at))
        todo.remove(q)
        for a, b in itertools.pairwise(way):
            d.wires.append((net, a, b))
        if way:
            d.wires = _split(d.wires, net, way[-1])
        have |= {p for p in _on_wires(d, net) if not _under_name(d, net, p)} | {q.at}
    return True


def _under_name(d, net, p) -> bool:
    """No wire turns off under the name: it goes on from the end of it."""
    return any(n == net and p != at and p[1] == at[1] and d.label_box(n, at, s)[0] - 0.1 < p[0]
               < d.label_box(n, at, s)[2] + 0.1 for n, at, s in d.labels if s in ("left", "right"))


def _price(ways) -> float:
    return sum(sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in itertools.pairwise(w)) / 1.27
               + BEND * max(0, len(w) - 2) for w in ways)


def _cost(d, net) -> float:
    """Length, bends and crossings of the drawn net."""
    from silkrein.schematic.authoring.rule_layout.counts import crossing
    mine = [(a, b) for n, a, b in d.wires if n == net]
    ends = collections.defaultdict(list)
    for a, b in mine:
        ends[a].append(a[0] == b[0])
        ends[b].append(a[0] == b[0])
    bends = sum(len(v) == 2 and v[0] != v[1] for v in ends.values())
    over = sum(crossing(a, b, c, e) for a, b in mine for n, c, e in d.wires if n != net)
    return _price([(a, b) for a, b in mine]) + BEND * bends + CROSS * over


# --- helpers over the drawing -------------------------------------------------------------------
def _pins(d):
    return [q for r in d.parts for q in d.pins(r)]


def _piece(d, net, at):
    """``(points, pins)`` of the wires of the net that hang together with this point."""
    from tidy import _graph, _reach
    reach = _reach(_graph(d, net), at) | {at}
    return reach, [q for q in _pins(d) if q.net == net and q.at in reach]


def _drop(d, net, reach):
    """Take off a piece of a net: its wires, symbols and names."""
    d.wires = [w for w in d.wires if w[0] != net or w[1] not in reach]
    d.powers = [g for g in d.powers if g[0] != net or g[1] not in reach]
    d.labels = [x for x in d.labels if x[0] != net or x[1] not in reach]


def _named_in(d, net, reach):
    return any(n == net and at in reach for n, at, _s in d.labels)


def _is_rail(d, net):
    return bool(net) and any(n == net for n, *_ in d.powers)


# --- parts at the pin they are for ----------------------------------------------------------------
def at_their_pin(d, done):
    """A two-pin part between a supply and ground, alone with its symbols, whose supply has a pin
    with a symbol of its own at the side of a chip or at a gate."""
    kinds = ("capacitor", "polarized_capacitor", "resistor")
    served = collections.Counter()
    low = {}                                    # the lowest row first: its wire passes below the others
    for q in _pins(d):
        if q.net and q.out[0] and len(d.pins(q.ref)) > 2:
            low[q.net] = max(low.get(q.net, -1e9), q.at[1])
    for ref in sorted(d.parts, key=lambda r: (-max((low.get(q.net, -1e9) for q in d.pins(r)), default=0), r)):
        pins = d.pins(ref)
        if d.kinds.get(ref) not in kinds or len(pins) != 2 or not all(_is_rail(d, q.net) for q in pins):
            continue
        ground = [q for q in pins if d.is_ground(q.net)]
        rail = [q for q in pins if not d.is_ground(q.net)]
        if len(ground) != 1 or len(rail) != 1:
            continue
        net = rail[0].net
        if any(q.ref != ref and len(d.pins(q.ref)) > 2 for q in _piece(d, net, rail[0].at)[1]):
            continue                    # it stands at a pin already
        want = [q for q in _pins(d) if q.net == net and q.out[0] and len(d.pins(q.ref)) > 2
                and d.kinds.get(q.ref) not in ("connector", "test_point", "switch", "button")
                and (q.type == "input" and len(d.pins(q.ref)) == 3 if d.kinds.get(ref) == "resistor" else
                     q.type.startswith("power") or (q.type == "output" and "regulator" in (d.kinds.get(q.ref) or "")))
                and served[q.at] < 2]
        old = _faults(d)
        for q in sorted(want, key=lambda q: (served[q.at], abs(q.at[0] - rail[0].at[0]) + abs(q.at[1] - rail[0].at[1]))):
            if best := _best_place(d, old, ref, q, rail[0].num) or _best_place(
                    d, old, ref, q, rail[0].num, wider=True) or _over_the_row(d, old, ref, q, rail[0].num):
                _take(d, best[1])
                served[next(o.at for o in d.pins(q.ref) if o.num == q.num)] += 1
                done["parts hung at their pin"] += 1
                break


def _best_place(d, old, ref, pin, top, wider=False):
    """``(price, drawing)`` with ``ref`` on the row of the pin; ``wider``: in a strip put in for it."""
    from silkrein.schematic.authoring.rule_layout.grid import G
    sheets = [d] if not wider else [
        got for k in (3.5, 5.5, 7.5, 9.5) if (got := stretched(d, pin.at[0] + pin.out[0] * k * G, 10 * G))]
    above = any(p.out == pin.out and p.net != pin.net and _is_rail(d, p.net) and 0 < pin.at[1] - p.at[1] < 4.5 * G
                for p in d.pins(pin.ref))       # a symbol that stands would bar the row of that supply
    best = None
    for sheet, k, turn in itertools.product(sheets, (4, 5, *range(6, 34, 2)), (0, 1)):
        q = next(o for o in sheet.pins(pin.ref) if o.num == pin.num)
        rail = next(o for o in sheet.pins(ref) if o.num == top)
        ground = next(o for o in sheet.pins(ref) if o.num != top)
        price = k + (6 if turn else 20 * above)
        if best and price >= best[0] or (new := _hung(sheet, ref, rail, ground, q, k, turn)) is None:
            continue
        price += 0 if _roomy(new, ref, 1.2) else 8
        if (best is None or price < best[0]) and not _worse(old, _faults(new)):
            best = price, new
    return best


def _taken_down(d, ref, rail, ground, pin):
    """The drawing with ``ref`` free of its wires, or nothing when the row of the pin serves another chip."""
    reach, on = _piece(d, pin.net, pin.at)
    if _named_in(d, pin.net, reach) or len({q.ref for q in on}) > 1 and any(
            len(d.pins(q.ref)) > 2 and q.ref != pin.ref for q in on):
        return None
    new = _copy(d)
    for q in (rail, ground):                    # its own wires go; what else hung there keeps a symbol
        gone, others = _piece(new, q.net, q.at)
        rest = [o for o in others if o.ref != ref]
        if not rest:
            _drop(new, q.net, gone)
        else:
            mine = new.parts.pop(ref)           # it stands in nobody's way while they look for room
            left = _leave(new, q)
            new.parts[ref] = mine
            if not left:
                return None
    return new


def _bare_row(new, pin) -> set:
    """Take the symbols off the piece of the pin, and the wires that led to them alone; the points left."""
    from shapes import _trim
    row = _on_wires(new, pin.net, _piece(new, pin.net, pin.at)[0]) | {pin.at}
    new.powers = [g for g in new.powers if g[0] != pin.net or g[1] not in row]
    _trim(new, pin.net)
    return _on_wires(new, pin.net, _piece(new, pin.net, pin.at)[0]) | {pin.at}


def _over_the_row(d, old, ref, pin, top):
    """``(price, drawing)`` with ``ref`` on a wire above the row of a pin that stands alone, for a chip whose
    next row leaves no room below."""
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    rail = next(o for o in d.pins(ref) if o.num == top)
    ground = next(o for o in d.pins(ref) if o.num != top)
    bare = _taken_down(d, ref, rail, ground, pin)
    if bare is None or len(_bare_row(bare, pin)) > 1:
        return None
    for up, s, k in sorted(itertools.product((8, 9, 10, 12), (1, 2, 3), (4, 6, 8, 12, 16, 20, 24, 28)), key=sum):
        x, y = pin.at[0] + pin.out[0] * s * G, pin.at[1]
        foot, corner, at = (x, y), (x, y - up * G), (x + pin.out[0] * k * G, y - up * G)
        foot, corner, at = point(foot), point(corner), point(at)
        new = _copy(bare)
        if not _stand(new, ref, top, at) or not _roomy(new, ref, 0.2) or not all(
                _clear_row(new, pin.net, a, b, ref) for a, b in ((pin.at, foot), (foot, corner), (corner, at))):
            continue
        new.wires += [(pin.net, pin.at, foot), (pin.net, foot, corner), (pin.net, corner, at)]
        new.powers += [(ground.net, next(q for q in new.pins(ref) if q.num == ground.num).at, 0), (pin.net, corner, 0)]
        if not _worse(old, _faults(new)):
            return up + s + k, new
    return None


def _hung(d, ref, rail, ground, pin, k, turn):
    """The drawing with ``ref`` hanging ``k`` steps out on the row of ``pin``, or nothing."""
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    new = _taken_down(d, ref, rail, ground, pin)
    if new is None:
        return None
    row = _bare_row(new, pin)
    tip = (max if pin.out[0] > 0 else min)([p for p in row if p[1] == pin.at[1]])
    if not any(len(new.pins(o.ref)) == 2 for o in _piece(new, pin.net, pin.at)[1]):
        new.wires = [w for w in new.wires if w[0] != pin.net or w[1] not in row]    # only its own lead
        tip = pin.at
    at = point((tip[0] + pin.out[0] * k * G, pin.at[1]))
    if not _stand(new, ref, rail.num, at):
        return None
    if not _clear_row(new, pin.net, tip, at, ref) or not _roomy(new, ref, 0.2):
        return None
    new.wires.append((pin.net, tip, at))
    foot = next(q for q in new.pins(ref) if q.num == ground.num)
    new.powers.append((ground.net, foot.at, 0))
    if turn:                                    # the symbol lies at the open end of the row
        end, glyph = _past_texts(new, ref, pin, at)
        if not _clear_row(new, pin.net, at, end, ref):
            return None
        new.wires.append((pin.net, at, end))
        new.powers.append(glyph)
    else:
        new.powers.append((pin.net, at, 0))
    return new


def _past_texts(d, ref, pin, at):
    """The end of the row and the symbol there, far enough out for its name not to touch those of the part."""
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    from tidy import _over
    own = [d.text_box(t, x, y, j) for t, (x, y, j) in zip((ref, d.parts[ref].value), d.captions(ref), strict=False)]
    for k in (2, 4, 6, 8):
        end = point((at[0] + pin.out[0] * k * G, at[1]))
        glyph = (pin.net, end, 90 if pin.out[0] < 0 else 270)
        if not any(_over(a, b, -0.3) for a in d.glyph_boxes(*glyph)[1:] for b in own):
            break
    return end, glyph


def _leave(d, q) -> bool:
    """Take the pin off its piece of a rail; what stays keeps a symbol, or gets one."""
    from tidy import _put
    here = [o for o in _pins(d) if o.net == q.net and o.at in _piece(d, q.net, q.at)[0] and o.ref != q.ref]
    lone = {o.at for o in here}
    d.powers = [g for g in d.powers if g[0] != q.net or g[1] != q.at or q.at in lone]
    _free_end(d, q, {q.ref})
    while lone:
        piece = _piece(d, q.net, min(lone))[0]
        if not any(g[0] == q.net and g[1] in piece for g in d.powers) and not _named_in(d, q.net, piece) \
                and not _put(d, q.net, sorted(piece), getattr(d, "port_names", {})):
            return False
        lone -= piece
    return True


def _stand(d, ref, top, at) -> bool:
    """The two-pin part upright with its pin ``top`` at the point, its texts on the right."""
    for rot in (0, 180, 90, 270):
        d.place(ref, at, rot)
        q = next(q for q in d.pins(ref) if q.num == top)
        if q.out == (0, -1):
            x0, y0 = d.parts[ref].at_mm
            d.place(ref, (x0 + at[0] - q.at[0], y0 + at[1] - q.at[1]), rot)
            break
    else:
        return False
    d.text.pop(ref, None)
    q = next(q for q in d.pins(ref) if q.num == top)
    return math.dist(q.at, at) < 0.01


def _roomy(d, ref, pad) -> bool:
    """Is there nothing but its own wires where the part, its texts and its ground symbol stand?"""
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    pins = {q.at for q in d.pins(ref)}
    boxes = [d.body(ref), *((*p, *p) for p in pins), *(
        d.text_box(t, x, y, j) for t, (x, y, j) in zip((ref, d.parts[ref].value), d.captions(ref), strict=False))]
    boxes += [d.glyph_boxes(*g)[0] for g in d.powers if g[1] in pins and d.is_ground(g[0])]
    top = min(p[1] for p in pins)
    box = (min(b[0] for b in boxes), top + 0.1 + pad, max(b[2] for b in boxes), max(b[3] for b in boxes))
    bare = _copy(d)
    bare.parts.pop(ref)
    bare.wires = [w for w in d.wires if w[1] not in pins and w[2] not in pins]
    bare.powers = [g for g in d.powers if g[1] not in pins]
    return Scene(bare).clear(box, pad)


def _clear_row(d, net, a, b, ref):
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    sc = Scene(d)
    return sc.free(net, a, b, touch=(a, b)) and ref in d.parts


# --- parts that look the wrong way ------------------------------------------------------------------
def mirrored(d, done):
    """A small part turned over, with what hangs on it alone, when its wires get shorter by it."""
    for ref in sorted(d.parts):
        pins = [q for q in d.pins(ref) if q.net]
        kind = d.kinds.get(ref) or ""
        pair = kind == "diode" and len(pins) == 3
        if not (pair or kind in ("oscillator", "crystal") and len({q.net for q in pins}) > 2):
            continue
        if any(r != ref and (o.symbol, o.rotation_deg, o.mirror) == (d.parts[ref].symbol, d.parts[ref].rotation_deg,
                                                                      d.parts[ref].mirror) for r, o in d.parts.items()):
            continue                            # a row of parts that stand alike stays alike
        old, best = _faults(d), None
        was = _look(d, ref, pair)
        for axis, dx in itertools.product(("x", "y", "xy") if pair else ("y",), (0, 4, 8, 12, 16, 20, -4, -8, -12)
                                          if pair else (0, 4, -4)):
            if dx and axis == "x":
                continue
            new = _turned(d, ref, axis, pair, dx)
            if new is None:
                continue
            now = _look(new, ref, pair) + abs(dx) / 2 + 10 * _tight(new, ref)
            if now < was - 3 and (best is None or now < best[0]) and not _worse(old, _faults(new)):
                best = now, new
        if best:
            _take(d, best[1])
            done["parts turned over"] += 1


def _tight(d, ref) -> bool:
    """Would its texts read as one with those of the part beside it?"""
    from tidy import _over
    boxes = {r: [d.text_box(t, x, y, j) for t, (x, y, j) in zip((r, d.parts[r].value), d.captions(r), strict=False)]
             for r in d.parts}
    return any(_over(a, b, -1.5) for r in d.parts if r != ref for b in boxes[r] for a in boxes[ref])


def _look(d, ref, pair):
    """What the wires of the part cost, a supply at a pin that points down, and a wired pin that
    looks away from its chip."""
    pins = [q for q in d.pins(ref) if q.net]
    down = any(q.out == (0, 1) and not d.is_ground(q.net) and _is_rail(d, q.net) for q in pins)
    away = 0
    for q in pins:
        chips = [o for o in _piece(d, q.net, q.at)[1] if o.ref != ref and len(d.pins(o.ref)) > 3]
        away += bool(chips) and all((o.at[0] - q.at[0]) * q.out[0] < 0 for o in chips)
    return sum(_cost(d, n) for n in {q.net for q in pins}) + 20 * (pair and down) + 40 * (pair and away)


def _flip(p, axis):
    """The pose of a part mirrored on the sheet: ``y`` left to right, ``x`` upside down."""
    rot, mirror = int(p.rotation_deg) % 360, p.mirror
    for a in axis:
        # KiCad mirrors the symbol first and turns it then, so the turn runs the other way
        if mirror is None:
            mirror, rot = a, (-rot) % 360
        elif mirror == a:
            mirror, rot = None, (-rot) % 360
        else:
            mirror, rot = None, (180 - rot) % 360
    return rot, mirror


def _turned(d, ref, axis, pair, dx=0):
    from silkrein.schematic.authoring.rule_layout.grid import G, point, snap
    from tidy import _put
    new, pins = _copy(d), [q for q in d.pins(ref) if q.net]
    group, outer = {ref}, []
    for q in pins:
        reach, on = _piece(d, q.net, q.at)
        others = {o.ref for o in on} - {ref}
        if others and not pair and _is_rail(d, q.net) and all(len(d.pins(o)) == 2 for o in others) \
                and not _named_in(d, q.net, reach):
            group |= others
        elif others or _named_in(d, q.net, reach):
            outer.append(q)
    for r in group - {ref}:                     # a satellite touches nothing but the group
        for q in d.pins(r):
            if not q.net or {o.ref for o in _piece(d, q.net, q.at)[1]} - group:
                return None
    x0, x1 = min(q.at[0] for r in group for q in d.pins(r)), max(q.at[0] for r in group for q in d.pins(r))
    cx = snap((x0 + x1) / 2)
    ys = [q.at[1] for q in d.pins(ref)]
    cy = snap(max(set(ys), key=ys.count))

    def to(p):
        return point(((2 * cx - p[0] if "y" in axis else p[0]) + dx * G, 2 * cy - p[1] if "x" in axis else p[1]))
    moved, kept = [], {id(q) for q in outer}
    for net in sorted({q.net for r in group for q in d.pins(r) if q.net}):
        for q in [q for r in sorted(group) for q in d.pins(r) if q.net == net]:
            if any(o.net == net and id(o) in kept for o in outer):
                continue
            reach, _on = _piece(new, net, q.at)
            moved.append((net, [w for w in new.wires if w[0] == net and w[1] in reach],
                          [g for g in new.powers if g[0] == net and g[1] in reach]))
            _drop(new, net, reach)
    for r in group:
        spots = {q.num: to(q.at) for q in d.pins(r)}
        rot, mirror = _flip(d.parts[r], axis)
        for rt, mr in ((rot, mirror), *itertools.product((0, 90, 180, 270), (None, "x", "y"))):
            new.place(r, to(d.parts[r].at_mm), rt, mr)
            first = new.pins(r)[0]
            ex, ey = spots[first.num][0] - first.at[0], spots[first.num][1] - first.at[1]
            new.parts[r] = replace(new.parts[r], at_mm=point((new.parts[r].at_mm[0] + ex, new.parts[r].at_mm[1] + ey)))
            if all(math.dist(q.at, spots[q.num]) < 0.01 for q in new.pins(r)):
                break
        else:
            return None
        turned = {"left": "right", "right": "left"}
        words = tuple((*to(c), turned.get(c[2], c[2]) if "y" in axis else c[2]) for c in d.captions(r))
        new.text.pop(r, None)
        if not pair:
            new.text[r] = words
        if r == ref and pair and "x" in axis:       # pin 3 is where the texts stood
            bx = new.body(r)
            new.text[r] = (((bx[0] + bx[2]) / 2, bx[3] + 1.5, ""), ((bx[0] + bx[2]) / 2, bx[3] + 3.4, ""))
    if pair:
        for net, _w, _g in moved:                   # a symbol for each pin, where there is room now
            for q in [q for q in new.pins(ref) if q.net == net]:
                if not _put(new, net, [q.at], getattr(d, "port_names", {})):
                    return None
    else:
        for net, wires, glyphs in moved:
            new.wires += [(net, *sorted((to(a), to(b)))) for _n, a, b in wires]
            new.powers += [(net, to(at), {90: 270, 270: 90}.get(r, r)) for _n, at, r in glyphs]
    for q in outer:                                 # the way to the others is drawn again
        end = next(o for o in new.pins(ref) if o.num == q.num)
        if (end.at, end.out) == (q.at, q.out):
            continue
        _free_end(new, q, {ref})
        if not _join(new, q.net, [end]):
            return None
        if _named_in(d, q.net, _piece(d, q.net, q.at)[0]) and not _named_in(new, q.net, _piece(new, q.net, end.at)[0]):
            return None
    return new


def _free_end(d, q, gone):
    """Take off the wire from where the pin was to the first point that others need."""
    from tidy import _graph, _rewired
    near = _graph(d, q.net)
    held = {o.at for o in _pins(d) if o.net == q.net and o.ref not in gone}
    held |= {at for n, at, *_ in (*d.powers, *d.labels) if n == q.net}
    at = q.at
    while at not in held and len(near[at]) == 1:
        step = next(iter(near[at]))
        near[at].discard(step)
        near[step].discard(at)
        at = step
    d.wires = _rewired(d, q.net, near)


# --- protection parts ---------------------------------------------------------------------------------
def stretched(d, x, by):
    """A copy with a strip of ``by`` mm put in at ``x``: what lies right of it moves, level wires grow.
    Nothing when a part or a symbol stands across the line."""
    from silkrein.schematic.authoring.rule_layout.grid import point
    if any(b[0] < x < b[2] for r in d.parts for b in [d.body(r)]):
        return None

    def to(p):
        return point((p[0] + by, p[1])) if p[0] > x else p
    new = _copy(d)
    new.wires = [(n, to(a), to(b)) for n, a, b in d.wires]
    new.labels = [(n, to(at), s) for n, at, s in d.labels]
    new.powers = [(n, to(at), r) for n, at, r in d.powers]
    new.notes = [(t, to(at)) for t, at in d.notes]
    new.parts = {r: replace(p, at_mm=to(p.at_mm)) if d.body(r)[0] > x else p for r, p in d.parts.items()}
    new.text = {r: tuple((c[0] + by, *c[1:]) for c in v) if d.body(r)[0] > x else v for r, v in d.text.items()}
    return new


def guards_wired(d, guards, done):
    """A protection part that names join to a connector of its block is wired below the rows it guards."""
    from silkrein.schematic.authoring.rule_layout.grid import G
    for ref in sorted(set(guards) & set(d.parts)):
        lines = [q for q in d.pins(ref) if q.net and not d.is_ground(q.net)]
        rest = [q for q in d.pins(ref) if q.net and d.is_ground(q.net)]
        nets = {q.net for q in lines}
        plugs = [r for r in d.parts if r != ref and d.kinds.get(r) == "connector" and nets <= {q.net for q in d.pins(r)}]
        if not plugs or not lines or any({o.ref for o in _piece(d, q.net, q.at)[1]} - {ref} for q in lines):
            continue
        plug = max(plugs, key=lambda r: len(d.pins(r)))
        rows = [q for q in d.pins(plug) if q.net in nets and q.out[0]]
        if len({q.out for q in rows}) != 1 or rows[0].out[0] < 0:
            continue
        bare = _copy(d)
        for q in (*lines, *rest):
            _drop(bare, q.net, _piece(bare, q.net, q.at)[0])
        part, words = bare.parts.pop(ref), bare.text.pop(ref, None)
        del words
        edge = max(p[0] for n, a, b in bare.wires if n in nets for p in (a, b)) + 0.5 * G
        old, best = _faults(d), None
        for wide in (0, 6, 8, 10, 12):
            room = stretched(bare, edge, wide * G) if wide else bare
            if room is None:
                continue
            for mirror, dx, dy in itertools.product((None, "y"), range(2, 10, 2), range(6, 26, 2)):
                new = _copy(room)
                new.parts[ref] = part
                spot = (edge - 0.5 * G + dx * G, max(q.at[1] for q in rows) + dy * G)
                got = _guard_at(new, ref, spot, mirror, lines, rest)
                if got is None or best and got >= best[0] - 1e-6:
                    continue
                if not _worse(old, _faults(new), crossings=2):
                    best = got, new
            if best:
                break
        if best:
            _take(d, best[1])
            done["protection parts wired"] += 1


def _guard_at(d, ref, spot, mirror, lines, rest):
    """Place it with its lines up and wire them; the cost, or nothing."""
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    p = d.parts.pop(ref)
    sc = Scene(d)
    d.parts[ref] = p
    for rot in (0, 90, 180, 270):
        d.place(ref, spot, rot, mirror)
        if all(q.out == (0, -1) for q in d.pins(ref) if q.net in {x.net for x in lines}):
            break
    else:
        return None
    d.text.pop(ref, None)
    x0, y0, x1, y1 = d.body(ref)
    pins = [q.at for q in d.pins(ref)]
    if not sc.clear((min(x0, *(p[0] for p in pins)), min(y0, *(p[1] for p in pins)), x1, max(y1, *(p[1] for p in pins)) + 3), 0.5):
        return None
    for q in d.pins(ref):
        if q.net in {x.net for x in rest}:
            d.powers.append((q.net, q.at, 0))
    order = [q for q in d.pins(ref) if q.net in {x.net for x in lines}]
    before = {q.net: _cost(d, q.net) for q in order}
    for q in sorted(order, key=lambda q: -max(w[1][1] for w in d.wires if w[0] == q.net)):
        if not _join(d, q.net, [q]):
            return None
    return sum(_cost(d, n) - c for n, c in before.items())


# --- names and wandering wires ------------------------------------------------------------------------
def one_pattern(d, ports, done):
    """A net that wanders is drawn again, with its name on the row of a pin. The names of its
    neighbours leave their loose ends first, for those stand in the way."""
    from tidy import _graph
    nets = sorted({n for n, *_ in d.wires if not _is_rail(d, n)})
    wander = []
    chips = {q.net for q in _pins(d) if len(d.pins(q.ref)) > 3}
    for net in (n for n in nets if n in chips):
        near = _graph(d, net)
        bends = sum(len(v) == 2 and len({p[0] for p in (k, *v)}) > 1 and len({p[1] for p in (k, *v)}) > 1
                    for k, v in near.items())
        if bends >= 3:
            wander.append(net)
    for net in wander:
        old, new = _faults(d), _copy(d)
        beside = [n for n in nets if n != net and any(_near(d, n, net))]
        for n in (net, *beside):
            _name_on_row(new, n, ports)
        pins = [q for q in _pins(new) if q.net == net]
        names = [x for x in new.labels if x[0] == net]
        new.wires, tips = [w for w in new.wires if w[0] != net], ()
        for q in list(pins):                    # the wire goes on from the end of the name
            if len(names) == 1 and names[0][1][1] == q.at[1] and q.out[0] and names[0][1] != q.at:
                new.wires.append((net, q.at, names[0][1]))
                pins.remove(q)
                tips = (names[0][1],)
                break
        if not _join(new, net, pins, tips) or any(at not in _on_wires(new, net) for _n, at, _s in names):
            continue
        if _cost(new, net) < _cost(d, net) - BEND and not _worse(old, _faults(new), crossings=1) \
                and len(new.labels) == len(d.labels):
            _take(d, new)
            done["wandering wires drawn again"] += 1


def _near(d, a, b):
    """Do two nets go to the same two parts? Then they should look alike."""
    one, two = ({q.ref for q in _pins(d) if q.net == n and len(d.pins(q.ref)) > 2} for n in (a, b))
    yield bool(one & two)


def _name_on_row(d, net, ports):
    """The name stands on the level wire that leaves a pin, and its loose end goes."""
    from silkrein.schematic.authoring.rule_layout.grid import G, drawn_width, point
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    from tidy import _graph, _reach, _rewired
    here = [x for x in d.labels if x[0] == net]
    pins = [q for q in _pins(d) if q.net == net]
    if len(here) != 1 or ports.get(net) or len(pins) < 2:
        return
    label = here[0]
    near = _graph(d, net)
    held = {q.at for q in pins} | {at for n, at, *_ in d.powers if n == net}
    if label[1] in held or len(near.get(label[1], ())) != 1:
        return
    wires, labels = list(d.wires), list(d.labels)
    at = label[1]
    while at not in held and len(near[at]) == 1:
        step = next(iter(near[at]))
        near[at].discard(step)
        near[step].discard(at)
        at = step
    d.labels.remove(label)
    d.wires = _rewired(d, net, {p: s for p, s in near.items() if p in _reach(near, pins[0].at)})
    size = math.ceil((drawn_width(net) + 0.6) / G) * G
    for q in sorted(pins, key=lambda q: -len(d.pins(q.ref))):
        if not q.out[0]:
            continue
        for k in (0, 1, 2):
            tip = point((q.at[0] + q.out[0] * (k * G + (size if q.out[0] > 0 else 0)), q.at[1]))
            spot = (net, tip, "left") if q.out[0] > 0 else (net, tip, "left")
            on = _on_wires(d, net)
            if tip in on and Scene(d).clear(d.label_box(*spot)):
                d.labels.append(spot)
                return
    d.wires, d.labels = wires, labels


def _hidden(d, net, at, side) -> bool:
    """Does a wire of the row above lie on the bar of this name?"""
    x0, _y0, x1, _y1 = d.label_box(net, at, side)
    y = at[1] - 2.54
    return any(n != net and a[1] == b[1] and abs(a[1] - y) < 0.4 and min(a[0], b[0]) < x1 - 0.5
               and max(a[0], b[0]) > x0 + 0.5 for n, a, b in d.wires)


def bars_shown(d, done):
    """KiCad draws the bar of ``~{NAME}`` as high over its wire as the next pin row lies: a wire there
    hides it, and the signal reads the wrong way round. Such a name moves along its own wire; one at the
    end of a stub goes past the end of the wire above (the owner's choice, 2026-12-25). From the top row
    down, for a name that has moved out has a longer wire over the next one."""
    ports = getattr(d, "port_names", {})
    for lab in sorted(d.labels, key=lambda x: (x[1][1], x[1][0], x[0])):
        net, _at, side = lab
        if not net.startswith("~{") or ports.get(net) or side not in ("left", "right") or not _hidden(d, *lab):
            continue
        old = _faults(d)
        for way, moves in (("bars shown", _slid), ("names staggered", _staggered)):
            new = next((got for got in moves(d, lab) if not _worse(old, _faults(got))), None)
            if new:
                _take(d, new)
                done[way] += 1
                break
        else:
            done["bars still hidden"] += 1


def _slid(d, lab):
    """The name elsewhere on its own wires, the nearest place first."""
    from silkrein.schematic.authoring.rule_layout.grid import G, drawn_width, on_segment, point
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    net, at, _side = lab
    if not any(on_segment(at, a, b) and at not in (a, b) or sum(at in w[1:] for w in d.wires) > 1
               for n, a, b in d.wires if n == net):
        return                                  # it stands at the end of its wire
    spots, w = [], drawn_width(net)
    for n, a, b in d.wires:
        if n == net and a[1] == b[1]:
            x0, x1 = sorted((a[0], b[0]))
            spots += [(net, point((x0 + k * G, a[1])), "right") for k in range(1, int((x1 - x0 - w) / G))]
    bare = _copy(d)
    bare.labels.remove(lab)
    sc = Scene(bare)
    for spot in sorted(spots, key=lambda s: abs(s[1][0] - at[0]) + abs(s[1][1] - at[1])):
        if not _hidden(d, *spot) and sc.clear(d.label_box(*spot), 0.2):
            new = _copy(bare)
            new.labels.append(spot)
            yield new


def _staggered(d, lab, most=40):
    """The stub of a name made longer, step by step, until the bar is clear of the wire above."""
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    from tidy import _graph, _rewired
    net, at, _side = lab
    pins = [q for q in _piece(d, net, at)[1] if q.at[1] == at[1] and q.out[0]]
    ends = [w for w in d.wires if w[0] == net and at in w[1:]]
    if len(pins) != 1 or len(ends) > 1 or (at[0] - pins[0].at[0]) * pins[0].out[0] < 0:
        return
    way = pins[0].out[0]
    bare = _copy(d)
    bare.labels.remove(lab)
    sc = Scene(bare)
    for k in range(1, most):
        tip = point((at[0] + way * k * G, at[1]))
        spot = (net, tip, "left" if way > 0 else "right")       # the text runs back over its wire
        if not sc.free(net, at, tip, touch=(at,)):
            return
        if _hidden(d, *spot) or not sc.clear(d.label_box(*spot), 0.0):
            continue
        new = _copy(bare)
        new.wires.append((net, *sorted((at, tip))))
        new.labels.append(spot)
        new.wires = _rewired(new, net, _graph(new, net))
        yield new


def motifs(d, guards, ports, done):
    """All of them, in order. One that fails leaves the drawing as it was, and is counted."""
    import shapes
    plain = shapes.symbols_off_wires, shapes.small_first, shapes.said_once, shapes.ends_off, shapes.captions_apart, shapes.notes_apart
    # these do not look at the counts themselves
    d.port_names = dict(ports)
    for step in (at_their_pin, mirrored, lambda d, done: guards_wired(d, guards, done),
                 lambda d, done: one_pattern(d, ports, done), shapes.arrays, shapes.chained, shapes.mirrored_groups,
                 shapes.brought_near, shapes.said_once, shapes.short_tails, shapes.off_detours, at_their_pin, shapes.symbols_off_wires, shapes.banked,
                 shapes.small_first, bars_shown, shapes.ports_off_wires, shapes.ends_off, shapes.symbols_apart, shapes.sources_off_wires, shapes.captions_apart, shapes.notes_apart,
                 lambda d, done: shapes.told(d, done, FEEDS, DECOUPLES),
                 lambda d, done: shapes.folded(d, done, PAPERS, TITLES)):
        new, did = _copy(d), collections.Counter()
        try:
            step(new, did)
        except Exception as e:  # noqa: BLE001 - a sheet is worth more than a nicer place for one part
            done[f"given up: {type(e).__name__}"] += 1
            continue
        if not did:
            continue
        if step in plain and _worse(_faults(d), _faults(new)):
            done[f"given up: {step.__name__}"] += 1
            continue
        _take(d, new)
        done.update(did)
