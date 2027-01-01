"""The drawing of a crystal with its load capacitors, as one element that keeps its shape.

``R`` and ``L``: the figure stands beside the chip and its two wires leave on the right or on the
left. The crystal stands between them, the capacitors lie side by side behind it, and a bar joins
their far ends to one ground symbol. ``F``: the crystal lies between two pins on opposite sides of
the chip, and the capacitors hang from its ends over that bar. The resistor across the crystal is
parallel to it, and a resistor in line lies in its wire. Lengths are grid units, Y down.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

from .elements import Built, Element, _stub_text
from .grid import TEXT_H, G, text_width

_LINE = 1.05 / G  # a caption of two lines: how far each stands from the middle
_TALL = TEXT_H / 2 / G  # half the height of a text
_AIR = 0.3  # least daylight between a text and a body
_SPLIT = 1.0  # the lines of a caption with a wire between them
_UP, _DOWN = (0, -1), (0, 1)


@dataclass(frozen=True)
class Stand:
    """The crystal in one pose, its first arm at the top (or on the left when it lies).
    ``live`` are the drawn points of the two ends with their directions; ``ground`` those of the
    case pins, each point once."""

    rot: int
    mirror: str | None
    live: tuple
    ground: tuple
    body: tuple


def figure_sides(m, osc):
    """The directions of the chip pins on each of the two nets."""
    pins = m.dev_pins(osc.chip, m.mirror.get(osc.chip))[0]
    return [{o for _p, n, _t, _at, o in pins if n == net} for net in osc.pins]


def ways(m, osc):
    """The poses worth trying, the natural one first."""
    a, b = figure_sides(m, osc)
    left, right = {(-1, 0)}, {(1, 0)}
    if (a, b) in ((left, right), (right, left)) and _pose(m, osc, a == right, lying=True):
        return ("F", "R", "L")
    return ("L", "R") if (1, 0) in a | b and (-1, 0) not in a | b else ("R", "L")


def start(m, osc):
    """The options the search starts with: the arm of the higher pin on top, and its wire the
    first to be drawn straight (``low``: the wire of the other arm)."""
    way = ways(m, osc)[0]
    row = {}
    for _p, n, _t, (x, y), _o in m.dev_pins(osc.chip, m.mirror.get(osc.chip))[0]:
        row.setdefault(n, x if way == "F" else y)
    return {"way": way, "flip": row[osc.pins[0]] > row[osc.pins[1]], "low": False}


def held(osc, opt):
    """The net whose wire is drawn straight before that of the other arm."""
    return osc.nets[opt["flip"] != opt["low"]]


def twisted(m, osc, opt, chip):
    """Do the two wires cross on the way to one side of the chip, drawn with the options
    ``chip``? The crystal the other way up undoes that."""
    pins = [
        next((at[1], o) for _p, n, _t, at, o in rows if n == net)
        for rows in [m.dev_pins(osc.chip, chip.get("mir"), chip.get("plan"))[0]]
        for net in osc.pins
    ]
    (y0, o0), (y1, o1) = pins
    return opt["way"] != "F" and o0 == o1 and bool(o0[0]) and (y0 > y1) != opt["flip"]


def drawable(m, osc):
    """Can the symbol of the crystal stand between two wires?"""
    return _pose(m, osc, False) is not None


def rows_between(m, osc, side):
    """How many rows apart the two wires are when the figure is on this side of the chip."""
    way = "R" if side == "L" else "L"
    return max(2 * _Upright(m, osc, {"way": way, "flip": f}).half for f in (False, True))


def _pose(m, osc, flip, outward=1, lying=False):
    """The best :class:`Stand`, with as few case pins as possible on the side of the chip
    (``outward`` points away from it), or ``None``."""
    known = m.__dict__.setdefault("_crystal_poses", {})
    k = osc.ref, flip, outward, lying
    if k not in known:
        known[k] = _find_pose(m, osc, flip, outward, _lies if lying else _stands)
    return known[k]


def _find_pose(m, osc, flip, outward, fits):
    top, low = (a.node for a in (osc.arms[::-1] if flip else osc.arms))
    best = None
    for mirror in (None, "x", "y"):
        for rot in (0, 90, 180, 270):
            m.d.place(osc.ref, (0, 0), rot, mirror)
            pins = [(q.net, (round(q.at[0] / G, 3), round(q.at[1] / G, 3)), q.out)
                    for q in m.d.pins(osc.ref) if q.net]  # fmt: skip
            live = tuple(next((at, o) for n, at, o in pins if n == k) for k in (top, low))
            ground = tuple(sorted({(at, o) for n, at, o in pins if n == osc.ground}))
            if not fits(live, ground):
                continue
            wrong = sum(o[0] == -outward for _at, o in ground)
            turned = sum(o[1] == 0 for _at, o in live)
            key = (wrong, turned, mirror is not None, rot != 90, rot)
            if best is None or key < best[0]:
                body = tuple(v / G for v in m.d.body(osc.ref))
                best = key, Stand(rot, mirror, live, ground, body)
    return best and best[1]


def _stands(live, ground):
    """Can each end reach its wire, the first one up, without crossing a case pin?"""
    (a, up), (b, down) = live
    if up == _DOWN or down == _UP or a[1] >= b[1] or any(o[0] == 0 for _at, o in ground):
        return False
    for (at, o), way in ((live[0], -1), (live[1], 1)):
        if o[0] and any(w == o and (q[1] - at[1]) * way >= 0 for q, w in ground):
            return False
    return not up[0] or up != down or a[1] < b[1]


def _lies(live, ground):
    (a, left), (b, right) = live
    return left == (-1, 0) and right == (1, 0) and a[1] == b[1] and all(
        o == _DOWN for _at, o in ground)  # fmt: skip


class _Figure:
    """Parts, wires and texts in grid units round the origin of the element."""

    def __init__(self, m, osc, opt):
        self.m, self.osc = m, osc
        self.arms = osc.arms[::-1] if opt["flip"] else osc.arms
        self.parts, self.text, self.wires, self.glyphs = [], {}, [], []
        self.labels = []
        self.ports, self.boxes = [], [(0, 0, 0, 0)]

    # --- the parts
    def two(self, ref, net, vertical):
        """``(half length, body box, place(x, y))`` of a two-pin part, ``net`` up or left."""
        p = self.m.p2[ref]
        rot, (cx, cy), half, body = p.pose(p.pins[p.nets.index(net)], vertical)

        def place(x, y):
            self.parts.append((ref, x - cx, y - cy, rot, None))
            self.boxes.append((x + body[0], y + body[1], x + body[2], y + body[3]))

        return half, body, place

    def wide(self, ref):
        """The width of a caption."""
        return max(text_width(ref), text_width(self.m.d.parts[ref].value))

    def write(self, ref, x, rows, just):
        """The caption: the reference and the value on two rows."""
        self.text[ref] = tuple((x, y, just) for y in rows)
        w = self.wide(ref)
        x0 = x if just == "left" else x - w if just == "right" else x - w / 2
        self.boxes.append((x0, min(rows) - _TALL, x0 + w, max(rows) + _TALL))

    def write_level(self, ref, x, y, body, over):
        """The caption of a lying part, over or under its body."""
        rows = (body[1] - 3.05 / G, body[1] - 1.2 / G) if over else (
            body[3] + 1.2 / G, body[3] + 3.05 / G)  # fmt: skip
        self.write(ref, x, [y + r for r in rows], "")

    # --- the copper
    def wire(self, net, *pts):
        self.wires.append((net, pts))
        self.boxes += [(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
                       for a, b in itertools.pairwise(pts)]  # fmt: skip

    def earth(self, x, y):
        self.glyphs.append((self.osc.ground, (x, y)))
        self.boxes.append((x - 1, y, x + 1, y + 2))

    def port(self, net, side, x, y, named):
        """Where the wire to the chip begins, or the name of a net that is joined by name."""
        if not named:
            self.ports.append((net, side, x, y))
            return
        sg = 1 if side == "R" else -1
        self.wire(net, (x, y), (x + sg * _stub_text(net), y))
        self.labels.append((net, x, y, "right" if sg > 0 else "left"))
        self.boxes.append((x, y - 1.7, x + sg * _stub_text(net), y))

    def element(self):
        """The finished element."""
        parts, wires, glyphs, text = self.parts, self.wires, self.glyphs, self.text
        labels = self.labels

        def mm(x, y):
            return (round(x * G, 4), round(y * G, 4))

        def draw(d, X, Y):
            for ref, x, y, rot, mirror in parts:
                d.place(ref, mm(X + x, Y + y), rot, mirror)
            for net, pts in wires:
                d.wire(net, *[mm(X + x, Y + y) for x, y in pts])
            for net, (x, y) in glyphs:
                d.power(net, mm(X + x, Y + y), 0)
                d.local.add(mm(X + x, Y + y))
            for ref, rows in text.items():
                d.text[ref] = tuple(((X + x) * G, (Y + y) * G, j) for x, y, j in rows)
            for net, x, y, side in labels:
                d.label(net, mm(X + x, Y + y), side)

        x0, y0 = (min(min(b[i], b[i + 2]) for b in self.boxes) for i in (0, 1))
        x1, y1 = (max(max(b[i], b[i + 2]) for b in self.boxes) for i in (0, 1))
        return Element(-y0, y1, -x0, x1, self.ports, draw)


class _Upright(_Figure):
    """The figure beside its chip. ``u`` counts from the ports away from the chip."""

    def __init__(self, m, osc, opt):
        super().__init__(m, osc, opt)
        self.sg = 1 if opt["way"] == "R" else -1  # the way to the chip
        self.stand = _pose(m, osc, opt["flip"], -self.sg)
        self.inner, self.outer = (
            [at for at, o in self.stand.ground if o[0] == way] for way in (self.sg, -self.sg)
        )
        self.caps = [self.two(a.cap, a.node if self.sg < 0 else osc.ground, False) if a.cap
                     else None for a in self.arms]  # fmt: skip
        self.half = self._half()

    def x(self, u):
        return -self.sg * u

    def _reach(self, box, way):
        """How far a box reaches towards the chip (-1) or away from it (1)."""
        return max(0, box[2] if way * -self.sg > 0 else -box[0])

    def _under_caps(self):
        """Does the caption of the crystal stand between the two capacitors?"""
        return any(self.caps) and (bool(self.stand.ground) or self.sg < 0)

    def _middle(self):
        """The row round which the caption of the crystal stands: that of its case wire."""
        return self.outer[0][1] if self.outer else 0

    def _half(self):
        """Rows from the middle to each wire: the crystal and all captions have room."""
        need = [2]
        for at, o in self.stand.live:
            need.append(abs(at[1]))
            if o[0] and any(self.caps):  # its wire goes on past the body
                need += [abs(at[1]) + 1, max(-self.stand.body[1], self.stand.body[3]) + 0.5]
        deep = max((c[1][3] for c in self.caps if c), default=0)
        if all(self.caps):
            need.append(deep + 0.5)
        if self._under_caps():
            text = (_SPLIT if self.outer else _LINE) + _TALL
            need.append(deep + text + 0.1 + abs(self._middle()))
        need += [y + 3 for _x, y in self.inner]
        if self.osc.across:
            net = self.m.p2[self.osc.across].nets[0]
            need.append(self.two(self.osc.across, net, True)[0])
        return math.ceil(max(need) - 1e-6)

    def draw(self, cut):
        """The element; the nets in ``cut`` are joined by name."""
        self.end = [0.0, 0.0]  # how far each wire is drawn
        u = 0.0
        outside = self.osc.across and set(self.m.p2[self.osc.across].nets) == {
            a.net for a in self.arms
        }
        if outside:
            u = self._across(u, "net")
        u = self._leads(u)
        if self.osc.across and not outside:
            u = self._across(u, "node")
        u, edge = self._crystal(u)
        self._capacitors(u, edge)
        for i, arm in enumerate(self.arms):
            y, cap = self.half * (2 * i - 1), "R" if self.sg > 0 else "L"
            self.port(arm.net, cap, 0, y, arm.net in cut)
        return self.element()

    def _run(self, i, u):
        """The wire of arm ``i`` goes on to ``u``."""
        arm, y = self.arms[i], self.half * (2 * i - 1)
        if u > self.end[i]:
            net = arm.net if arm.lead and self.end[i] < self.led else arm.node
            self.wire(net, (self.x(self.end[i]), y), (self.x(u), y))
            self.end[i] = u

    led = math.inf  # where the resistors in line are passed

    def _across(self, u, end):
        """The resistor parallel to the crystal."""
        top, low = (getattr(a, end) for a in self.arms)
        ref = self.osc.across
        half, body, place = self.two(ref, top, True)
        text = body[2] + 0.9 + self.wide(ref)
        near, far = (text, -body[0]) if self.sg > 0 else (-body[0], text)
        at = math.ceil(u + near + 1)
        x = self.x(at)
        place(x, 0)
        self.write(ref, x + body[2] + 0.9, (-_LINE, _LINE), "left")
        for i, net in enumerate((top, low)):
            way = 2 * i - 1
            self._run(i, at)
            if self.half > half:
                self.wire(net, (x, way * half), (x, way * self.half))
        return at + far

    def _leads(self, u):
        """The resistors in line with the crystal."""
        if not any(a.lead for a in self.arms):
            return u
        size = max(max(self.two(a.lead, a.net, False)[0], self.wide(a.lead) / 2)
                   for a in self.arms if a.lead)  # fmt: skip
        at = math.ceil(u + size)
        for i, arm in enumerate(self.arms):
            if not arm.lead:
                continue
            left = arm.node if self.sg > 0 else arm.net
            half, body, place = self.two(arm.lead, left, False)
            y = self.half * (2 * i - 1)
            self._run(i, at - half)
            place(self.x(at), y)
            self.write_level(arm.lead, self.x(at), y, body, i == 0)
            self.end[i] = at + half
        self.led = min(e for e, a in zip(self.end, self.arms, strict=True) if a.lead)
        return at + size

    def _crystal(self, u):
        """The crystal and its case pins. ``(where the wires turn to it, where nothing of it is in
        the way any more)``."""
        s, ref = self.stand, self.osc.ref
        turned = [at for at, o in s.live if o[0] == self.sg]
        # the ground symbol hangs clear of a wire that turns below it
        step = {at: 3 if any(q[1] > at[1] for q in turned) else 1 for at in self.inner}
        # the caption stands on the side of the chip where capacitors are in its way behind
        beside = not s.ground and self.sg > 0 and any(self.caps)
        near = self._reach(s.body, -1)
        near = max([near, *(abs(at[0]) + k + 1 for at, k in step.items())])
        near = max([near, *(abs(at[0]) + 1 for at in turned)])
        if beside:
            near = s.body[2] + 0.9 + self.wide(ref)
        at = math.ceil(u + near + (0.5 if u else 1))
        x0 = self.x(at)
        self.behind = at + self._reach(s.body, 1)
        self.parts.append((ref, x0, 0, s.rot, s.mirror))
        self.boxes.append(tuple(v + (0 if k % 2 else x0) for k, v in enumerate(s.body)))
        turn = at
        for i, (p, o) in enumerate(s.live):
            y = self.half * (2 * i - 1)
            x = x0 + p[0] + o[0]
            self._run(i, abs(x))
            turn = max(turn, abs(x))
            self.wire(self.arms[i].node, (x0 + p[0], p[1]), (x, p[1]), (x, y))
        for p, k in step.items():
            self.wire(self.osc.ground, (x0 + p[0], p[1]), (x0 + p[0] + self.sg * k, p[1]))
            self.earth(x0 + p[0] + self.sg * k, p[1])
        self.bar = [(abs(x0 + p[0]), p[1]) for p in self.outer]
        text = at + max([self._reach(s.body, 1) + 0.9, *(abs(p[0]) + 0.4 for p in self.outer),
                         *(abs(p[0]) + 1.4 for p, o in s.live if o[0] == -self.sg)])  # fmt: skip
        rows, just = (-_LINE, _LINE), "right" if self.sg > 0 and not beside else "left"
        if self.outer:
            y = self._middle()
            rows = (y - _SPLIT, y + (_SPLIT if any(self.caps) else -_SPLIT - 2 * _LINE))
            rows = tuple(sorted(rows))
        self.write(ref, x0 + s.body[2] + 0.9 if beside else self.x(text), rows, just)
        return turn, 0 if beside else text + self.wide(ref)

    def _capacitors(self, turn, edge):
        """The load capacitors side by side, and the ground they share with the case."""
        feet = list(self.bar)
        far = max([0, *(u + 1 for u, _y in feet)])
        inner = turn + 1
        for cap, arm in zip(self.caps, self.arms, strict=True):
            if cap:
                inner = max(inner, math.ceil(self._lead_edge() + self.wide(arm.cap) / 2 - cap[0]))
                inner = max(inner, self._past_crystal(cap))
        for i, cap in enumerate(self.caps):
            if not cap:
                continue
            half, body, place = cap
            y, ref = self.half * (2 * i - 1), self.arms[i].cap
            self._run(i, inner)
            place(self.x(inner + half), y)
            self.write_level(ref, self.x(inner + half), y, body, i == 0)
            feet.append((inner + 2 * half, y))
            # the ground symbol hangs clear of the name of the lower one
            far = max(far, inner + 2 * half, (inner + half + self.wide(ref) / 2 + 1 + _AIR) * i)
        if not feet:
            return
        rows = [y for _u, y in feet]
        if any(self.caps) and min(rows) < self.half:  # clear of the caption of the crystal
            far = max(far, edge + 1 + _AIR)
        x = self.x(math.ceil(far - 1e-6))
        for u, y in feet:
            self.wire(self.osc.ground, (self.x(u), y), (x, y))
        self.wire(self.osc.ground, (x, min(rows)), (x, max(rows)))
        self.earth(x, max(rows))

    def _past_crystal(self, cap):
        """Where a short capacitor begins that would stand beside the crystal, on its rows."""
        half, body, _place = cap
        s = self.stand.body
        if self.half - max(-body[1], body[3]) >= max(-s[1], s[3]) + _AIR:
            return 0
        return math.ceil(self.behind + _AIR + self._reach(body, -1) - half)

    def _lead_edge(self):
        """How far the names of the resistors in line reach."""
        ends = [abs(t[0][0]) + self.wide(a.lead) / 2 for a in self.arms if a.lead
                for t in [self.text[a.lead]]]  # fmt: skip
        return max(ends, default=-99)


class _Flat(_Figure):
    """The figure between two pins on opposite sides: the first arm runs to the left."""

    def draw(self, cut):
        """The element; the nets in ``cut`` are joined by name."""
        osc, ref = self.osc, self.osc.ref
        s = _pose(self.m, osc, self.arms != osc.arms, lying=True)
        caps = [self.two(a.cap, a.node, True) if a.cap else None for a in self.arms]
        reach, row = max(abs(at[0]) for at, _o in s.live), s.live[0][0][1]
        if caps[0]:  # the name of the left capacitor stands before the middle
            reach = max(reach + 1, caps[0][1][2] + 0.9 + self.wide(self.arms[0].cap) + _AIR)
        if caps[1]:
            reach = max(reach + 1, -caps[1][1][0] + _AIR)
        w = math.ceil(reach - 1e-6)
        self.parts.append((ref, 0, -row, s.rot, s.mirror))
        self.boxes.append((s.body[0], s.body[1] - row, s.body[2], s.body[3] - row))
        self.write_level(ref, 0, 0, (0, s.body[1] - row, 0, 0), True)
        feet = [(at[0], at[1] - row) for at, _o in s.ground]
        for sg, arm, cap, (at, _o) in zip((-1, 1), self.arms, caps, s.live, strict=True):
            self.wire(arm.node, (at[0], 0), (sg * w, 0))
            if cap:
                half, body, place = cap
                place(sg * w, half)
                self.write(arm.cap, sg * w + body[2] + 0.9, (half - _LINE, half + _LINE), "left")
                feet.append((sg * w, 2 * half))
        if feet:
            self._bar(feet)
        self._ends(w, cut, s.body[1] - row)
        return self.element()

    def _bar(self, feet):
        low, xs = max(y for _x, y in feet), sorted({x for x, _y in feet})
        for x, y in feet:
            self.wire(self.osc.ground, (x, y), (x, low))
        self.wire(self.osc.ground, (xs[0], low), (xs[-1], low))
        self.earth(xs[len(xs) // 2] if len(xs) % 2 else math.floor((xs[0] + xs[-1]) / 2), low)

    def _ends(self, w, cut, top):
        """The wires from the crystal to the ports, the resistors in line in them and the one
        across it over them."""
        osc, out = self.osc, [w, w]
        for i, (sg, arm) in enumerate(zip((-1, 1), self.arms, strict=True)):
            if arm.lead:
                half, body, place = self.two(arm.lead, arm.net if sg < 0 else arm.node, False)
                at = math.ceil(w + 1 + max(half, self.wide(arm.lead) / 2))
                self.wire(arm.node, (sg * w, 0), (sg * (at - half), 0))
                place(sg * at, 0)
                self.write_level(arm.lead, sg * at, 0, body, True)
                out[i] = at + half
        if osc.across:
            nets = set(self.m.p2[osc.across].nets)
            inside = nets == {a.node for a in self.arms}
            half, body, place = self.two(
                osc.across, self.arms[0].node if inside else self.arms[0].net, False
            )
            ends = [w, w] if inside else out
            up = math.ceil(-top + 3.05 / G + _TALL + body[3] + _AIR)
            place(0, -up)
            self.write_level(osc.across, 0, -up, body, True)
            for sg, arm, e in zip((-1, 1), self.arms, ends, strict=True):
                net = arm.node if inside else arm.net
                self.wire(net, (sg * e, 0), (sg * e, -up), (sg * half, -up))
        for side, sg, arm, e in zip("LR", (-1, 1), self.arms, out, strict=True):
            self.port(arm.net, side, sg * e, 0, arm.net in cut)


def build_oscillator(b0, node, opt):
    """The one element of the figure."""
    b = Built()
    kind = _Flat if opt["way"] == "F" else _Upright
    b.el.append(kind(b0.m, node.osc, opt).draw(b0.cut))
    return b
