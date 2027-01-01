"""A chip, a transistor or a connector as elements: its symbol with what is wired to each pin."""

from __future__ import annotations

import copy
import itertools
import math
from collections import defaultdict

from .elements import RAIL_H, Built, Element, _stub_text
from .grid import CROSS, G, drawn_width, text_width
from .values import _padkey, value_num

LYING = 3  # how far a supply or ground symbol that lies at a level pin reaches out
FAR = 10  # a name does not begin further out than this
DAYLIGHT = 0.3  # millimetres from the number of a pin to its name: `10 D1`, not `10D1`
BANK_ROW = 6  # bypass capacitors in one row before the bank is folded


def build_chip(b0, node, opt):
    """The elements of one many-pin part, its own symbol in the middle."""
    return _Chip(b0, node.ref, opt).build()


class _Chip:
    """One many-pin part under construction. ``dec`` lists what is drawn with it, in grid units
    from its origin: ``("w", net, a, b)`` a wire, ``("p", net, at, rotation)`` a supply or ground
    symbol, ``("label", net, at, side)`` a name, ``("lie", net, at, element)`` a lying part."""

    def __init__(self, b0, ref, opt):
        self.b0, self.m, self.ref, self.opt = b0, b0.m, ref, opt
        self.mir = opt.get("mir")
        self.pins, self.box = self.m.dev_pins(ref, self.mir, opt.get("plan"))
        x0, y0, x1, y1 = self.box
        at = [q[3] for q in self.pins]
        self.up, self.dn = max([-y0, *[-y for _x, y in at]]), max([y1, *[y for _x, y in at]])
        self.xl, self.xr = max([-x0, *[-x for x, _y in at]]), max([x1, *[x for x, _y in at]])
        self.dec, self.ports, self.tap, self.name_at = [], [], {}, None

    def end(self, n):
        """How the wire of a pin on net ``n`` is finished."""
        e = self.b0.end(n)
        if n in self.opt.get("lab", ()):
            return "label"
        if e == "port" and self.m.c(n) == "P" and self.ref not in self.m.lane_dev[n]:
            return "glyph"
        return e

    def build(self):
        """The finished elements and links."""
        for sg in (-1, 1):
            self._side(sg)
        self._captions()
        named = 0 if len(self.pins) <= 4 else 3.2
        self.plain_up = max([-self.box[1] + named, *[-a[1] for *_x, a, o in self.pins]])
        above, below = self._ends(-1), self._ends(1)
        body = Element(self.up, self.dn, self.xl, self.xr, self.ports, self._draw)
        body.tap = self.tap
        if self.ref in self.m.conn and self.name_at:
            body.name = (*self.name_at, self.cap[1] - 1, self.cap2[1] + 1)
        glyphs = [t for t in self.dec if t[0] == "p"]
        body.gnd = [t[2] for t in glyphs if self.m.c(t[1]) == "G"]
        body.sup = [
            (t[1], *t[2])
            for t in glyphs
            if self.m.c(t[1]) == "P" and t[1] not in self.m.neg and t[3] == 0
        ]
        return self._stacked(body, above, below)

    # --- the pins on the left and on the right
    def _pin_groups(self, sg):
        """``[(net, [rows], x)]`` of one side, neighbour pins on one net together."""
        side = [(y, x, n) for _p, n, _t, (x, y), o in self.pins if o == (sg, 0)]
        rows = sorted(side, key=lambda q: (q[0], q[1], q[2] or ""))
        groups = []
        for y, x, n in rows:
            last = groups[-1] if groups else None
            near = last and last[2] == x and y - last[1][-1] <= 4
            if near and n and last[0] == n and n not in self.b0.apart:
                last[1].append(y)
            else:
                groups.append((n, [y], x))
        return groups

    def _side(self, sg):
        groups = self._pin_groups(sg)
        names = [self._past_number(sg, x, ys[0]) for n, ys, x in groups if self.end(n) == "label"]
        for i, (n, ys, x) in enumerate(groups):
            e = self.end(n)
            if e == "none" and not self._cross_moves_out(sg, x, ys[0]):
                continue
            s = 2 if len(ys) > 1 or e in ("glyph", "ground") else 0
            if len(ys) > 1:
                self.dec.append(("w", n, (x + sg * s, ys[0]), (x + sg * s, ys[-1])))
                self.dec += [("w", n, (x, y), (x + sg * s, y)) for y in ys]
            if e == "none":
                ext = 1  # no wire runs where the cross stands
            elif e == "port":
                ext = self._side_port(sg, n, ys, x, s)
            elif e == "label":
                start = max(self._past_symbol(sg, x, ys[0], s), *names)  # they make a column
                ext = self._side_label(sg, n, ys[0], x, s, start)
            elif e == "glyph":
                ext = self._side_supply(
                    sg, n, ys[0], x, s, ys[0] - groups[i - 1][1][-1] if i else 99
                )
            elif e == "ground":
                rest = groups[i + 1 :]
                gap = rest[0][1][0] - ys[-1] if rest else 99
                wide = self.m.half_ground(n) > s  # its name would reach the number of the next pin
                free = gap >= (6 if wide else 4) or (not wide and rest[0][0] is None)
                ext = self._side_ground(sg, n, ys[-1], x, s, free)
            if sg < 0:
                self.xl = max(self.xl, -x + ext)
            else:
                self.xr = max(self.xr, x + ext)

    def _side_port(self, sg, n, ys, x, s):
        yp = ys[0] if n not in self.opt.get("low", ()) else ys[-1]
        bus = self.m.busof.get(n)
        self.ports.append((bus or n, "L" if sg < 0 else "R", x + sg * s, yp))
        if bus:
            self.tap[bus, yp, "L" if sg < 0 else "R"] = n
        named = not bus and self.m.name_at.get(n) == self.ref
        return s + (text_width(n) + 1 if named else 0)

    def _past_symbol(self, sg, x, y, s):
        """Where a name at the pin of row ``y`` begins, in steps from the pin: a supply or ground
        symbol that lies on the pin above reaches down to the row, and so does its name."""
        for kind, n, at, turn in self.dec:
            if kind == "p" and turn % 180 and at == (x + sg, y - 2):
                named = self.m.c(n) != "G" or self.m.half_ground(n)
                past = math.ceil(LYING + 0.4 + text_width(n)) if named else LYING
                return past if past <= FAR else LYING
        return s

    def _past_number(self, sg, x, y):
        """How far a long pin number (``DSW2``) and some daylight reach out over the pin's tip."""
        lead = sg * x - (self.box[2] if sg > 0 else -self.box[0])
        wide = max(text_width(str(p)) for p, _n, _t, at, _o in self.pins if at == (x, y))
        return math.ceil(max(0.0, (wide - lead) / 2 + DAYLIGHT / G))

    def _cross_moves_out(self, sg, x, y):
        """Does the number of an open pin, or of the pin below it, reach the cross at its tip? Then
        the cross stands one step further out (:mod:`.crosses`)."""
        if not any(n is None and t != "no_connect" and at == (x, y)
                   for _p, n, t, at, _o in self.pins):  # fmt: skip
            return False
        lead = sg * x - (self.box[2] if sg > 0 else -self.box[0])
        return any(at in ((x, y), (x, y + 2)) and (lead * G - drawn_width(p)) / 2 < CROSS
                   for p, _n, _t, at, _o in self.pins)  # fmt: skip

    def _side_label(self, sg, n, y, x, s, start):
        """A name on a stub; it begins ``start`` steps out."""
        w = _stub_text(n)
        self.dec += [
            ("w", n, (x + sg * s, y), (x + sg * (start + w), y)),
            ("label", n, (x + sg * start, y), "right" if sg > 0 else "left"),
        ]
        return start + w + (2 if self.m.types[n] == {"input"} else 0)  # room for what feeds it

    def _side_supply(self, sg, n, y, x, s, room_up):
        """A supply symbol: upright on a short lead, or lying where the pin above is close."""
        if room_up >= 5:
            if self.box[1] < y - 2:  # the name stands beside the body and keeps off it
                s = max(s, self._off_body(sg, x, text_width(n) / 2))
            self.dec += [("w", n, (x, y), (x + sg * s, y)), ("p", n, (x + sg * s, y), 0)]
            self.up = max(self.up, RAIL_H - y)
            return s + max(1, text_width(n) / 2)
        self.dec += [("w", n, (x, y), (x + sg, y)), ("p", n, (x + sg, y), 90 if sg < 0 else 270)]
        return 1 + 2.4 + text_width(n)

    def _off_body(self, sg, x, half):
        """How far out from a pin a name that reaches ``half`` to each side clears the body."""
        edge = self.box[2] if sg > 0 else -self.box[0]
        return math.ceil(half + 0.2 - (sg * x - edge))

    def _side_ground(self, sg, n, y, x, s, free):
        if free:
            if self.box[3] > y + 2:  # the name stands beside the body and keeps off it
                s = max(s, self._off_body(sg, x, self.m.half_ground(n)))
            self.dec += [("w", n, (x, y), (x + sg * s, y)), ("p", n, (x + sg * s, y), 0)]
            self.dn = max(self.dn, y + self.m.gnd_h)
            return s + max(1, self.m.half_ground(n))
        self.dec += [("w", n, (x, y), (x + sg, y)), ("p", n, (x + sg, y), 270 if sg < 0 else 90)]
        return 1 + 2.4 + text_width(n) if self.m.half_ground(n) else 3

    # --- the reference and the value
    def _captions(self):
        m, ref, pins = self.m, self.ref, self.pins
        x0, y0, x1, _y1 = self.box
        ways = {o for _p, n, _t, _a, o in pins if n or o[1] == 0 or len(pins) == 2}
        two_gates = ref not in m.d.units and m.d.cat.is_multi_unit(m.d.parts[ref].symbol)
        w = max(text_width(ref) + two_gates, text_width(m.d.parts[ref].value))
        if ref not in m.strip and len(pins) <= 4 and {(0, -1), (0, 1)} <= ways:
            self._small_captions(ways, w)
            self.name_w = w
            return
        rows = [y for *_q, (_x, y), o in pins if o[0]]
        if rows and min(rows) < y0:  # a symbol of leads only: over the first of them
            y0 = min(rows) - 1
        cx, just, lead = self._name_spot(w)
        a, b = y0 - 2.4 + lead, y0 - 0.95 + lead
        w += 1 if lead else 0  # daylight to a wire that runs up past the name
        self.cap, self.cap2 = (cx, a, just), (cx, b, just)
        self.up = max(self.up, -y0 + 3.2)
        # a name longer than the chip gets no column of its own: `captions` finds it a place, and a
        # try that starts because it found none reserves the width
        self.name_at = (cx - w, cx) if just == "right" else (cx, cx + w)
        if (ref not in m.strip and len(pins) < 5) or w <= x1 - x0 or ref in self.b0.roomy:
            if just == "right":
                self.xl = max(self.xl, -cx + w)
            else:
                self.xr = max(self.xr, cx + w)
        self.name_w = w

    def _small_captions(self, ways, w):
        """A transistor or a pot: beside the body, on the side without a pin."""
        x0, y0, x1, y1 = self.box
        mid = (y0 + y1) / 2 - 0.85
        if (1, 0) in ways and (-1, 0) not in ways:
            self.cap = (x0 - 0.8, mid, "right")
            self.xl = max(self.xl, -x0 + 0.8 + w)
        else:
            self.cap = (x1 + 0.8, mid, "left")
            self.xr = max(self.xr, x1 + 0.8 + w)
        self.cap2 = (self.cap[0], self.cap[1] + 1.7, self.cap[2])
        if (1, 0) in ways and (-1, 0) in ways:
            self.cap, self.cap2 = (x1 + 0.5, y0 - 1.3, "left"), (x1 + 0.5, y0 + 0.3, "left")

    def _name_spot(self, w):
        """``(x, justify, how much lower)`` of the name over a chip: clear of its top pins and of
        the capacitors that stand there."""
        m, ref = self.m, self.ref
        x0, _y0, x1, _y1 = self.box
        top = [(n, x) for _p, n, _t, (x, _y), o in self.pins if o == (0, -1) and n]
        tops = sorted(x for _n, x in top)
        lies = any(q[0] == ref for q in m.pincap)
        lead = 0.2 if lies else 0
        if ref in m.conn:
            right = any(o == (1, 0) for *_x, o in self.pins)
            return (x1, "right", lead) if right else (x0, "left", 0)
        if lies and tops:  # a capacitor lies on the right of the pin
            return tops[0] - 1.6, "right", lead
        if not tops or (x0 + w < tops[0] - 2.9 and x0 + w < x1):
            return x0, "left", 0
        if any(q[0] == ref for q in m.topbank) and self.opt.get("bank") != "L":
            return tops[0] - 2, "right", lead  # the capacitors stand on the right of the pin
        return tops[-1] + (1.6 if any(m.c(n) == "P" for n, _x in top) else 1.5), "left", 0

    # --- the pins on the top and on the bottom
    def _ends(self, sg):
        """What hangs on the pins of the top (-1) or the bottom (1): ``[(chain, pin points, net,
        kind)]``, listed outwards. Supplies are drawn with the symbol itself."""
        m, out = self.m, []
        grp = defaultdict(list)
        for p, n, _t, (x, y), o in self.pins:
            if o == (0, sg) and n:
                grp[n].append((x, y, p))
        for ps in grp.values():
            ps.sort()
        # the supplies first: a name at a signal pin begins past what hangs beside it
        for n, ps in sorted(grp.items(), key=lambda t: (m.c(t[0]) not in "GP", t[1])):
            x, y, p = ps[0]
            if m.c(n) in "GP":
                if sg < 0 and (self.ref, n) in m.topbank and m.c(n) == "P":
                    out.append((ps, [(q[0], q[1], 0) for q in ps], n, "bank"))
                else:
                    for k, run in enumerate(self._runs(sg, n, ps, grp)):
                        self._supply_pins(sg, n, run, not k)
                continue
            if self.end(n) == "label" and self._between(sg, n, ps):  # each pin says its name
                for x1, y1, _p in ps[1:]:
                    self._end_label(sg, n, x1, y1)
                far = 0
            else:
                far = self._bar(sg, n, ps) if len(ps) > 1 else 0
            on_it = m.stack.get(self.ref, {})
            st = next((on_it[q[2]] for q in ps if q[2] in on_it), None)
            if st:
                out.append((self._string(sg, n, *st), [(x, y, far)], n, "stack"))
            elif self.end(n) == "label":
                self._end_label(sg, n, x, y + sg * far)
            else:
                f = Built()
                f.el.append(self.b0._foot(n, self._foot_side(sg, n, grp), dx=0))
                out.append((f, [(x, y, far)], n, "foot"))
        hung = [q[0] for _chain, pp, _n, kind in out for q in (pp if kind == "bank" else pp[:1])]
        self._names_apart(sg, [(q[0], n) for n, ps in grp.items() for q in ps], hung)
        return out

    def _past_hung(self, sg, n, x, y):
        """How far out from its pin an upright name begins: past the supply and ground symbols
        beside it, and past a bar between such pins that runs by. The text stands on the left of
        its wire, so a symbol on the right meets it only with a wide name of its own."""
        out, long = 0, _stub_text(n)
        for kind, q, at, *more in self.dec:
            up = sg * (at[1] - y)
            if kind == "p" and up < long:
                reach = self._half_name(q)
                if -max(1, reach) < x - at[0] <= max(2, reach + 1.5) and x != at[0]:
                    out = max(out, up + (self.m.gnd_h if self.m.c(q) == "G" else RAIL_H))
            elif kind == "w" and q != n and 0 <= up < long:
                (a, row), (b, end) = at, more[0]
                if row == end and min(a, b) < x < max(a, b):
                    out = max(out, up + 1)
        return math.ceil(out)

    def _between(self, sg, n, ps):
        """The other pins, ``(row, pad)``, that stand between these pins of net ``n``."""
        return [
            (sg * y, p)
            for p, k, _t, (x, y), o in self.pins
            if o == (0, sg) and k != n and ps[0][0] < x < ps[-1][0]
        ]

    def _bar(self, sg, n, ps):
        """The wire that joins the pins of one net on the top or the bottom; how far it stands out
        from the first pin. It runs along the pin ends, or past those of open pins between them:
        a wire over the end of a pin joins it. No wired pin is between them (``Builder.cut``)."""
        ends = [sg * y for _x, y, _p in ps]
        between = [(y, p) for y, p in self._between(sg, n, ps) if y >= max(ends)]
        row = max(ends)
        if between:  # the cross of an open pin with a long number stands one step out
            row = max(y + (1 if len(p) < 2 else 2) for y, p in between)
        self.dec.append(("w", n, (ps[0][0], sg * row), (ps[-1][0], sg * row)))
        self.dec += [("w", n, (x, y), (x, sg * row)) for x, y, _p in ps if sg * y != row]
        if sg < 0:
            self.up = max(self.up, row)
        else:
            self.dn = max(self.dn, row)
        return row - ends[0]

    def _runs(self, sg, n, ps, grp):
        """The pins of a supply or ground in the runs that share a symbol. The symbols and the
        bars of a side lie on the same rows, so a bar ends where the pin of another supply or
        ground stands. One under a bank of capacitors has no symbol there, only its wire."""
        if n in self.b0.apart:
            return [[q] for q in ps]
        if not _barred(ps):
            return [ps]
        others = [
            q[0] for k, qs in grp.items() if k != n and self.m.c(k) in "GP"
            and not (sg < 0 and (self.ref, k) in self.m.topbank)
            for q in qs
        ]  # fmt: skip
        out = [[ps[0]]]
        for a, b in itertools.pairwise(ps):
            if any(a[0] < x < b[0] for x in others):
                out.append([])
            out[-1].append(b)
        return out

    def _half_name(self, n):
        """Half the width of the name at the symbol of a net."""
        return self.m.half_ground(n) if self.m.c(n) == "G" else text_width(n) / 2

    def _names_apart(self, sg, pins, hung=()):
        """Two grounds or supplies on neighbour pins: where their names would meet, the symbol of
        an outer pin steps aside, and one between other pins goes further out. ``pins``: the
        places and the nets of the wired pins of this side; ``hung``: the places of those from
        which a wire leads straight on or a part hangs."""
        first, last = min(pins, default=(0, ""))[0], max(pins, default=(0, ""))[0]
        rows = [sg * y for _p, _n, _t, (_x, y), o in self.pins if o == (0, sg)]
        base = max(rows, default=0) + 1.5  # a symbol at the pins, no farther
        turn = {"G": 0 if sg > 0 else 180, "P": 180 if sg > 0 else 0}
        upright = sorted(
            (t[2][0], i) for i, t in enumerate(self.dec)
            if t[0] == "p" and 0 < t[2][1] * sg <= base and first <= t[2][0] <= last
            and t[3] == turn[self.m.c(t[1])]
        )  # fmt: skip
        if moves := self._off_the_leads(sg, upright, hung):
            for move in moves:
                self._aside(sg, *move)
            return
        moves = []
        for (xa, a), (xb, b) in itertools.pairwise(upright):
            need = self._half_name(self.dec[a][1]) + self._half_name(self.dec[b][1]) + 0.5
            if self.dec[a][1] == self.dec[b][1] or xb - xa >= need:
                continue
            step = math.ceil(need - (xb - xa))
            if all(x < xb or n == self.dec[b][1] for x, n in pins):
                moves.append((b, step, 1))
            elif all(x > xa or n == self.dec[a][1] for x, n in pins):
                moves.append((a, -step, 1))
            elif self._half_name(self.dec[a][1]) + 0.2 < xb - xa:  # its lead passes the name
                moves.append((b, 0, 4))
            else:
                moves = self._stairs(upright, pins)
                break
        for move in moves:
            self._aside(sg, *move)

    def _off_the_leads(self, sg, upright, hung):
        """Where the name of a symbol would lie on the wire of a signal beside it: that symbol steps
        away from the wire, and those that are in its way step on before it, each a row higher.
        Nothing where signals stand on both sides."""
        dec, moves = self.dec, []
        for side in (1, -1):  # the wire on the right, on the left
            line, last = sorted(upright, reverse=side > 0), None
            for x, i in line:
                half, to = self._half_name(dec[i][1]), side * x
                walls = [side * q for q in hung if side * q > side * x]
                if walls:
                    to = min(to, min(walls) - half - 0.3)
                if last:
                    to = min(to, last[0] - last[1] - half - 0.5)
                step = math.ceil(side * x - to)
                if moves and not step:
                    break
                if not step:
                    continue
                last = (side * x - step, half)
                moves.append((i, -side * step))
            if moves:
                gone = last[0] - last[1]
                if any(gone < side * q < side * dec[moves[0][0]][2][0] for q in hung):
                    return []
                break
        out, row = [], 0
        for i, step in reversed(moves):
            y = sg * dec[i][2][1]
            row = max(row, y) + 1
            out.append((i, step, row - y))
        return out

    def _stairs(self, upright, pins):
        """Every symbol of a row one storey lower than the one before, and so far to the side that
        its name clears the lead of the next pin."""
        ends = min(pins)[1], max(pins)[1]
        right = ends[1] == self.dec[upright[-1][1]][1] and ends[0] != self.dec[upright[0][1]][1]
        out, rows = [], 1
        for x, i in reversed(upright) if right else upright:
            n = self.dec[i][1]
            gap = min((abs(q - x) for q, net in pins
                       if net != n and (q < x if right else q > x)), default=99)
            step = math.ceil(max(0, self._half_name(n) + 0.3 - gap))
            out.append((i, step if right else -step, rows))
            rows += math.ceil(self.m.gnd_h if self.m.c(n) == "G" else RAIL_H) + 1
        return out

    def _aside(self, sg, i, step, rows=1):
        """Lead the symbol ``dec[i]`` some rows out and ``step`` to the side."""
        _p, n, (x, y), turn = self.dec[i]
        at = (x + step, y + sg * rows)
        self.dec[i] = ("p", n, at, turn)
        self.dec += [("w", n, (x, y), (x, at[1])), ("w", n, (x, at[1]), at)]
        half = max(1, self._half_name(n))
        reach = abs(at[1]) + (self.m.gnd_h if self.m.c(n) == "G" else RAIL_H)
        self.up, self.dn = (max(self.up, reach), self.dn) if sg < 0 else (
            self.up, max(self.dn, reach))  # fmt: skip
        self.xl, self.xr = max(self.xl, half - at[0]), max(self.xr, half + at[0])

    def _supply_pins(self, sg, n, ps, first=True):
        """The supply or ground symbols of pins on the top or the bottom, and the bypass
        capacitor that lies at the ``first`` of them."""
        m, c, y = self.m, self.m.c(n), ps[0][1]
        at = [(q[0], q[1]) for q in ps]
        if _barred(ps):
            yb = y + sg
            self.dec.append(("w", n, (ps[0][0], yb), (ps[-1][0], yb)))
            self.dec += [("w", n, (q[0], q[1]), (q[0], yb)) for q in ps]
            at = [(self._middle_of(sg, n, ps), yb)]
        if first and (self.ref, n) in m.pincap and sg == self._fed_from(n):
            lie = lying_cap(self.b0, m.pincap[self.ref, n], n, sg)
            q = (at[0][0], at[0][1] + 2 * sg)
            self.dec += [("w", n, at[0], q), ("lie", n, q, lie)]
            at = [q, *at[1:]]
            self.up, self.dn = max(self.up, lie.up - q[1]), max(self.dn, q[1] + lie.dn)
            self.xr = max(self.xr, q[0] + lie.xr)
        half = max(1, self._half_name(n))
        for q in at:
            self.dec.append(("p", n, q, 0 if (c == "G") == (sg > 0) else 180))
            ext = abs(q[1]) + (self.m.gnd_h if c == "G" else RAIL_H)
            if sg < 0:
                self.up = max(self.up, ext)
            else:
                self.dn = max(self.dn, ext)
            self.xl, self.xr = max(self.xl, half - q[0]), max(self.xr, half + q[0])

    def _fed_from(self, n):
        """The side of the pin that takes this supply, -1 for the top. The net may be at another pin
        too, such as the one that switches the chip on."""
        pins = [(p, o[1]) for p, k, _t, _at, o in self.pins if k == n and not o[0]]
        fed = [y for p, y in pins if self.m.reading.role(self.ref, p) == "supply"]
        return min(fed or [y for _p, y in pins])

    def _middle_of(self, sg, n, ps):
        """Where the symbol stands on the bar over these pins: in the middle, and on the outer pin
        where the pin of another net has its wire there."""
        if len(ps) % 2:
            return ps[len(ps) // 2][0]
        x = round((ps[0][0] + ps[-1][0]) / 2)
        met = any(k and k != n and o == (0, sg) and at[0] == x for _p, k, _t, at, o in self.pins)
        return ps[-1][0] if met else x

    def _string(self, sg, n, refs, nets):
        """The string of parts that stands on this pin."""
        open_end = len(self.m.nodes_of[n]) > 2 and self.end(n) != "none"
        if sg < 0:
            return self.b0._chain(refs[::-1], nets[::-1], exposed={len(refs): open_end})
        return self.b0._chain(refs, nets, exposed={0: open_end})

    def _end_label(self, sg, n, x, y):
        """A name at a top or bottom pin; past what hangs beside the pin or runs by it, on which the
        upright name would lie."""
        past = self._past_hung(sg, n, x, y)
        if past:
            self.dec.append(("w", n, (x, y), (x, y + sg * past)))
        self.dec.append(("label", n, (x, y + sg * past), "up" if sg < 0 else "down"))
        if sg < 0:
            self.up = max(self.up, -y + past + _stub_text(n))
        else:
            self.dn = max(self.dn, y + past + _stub_text(n))

    def _foot_side(self, sg, n, grp):
        """The side on which the wire of a top or bottom pin may leave."""
        sig = [k for k in grp if self.m.c(k) == "S"]
        x = grp[n][0][0]
        if sg < 0 and len(grp) > 1 and len(sig) == 1:
            ox = [q[0] for k, v in grp.items() if k != n for q in v]
            return "L" if x < min(ox) else "R" if x > max(ox) else "LR"
        if len(sig) == 1 or len(self.pins) <= 4:
            return "LR"
        return "L" if n == min(sig, key=lambda k: min(grp[k])) else "R"

    # --- put together
    def _draw(self, d, X, Y):
        def at(p):
            return self.b0.mm(X + p[0], Y + p[1])

        d.place(self.ref, at((0, 0)), *self.m.stand(self.ref, self.mir))
        d.text[self.ref] = tuple(
            ((X + c[0]) * G, (Y + c[1]) * G, c[2]) for c in (self.cap, self.cap2)
        )
        for kind, n, a, b in self.dec:
            if kind == "w":
                d.wire(n, at(a), at(b))
            elif kind == "p":
                d.power(n, at(a), b)
            elif kind == "lie":
                b.draw(d, X + a[0], Y + a[1])
            else:
                d.label(n, at(a), b)

    def _stacked(self, body, above, below):
        order = {"foot": 0, "stack": 1, "bank": 2}
        top_el, top_lk, bot_el, bot_lk = [], [], [], []
        if wings := self._wings(above):
            top_el, top_lk = wings
            above = [t for t in above if t[3] != "bank"]
        for ch, pp, n, kind in sorted(above, key=lambda t: (-order[t[3]], -_enclosing(t, above))):
            if kind == "bank":
                bank, links = self._bank(len(top_el), ch, pp, n)
                top_el.append(bank)
                top_lk += links
                continue
            x, y, far = pp[0]
            top_lk += _links(ch, len(top_el), x)
            top_el += [_shifted(e, x) for e in ch.el]
            half = 0 if ch.el[-1].row else ch.el[-1].dn
            clear = half + (max(self.plain_up, *self._long_names(-1)) if kind == "foot" else -y)
            clear = max(clear, half - y + far + 1) if far else clear
            clear = max(clear, half + self._past_ends(-1, n, x)) if kind == "foot" else clear
            top_lk.append((len(top_el) - 1, None, x, half, y, n, clear))
        for ch, pp, n, kind in sorted(below, key=lambda t: order[t[3]]):
            x, y, far = pp[0]
            low = max(0, *self._names_below(y), *(v - y for v in self._long_names(1))) \
                if kind == "foot" else 0  # fmt: skip
            low = max(low, far + 1) if far else low
            low = max(low, self._past_ends(1, n, x) - y) if kind == "foot" else low
            lead = 0 if ch.el[0].row else ch.el[0].up
            i0 = len(bot_el)
            bot_lk.append((None, i0, x, y, -lead, n, y + low + lead))
            bot_lk += _links(ch, i0, x)
            bot_el += [_shifted(e, x) for e in ch.el]
        out, nb = Built(), len(top_el)
        out.el = [*top_el, body, *bot_el]
        out.links = [(a, nb if c is None else c, *r) for a, c, *r in top_lk]
        out.links += [(nb if a is None else a + nb + 1, c + nb + 1, *r) for a, c, *r in bot_lk]
        out.body = nb
        return out

    def _wings(self, above):
        """The capacitors of two or more supplies on the top of a chip: those of the leftmost supply
        hang to the left and those of the rightmost one to the right, on one level. What stands
        between them goes up between their symbols and does the same a level higher, and one in the
        middle has the top to itself. One over the other, the lead of a left pin ran through the
        symbol of the next one. ``None`` when it has no two such supplies side by side."""
        banks = sorted((t for t in above if t[3] == "bank"), key=lambda t: t[1][0][0])
        if self.opt.get("bank") or len(banks) < 2 or any(
            a[1][-1][0] >= b[1][0][0] for a, b in itertools.pairwise(banks)
        ):
            return None
        half = len(banks) // 2
        if any(len(self.m.topbank[self.ref, t[2]]) > BANK_ROW for t in banks[:half]):
            return None
        els, links = [], []
        for k in reversed(range(len(banks) - half)):  # the top level first
            pair = [banks[k]] * (k < half) + [banks[-1 - k]]
            made = self._wing_pair(banks, k, pair)
            sep = max(self._over_chip(e) for e in made)
            links += [
                (len(els), None, x, 0, y, n, None if q else sep)
                for _ps, pins, n, _k in pair for q, (x, y, _h) in enumerate(pins)]  # fmt: skip
            els.append(_joined(*made) if len(made) > 1 else made[0])
        return els, links

    def _wing_pair(self, banks, k, pair):
        """The rows of level ``k``, counted from the chip up; their names keep off the leads that
        go up between them."""
        caps = [self.m.topbank[self.ref, t[2]] for t in pair]
        *_, (qs, right, b, _q) = pair
        up = [pins for _ps, pins, *_ in banks[k + 1 : len(banks) - 1 - k]]
        wall = up[-1][-1][0] if up else None
        two = bank_row(self.b0, caps[-1], b, qs, wall=wall)
        if len(pair) == 1:
            return [two]
        _ps, left, a, _k = pair[0]
        end = up[0][0][0] if up else right[0][0] - text_width(b) / 2
        clear = 0.3 if up else 1
        return [bank_row_left(self.b0, caps[0], a, [q[0] for q in left], end - clear), two]

    def _over_chip(self, el):
        """How far a row of capacitors stands over the middle of the chip: clear of its box, its
        name, and the pins and symbols under the row."""
        x, w = self.cap[0], self.name_w
        name = (x - w, x) if self.cap[2] == "right" else (x, x + w)
        high = [-a[1] for _p, _n, _t, a, o in self.pins if o == (0, -1)
                and any(x0 < a[0] < x1 for x0, x1 in el.cols)]  # fmt: skip
        under = any(name[0] < x1 and x0 < name[1] for x0, x1 in el.cols)
        high += self._symbols_under(el.cols)
        return el.dn + max([-self.box[1] + (3.2 if under else 0), *high]) + 0.5

    def _symbols_under(self, cols):
        """How high the supply and ground symbols on the top pins reach that stand under one of the
        columns ``(left, right)`` of a bank."""
        out = []
        for kind, n, at, *_turn in self.dec:
            half = max(1, self._half_name(n)) if kind == "p" and at[1] < self.box[1] else None
            if half and any(at[0] - half < x1 and x0 < at[0] + half for x0, x1 in cols):
                out.append((self.m.gnd_h if self.m.c(n) == "G" else RAIL_H) - at[1])
        return out

    def _past_ends(self, sg, n, x):
        """How far out from the middle of the part the wire of a top or bottom pin turns aside: past
        the ends of the other wired pins there that it may run over, and their symbols (#783)."""
        ends = [(at[0], sg * at[1], k) for _p, k, _t, at, o in self.pins if o == (0, sg)]
        grp = defaultdict(list)
        for x1, y1, k in ends:
            if k:
                grp[k].append((x1, y1))
        way = self._foot_side(sg, n, grp)
        out = [0]
        for x1, y1, k in ends:
            if k and k != n and (way == "LR" or (x1 < x) == (way == "L")):
                out.append(y1 + 1)
        for kind, k, at, *_turn in self.dec:
            # one that stepped aside from its neighbour stands beside its pin
            if kind == "p" and sg * at[1] >= min(y1 for _x, y1, _k in ends) and at[0] != x and (
                    way == "LR" or (at[0] < x) == (way == "L")):  # fmt: skip
                high = self.m.gnd_h if self.m.c(k) == "G" else RAIL_H
                out.append(math.ceil(sg * at[1] + high))
        return max(out)

    def _names_below(self, y):
        """Room for the names of the supply symbols that hang under the chip."""
        return [
            t[2][1] + RAIL_H + 1 - y
            for t in self.dec
            if t[0] == "p" and t[3] == 180 and self.m.c(t[1]) == "P"
        ]

    def _long_names(self, sg):
        """How far out the names at the pins of the top (-1) or the bottom (1) reach: the wire of
        a pin that leaves to the side runs past their ends."""
        way = "up" if sg < 0 else "down"
        names = [t for t in self.dec if t[0] == "label" and t[3] == way]
        return [0, *(sg * t[2][1] + _stub_text(t[1]) + 1 for t in names)]

    def _bank(self, i, ps, pp, n):
        """The row of bypass capacitors over or beside the chip, element ``i``, and its links."""
        side = self.opt.get("bank")
        beside = side and (side, self.xr if side == "R" else self.xl)
        el = bank_row(self.b0, self.m.topbank[self.ref, n], n, ps, beside)
        tops = [(a, k) for _p, k, _t, a, o in self.pins if o == (0, -1) and k]
        if side:  # beside the chip: the rail runs just above its pins
            sep = max(-a[1] for a, _k in tops) + 2
        else:
            first = max(q[0] for q in pp) + 1.5
            wide = len(self.pins) > 4 or self.ref in self.m.strip
            over = self.cap[0] > first or (
                self.cap[2] == "left" and self.cap[0] + self.name_w > first
            )
            high = [-a[1] for _p, _n, _t, a, o in self.pins if o == (0, -1) and a[0] > first]
            high += self._symbols_under(el.cols)
            sep = el.dn + max([-self.box[1] + (3.2 if wide and over else 0), *high]) + 0.5
        return el, [
            (i, None, x, 0, y, n, sep if q == 0 else None) for q, (x, y, _h) in enumerate(pp)
        ]


def _enclosing(bank, above):
    """How many supplies have pins on both sides of this one's. It goes over them: under them its
    capacitors would stand on their leads."""
    if bank[3] != "bank":
        return 0
    xs = [x for x, *_ in bank[1]]
    return sum(k == "bank" and pp[0][0] < min(xs) and max(xs) < pp[-1][0]
               for _ch, pp, _n, k in above)  # fmt: skip


def _barred(ps):
    """Do these pins of one supply or ground share a bar?"""
    near = len(ps) > 1 and max(b[0] - a[0] for a, b in itertools.pairwise(ps)) <= 4
    return near or len(ps) > 2


def _links(chain, first, x):
    return [(a + first, c + first, x, da, db, n, ms) for a, c, _dx, da, db, n, ms in chain.links]


def _shifted(el, dx):
    """The element with its origin moved by ``dx``."""
    if not dx:
        return el
    el, old = copy.copy(el), el.draw
    el.draw = (lambda d, X, Y: old(d, X + dx, Y)) if old else None
    el.xl, el.xr = el.xl - dx, el.xr + dx
    el.ports = [(n, s, x + dx, y) for n, s, x, y in el.ports]
    el.gnd = [(x + dx, y) for x, y in el.gnd]
    el.sup = [(n, x + dx, y) for n, x, y in el.sup]
    return el


def lying_cap(b0, cap, rail, sg):
    """A bypass capacitor lying at a supply pin: rail node, capacitor, its own ground.
    Origin = the rail node."""
    p, mm = b0.m.p2[cap], b0.mm
    gnd = b0.m.other(cap, rail)
    rot, (cx, cy), half, bx = p.pose(p.pins[p.nets.index(rail)], False)
    wide = max(text_width(cap), text_width(p.value)) / 2
    x = math.ceil(max(half + 1, text_width(rail) / 2 + 0.8 + wide))
    named = b0.m.half_ground(gnd)
    # under the chip the value stands below the part, and so does the name of the ground
    out = math.ceil(wide + named + 0.3) if named and sg > 0 else half

    def draw(d, X, Y):
        d.place(cap, mm(X + x - cx, Y - cy), rot)
        y = (Y + (bx[1] if sg < 0 else bx[3])) * G
        a, v = (y - 3.05, y - 1.2) if sg < 0 else (y + 1.2, y + 3.05)
        d.text[cap] = (((X + x) * G, a, ""), ((X + x) * G, v, ""))
        d.wire(rail, mm(X, Y), mm(X + x - half, Y))
        if out > half:
            d.wire(gnd, mm(X + x + half, Y), mm(X + x + out, Y))
        d.power(gnd, mm(X + x + max(half, out), Y), 0)
        d.local.add(mm(X + x + max(half, out), Y))

    return Element(
        3.2 - bx[1] if sg < 0 else 1,
        b0.m.gnd_h if sg < 0 else bx[3] + 3.2,
        1,
        x + max(half, out) + max(1, named, wide - half),
        [],
        draw,
    )


def _joined(one, two):
    """Two rows of capacitors on one level as one element."""
    def draw(d, X, Y):
        one.draw(d, X, Y)
        two.draw(d, X, Y)

    el = Element(max(one.up, two.up), max(one.dn, two.dn), max(one.xl, two.xl),
                 max(one.xr, two.xr), [], draw, net=two.net)  # fmt: skip
    el.gnd, el.sup, el.cols = one.gnd + two.gnd, one.sup + two.sup, one.cols + two.cols
    return el


def bank_row_left(b0, caps, n, pins, end):
    """:func:`bank_row` to the left of the ``pins``. The supply symbol stands over the first
    capacitor, and its name ends before ``end``."""
    value = {c: value_num(b0.m.d.parts[c].value) for c in caps}
    caps = sorted(caps, key=lambda c: (value[c], _padkey(c)))  # the small one nearest the pin
    made = [b0._vpart(c, n, False, True) for c in caps]
    wide = math.ceil(max(el.xr for el, _h in made))
    step = wide + math.ceil(max(0, *[el.xl - 2 for el, _h in made])) + 2
    first = math.floor(min(pins[0] - max(4, wide + 1), end - text_width(n) / 2))
    items = [(first - k * step, el, half) for k, (el, half) in enumerate(made)]
    mm = b0.mm

    def draw(d, X, Y):
        d.wire(n, mm(X + items[-1][0], Y), mm(X + pins[-1], Y))
        d.power(n, mm(X + first, Y))
        for x, el, half in items:
            el.draw(d, X + x, Y + half)

    el = Element(RAIL_H, max(e.dn + half for _x, e, half in items),
                 max(text_width(n) / 2 - first, *[e.xl - x for x, e, _h in items]),
                 max(0, pins[-1]), [], draw, net=n)  # fmt: skip
    el.gnd = [(x + dx, half + dy) for x, e, half in items for dx, dy in e.gnd]
    el.sup = [(n, first, 0)]
    el.cols = [(x - e.xl, x + e.xr) for x, e, _h in items]
    return el


def bank_row(b0, caps, n, ps, beside=None, wall=None):
    """Bypass capacitors hanging from one horizontal rail, each with its own ground glyph.
    They stand over the chip, or `beside` it (side, reach of the chip on that side), where
    their ground can drop straight to a rail under the sheet. The supply symbol stands over the
    first pin, or over the first capacitor where its name is clear of a lead at ``wall``."""
    x = (max(q[0] for q in ps) if ps else 0) + (4 if ps else 0)
    items, side = [], beside[0] if beside else None
    if beside:
        x = math.ceil(beside[1]) + 1

    def size(c):
        return value_num(b0.m.d.parts[c].value)  # the small one stands nearest the pin it serves

    if len(caps) <= BANK_ROW:  # a folded bank keeps the order of the spec
        caps = sorted(caps, key=lambda c: (-size(c) if side == "L" else size(c), _padkey(c)))
    made = [b0._vpart(c, n, False, True) for c in caps]
    rows = math.ceil(len(caps) / BANK_ROW)
    per = math.ceil(len(caps) / rows)
    # whole grid steps: a part beside the grid meets no wire
    lead = math.ceil(max(0, *[el.xl - (0 if beside else 2) for el, _h in made]))
    step = (
        lead + math.ceil(max(el.xr for el, _h in made)) + (1 if beside else 2)
    )  # one pitch for the whole bank
    deep = math.ceil(max(el.dn + half for el, half in made) + 2) + (2 if beside else 0)
    upper = (
        (rows - 1) * per if beside else 0
    )  # these get one ground bar and one ground symbol per row
    made = [
        b0._vpart(c, n, False, False) if i < upper else q
        for i, (c, q) in enumerate(zip(caps, made, strict=False))
    ]
    spare = (
        3 if rows > 1 else 0
    )  # the feed of the lower rows runs between the chip and the first part
    for i, (el, half) in enumerate(made):
        r, c = divmod(i, per)
        if side == "L":
            items.append((-(x + spare + step - lead + (per - 1 - c) * step), el, half, r * deep))
        else:
            items.append((x + spare + lead + c * step, el, half, r * deep))
    feed = (
        (
            max(i[0] for i in items) + step - lead + 1
            if side == "L"
            else min(i[0] for i in items) - lead - 2
        )
        if spare
        else None
    )
    gnd = b0.m.other(caps[0], n)
    last = max(i[3] for i in items)
    gx = ps[0][0] if ps else items[0][0]
    cols = [i[0] for i in items]
    if wall is not None and gx - text_width(n) / 2 < wall + 0.3:
        gx = next((x for x in sorted(cols) if x - text_width(n) / 2 >= wall + 0.3), max(cols))
    x_last, x_first = max([q[0] for q in ps] + cols), min([q[0] for q in ps] + cols)
    mm = b0.mm

    def draw(d, X, Y):
        d.wire(n, mm(X + x_first, Y), mm(X + x_last, Y))
        d.power(n, mm(X + gx, Y))
        for cx, el, half, low in items:
            el.draw(d, X + cx, Y + low + half)
        for low in sorted({i[3] for i in items[:upper]}):
            row = [i for i in items if i[3] == low]
            yb, at = Y + low + 2 * row[0][2], sorted(i[0] for i in row)
            d.wire(gnd, *[mm(X + v, yb) for v in at])
            d.power(gnd, mm(X + at[-1 if side == "R" else 0], yb), 0)
            d.local.add(mm(X + at[-1 if side == "R" else 0], yb))
        for low in sorted(
            {i[3] for i in items} - {0}
        ):  # a lower row hangs from its own piece of rail
            here = [i[0] for i in items if i[3] == low]
            d.wire(n, mm(X + feed, Y), mm(X + feed, Y + low))
            d.wire(n, mm(X + min(feed, *here), Y + low), mm(X + max(feed, *here), Y + low))

    dn = max(el.dn + half + low for _cx, el, half, low in items)
    el = Element(
        RAIL_H,
        dn,
        max([text_width(n) / 2 - gx, 0, *[e.xl - cx for cx, e, _h, _l in items]]),
        max([x_last, *[cx + e.xr for cx, e, _h, _l in items]]),
        [],
        draw,
        row=False,
        net=n,
    )
    el.gnd = [
        (cx + dx, low + half + dy) for cx, e, half, low in items if low == last for dx, dy in e.gnd
    ]
    el.sup = [(n, gx, 0)]
    el.cols = [(cx - e.xl, cx + e.xr) for cx, e, _h, _l in items]
    return el
