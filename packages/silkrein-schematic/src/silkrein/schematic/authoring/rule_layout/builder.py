"""From nodes to elements: each part with the wires, names and symbols at its ends."""

from __future__ import annotations

import math
import re

from .chip_element import build_chip
from .elements import RAIL_H, Built, Element, Node, _stub_text
from .flow import stays
from .grid import G, text_width
from .model import Model
from .net_use import is_auto_name
from .oscillator_figure import build_oscillator


def _fenced(m):
    """Signals with two pins on the top or the bottom of one part and a wired pin between them: the
    wire from one to the other would run through the symbol, the part or the name there. They are
    joined by name. Past an open pin the wire runs (:meth:`.chip_element._Chip._bar`)."""
    out = set()
    for r in m.dev:
        pins = m.dev_pins(r)[0]
        for way in ((0, -1), (0, 1)):
            row = sorted((at[0], n or "") for _p, n, _t, at, o in pins if o == way)
            nets = [n for _x, n in row]
            for n in {n for n in nets if n and m.c(n) == "S"}:
                first, last = nets.index(n), len(nets) - 1 - nets[::-1].index(n)
                if set(nets[first:last]) - {n, ""}:
                    out.add(n)
    return out


class Builder:
    """Turns a node plus its options into elements with ports, extents and a draw closure."""

    def __init__(self, m: Model, cut=(), roomy=(), apart=()):
        self.m, self.cache = m, {}
        self.cut = set(cut) | _fenced(m)  # nets degraded to labels
        self.roomy = set(roomy)  # chips whose name gets a column of its own
        self.apart = set(apart)  # supplies and grounds with a symbol at each pin of a chip
        self._labels()

    def _labels(self):
        """Drawing-output and pulled-up nets carry their name at the open end of the lane. A name
        nobody gave tells nothing there, so such a net ends at its last pin."""
        m = self.m
        clocked = {n for o in m.osc.values() for n in o.nets + o.pins}
        for n, c in m.cls.items():
            nn = m.nodes_of[n]
            if c != "S" or len(nn) < 2 or n in self.cut or n in clocked:
                continue
            if n in m.kept or is_auto_name(n):  # it has its name anyway, or none worth writing
                continue
            devs = {r for r, _ in nn if r in m.dev}
            others = {r for r, _ in nn if r in m.two}
            out = "output" in m.types[n] and len(devs) == 1
            # a load at a transistor is no open output, however KiCad types the collector
            switched = any(map(m.is_transistor, devs))
            od = (
                len(devs) == 1
                and others
                and not switched
                and m.lr[n]
                and m.types[n] != {"passive"}
                and all(m.c(m.other(r, n)) == "P" and m.kind[r] == "R" for r in others)
            )
            if (out or od) and stays(m, n):
                continue
            if out and any(n in (a, b) and r not in m.fb for r, a, b in m.S):
                continue
            tied = bool(m.types[n]) and not switched and m.types[n] <= {
                "output",
                "open_collector",
                "open_emitter",
            }  # wired outputs that nothing reads
            # inputs that nothing drives; a pin called OUT drives, whatever its type
            fed = m.types[n] == {"input"} and not others and not m.drv[n]
            if (out or od or ((tied or fed) and not devs & set(m.strip))) and not any(
                r in m.conn for r in devs
            ):
                side = "R" if any(s == "R" for _r, s, _t in m.lr[n]) and not fed else "L"
                m.nodes["~" + n] = Node("~" + n, "T", net=n, side=side)
        for n in sorted(m.lane):
            if not any(
                v.kind == "V" and n == v.nets[0] and not self.pullup(v) for v in m.nodes.values()
            ):
                m.nodes["^" + n] = Node("^" + n, "T", net=n, side=None)

    # --- helpers
    def end(self, n):
        """How a part end on net `n` is finished: port / glyph / ground / label / none."""
        m = self.m
        if n is None:
            return "none"
        c = m.c(n)
        if c == "G":
            return "ground"
        if c == "P" and n not in m.lane:
            return "glyph"
        if n in self.cut or len(m.nodes_of[n]) == 1:
            return "label"
        return "port"

    @staticmethod
    def mm(x, y):
        """Grid units to millimetres, on the grid."""
        return (round(x * G, 4), round(y * G, 4))

    def build(self, node, opt):
        """The elements of a node drawn with these options; the caller must not change them."""
        k = (node.name, tuple(sorted(opt.items(), key=lambda t: t[0])))
        if k not in self.cache:
            b = _BUILD[node.kind](self, node, opt)
            for e in b.el:
                e.node = node.name
            self.cache[k] = b
        return self.cache[k]

    # --- terminal label / rail name
    def _T(self, node, opt):
        b, n, m = Built(), node.net, self.m
        mm = self.mm
        if node.side is None:
            w = max(1, text_width(n) / 2)
            up, turn = (0, 180) if n in m.neg else (RAIL_H, 0)
            b.el.append(
                Element(
                    up,
                    RAIL_H - up,
                    w,
                    w,
                    [(n, "LR", 0, 0)],
                    lambda d, X, Y: d.power(n, mm(X, Y), turn),
                    row=True,
                )
            )
            return b
        w = _stub_text(n)
        s = "right" if node.side == "R" else "left"
        sg = 1 if node.side == "R" else -1

        length = w

        def draw(d, X, Y):
            d.wire(n, mm(X, Y), mm(X + sg * length, Y))
            d.label(n, mm(X, Y), s)

        if m.types[n] == {"input"}:  # room for the port that feeds it
            w += 2
        b.el.append(
            Element(
                1.7,
                0,
                w if sg < 0 else 0,
                w if sg > 0 else 0,
                [(n, "L" if sg > 0 else "R", 0, 0)],
                draw,
                row=True,
            )
        )
        return b

    # --- one vertical part
    def _vpart(self, ref, top_net, top_glyph=None, bot_glyph=None, memo=""):
        p = self.m.p2[ref]
        rot, (cx, cy), half, bx = p.pose(p.pins[p.nets.index(top_net)], True)
        nets = p.nets if p.nets[0] == top_net else p.nets[::-1]
        txt = max(text_width(ref), text_width(p.value))
        mm = self.mm
        drop = (
            1 if bot_glyph and bx[3] > half - 0.8 else 0
        )  # keep the glyph off a body that reaches its pin end

        named = self.m.half_ground(nets[0])
        # a ground beside the upper lead keeps off a wide body that begins above its tip
        beside = named or (1.2 if bx[1] < self.m.gnd_h - half else 0)
        away = max(2, math.ceil(beside - bx[0]))

        def draw(d, X, Y):
            d.place(ref, mm(X - cx, Y - cy), rot)
            x = (X + bx[2] + 0.9) * G
            if drop:
                d.wire(nets[1], mm(X, Y + half), mm(X, Y + half + drop))
            d.text[ref] = ((x, Y * G - 1.05, "left"), (x, Y * G + 1.05, "left"))
            if memo:
                d.note(memo, (x, math.ceil(Y + (2.4 + 1.05 * len(memo.split("\n"))) / G) * G))
            if (
                top_glyph and self.m.c(nets[0]) == "G"
            ):  # over a negative supply: the ground stands beside the lead
                d.wire(nets[0], mm(X, Y - half), mm(X - away, Y - half))
                d.power(nets[0], mm(X - away, Y - half), 0)
            elif top_glyph:
                d.power(nets[0], mm(X, Y - half), 0)
            if bot_glyph:
                d.power(nets[1], mm(X, Y + half + drop), 0 if self.m.c(nets[1]) == "G" else 180)

        up = half + (0 if not top_glyph else RAIL_H if self.m.c(nets[0]) == "P" else 0.3)
        low = self.m.gnd_h if self.m.c(nets[1]) == "G" else RAIL_H
        dn = half + drop + (low if bot_glyph else 0)
        xl = max(
            -bx[0],
            0 if not top_glyph else text_width(nets[0]) / 2 if self.m.c(nets[0]) == "P"
            else away + max(1, named),
            self.m.half_ground(nets[1]) if bot_glyph else 0,
        )
        if memo:
            txt = max([txt, *map(text_width, memo.split("\n"))])
            dn = max(dn, (2.9 + 2.1 * len(memo.split("\n"))) / G + 1)
        el = Element(up, dn, xl, bx[2] + 0.9 + txt, [], draw)
        if bot_glyph and self.m.c(nets[1]) == "G":
            el.gnd = [(0, half + drop)]
        if top_glyph and self.m.c(nets[0]) == "P":
            el.sup = [(nets[0], 0, -half)]
        return el, half

    def _foot(self, n, side="LR", glyph=False, dx=0.0):
        w = max(1, text_width(n) / 2) if glyph else 0
        mm = self.mm
        el = Element(
            RAIL_H if glyph else 0,
            0,
            w - dx,
            w + dx,
            [(n, side, dx, 0)],
            (lambda d, X, Y: d.power(n, mm(X + dx, Y))) if glyph else None,
            row=True,
            net=n,
        )
        el.sup = [(n, dx, 0)] if glyph else []
        return el

    def _chain(self, refs, nets, glyph_top=False, exposed=None, byname=False, name=None, tap="LR"):
        """Elements and links of a vertical string, top to bottom."""
        b = Built()
        prev = None  # (elem index, dy of its lower end)
        k = len(refs)
        for i in range(k + 1):
            n, e = nets[i], self.end(nets[i]) if i or not byname else "glyph"
            foot = e in ("port", "label") and (
                (0 < i < k and len(self.m.nodes_of[n]) > 2) or i in (0, k)
            )
            if exposed is not None and i in exposed:
                foot = exposed[i]
            if foot:
                f = (
                    self._foot_label(n, (), 2 * (i > 0))
                    if e == "label"
                    else self._foot_label(n, [(n, "LR", 0, 0)], 2 * (i > 0))
                    if n == name
                    else self._foot(
                        n,
                        tap if 0 < i < k else "LR",
                        glyph_top and i == 0 and not self.inner_rail(n),
                    )
                )
                b.el.append(f)
                if prev:
                    b.links.append((prev[0], len(b.el) - 1, 0, prev[1], 0, n, prev[1]))
                prev = (len(b.el) - 1, 0.0)
            if i == k:
                break
            tg = i == 0 and not foot and e in ("glyph", "ground")
            nb = nets[i + 1]
            bg = i + 1 == k and self.end(nb) in ("ground", "glyph")
            el, half = self._vpart(
                refs[i], n, tg, bg, self.m.memo.get(refs[i], "") if k == 1 and bg else ""
            )
            b.el.append(el)
            if prev:
                b.links.append((prev[0], len(b.el) - 1, 0, prev[1], -half, n, prev[1] + half))
            prev = (len(b.el) - 1, half)
        return b

    def inner_rail(self, n):
        """A supply one device makes for itself (one bypass network, used nowhere else): a plain
        label names it."""
        m = self.m
        return (
            not re.search(r"IN|OUT|BUS|BAT|SYS|^[+-]", n.upper())
            and len(m.lane_dev[n]) == 1
            and not any(m.reading.role(r, p) == "output" for r, p in m.nodes_of[n])
            and all(r in m.two or r in m.lane_dev[n] for r, _ in m.nodes_of[n])
            and not any(
                v.kind == "V" and self.pullup(v) and v.nets[0] == n for v in m.nodes.values()
            )
        )

    def _foot_label(self, n, ports=(), gap=0):
        w, mm = _stub_text(n), self.mm

        def draw(d, X, Y):
            d.wire(n, mm(X, Y), mm(X - w - gap, Y))
            d.label(n, mm(X - gap, Y), "left")

        return Element(1.7 if not gap else 0, 0, w + gap, 0, list(ports), draw, row=True, net=n)

    def pullup(self, node):
        """A part from a drawn rail to a signal, or the capacitor of a chip beside the rail: it may
        take the rail by name instead of by wire."""
        return node.name in self.m.byname or (
            node.kind == "V"
            and node.nets[0] in self.m.lane
            and self.m.c(node.nets[-1]) != "G"
            and node.nets[-1] not in self.m.neg
        )

    def _V(self, node, opt):
        if self.pullup(node) and not opt.get("wired"):
            return self._chain(node.refs, node.nets, byname=True, name=opt.get("name"))
        return self._chain(
            node.refs,
            node.nets,
            opt.get("glyph", False),
            name=opt.get("name"),
            tap=opt.get("tap") or "LR",
        )

    # --- a part lying in the signal path (or standing between two lanes)
    def _S(self, node, opt):
        ref, left = node.ref, opt["left"]
        p = self.m.p2[ref]
        right = p.nets[1] if p.nets[0] == left else p.nets[0]
        pose = opt.get("pose", "S")
        if pose != "S":
            nets = [left, right] if pose == "Vd" else [right, left]
            return self._chain([ref], nets, name=opt.get("name"))
        _rot, _mid, half, bx = p.pose(p.pins[p.nets.index(left)], False)
        side, cap = max(text_width(ref), text_width(p.value)) / 2, opt.get("cap", "A")
        over, under = {"A": (3.2, 0), "B": (0, 3.2)}.get(cap, (1.75, 1.75))
        el = Element(over - bx[1], under + bx[3], max(half, side), max(half, side))
        ends = [self._lying_end(el, n, sg, half, opt) for n, sg in ((left, -1), (right, 1))]
        el.draw = self._lying(ref, p.pins[p.nets.index(left)], cap, [e for e in ends if e])
        b = Built()
        b.el.append(el)
        return b

    def _lying_end(self, el, n, sg, half, opt):
        """One end of a lying part: a port of the element, or what finishes the wire there."""
        e = self.end(n) if n != opt.get("name") else "label"
        if e == "none":
            return None
        if e == "port":
            bus = self.m.busof.get(n)
            el.ports.append((bus or n, "L" if sg < 0 else "R", sg * half, 0))
            if bus:
                el.tap[bus, 0, "L" if sg < 0 else "R"] = n
            return None
        w = 0
        if e == "label":
            w = _stub_text(n)
        elif e == "glyph":
            el.up = max(el.up, RAIL_H)
            el.sup.append((n, sg * half, 0))
        else:
            el.dn = max(el.dn, self.m.gnd_h)
            el.gnd.append((sg * half, 0))
        reach = half + (text_width(n) / 2 if e == "glyph" else w)
        if sg < 0:
            el.xl = max(el.xl, reach)
        else:
            el.xr = max(el.xr, reach)
        return e, n, sg, w

    def _lying(self, ref, first_pin, cap, ends):
        """The drawing of a lying part and of its ends."""
        rot, (cx, cy), half, bx = self.m.p2[ref].pose(first_pin, False)
        mm = self.mm

        def draw(d, X, Y):
            d.place(ref, mm(X - cx, Y - cy), rot)
            x, y0, y1 = X * G, (Y + bx[1]) * G, (Y + bx[3]) * G
            a, v = {
                "A": (y0 - 3.05, y0 - 1.2),
                "B": (y1 + 1.2, y1 + 3.05),
                "S": (y0 - 1.3, y1 + 1.3),
            }[cap]
            d.text[ref] = ((x, a, ""), (x, v, ""))
            for kind, n, sg, w in ends:
                q = mm(X + sg * half, Y)
                if kind == "label":
                    d.wire(n, q, mm(X + sg * (half + w), Y))
                    d.label(n, q, "right" if sg > 0 else "left")
                else:
                    d.power(n, q, 0)

        return draw


_BUILD = {"D": build_chip, "O": build_oscillator, "V": Builder._V, "S": Builder._S,
          "T": Builder._T}  # fmt: skip
