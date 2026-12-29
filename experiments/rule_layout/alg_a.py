"""Approach A: constructive, rule-structured schematic layout.  layout(spec) -> kit.Drawing

  1 classify   nets -> ground / positive rail / negative rail / signal (+ "path" rails: the supply lines worth drawing
               as wires) with a flow side (inputs left, outputs right); two-pin parts by the nets they join.
  2 reduce     two-pin parts -> tapped series / parallel blocks, each a rigid sub-drawing with ports.
  3 hang       anchor first, then every block / part is hung on the drawn lanes of its nets: its pose comes from
               its class, its place from the cheapest lane route (length, bends, crossings, flow side, common rows).
               The lane in front of a pin that is still open is reserved.
  4 compose    further active parts are hung the same way through the nets they share; what shares no wire is banked.
  5 verify     every candidate is checked on the grid when hung; a net whose wire costs more than a label pair is
               labelled; the finished sheets of several hanging orders are compared and kit.metrics has the last word.

Units inside this file: grid steps of 1.27 mm, Y down.
"""
from __future__ import annotations

import math
import random
import re
import sys
import time
import warnings
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np

from kit import CHAR_W, Drawing, G, load_spec, metrics, verify

INF = 1e6
HEAD = [(1, 0), (-1, 0), (0, 1), (0, -1)]                 # travel directions R L D U
OPP = [1, 0, 3, 2]
W_STEP, W_BEND, W_CROSS, W_TAP, W_LABEL = .6, 5.0, 8.0, 1.0, 50.0
UP, DOWN, LEFT, RIGHT = (0, -1), (0, 1), (-1, 0), (1, 0)


class Sheet(Drawing):
    """kit.Drawing plus two things it does not do: a dot where three pins meet without a wire, and a net that has only input pins gets a PWR_FLAG as well
    (KiCad reports `pin_not_driven` for it, and the kit only answers `power_pin_not_driven`)."""

    def junctions(self):
        """Also a dot where three pins (or glyphs) meet without any wire."""
        at = defaultdict(int)
        for r in self.parts:
            for q in self.pins(r):
                at[q.at] += 1
        for _n, p, _r in self.powers:
            at[p] += 1
        return sorted({*super().junctions(), *(p for p, k in at.items() if k >= 3)})

    def emit(self, flags=()):
        lone = defaultdict(set)
        for r in self.parts:
            for q in self.pins(r):
                if q.net:
                    lone[q.net].add(q.type)
        return super().emit(sorted(set(flags) | {n for n, t in lone.items() if t == {"input"}}))


# ---------------------------------------------------------------- 1. classification
OUT_PIN = re.compile(r"^(D|C|OUT.*|VO|VOUT.*|Q|SW\d?|LX\d?|PH|PHASE|BUCK.*|HO|LO|SYS|PMID)$", re.IGNORECASE)
IN_PIN = re.compile(r"^(G|B|IN.*|\+|-|VI|VIN.*|PVIN.*|EN.*|FB|VBUS|ADJ|SET)$", re.IGNORECASE)
OUT_NET = re.compile(r"(OUT|VOUT|LOAD|SYS|VBAT|BAT)\d*[NP+-]?$|^V?O(UT)?[_\d]", re.IGNORECASE)
IN_NET = re.compile(r"(^|_)V?(IN|INP|INN|BUS)\d*[NP+-]?$|^V?IN[_\d]", re.IGNORECASE)
NEG = re.compile(r"^(-.*|V-|VS-|VEE.*|VNEG.*|V_NEG|.*_NEG)$", re.IGNORECASE)
PLUS = re.compile(r"^(V\+|VS\+|V[SP]P)$", re.IGNORECASE)
COMMON_RAIL = re.compile(r"^(\+?\d+V\d*|V[CD]D(_?\w+)?|VCC(_?\w+)?|AVDD|DVDD|\+\d.*|V\+|V-|-\d.*|VEE|VSS)$", re.IGNORECASE)


class Circuit:
    def __init__(self, d: Drawing):
        self.d = d
        self.shape_cache = {}
        self.pins = {r: d.pins(r) for r in d.parts}
        self.nodes = defaultdict(list)
        for r, ps in self.pins.items():
            for q in ps:
                if q.net:
                    self.nodes[q.net].append(q)
        self.two = {r for r in d.parts if len(self.pins[r]) == 2 and all(q.net for q in self.pins[r])
                    and self.pins[r][0].net != self.pins[r][1].net
                    and not re.match(r"^(J|P|CN|CON|U|IC)\d", r) and "Conn" not in d.parts[r].symbol
                    and "synth" not in d.parts[r].symbol}
        self.active = [r for r in d.parts if r not in self.two]
        self.cls = {n: self._class(n) for n in self.nodes}
        self.path = {n for n in self.nodes if self.cls[n] in "+-" and self._is_path(n)}
        self.side = {}
        self._flow()
        self.feeds = self._feeds()
        self.pos = self._positions()

    def strip(self, r):
        return len({q.out for q in self.pins[r]}) == 1

    def amp(self, r):
        return {"+", "-"} <= {q.name for q in self.pins[r]}

    def transistor(self, r):
        """A small part whose pins have fixed electrical directions: three or four pins, no supply pins, not a box."""
        ps, s = self.pins[r], self.d.parts[r].symbol
        return (2 < len(ps) <= 4 and not self.strip(r) and not any(q.type.startswith("power") for q in ps)
                and "synth" not in s and not r.startswith(("U", "J")))

    def connector(self, r):
        return bool(re.match(r"^(J|P|CN|CON)\d", r)) or "Connector" in self.d.parts[r].symbol

    def _apins(self, n):
        return [q for q in self.nodes[n] if q.ref not in self.two]

    def _class(self, n):
        if self.d.is_ground(n):
            return "0"
        ap = self._apins(n)
        types = {q.type for q in ap}
        named = self.d.is_rail(n) or NEG.match(n) or PLUS.match(n)
        if not named and not (types & {"power_in", "power_out"}):
            return "s"
        if types and types <= {"input", "output"} and not PLUS.match(n) and not NEG.match(n) and not COMMON_RAIL.match(n):
            return "s"                                        # VIN / VOUT of an amplifier: a signal by its pins
        if not types & {"power_in", "power_out"} and not COMMON_RAIL.match(n):
            far = [self.other(q.ref, n) for q in self.nodes[n] if q.ref in self.two and self.kind(q.ref) == "R"]
            if any(self.d.is_ground(f) for f in far) and any(self.d.is_rail(f) for f in far):
                return "s"                                    # the middle of a divider
        return "-" if NEG.match(n) else "+"

    def kind(self, r):
        s = self.d.parts[r].symbol.split(":")[-1]
        m = re.match(r"(LED|D|R|C|L|FerriteBead|Fuse|Crystal)", s)
        return {"FerriteBead": "L", "Fuse": "L", "Crystal": "Y", "LED": "D"}.get(m[1], m[1]) if m else r[0]

    def other(self, r, n):
        a, b = (q.net for q in self.pins[r])
        return b if a == n else a

    def power_series(self, r, rail):
        """An inductor / bead between a supply and an IC pin or another supply lies in the power path; one that hangs
        a transistor on its supply is a load and stands."""
        far = self.other(r, rail)
        return self.cls[far] == self.cls[rail] or OUT_NET.search(rail) is not None or any(
            not self.transistor(q.ref) for q in self._apins(far))

    def _is_path(self, n):
        ap = self._apins(n)
        if ap and all(self.amp(q.ref) for q in ap):
            return False                                      # amplifier supplies: glyphs, bypasses in a bank
        if any(q.type == "power_out" for q in ap) or not COMMON_RAIL.match(n):
            return True
        if any(self.kind(q.ref) == "L" and self.power_series(q.ref, n) for q in self.nodes[n] if q.ref in self.two):
            return True
        return len(ap) <= 1 and len(self.nodes[n]) <= 4 and not any(
            self.cls[self.other(q.ref, n)] == "s" for q in self.nodes[n] if q.ref in self.two)

    def _flow(self):
        """side -1: comes in on the left; +1: leaves on the right; 0: no opinion."""
        for n in self.nodes:
            ap = [q for q in self._apins(n) if not self.connector(q.ref)]
            s = 0
            if any(q.type in ("output", "power_out") or OUT_PIN.match(q.name) for q in ap) or any(q.name in ("S", "E") for q in ap) and self.cls[n] == "s" and not any(
                    self.cls[self.other(q.ref, n)] in "0-" for q in self.nodes[n] if q.ref in self.two):
                s = 1
            elif any(q.type in ("input", "power_in") or IN_PIN.match(q.name) for q in ap):
                s = -1
            if self.cls[n] != "0":
                if OUT_NET.search(n) and s <= 0 and not any(q.type == "input" for q in ap):
                    s = 1
                elif IN_NET.search(n) and s >= 0 and not any(q.type in ("output", "power_out") for q in ap):
                    s = -1
            self.side[n] = s
        for _ in range(3):
            for n in self.nodes:
                if self.side[n] == 0 and self.cls[n] == "s":
                    near = [self.side[self.other(q.ref, n)] for q in self.nodes[n] if q.ref in self.two
                            and self.cls[self.other(q.ref, n)] != "0"]
                    self.side[n] = int(np.sign(sum(near))) if near else 0

    def _positions(self):
        """How far along the signal path a net is: hops from an input minus hops to an output, over series parts only."""
        near = defaultdict(set)
        for r in self.two:
            a, b = (q.net for q in self.pins[r])
            if self.cls[a] == self.cls[b] == "s":
                near[a].add(b)
                near[b].add(a)

        def hops(front):
            d = dict.fromkeys(front, 0)
            front = list(front)
            for n in front:
                for m in sorted(near[n]):
                    if m not in d:
                        d[m] = d[n] + 1
                        front.append(m)
            return d
        named = [n for n in sorted(self.nodes) if self.interface(n)]
        i, o = hops([n for n in named if self.side[n] < 0]), hops([n for n in named if self.side[n] > 0])
        return {n: i.get(n, 0) - o.get(n, 0) for n in self.nodes if n in i or n in o}

    def _feeds(self):
        """Pairs (a, b): an output of active part a reaches an input of b, directly or through series parts."""
        out = set()
        drv = {n: {q.ref for q in self._apins(n) if q.type in ("output", "power_out")
                   or (not self.connector(q.ref) and OUT_PIN.match(q.name))} for n in self.nodes}
        for n in self.nodes:
            if self.cls[n] != "s" and n not in self.path:
                continue
            src = drv[n]
            if not src:
                continue
            seen, front = {n}, [n]
            for _ in range(3):
                front = [self.other(q.ref, m) for m in front for q in self.nodes[m] if q.ref in self.two]
                front = [m for m in front if m not in seen and self.cls[m] == "s" and not drv[m]]
                seen |= set(front)
            for m in seen:
                for q in self._apins(m):
                    if q.type in ("input", "power_in") or IN_PIN.match(q.name) or self.connector(q.ref):
                        out |= {(a, q.ref) for a in src if a != q.ref}
        return {(a, b) for a, b in out if (b, a) not in out}

    def interface(self, n):
        """A signal that has to carry its name on the sheet."""
        if self.cls[n] != "s":
            return False
        return bool(len(self.nodes[n]) == 1 or OUT_NET.search(n) or IN_NET.search(n))

    # geometry of one part at one pose, in grid steps relative to its origin
    def shape(self, r, rot, mir):
        k = (r, rot, mir)
        if k not in self.shape_cache:
            self.d.place(r, (0, 0), rot, mir)
            b = [v / G for v in self.d.body(r)]
            pins = [(q.num, q.name, q.type, q.net, (round(q.at[0] / G), round(q.at[1] / G)), q.out) for q in self.d.pins(r)]
            for *_x, (px, py), o in pins:                      # LED arrows inflate the box past the part's own pin tip
                for i, tip in ((0, px), (1, py)):
                    if o[i] < 0:
                        b[i] = max(b[i], tip + 1)
                    elif o[i] > 0:
                        b[i + 2] = min(b[i + 2], tip - 1)
            self.shape_cache[k] = (tuple(b), pins)
        return self.shape_cache[k]


# ---------------------------------------------------------------- items: rigid sub-drawings
@dataclass
class Item:
    key: str
    parts: list = field(default_factory=list)              # (ref, (x, y), rot, mirror, captions)
    wires: list = field(default_factory=list)              # (net, a, b)
    glyphs: list = field(default_factory=list)             # (net, at, rot)
    labels: list = field(default_factory=list)             # (net, at, side)
    pins: list = field(default_factory=list)               # (ref, num, net, at, out, state) state: open/joined/nc
    boxes: list = field(default_factory=list)              # (kind, x0, y0, x1, y1)
    cost: float = 0.0
    rows: list = field(default_factory=list)               # y of lines worth aligning (vertical parts)
    cols: list = field(default_factory=list)
    want: float = 0.0                                      # wished flow side of the item as a whole

    def shifted(self, dx, dy):
        t = lambda p: (p[0] + dx, p[1] + dy)
        return Item(self.key, [(r, t(o), a, m, [(x + dx, y + dy, j) for x, y, j in c]) for r, o, a, m, c in self.parts],
                    [(n, t(a), t(b)) for n, a, b in self.wires], [(n, t(p), r) for n, p, r in self.glyphs],
                    [(n, t(p), s) for n, p, s in self.labels],
                    [(r, k, n, t(p), o, s) for r, k, n, p, o, s in self.pins],
                    [(k, a + dx, b + dy, c + dx, e + dy) for k, a, b, c, e in self.boxes], self.cost,
                    [y + dy for y in self.rows], [x + dx for x in self.cols], self.want)

    def extent(self):
        b = np.array([q[1:] for q in self.boxes])
        return b[:, 0].min(), b[:, 1].min(), b[:, 2].max(), b[:, 3].max()


def tbox(s, x, y, j):
    return tuple(v / G for v in Drawing.text_box(s, x * G, y * G, j))


class Maker:
    """Builds item variants from parts."""

    def __init__(self, c: Circuit):
        self.c = c

    def captions(self, r, body, pins, var):
        x0, y0, x1, y1 = body
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        outs = {p[5] for p in pins}
        u = 1 / G
        small = r in self.c.two or self.c.transistor(r)
        if len(pins) == 2 and outs <= {LEFT, RIGHT} and small:
            if var == 0:
                return [(cx, y0 - 1.3 * u, ""), (cx, y1 + 1.3 * u, "")]
            if var == 1:
                return [(cx, y0 - 3.1 * u, ""), (cx, y0 - 1.3 * u, "")]
            return [(cx, y1 + 1.3 * u, ""), (cx, y1 + 3.1 * u, "")]
        if small:
            right = (1, 0) in outs
            if var == 0 and not right:
                return [(x1 + u, cy - u, "left"), (x1 + u, cy + u, "left")]
            if var == 1 and not (-1, 0) in outs:
                return [(x0 - u, cy - u, "right"), (x0 - u, cy + u, "right")]
            if var == 2:
                return [(x1 + u, y0 - 1.6 * u, "left"), (x1 + u, y0 + .3 * u, "left")]
            if var == 3:
                return [(cx, y1 + 1.4 * u, ""), (cx, y1 + 3.3 * u, "")]
            if len(pins) == 3:
                top = [p for p in pins if p[5] == UP]
                if var == 1 and not top:
                    return [(cx, y0 - 3.1 * u, ""), (cx, y0 - 1.3 * u, "")]
            return None
        top = [p[4][0] for p in pins if p[5] == UP]
        bot = [p[4][0] for p in pins if p[5] == DOWN]
        if var == 0:
            x = max(top) + 1.4 * u if top else x0
            return [(x, y0 - 3.1 * u, "left"), (x, y0 - 1.3 * u, "left")]
        if var == 1:
            x = max(bot) + 1.4 * u if bot else x0
            return [(x, y1 + 1.4 * u, "left"), (x, y1 + 3.2 * u, "left")]
        if var == 2 and top:
            x = min(top) - 2.3 * u
            return [(x, y0 - 3.1 * u, "right"), (x, y0 - 1.3 * u, "right")]
        return None

    def part(self, r, rot=0, mir=None, cap=0, at=(0, 0)):
        """Item of one part; every pin with a net is an open pin."""
        body, pins = self.c.shape(r, rot, mir)
        cs = self.captions(r, body, pins, cap)
        if cs is None:
            return None
        it = Item(r, [(r, (0, 0), rot, mir, cs)])
        lying = r in self.c.two and {q[5] for q in pins} <= {LEFT, RIGHT}
        it.boxes.append(("lying" if lying else "body", *body))
        for s, (x, y, j) in zip((r, self.c.d.parts[r].value), cs):
            it.boxes.append(("text", *tbox(s, x, y, j)))
        for num, _name, typ, net, (px, py), o in pins:
            end = (min(max(px, body[0]), body[2]), min(max(py, body[1]), body[3]))
            a = (px - .5 * o[0], py - .5 * o[1])
            n = 0 if r in self.c.two else 1.25                  # the pin number is printed above / left of the line
            it.boxes.append(("pin", min(a[0], end[0]) - n * (o[0] == 0), min(a[1], end[1]) - n * (o[1] == 0),
                             max(a[0], end[0]), max(a[1], end[1])))
            if net or typ != "no_connect":
                it.pins.append((r, num, net, (px, py), o, "open" if net else "nc"))
        return it.shifted(*at) if at != (0, 0) else it

    def merge(self, key, items):
        out = Item(key)
        for i in items:
            for f in ("parts", "wires", "glyphs", "labels", "pins", "boxes", "rows", "cols"):
                getattr(out, f).extend(getattr(i, f))
            out.cost += i.cost
        return out

    @staticmethod
    def add_wire(it, net, *pts):
        for a, b in zip(pts, pts[1:]):
            if a != b:
                it.wires.append((net, a, b))
                it.boxes.append(("wire", min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))

    @staticmethod
    def join(it, net, pts):
        """mark pins at pts as joined (they are part of drawn wires already)."""
        it.pins = [(r, k, n, p, o, "joined" if n == net and p in pts and s in ("open", "tap") else s) for r, k, n, p, o, s in it.pins]

    @staticmethod
    def add_glyph(it, net, at, rot):
        it.glyphs.append((net, at, rot))
        gnd = Drawing.is_ground(net)
        dx, dy = {0: UP, 90: LEFT, 180: DOWN, 270: RIGHT}[rot % 360]
        if gnd:
            dx, dy = -dx, -dy
        for i, b in enumerate(Drawing.glyph_boxes(net, (at[0] * G, at[1] * G), rot)):
            x0, y0, x1, y1 = (v / G for v in b)
            if i == 0:                                        # the first step of the glyph is just its lead
                x0, x1 = (x0 + .8 * (dx > 0), x1 - .8 * (dx < 0))
                y0, y1 = (y0 + .8 * (dy > 0), y1 - .8 * (dy < 0))
            it.boxes.append(("glyph", x0, y0, x1, y1))
        Maker.join(it, net, [at])

    def add_label(self, it, net, at, side):
        it.labels.append((net, at, side))
        b = self.c.d.label_box(net, (at[0] * G, at[1] * G), side)
        it.boxes.append(("text", *(v / G for v in b)))
        Maker.join(it, net, [at])

    def finish(self, it, rails=()):
        """Glyphs / labels that sit directly on open pins: ground pins that point down, rails that point up."""
        c = self.c
        for r, _k, n, p, o, s in list(it.pins):
            if s != "open" and not (s == "tap" and o in (UP, DOWN)):
                continue
            k = c.cls[n]
            if k == "0" and o == DOWN or k == "+" and o == UP and (n in rails or n not in c.path):
                self.add_glyph(it, n, p, 0)
            elif k == "-" and o == DOWN:
                self.add_glyph(it, n, p, 180)
            elif k == "-" and o == UP and (r in c.two or r is None):
                self.add_glyph(it, n, p, 0)
            elif k == "s" and len(c.nodes[n]) == 1:
                side = {UP: "up", DOWN: "down", LEFT: "left", RIGHT: "right"}[o]
                if o in (UP, DOWN):
                    q = (p[0], p[1] + 2 * o[1])
                    sd = "right" if c.side[n] >= 0 else "left"
                    self.add_wire(it, n, p, q)
                    self.join(it, n, [p])
                    self.add_label(it, n, q, sd)
                else:
                    self.add_label(it, n, p, side)
        return it

    # ---- 2. blocks: tree = ref | ("S", [trees], [mid nets]) | ("P", [trees]); all oriented from net a (top/left) to b
    def leaf(self, r, a, vert, cap):
        for rot in (0, 90, 180, 270):
            _b, pins = self.c.shape(r, rot, None)
            p = next(q for q in pins if q[3] == a)
            if p[5] == (UP if vert else LEFT):
                it = self.part(r, rot, None, cap)
                q = next(q for q in pins if q[3] != a)
                it = it.shifted(-p[4][0], -p[4][1])
                return it, (q[4][0] - p[4][0], q[4][1] - p[4][1])
        raise LookupError(r)

    def block(self, tree, a, b, vert, cap):
        """-> (item, end) with net a at (0, 0) and net b at end, straight below / right."""
        if isinstance(tree, str):
            it, e = self.leaf(tree, a, vert, cap)
            (it.rows if vert else it.cols).append(0)
            return it, e
        if tree[0] == "S":
            nets, pos, its = [a, *tree[2], b], (0, 0), []
            for i, t in enumerate(tree[1]):
                it, e = self.block(t, nets[i], nets[i + 1], vert, cap)
                its.append(it.shifted(*pos))
                end = (pos[0] + e[0], pos[1] + e[1])
                gap = 2 if len(self.c.nodes[nets[i + 1]]) > 2 else (1 if vert else 2)
                pos = (end[0], end[1] + gap) if vert else (end[0] + gap, end[1])
                if i + 1 < len(tree[1]):
                    w = Item("w")
                    self.add_wire(w, nets[i + 1], end, pos)
                    its.append(w)
            out = self.merge("", its)
            at = {}
            for w, x, y in out.wires:
                at.setdefault(w, []).append(((x[0] + y[0]) // 2, (x[1] + y[1]) // 2))
            for n in nets[1:-1]:
                self.join(out, n, {p for m, x, y in out.wires if m == n for p in (x, y)})
                if len(self.c.nodes[n]) > 2:
                    out.pins.append((None, None, n, at[n][0], RIGHT, "tap"))
            return out, end
        if tree[0] == "PI":
            ser, s1, s2 = tree[1]
            gnd = next(q.net for q in self.c.pins[s1] if self.c.cls[q.net] == "0")
            gnd2 = next(q.net for q in self.c.pins[s2] if self.c.cls[q.net] == "0")
            it, e = self.block(ser, a, b, False, 1 if cap else 0)
            l1, _ = self.block(s1, a, gnd, True, 1)
            l2, _ = self.block(s2, b, gnd2, True, 0)
            w = Item("w")
            p, q = (-2, 0), (e[0] + 2, 0)
            self.add_wire(w, a, p, (0, 0))
            self.add_wire(w, b, e, q)
            self.add_wire(w, a, p, (-2, 2))
            self.add_wire(w, b, q, (q[0], 2))
            out = self.merge("", [it, w, l1.shifted(-2, 2), l2.shifted(q[0], 2)])
            for n, z, o in ((a, p, LEFT), (b, q, RIGHT)):
                self.join(out, n, {x for m, *xy in out.wires if m == n for x in xy})
                out.pins.append((None, None, n, z, o, "tap"))
            return out, e
        subs = [self.block(t, a, b, vert, cap) for t in tree[1]]
        length = max(e[1] if vert else e[0] for _i, e in subs)
        its, prev, off = [], None, 0
        for it, e in subs:
            if prev is not None:
                x0, y0, x1, y1 = it.extent()
                off = math.ceil((prev[2] - x0 if vert else prev[3] - y0) + .8)
            sh = (off, 0) if vert else (0, off)
            it = it.shifted(*sh)
            prev = it.extent()
            w = Item("w")
            end = (e[0] + sh[0], e[1] + sh[1])
            far = (sh[0], length) if vert else (length, sh[1])
            self.add_wire(w, b, end, far)
            if off:
                self.add_wire(w, a, (0, 0), sh)
                self.add_wire(w, b, (0, length) if vert else (length, 0), far)
            its += [it, w]
        out = self.merge("", its)
        far = (0, length) if vert else (length, 0)
        for n, p, o in ((a, (0, 0), UP if vert else LEFT), (b, far, DOWN if vert else RIGHT)):
            self.join(out, n, {p for m, x, y in out.wires if m == n for p in (x, y)})
            out.pins.append((None, None, n, p, o, "tap"))
        return out, far


def reduce_blocks(c: Circuit):
    """Two-pin parts -> list of (key, tree, net a, net b), a the upper / left one."""
    rank = lambda n: {"+": 3, "s": 2, "-": 1, "0": 0}[c.cls[n]]
    el = []
    for r in sorted(c.two):
        a, b = (q.net for q in c.pins[r])
        if c.cls[a] == "-" and c.cls[b] == "0":
            pass                                              # bypass of a negative rail keeps its rail on top
        elif c.cls[b] == "-" and c.cls[a] == "0" or rank(a) < rank(b) or (rank(a) == rank(b) and c.side[a] > c.side[b]):
            a, b = b, a
        el.append([r, a, b])
    kinds = lambda t: {c.kind(t)} if isinstance(t, str) else set().union(*(kinds(x) for x in t[1]))
    changed = True
    while changed:
        changed = False
        by = defaultdict(list)
        for e in el:
            by[frozenset(e[1:])].append(e)
        for es in by.values():                                # parallel, unless one end is ground (those stay on the lane)
            if len(es) > 1 and not any(c.cls[n] == "0" for n in es[0][1:]):
                es.sort(key=lambda e: ({"R": 0, "L": 0}.get(min(kinds(e[0])), 1), str(e[0])))
                el = [e for e in el if e not in es] + [[("P", [e[0] for e in es]), es[0][1], es[0][2]]]
                changed = True
                break
        if changed:
            continue
        for n in sorted(c.nodes):
            if c.cls[n] != "s":
                continue
            es = [e for e in el if n in e[1:]]
            act = [q for q in c.nodes[n] if q.ref not in c.two]
            ends = lambda e: e[2] if e[1] == n else e[1]
            pair = None
            if len(es) == 2 and not act:
                pair = es
            else:                                             # tapped divider: one resistive leg up to a rail, one down
                dc = [e for e in es if kinds(e[0]) <= {"R", "D", "L"}]
                up = [e for e in dc if c.cls[ends(e)] == "+" or (e[2] == n and _to_rail(c, el, e, n))]
                dn = [e for e in dc if c.cls[ends(e)] in "0-" or (e not in up and _to_ground(c, el, e, n))]
                if len(up) == 1 and len(dn) == 1 and up[0] is not dn[0]:
                    pair = [up[0], dn[0]]
            if not pair or ends(pair[0]) == ends(pair[1]):
                continue
            p, q = pair
            if rank(ends(p)) < rank(ends(q)) or (rank(ends(p)) == rank(ends(q)) and c.side[ends(p)] > c.side[ends(q)]):
                p, q = q, p
            if (c.interface(n) and c.cls[ends(p)] == "s" and c.cls[ends(q)] == "0"
                    and (kinds(p[0]) | kinds(q[0])) != {"R"}):
                continue                                      # series part then shunt, with an output between: a filter, not a string
            seq = lambda e, first: (
                ([e[0]], []) if isinstance(e[0], str) or e[0][0] == "P" else (
                    (e[0][1], e[0][2]) if (e[1] == first) else (e[0][1][::-1], e[0][2][::-1])))
            t1, m1 = seq(p, ends(p))
            t2, m2 = seq(q, n)
            el = [e for e in el if e is not p and e is not q] + [[("S", [*t1, *t2], [*m1, n, *m2]), ends(p), ends(q)]]
            changed = True
            break
    for e in [x for x in el if isinstance(x[0], str) and c.cls[x[1]] == c.cls[x[2]] == "s"]:
        sh = []                                               # both ends on one part, each with its own shunt: a pi block
        for n in e[1:]:
            sh.append([x for x in el if isinstance(x[0], str) and x is not e and n in x[1:] and "0" in (c.cls[x[1]], c.cls[x[2]])])
        same = {q.ref for q in c._apins(e[1])} & {q.ref for q in c._apins(e[2])}
        if same and [len(x) for x in sh] == [1, 1]:
            el = [x for x in el if x is not e and x is not sh[0][0] and x is not sh[1][0]]
            el.append([("PI", [e[0], sh[0][0][0], sh[1][0][0]]), e[1], e[2]])
    return [(leaves(t)[0], t, a, b) for t, a, b in el]


def _walk(c, el, e, n, goal):
    seen, cur, at = {id(e)}, e, n
    while True:
        far = cur[2] if cur[1] == at else cur[1]
        if c.cls[far] != "s":
            return c.cls[far] in goal
        nxt = [f for f in el if far in f[1:] and id(f) not in seen and all(c.kind(x) == "R" for x in leaves(f[0]))]
        if len(nxt) != 1:
            return False
        cur, at = nxt[0], far
        seen.add(id(cur))


def _to_rail(c, el, e, n):
    return all(c.kind(x) == "R" for x in leaves(e[0])) and _walk(c, el, e, n, "+")


def _to_ground(c, el, e, n):
    return all(c.kind(x) == "R" for x in leaves(e[0])) and _walk(c, el, e, n, "0-")


def leaves(t):
    return [t] if isinstance(t, str) else [x for s in t[1] for x in leaves(s)]


# ---------------------------------------------------------------- canvas: what is drawn so far
MARGIN = {("body", "body"): .9, ("body", "text"): .25, ("body", "glyph"): .4, ("body", "pin"): .4, ("body", "wire"): .7,
          ("text", "text"): .3, ("glyph", "text"): .25, ("pin", "text"): .25, ("text", "wire"): .2, ("glyph", "glyph"): .3,
          ("glyph", "pin"): .3, ("glyph", "wire"): .4, ("pin", "pin"): .4, ("pin", "wire"): .3, ("wire", "wire"): .5}
KIND = ["body", "text", "glyph", "pin", "wire", "lying"]     # "lying": body of a horizontal two-pin part
_B = lambda k: "body" if k == "lying" else k
MTAB = np.array([[.35 if a == b == "lying" else MARGIN.get(tuple(sorted((_B(a), _B(b)))), 0.0) for b in KIND] for a in KIND])


class Canvas:
    def __init__(self, c):
        self.c, self.items = c, []
        self.boxes = []                     # (kind index, x0, y0, x1, y1)
        self.wires = []
        self.pinat = {}                     # tip -> (net, out, state, ref)
        self.comps = defaultdict(list)      # net -> [set of points]
        self.named = set()                  # points carrying a glyph or a label
        self.cost = 0.0
        self.rule = 0.0                     # price of the drawing rules that were bent (not of wire)

    def copy(self):
        n = Canvas(self.c)
        n.items, n.boxes, n.wires = list(self.items), list(self.boxes), list(self.wires)
        n.pinat, n.named, n.cost, n.rule = dict(self.pinat), set(self.named), self.cost, self.rule
        n.comps = defaultdict(list, {k: [set(s) for s in v] for k, v in self.comps.items()})
        return n

    def extent(self):
        b = np.array([q[1:] for q in self.boxes])
        return b[:, 0].min(), b[:, 1].min(), b[:, 2].max(), b[:, 3].max()

    def add(self, it: Item):
        self.items.append(it)
        self.boxes += [(KIND.index(k), *b) for k, *b in it.boxes if k != "wire"]
        for r, _k, n, p, o, s in it.pins:
            if s != "tap" and (p not in self.pinat or s != "nc"):
                self.pinat[p] = (n, o, s, r)
            if n:
                self.merge_points(n, {p})
        for n, p, _r in it.glyphs + it.labels:
            self.named.add(p)
            self.merge_points(n, {p})
        for w in it.wires:
            self.add_wire(*w)

    def add_wire(self, n, a, b):
        self.wires.append((n, a, b))
        self.boxes.append((4, min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))
        self.merge_points(n, set(cells(a, b)))
        for p in (a, b):
            if p in self.pinat and self.pinat[p][0] == n:
                self.pinat[p] = (n, self.pinat[p][1], "joined", self.pinat[p][3])

    def lanes(self, n):
        """Drawn pieces of net n one can hook on to: a pin that carries its own glyph is finished."""
        return [s for s in self.comps.get(n, []) if len(s) > 1 or not s & self.named]

    def merge_points(self, n, pts):
        hit = [s for s in self.comps[n] if s & pts]
        self.comps[n] = [s for s in self.comps[n] if not s & pts] + [set().union(pts, *hit)]

    def window(self, pad):
        x0, y0, x1, y1 = self.extent()
        return int(x0) - pad, int(y0) - pad, int(x1) + pad + 1, int(y1) + pad + 1


def cells(a, b):
    if a[0] == b[0]:
        s = 1 if b[1] >= a[1] else -1
        return [(a[0], y) for y in range(a[1], b[1] + s, s)]
    s = 1 if b[0] >= a[0] else -1
    return [(x, a[1]) for x in range(a[0], b[0] + s, s)]


class Field:
    """Lane costs from the drawn geometry of one net to every grid point, by travel direction."""

    def __init__(self, cv: Canvas, net, win, skip=None):
        self.cv, self.net, self.win = cv, net, win
        X0, Y0, X1, Y1 = win
        shp = (X1 - X0 + 1, Y1 - Y0 + 1)
        blk = np.zeros(shp, bool)
        bh, bv, nob = blk.copy(), blk.copy(), blk.copy()
        ch, cv_ = np.full(shp, W_STEP), np.full(shp, W_STEP)

        def sl(x0, y0, x1, y1, m):
            i0, i1 = math.ceil(x0 - m) - X0, math.floor(x1 + m) - X0 + 1
            j0, j1 = math.ceil(y0 - m) - Y0, math.floor(y1 + m) - Y0 + 1
            return slice(max(i0, 0), max(i1, 0)), slice(max(j0, 0), max(j1, 0))
        for k, x0, y0, x1, y1 in cv.boxes:
            if k == 4:
                continue
            m = {0: .75, 1: .22, 2: .3, 3: .1, 5: .75}[k]
            blk[sl(x0, y0, x1, y1, m)] = True
            if k in (0, 1, 2, 5):
                s = sl(x0, y0, x1, y1, m + 1)
                ch[s] += .35
                cv_[s] += .35
        for n, a, b in cv.wires:
            s = sl(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]), 0)
            if n != net:
                nob[s] = True
                if a[1] == b[1]:
                    bh[s] = True
                    cv_[s] += W_CROSS
                    for d in (-1, 1):
                        ch[sl(min(a[0], b[0]), a[1] + d, max(a[0], b[0]), a[1] + d, 0)] += .6
                else:
                    bv[s] = True
                    ch[s] += W_CROSS
                    for d in (-1, 1):
                        cv_[sl(a[0] + d, min(a[1], b[1]), a[0] + d, max(a[1], b[1]), 0)] += .6
                for p in (a, b):
                    blk[sl(*p, *p, 0)] = True
        for p, (n, o, s, _r) in cv.pinat.items():
            if n != net:
                blk[sl(*p, *p, 0)] = True
                if s == "nc":
                    q = (p[0] + o[0], p[1] + o[1])
                    blk[sl(*q, *q, 0)] = True
                elif s == "open":                               # the lane in front of an open pin is reserved
                    for i in range(1, 6):
                        q = (p[0] + i * o[0], p[1] + i * o[1])
                        s_ = sl(*q, *q, 0)
                        ch[s_] += 7 - i
                        cv_[s_] += 7 - i
        self.blk, self.bh, self.bv, self.nob = blk, bh, bv, nob
        self.ch = np.where(blk | bh, INF, ch)
        self.cv_ = np.where(blk | bv, INF, cv_)
        self.turn = np.where(blk | nob, INF, W_BEND)
        self.deg, self.mid = defaultdict(int), set()
        for n, a, b in cv.wires:
            if n == net:
                self.deg[a] += 1
                self.deg[b] += 1
                for p in cells(a, b)[1:-1]:
                    self.deg[p] += 2
                    self.mid.add(p)
        D = np.full((4, *shp), INF)
        self.src = {}
        for s in (cv.lanes(net) if net else []):
            if skip is not None and s is skip:
                continue
            for p in s:
                i, j = p[0] - X0, p[1] - Y0
                if not (0 <= i < shp[0] and 0 <= j < shp[1]):
                    continue
                for h in range(4):
                    D[h, i, j] = min(D[h, i, j], self.end_cost(p, h))
                self.src[p] = D[:, i, j].copy()
        self.D = D
        self.close = np.zeros(shp)                               # a part does not sit right on the pin of an active part
        for p, (n, o, s, r) in cv.pinat.items():
            if n == net and s == "open" and r not in cv.c.two:
                for d_, v in ((0, 4.0), (1, 2.0)):
                    i, j = p[0] + d_ * o[0] - X0, p[1] + d_ * o[1] - Y0
                    if 0 <= i < shp[0] and 0 <= j < shp[1]:
                        self.close[i, j] = v
        self.sweep()

    def end_cost(self, p, h):
        """Leaving drawn point p in direction h."""
        pin = self.cv.pinat.get(p)
        g = self.deg[p]
        if pin and pin[0] == self.net and g == 0:
            if HEAD[h] == pin[1]:
                return 0.0 if p not in self.cv.named else 6.0
            if HEAD[OPP[h]] == pin[1]:
                return INF
            return W_BEND + .5 if p not in self.cv.named else 2.0
        two = self.cv.c.two
        base = W_TAP + (3.0 if g >= 3 else 0.0) + (1.0 if p in self.mid else 0.0) + (1.5 if pin and pin[3] not in two else 0.0)
        if g == 1 and not pin:
            return 0.5
        return base

    def sweep(self):
        D, ch, cv_, turn = self.D, self.ch, self.cv_, self.turn
        nx, ny = ch.shape
        chl, cvl, = ch, cv_
        for _ in range(6):
            old = D.copy()
            t = np.minimum(D[2], D[3]) + turn
            np.minimum(D[0], t, out=D[0])
            np.minimum(D[1], t, out=D[1])
            r, l_ = D[0], D[1]
            for x in range(1, nx):
                np.minimum(r[x], r[x - 1] + chl[x], out=r[x])
            for x in range(nx - 2, -1, -1):
                np.minimum(l_[x], l_[x + 1] + chl[x], out=l_[x])
            t = np.minimum(D[0], D[1]) + turn
            np.minimum(D[2], t, out=D[2])
            np.minimum(D[3], t, out=D[3])
            dn, up = D[2].T, D[3].T
            cvt = cvl.T
            for y in range(1, ny):
                np.minimum(dn[y], dn[y - 1] + cvt[y], out=dn[y])
            for y in range(ny - 2, -1, -1):
                np.minimum(up[y], up[y + 1] + cvt[y], out=up[y])
            if np.array_equal(old, D):
                break

    def arrive(self, o, soft, tap=False):
        """Cost map for a pin with outward direction o placed at each point."""
        if tap:
            return np.where(self.blk | self.nob, INF, self.D.min(0) + (W_TAP if o in (LEFT, RIGHT) else 0))
        h = HEAD.index(o)
        perp = [k for k in range(4) if k not in (h, OPP[h])]
        m = np.minimum(self.D[OPP[h]], np.minimum(self.D[perp[0]], self.D[perp[1]]) + (.5 if soft else W_BEND))
        return np.where(self.blk | self.nob, INF, m + self.close)

    def best_target(self, pts):
        """Cheapest arrival at one of pts (drawn points of the same net): (cost, point, heading)."""
        X0, Y0, X1, Y1 = self.win
        best = (INF, None, None)
        for p in pts:
            i, j = p[0] - X0, p[1] - Y0
            if not (0 <= i < self.D.shape[1] and 0 <= j < self.D.shape[2]):
                continue
            for h in range(4):
                e = self.end_cost(p, OPP[h])
                if e >= INF:
                    continue
                v = self.D[h, i, j] + e
                if v < best[0]:
                    best = (v, p, h)
        return best

    def trace(self, p, h):
        X0, Y0, *_ = self.win
        pts, guard = [p], 0
        x, y = p[0] - X0, p[1] - Y0
        while guard < 2000:
            guard += 1
            v = self.D[h, x, y]
            q = (x + X0, y + Y0)
            if q in self.src and abs(self.src[q][h] - v) < 1e-6:
                break
            dx, dy = HEAD[h]
            i, j = x - dx, y - dy
            step = (self.ch if dx else self.cv_)[x, y]
            if 0 <= i < self.D.shape[1] and 0 <= j < self.D.shape[2] and abs(self.D[h, i, j] + step - v) < 1e-6:
                x, y = i, j
                continue
            for k in range(4):
                if HEAD[k][0] * dx + HEAD[k][1] * dy == 0 and abs(self.D[k, x, y] + self.turn[x, y] - v) < 1e-6:
                    pts.append(q)
                    h = k
                    break
            else:
                return None
        pts.append((x + X0, y + Y0))
        return [a for a, b in zip(pts, pts[1:] + [None]) if a != b]


# ---------------------------------------------------------------- 3/4. hanging
class Builder:
    def __init__(self, c: Circuit, seed=0, jitter=0.0, keys=None, air=0, plain=False):
        self.c, self.m = c, Maker(c)
        self.rng = random.Random(seed)
        self.jit = jitter
        self.keys = keys or {}
        self.blocks = {k: (t, a, b) for k, t, a, b in reduce_blocks(c)}
        self.left_items = {}
        self.cv = Canvas(c)
        self.log = []
        self.plain = self.apart = plain
        self.air = air                                        # extra clearance round every part (the wider retries)
        self.labelled = {n for n in c.nodes} if plain else set()     # last resort: every net by name

    # ---- variants
    def block_variants(self, key):
        """All poses of a block that its class allows: [(item, class)]."""
        c, m = self.c, self.m
        t, a, b = self.blocks[key]
        ca, cb = c.cls[a], c.cls[b]
        out = []
        pi = not isinstance(t, str) and t[0] == "PI"
        lying = ca == cb == "s" or ca == cb == "+" or ca == cb == "-"
        if not lying and {ca, cb} == {"+", "s"} and all(c.kind(r) == "L" for r in leaves(t)):
            lying = c.power_series(leaves(t)[0], b if ca == "s" else a)
        poses = []
        if lying:
            cross = all(self.cv.lanes(x) for x in (a, b))
            for x, y in ((a, b), (b, a)):
                poses += [(x, y, False, cap, 0) for cap in (0, 1, 2)]
                poses += [(x, y, True, cap, 2 if cross else 14) for cap in (0, 1) if not pi]
        else:
            poses = [(a, b, True, cap, 0) for cap in (0, 1)]
        for x, y, vert, cap, cost in poses:
            tt = t if x == a else flip(t)
            it, end = m.block(tt, x, y, vert, cap)
            it.key = key
            it.cost = cost + (1.2 if cap else 0)
            if lying and not vert and c.pos.get(x, 0) > c.pos.get(y, 0) and x in c.pos and y in c.pos:
                it.cost += 5
            for rails in ((), tuple(k for k in (x, y) if k in c.path)):
                v = Item(key, *[list(getattr(it, f)) for f in ("parts", "wires", "glyphs", "labels", "pins", "boxes")],
                         it.cost, list(it.rows), list(it.cols))
                if rails == () and any(k in c.path for k in (x, y)):
                    m.finish(v)
                elif rails:
                    m.finish(v, rails)
                    v.cost += 26 if any(k in rails and self.cv.lanes(k) for k in (x, y)) else 13
                else:
                    m.finish(v)
                    out.append(v)
                    break
                out.append(v)
        return out

    def part_variants(self, r):
        c, m = self.c, self.m
        ps = c.pins[r]
        small = c.transistor(r)
        amp = c.amp(r)
        poses = [(0, None, 0)]
        if small:
            poses = [(rot, mir, (9 if rot in (90, 270) else 4 if rot else 0) + (1 if mir else 0)) for rot in (0, 90, 180, 270) for mir in (None, "y")]
        elif c.strip(r):
            poses = [(0, None, 0), (0, "y", 0 if re.match(r"^(J|P|CN|CON)\d", r) else 20)]
        elif amp:
            poses = [(0, None, 0), (0, "x", 1)]
        else:
            poses = [(0, None, 0), (0, "y", 1 if c.connector(r) else 10)]
        out = []
        for rot, mir, cost in poses:
            for cap in (0, 1, 2, 3):
                it = m.part(r, rot, mir, cap)
                if it is None:
                    continue
                m.finish(it)
                it.cost = cost + (0, 1.2, 1.5, 2)[cap]
                for _r, _k, n, _p, o, _s in it.pins:
                    if n is None:
                        continue
                    k = c.cls[n]
                    if small or amp:
                        it.cost += {"+": (0, 7, 14), "0": (14, 7, 0), "-": (14, 7, 0), "s": (0, 0, 0)}[k][
                            0 if o == UP else 2 if o == DOWN else 1]
                    if k == "s" and c.side[n] and o in (LEFT, RIGHT) and not c.strip(r):
                        it.cost += 0 if o[0] == c.side[n] else 5
                    if small and len([x for x in ps if x.net == n]) == 1 and c.d.parts[r].symbol.split(":")[-1][0] == "Q":
                        nm = next((x.name for x in ps if x.num == _k), "")
                        if nm in ("G", "B") and o in (UP, DOWN):
                            it.cost += 6
                out.append(it)
        return out

    # ---- placing
    def fields(self, nets, win):
        return {n: Field(self.cv, n, win) for n in nets}

    def port(self, q):
        """Does this item pin want a lane? Ordinary rails of active parts get glyphs instead."""
        r, _k, n, _p, _o, s = q
        if s not in ("open", "tap") or not self.wired(n):
            return False
        return r in self.c.two or r is None or self.c.cls[n] == "s" or n in self.c.path

    def wired(self, n):
        return n is not None and self.c.cls[n] != "0" and n not in self.labelled

    def hang(self, variants, *, limit=14, free=None, extra=None, flow=None):
        """Put the best variant at its best place; False if nothing legal exists. free(X, Y, item) -> extra cost."""
        cv, c = self.cv, self.c
        win = cv.window(26)
        X0, Y0, X1, Y1 = win
        need = {q[2] for it in variants for q in it.pins if self.port(q) and cv.lanes(q[2])}
        fl = self.fields(sorted(need), win)
        base = Field(cv, "", win) if any(True for _ in variants) else None
        ex = cv.extent()
        rows = np.array(sorted({y for i in cv.items for y in i.rows}) or [10 ** 6])
        cols = np.array(sorted({x for i in cv.items for x in i.cols}) or [10 ** 6])
        XX, YY = np.meshgrid(np.arange(X0, X1 + 1), np.arange(Y0, Y1 + 1), indexing="ij")
        XX, YY = XX.ravel(), YY.ravel()
        W, H = X1 - X0 + 1, Y1 - Y0 + 1
        pool = []
        ax = self.ax
        for vi, it in enumerate(variants):
            cost = np.zeros(XX.shape)
            rule = np.full(XX.shape, it.cost, float)
            seen = set()
            hooked = False
            for _r, _k, n, (px, py), o, s in it.pins + ([(None, None, g[0], g[1], None, "g") for g in it.glyphs + it.labels] if it.parts else []):
                i, j = XX + px - X0, YY + py - Y0
                ok = (i >= 0) & (i < W) & (j >= 0) & (j < H)
                i, j = np.clip(i, 0, W - 1), np.clip(j, 0, H - 1)
                if n in fl and self.port((_r, _k, n, None, o, s)):
                    if s == "tap":
                        a = fl[n].arrive(o, True, True)[i, j]
                    elif n in seen and _r not in c.two:
                        a = fl[n].arrive(o, False)[i, j] * .6
                    else:
                        a = fl[n].arrive(o, _r in c.two)[i, j]
                    seen.add(n)
                    hooked = True
                    cost += np.where(ok, np.minimum(a, W_LABEL if not (free or _r is None) else INF), INF)
                    sd = c.side[n]
                    if sd and it.parts:
                        rule += .3 * np.maximum(0, -sd * (XX + px - ax[0 if sd > 0 else 1]))
                else:
                    f = base
                    cost += np.where(ok & ~(f.blk | f.nob)[i, j], 0, INF)
                    if s == "open" and n in c.path and seen and not lyingish(it):
                        rule += 45.0                            # a supply lane nobody has drawn yet: glyph instead
                    if s == "open" and c.cls[n] != "0" and c.side[n] and seen and _r in c.two:   # a new net further along
                        q0 = next((q for q in it.pins if q[2] in fl), None)
                        if q0 and c.side[n]:
                            rule += np.where(c.side[n] * (px - q0[3][0]) < 0, 12.0, 0.0)
            e = it.extent()
            cost += .22 * (np.maximum(0, ex[0] - XX - e[0]) + np.maximum(0, XX + e[2] - ex[2]))
            cost += .22 * (np.maximum(0, ex[1] - YY - e[1]) + np.maximum(0, YY + e[3] - ex[3]))
            for y in it.rows[:1]:
                rule -= 4.0 * np.isin(YY + y, rows)
            for x in it.cols[:1]:
                cost -= 1.0 * np.isin(XX + x, cols)
            if len(it.rows) and need and it.key in self.blocks:     # shunts hang below their lane, pulls above, both close
                ends = {c.cls[x] for x in self.blocks[it.key][1:]}
                sg = [q for q in it.pins if q[5] in ("open", "tap") and q[2] in fl]
                if len({q[2] for q in sg if c.cls[q[2]] == "s"}) == 1 and (ends == {"s", "+"} or ends == {"s", "0"}):
                    q = next(q for q in sg if c.cls[q[2]] == "s")
                    ys = [p[1] for lane in cv.lanes(q[2]) for p in lane]
                    rule += 14.0 * (YY + q[3][1] > max(ys)) if "+" in ends else 8.0 * (YY + q[3][1] < min(ys))
                if len({q[2] for q in sg}) == 1 and len(ends) == 2:
                    ys = np.array(sorted({p[1] for lane in cv.lanes(sg[0][2]) for p in lane}))
                    drop = np.abs((YY + sg[0][3][1])[:, None] - ys[None]).min(1)
                    rule += .8 * np.maximum(0, drop - 2)
            if it.want:                                       # a label belongs at the outer end of its lane
                edge = ex[2] - XX if it.want > 0 else XX - ex[0]
                cost += .5 * np.maximum(0, edge)
            if flow is not None:
                rule += flow(XX, YY, it)
            if extra is not None:
                cost += extra(XX, YY, it)
            if free is not None:
                cost += free(XX, YY, it)
            elif not hooked and it.parts:
                cost += W_LABEL
            if it.cols and not it.rows and it.parts:             # series parts keep the row of the signal they carry
                for q in it.pins:
                    if q[2] in fl and q[2] in self.flow_y and len({x[2] for x in it.pins if x[2] in fl}) == 1:
                        rule += 4.0 * (YY + q[3][1] != self.flow_y[q[2]])
            if it.parts and it.parts[0][0] not in c.two:         # a further active part lines its pins up with the lanes
                for q in it.pins:
                    if q[2] in fl and q[2] in self.flow_y and q[4] in (LEFT, RIGHT):
                        rule += 3.0 * (YY + q[3][1] != self.flow_y[q[2]])
            if it.parts:                                         # nobody ends on the row a lane still has to run along
                for n, (x0, y0, o) in self.runs().items():
                    for q in it.pins:
                        if q[2] != n:
                            rule += 7.0 * ((YY + q[3][1] == y0) & ((XX + q[3][0] - x0) * o[0] > 0) & (abs(XX + q[3][0] - x0) < 30))
            cost += rule
            good = np.nonzero(cost < 400)[0]
            if len(good) > 900:
                good = good[np.argpartition(cost[good], 900)[:900]]
            if len(good):
                ill, tight = self.legal(it, XX[good], YY[good])
                cc = cost[good] + 5.0 * tight
                keep = ~ill
                rr = (rule[good] + 5.0 * tight)[keep]
                pool += [(v, vi, x, y, r) for v, x, y, r in zip(cc[keep], XX[good][keep], YY[good][keep], rr)]
        pool.sort(key=lambda t: t[0])
        best, tries = None, 0
        for v, vi, x, y, r in pool:
            if tries >= limit or (best and v >= best[0]):
                break
            tries += 1
            got = self.try_place(variants[vi].shifted(int(x), int(y)), v, best[0] if best else INF)
            if got and (best is None or got[0] < best[0]):
                best = (*got, r)
        if best is None:
            return False
        self.cv, self.labelled = best[1], best[2]
        self.cv.cost += best[0]
        self.cv.rule += best[3]
        return True

    def runs(self):
        """Lanes that still wait for an active part: net -> (pin, direction)."""
        here = {p[0] for i in self.cv.items for p in i.parts}
        return {n: v for n, v in self.flow_o.items() if self.c.cls[n] == "s" and any(q.ref not in here for q in self.c._apins(n))}

    def legal(self, it, X, Y):
        cv = self.cv
        B = np.array(cv.boxes, float)
        lanes, mine = [], {q[2] for q in it.pins}
        for p, (n, o, s, _r) in cv.pinat.items():
            if s == "open" and n and n not in mine:
                for ln, w in ((4, 1.3), (12, .5)):
                    q = (p[0] + ln * o[0], p[1] + ln * o[1])
                    lanes.append((min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1]), w))
        ill = np.zeros(len(X), bool)
        tight, far = np.zeros(len(X)), np.zeros(len(X), bool)
        kb = B[:, 0].astype(int)
        for k, x0, y0, x1, y1 in it.boxes:
            ki = KIND.index(k)
            m = MTAB[ki][kb] + (self.air if k in ("body", "lying") else 0)
            gx = np.maximum(B[:, 1][None] - (X + x1)[:, None], (X + x0)[:, None] - B[:, 3][None])
            gy = np.maximum(B[:, 2][None] - (Y + y1)[:, None], (Y + y0)[:, None] - B[:, 4][None])
            g = np.maximum(gx, gy)
            if k == "wire":                                     # own ends may touch what they belong to
                g = np.where(kb[None] == 4, np.where(g < 0, g, 9), g)
            ill |= (g < m[None]).any(1)
            tight = np.maximum(tight, (g < m[None] + ({"body": 1.6, "lying": .6, "text": .8, "glyph": .8}.get(k, 0))).any(1))
            for a, b, c_, d_, w in lanes:
                gx = np.maximum(a - (X + x1), (X + x0) - c_)
                gy = np.maximum(b - (Y + y1), (Y + y0) - d_)
                if k != "wire" and w > 1:
                    tight = np.maximum(tight, (np.maximum(gx, gy) < .4) * w)
                elif k != "wire":
                    far |= np.maximum(gx, gy) < .2
        if self.apart and it.parts:                              # drawn on its own: leave every open pin room for its name
            def slot(p, o, n):
                ln = 3 + (len(n) * CHAR_W / G if o[1] == 0 else 2)
                q = (p[0] + ln * o[0], p[1] + ln * o[1])
                return min(p[0], q[0]) - .4, min(p[1], q[1]) - .4, max(p[0], q[0]) + .4, max(p[1], q[1]) + .4
            old = [slot(p, o, n) for p, (n, o, s, _r) in cv.pinat.items() if s == "open" and n]
            new = [slot(q[3], q[4], q[2]) for q in it.pins if q[5] == "open" and q[2]]
            ours = [b[1:] for b in it.boxes if b[0] in ("body", "lying", "text", "glyph")] + new
            theirs = [b[1:] for b in cv.boxes if KIND[int(b[0])] in ("body", "lying", "text", "glyph")] + old
            for x0, y0, x1, y1 in ours:
                for a, b, c_, d_ in theirs:
                    ill |= (X + x1 > a) & (X + x0 < c_) & (Y + y1 > b) & (Y + y0 < d_)
        return ill, tight + .6 * far

    def try_place(self, it, v, bound):
        """Commit the item on a copy and draw its lanes; returns (true cost, canvas, labelled)."""
        cv = self.cv.copy()
        lab = set(self.labelled)
        nets = []
        predicted = 0.0
        for _r, _k, n, p, o, s in it.pins:
            if self.port((_r, _k, n, p, o, s)) and cv.lanes(n) and n not in nets:
                nets.append(n)
        cv.add(it)
        total = v
        real = 0.0
        for n in nets:
            pts = {q[3] for q in it.pins if q[2] == n and q[5] != "nc"}
            for _ in range(8):
                own = [s for s in cv.comps[n] if s & pts]
                if not own or not any(s is not own[0] for s in cv.lanes(n)):
                    break
                f = Field(cv, n, cv.window(8), skip=own[0])
                cst, p, h = f.best_target(own[0])
                path = f.trace(p, h) if p is not None and cst < W_LABEL * (1.0 if self.c.cls[n] == "s" else 1.6) else None
                if path is None:
                    if not it.parts:
                        return None
                    lab.add(n)
                    real += W_LABEL
                    break
                real += cst
                if v + real - predicted > bound + 200:
                    return None
                for a, b in zip(path, path[1:]):
                    cv.add_wire(n, a, b)
        # what the maps predicted against what the lanes really cost
        est = self.estimate(it, nets)
        total = v - est + real
        return total, cv, lab

    def estimate(self, it, nets):
        tot = 0.0
        for n in nets:
            f = self._f.get(n)
            if f is None:
                f = self._f[n] = Field(self.cv, n, self.cv.window(26))
            X0, Y0, *_ = f.win
            first = True
            for r, _k, m, p, o, s in it.pins:
                if m == n and s in ("open", "tap"):
                    a = float(f.arrive(o, r in self.c.two, s == "tap")[p[0] - X0, p[1] - Y0])
                    if not first and r not in self.c.two and s == "open":
                        a = float(f.arrive(o, False)[p[0] - X0, p[1] - Y0]) * .6
                    tot += min(a, W_LABEL)
                    first = False
        return tot

    # ---- the construction
    def run(self):
        c, m = self.c, self.m
        todo_parts = [r for r in c.active]
        todo_blocks = set(self.blocks)
        prio = {k: self.keys.get(k, 0.0) + self.rng.gauss(0, self.jit) for k in [*todo_parts, *sorted(todo_blocks)]}
        self.prio = prio
        weight = lambda r: (not c.connector(r), len({q.net for q in c.pins[r] if q.net and c.cls[q.net] != "0"}),
                            len(c.pins[r]))
        depth = {}
        if todo_parts:
            anchor = max(todo_parts, key=lambda r: (*weight(r), r))
            vs = self.part_variants(anchor)
            vs.sort(key=lambda v: v.cost)
            pick = 0
            if self.jit and len(vs) > 1:
                near = [i for i, v in enumerate(vs) if v.cost < vs[0].cost + 4]
                pick = self.rng.choice(near)
            first = vs[pick]
            todo_parts.remove(anchor)
        else:
            k = max(todo_blocks, key=lambda k: (len(leaves(self.blocks[k][0])), k))
            first = min(self.block_variants(k), key=lambda v: v.cost)
            todo_blocks.discard(k)
        self.cv.add(first)
        self.cv.cost += first.cost
        self.cv.rule += first.cost
        self.flow_y, self.flow_o, self.bank = {}, {}, []
        e = first.extent()
        b = [q for q in first.boxes if q[0] in ("body", "lying")]
        self.ax = (b[0][1], b[0][3])
        self.ay = (b[0][2], b[0][4])
        del e
        for q in first.pins:
            if q[2]:
                depth.setdefault(q[2], 0)
        self.settle(first)
        guard = 0
        while (todo_parts or todo_blocks) and guard < 200:
            guard += 1
            cand = []
            for k in sorted(todo_blocks):
                t, a, bb = self.blocks[k]
                nets = [n for n in sorted({a, bb, *mids(t)}) if self.wired(n) and self.cv.comps.get(n)
                        and (c.cls[n] == "s" or n not in c.path or self.cv.lanes(n))]
                sig = [n for n in nets if c.cls[n] == "s" or n in c.path]
                if not sig and not nets:
                    continue
                need = [n for n in (a, bb) if c.cls[n] == "s"]
                if not sig:
                    p = 5.0 + (.6 if c.cls[a] == "-" else 0)  # only an ordinary rail in common: a bypass
                elif len(need) == 2 and all(n in nets for n in need):
                    p = 0.0
                elif len(need) == 2:
                    p = 2.6 if c.side[a] * c.side[bb] >= 0 else 3.4    # a feedback part waits for both its nets
                else:
                    p = 1.0
                if any(n in c.path and not self.cv.lanes(n) and self.coming(n, k, todo_blocks, todo_parts) for n in (a, bb)):
                    p += 2.4                                  # its supply lane is about to be drawn
                y = np.mean([min(q[1] for s in self.cv.comps[n] for q in s) for n in sig or nets])
                up = c.cls[a] == "+" and c.cls[bb] == "s"
                p += .35 * min(depth.get(n, 3) for n in nets) + (.004 * y if up else -.004 * y)
                cand.append((p + prio[k], "b" if sig else "bank", k))
            for r in todo_parts:
                nets = {q.net for q in c.pins[r] if q.net and self.wired(q.net) and self.cv.comps.get(q.net)}
                sig = [n for n in nets if c.cls[n] == "s" or n in c.path]
                if sig:
                    cand.append((2.0 + .35 * min(depth.get(n, 3) for n in sig) - .1 * len(sig) + prio[r], "p", r))
            lone = [r for r in todo_parts if not c.connector(r)]
            if cand and min(cand)[1] == "bank" and lone:      # a part known by its rails only comes before the bank
                cand = []
            if cand:
                _p, kind, k = min(cand)
                self._f = {}
                bypass, kind = kind == "bank", kind[0]
                vs = self.block_variants(k) if kind == "b" else self.part_variants(k)
                ok = self.hang(vs, free=self.bank_cost(k) if bypass else None,
                               extra=None if kind == "b" else self.room(),
                               flow=None if kind == "b" else self.order(k))
                if not ok:
                    ok = self.hang(vs, free=self.bank_cost(k))
                if not ok:
                    self.log.append(f"no place for {k}")
                    return None
            else:
                kind, k = self.loose(todo_parts, todo_blocks, weight)
                self._f = {}
                vs = self.block_variants(k) if kind == "b" else self.part_variants(k)
                self.apart = self.plain or kind != "b"
                ok = self.hang(vs, free=self.bank_cost(k))
                self.apart = self.plain
                if not ok:
                    self.log.append(f"no place for {k}")
                    return None
            (todo_blocks.discard if kind == "b" else todo_parts.remove)(k)
            it = self.cv.items[-1]
            if kind == "b" and it.rows and (not cand or bypass):
                self.bank.append((it.extent()[2], it.rows[0], it.extent()[0]))
            d0 = min([depth[q[2]] for q in it.pins if q[2] in depth and c.cls[q[2]] != "0"] or [2])
            for q in it.pins:
                if q[2]:
                    depth.setdefault(q[2], d0 + 1)
            self.settle(it)
        return self.finish()

    def coming(self, n, k, blocks, parts):
        c = self.c
        return any(j != k and n in self.blocks[j][1:] and c.cls[self.blocks[j][1]] != "0" and c.cls[self.blocks[j][2]] != "0"
                   and all(c.kind(r) in "LD" for r in leaves(self.blocks[j][0])) for j in blocks) or any(
            q.ref in parts and not c.connector(q.ref) for q in c.nodes[n])

    def loose(self, parts, blocks, weight):
        if parts:
            r = max(parts, key=lambda r: (*weight(r), r))
            bank = all("s" not in (self.c.cls[self.blocks[k][1]], self.c.cls[self.blocks[k][2]]) for k in blocks)
            if not c_only_rails(self.c, r) or not blocks or (bank and not self.c.connector(r)):
                return "p", r
        if blocks:
            sig = [k for k in blocks if "s" in (self.c.cls[self.blocks[k][1]], self.c.cls[self.blocks[k][2]])]
            return "b", min(sig or blocks)
        return "p", parts[0]

    def room(self):
        """Two active parts joined by lanes stand far enough apart for the pulls and shunts those lanes still get."""
        c = self.c
        count = defaultdict(int)
        for k in self.blocks:
            t, a, b = self.blocks[k]
            for n in {a, b, *mids(t)}:
                far = c.cls[a] if n == b else c.cls[b]
                if (c.cls[n] == "s" and far != "s") or (n in c.path and far == "0"):
                    count[n] += 1

        def f(X, _Y, it):
            pull, best = 0, None
            for q in it.pins:
                if q[5] == "open" and count.get(q[2]) and self.cv.lanes(q[2]) and q[4] in (LEFT, RIGHT):
                    pull += count[q[2]]
                    xs = [p[0] for lane in self.cv.lanes(q[2]) for p in lane]
                    d = X + q[3][0] - max(xs) if q[4] == LEFT else min(xs) - X - q[3][0]
                    best = d if best is None else np.minimum(best, d)
            pull = min(pull, 4)
            return 0 if best is None else 1.2 * np.maximum(0, 4 + 8 * pull - best)
        return f

    def order(self, r):
        """Signal flow between active parts: what r feeds stands right of it, what feeds r stands left."""
        c = self.c
        box = {}
        for i in self.cv.items:
            for (ref, *_), b in zip(i.parts, [b for b in i.boxes if b[0] in ("body", "lying")]):
                box[ref] = b

        def f(X, _Y, it):
            b = next(b for b in it.boxes if b[0] == "body")
            tot = 0
            for a, z in c.feeds:
                if z == r and a in box:
                    tot = tot + .9 * np.minimum(30, np.maximum(0, box[a][3] + 4 - X - b[1]))
                elif a == r and z in box:
                    tot = tot + .9 * np.minimum(30, np.maximum(0, X + b[3] + 4 - box[z][1]))
            return tot
        return f

    def bank_cost(self, key):
        """Where an item without a lane goes: bypass beside its supply pin's part on a common row, connectors at the side."""
        c, ex = self.c, self.cv.extent()
        isconn = key in c.d.parts and key not in c.two and c.connector(key)

        def f(X, Y, it):
            e = it.extent()
            if isconn:
                sd = -1
                if any(c.side.get(q.net, 0) > 0 for q in c.pins[key] if q.net):
                    sd = 1
                gap = (ex[0] - (X + e[2])) if sd < 0 else (X + e[0] - ex[2])
                back = 10.0 * all(q[4] == (LEFT if sd < 0 else RIGHT) for q in it.pins)     # pins face the circuit
                return back + np.where(gap < 3, 40.0, .8 * gap) + .3 * np.abs(Y + (e[1] + e[3]) / 2 - (ex[1] + ex[3]) / 2)
            if self.bank:                                     # the bank goes on: same row, one step further right
                bx, by, _l = self.bank[-1]
                if len(self.bank) % 6 == 0:                   # a full row: start the next one below its first part
                    bx, by = self.bank[-6][2] - 2, by + 16
                d = X + e[0] - bx
                return np.where(d < 2, 14 + .3 * np.abs(d), 1.5 * (d - 2)) + 2.5 * np.minimum(6, np.abs(Y + (it.rows[0] if it.rows else it.extent()[1]) - by))
            gap = X + e[0] - ex[2]
            mid = (self.ay[0] + self.ay[1]) / 2
            return np.where(gap < 2, 12 + .15 * np.abs(X - self.ax[1]), 2 * (gap - 2) + 3) + .25 * np.abs(Y + (e[1] + e[3]) / 2 - mid)
        return f

    def settle(self, it):
        """Straight after a part is drawn (its nets start here, on this row): its own pins that share a net are joined, side-facing supply pins get a glyph."""
        c = self.c
        refs = {p[0] for p in it.parts}
        for q in it.pins:
            if q[2] and q[5] == "open" and q[4] in (LEFT, RIGHT):
                self.flow_y.setdefault(q[2], q[3][1])
                if q[0] in c.active:
                    self.flow_o.setdefault(q[2], (*q[3], q[4]))
        nets = []
        for q in it.pins:
            if q[2] and q[2] not in nets:
                nets.append(q[2])
        for q in it.pins:
            r, _k, n, p, o, s = q
            if (n and s == "open" and o == RIGHT and r in c.active and c.side[n] > 0 and c.interface(n)
                    and not self.cv.comps[n][0] & self.cv.named and self.last_stop(n, r)):
                hangs = sum(1 for x in c.nodes[n] if x.ref in c.two and c.cls[c.other(x.ref, n)] != "s")
                e = (p[0] + 4 + 8 * hangs, p[1])
                t = Item(f"@{n}")
                self.m.add_wire(t, n, p, e)
                self.m.add_label(t, n, e, "right")
                if not self.legal(t, np.array([0]), np.array([0]))[0][0]:
                    self.cv.add(t)
        for n in nets:
            same = [q for q in it.pins if q[2] == n]
            if c.cls[n] != "s" and all(q[3] in self.cv.named for q in same):
                continue                                      # every pin has its glyph already
            if len(same) > 1 and n not in self.labelled and len(it.parts) == 1:
                self.join_net(n, only={q[3] for q in same})
        for q in it.pins:
            r, _k, n, p, o, _s = q
            if not n or r not in refs or self.cv.pinat[p][2] != "open":
                continue
            k = c.cls[n]
            if k == "s" or n in c.path:
                continue
            comp = next(s for s in self.cv.comps[n] if p in s)
            if comp & self.cv.named:
                continue
            self._f = {}
            if not self.terminal(n, only=p):
                self.log.append(f"no glyph for {r} {n}")

    def last_stop(self, n, r):
        """Nothing further right hangs on the output net n of part r: only its own feedback, shunts and pulls."""
        c = self.c
        for x in c.nodes[n]:
            if x.ref == r:
                continue
            if x.ref not in c.two:
                return False
            far = c.other(x.ref, n)
            if c.cls[far] == "s" and not self.reaches(far, r, {n}):
                return False
        return True

    def reaches(self, n, r, seen):
        c = self.c
        if any(q.ref == r for q in c.nodes[n]):
            return True
        return any(self.reaches(c.other(q.ref, n), r, seen | {n}) for q in c.nodes[n] if q.ref in c.two
                   and c.other(q.ref, n) not in seen and c.cls[c.other(q.ref, n)] == "s")

    def ride(self, n, only):
        """A name that is not the end of a lane is written on a straight stretch of it."""
        c = self.c
        comp = next(s for s in self.cv.comps[n] if only in s)
        w = len(n) * CHAR_W / G
        best = None
        for m, a, b in tidy(self.cv.wires):
            if m != n or a[1] != b[1] or a not in comp or b[0] - a[0] < w + 1:
                continue
            for x in range(a[0], int(b[0] - w) + 1):
                t = Item(f"@{n}")
                self.m.add_label(t, n, (x, a[1]), "right")
                if not self.legal(t, np.array([0]), np.array([0]))[0][0]:
                    v = abs(2 * x + w - a[0] - b[0])
                    if best is None or v < best[0]:
                        best = (v, t)
        if best:
            self.cv.add(best[1])
        return best is not None

    def terminal(self, n, only=None, label=False):
        """A rail glyph or a net label on a short lane from the net (or from the pin `only`)."""
        c, m = self.c, self.m
        vs = []
        if label or c.cls[n] == "s":
            for sd in ("right", "left"):
                it = Item(f"@{n}")
                o = LEFT if sd == "right" else RIGHT
                it.pins.append((None, None, n, (0, 0), o, "open"))
                m.add_label(it, n, (0, 0), sd)
                it.pins = [(None, None, n, (0, 0), o, "open")]
                want = c.side[n]
                it.cost = 0 if want == 0 or (want > 0) == (sd == "right") else 7
                it.want = 1 if sd == "right" else -1
                vs.append(it)
        else:
            side = 24 if c.cls[n] == "0" else 14
            for rot, cost in ((0, 0), (90, side), (270, side), (180, 0 if c.cls[n] == "-" else 30)):
                it = Item(f"@{n}")
                m.add_glyph(it, n, (0, 0), rot)
                up = {0: DOWN, 90: RIGHT, 180: UP, 270: LEFT}[rot]     # where the lane comes from, for a rail
                if c.cls[n] == "0":
                    up = (-up[0], -up[1])
                it.pins = [(None, None, n, (0, 0), up, "open")]
                it.cost = cost if not (c.cls[n] == "-" and rot == 0) else 6
                vs.append(it)
        saved = None
        if only is not None:
            saved = [s for s in self.cv.comps[n] if only not in s]
            self.cv.comps[n] = [s for s in self.cv.comps[n] if only in s]
        if c.cls[n] == "0" and n not in self.labelled:
            self._gnd = True
        old = self.wired
        self.wired = lambda k: k == n
        self._f = {}
        cost0 = self.cv.cost
        near = None
        if only is not None and c.cls[n] != "s":
            near = lambda X, Y, _it: .7 * (np.abs(X - only[0]) + np.abs(Y - only[1]))
        ok = self.hang(vs, limit=6, extra=near)
        self.wired = old
        if saved:
            self.cv.comps[n] += saved
        self.cv.cost = cost0 + (self.cv.cost - cost0) * .8
        return ok

    def join_net(self, n, only=None):
        cv = self.cv
        for _ in range(12):
            comps = [s for s in cv.comps[n] if only is None or s & only]
            if len(comps) < 2:
                return True
            keep, cv.comps[n] = cv.comps[n], comps
            a = min(comps, key=lambda s: (len(s), min(s)))
            f = Field(cv, n, cv.window(8), skip=a)
            cst, p, h = f.best_target(a)
            cv.comps[n] = keep
            path = f.trace(p, h) if p is not None and cst < W_LABEL * 1.4 else None
            if path is None:
                return False
            cv.cost += cst
            for x, y in zip(path, path[1:]):
                cv.add_wire(n, x, y)
        return False

    def finish(self):
        c, cv = self.c, self.cv
        for n in sorted(c.nodes, key=lambda n: (c.cls[n] == "s", n)):
            cv = self.cv
            comps = list(cv.comps[n])
            if len(comps) > 1 and c.cls[n] == "s":
                self.labelled.discard(n)
                cs = [s for s in comps if not s & cv.named]
                self.log.append(f"{n}: {len(comps)} labelled pieces")
                cv.cost += W_LABEL
                for s in cs:
                    if not self.terminal(n, only=min(s), label=True):
                        return None
                continue
            for s in comps:
                if s & cv.named:
                    continue
                if c.cls[n] == "s" and not c.interface(n):
                    continue
                if c.cls[n] == "s" and len(c._apins(n)) > 1 and self.ride(n, min(s)):
                    continue
                if not self.terminal(n, only=min(s)):
                    if c.cls[n] != "s" or len(comps) > 1:
                        return None
        for n, comps in self.cv.comps.items():                # own netlist check: one piece, or every piece named
            if len(comps) > 1 and not all(s & self.cv.named for s in comps):
                self.log.append(f"{n} is open")
                return None
        return self.cv

    def drawing(self, spec_drawing):
        d, cv = spec_drawing, self.cv
        x0, y0, x1, y1 = cv.extent()
        w, h = (x1 - x0) * G + 40, (y1 - y0) * G + 60
        W, H = next(((a, b) for a, b in ((297, 210), (420, 297), (594, 420), (841, 594)) if w < a and h < b), (1189, 841))
        ox = round((W / 2) / G - (x0 + x1) / 2)
        oy = round((H / 2) / G - (y0 + y1) / 2 - 4)
        mm = lambda p: (round((p[0] + ox) * G, 4), round((p[1] + oy) * G, 4))
        d.wires, d.labels, d.powers, d.text = [], [], [], {}
        for it in cv.items:
            for r, o, rot, mir, caps in it.parts:
                d.place(r, mm(o), rot, mir)
                d.text[r] = tuple((*mm((x, y)), j) for x, y, j in caps)
            for n, p, rot in it.glyphs:
                d.power(n, mm(p), rot)
            for n, p, s in it.labels:
                d.label(n, mm(p), s)
        for n, a, b in tidy(cv.wires, [(n, p) for it in cv.items for n, p, _r in it.glyphs]):
            d.wire(n, mm(a), mm(b))
        return d


def lyingish(it):
    return bool(it.cols) and not it.rows


def flip(t):
    if isinstance(t, str):
        return t
    if t[0] == "S":
        return ("S", [flip(x) for x in t[1][::-1]], t[2][::-1])
    if t[0] == "PI":
        return ("PI", [t[1][0], t[1][2], t[1][1]])
    return ("P", [flip(x) for x in t[1]])


def mids(t):
    return [] if isinstance(t, str) else [*(t[2] if t[0] == "S" else []), *(n for s in t[1] for n in mids(s))]


def c_only_rails(c, r):
    return all(q.net is None or c.cls[q.net] != "s" for q in c.pins[r])


def tidy(wires, stops=()):
    """Join collinear touching / overlapping segments of one net; split where lanes of the net cross and at `stops`
    (glyph pins), because the kit dots only the ends of segments."""
    lines = defaultdict(list)
    for n, a, b in wires:
        if a[1] == b[1]:
            lines[(n, "h", a[1])].append((min(a[0], b[0]), max(a[0], b[0])))
        else:
            lines[(n, "v", a[0])].append((min(a[1], b[1]), max(a[1], b[1])))
    out = []
    for (n, o, k), ss in lines.items():
        ss.sort()
        cur = list(ss[0])
        runs = []
        for s in ss[1:]:
            if s[0] <= cur[1]:
                cur[1] = max(cur[1], s[1])
            else:
                runs.append(tuple(cur))
                cur = list(s)
        runs.append(tuple(cur))
        out += [(n, (a, k), (b, k)) if o == "h" else (n, (k, a), (k, b)) for a, b in runs]
    hs = [(n, a, b) for n, a, b in out if a[1] == b[1]]
    res = []
    for n, a, b in out:
        ax = 0 if a[1] == b[1] else 1
        cut = {p[ax] for m, p in stops if m == n and p[1 - ax] == a[1 - ax] and a[ax] < p[ax] < b[ax]}
        if ax == 1:
            cut |= {h[0][1] for h in ((x, y) for m, x, y in hs if m == n) if h[0][0] < a[0] < h[1][0] and a[1] < h[0][1] < b[1]}
        pts = [a[ax], *sorted(cut), b[ax]]
        res += [(n, (u, a[1]), (v, a[1])) if ax == 0 else (n, (a[0], u), (a[0], v)) for u, v in zip(pts, pts[1:])]
    return res


# ---------------------------------------------------------------- 5. choice between hanging orders
BAD = ("unplaced", "body_overlap", "wire_through_body", "wire_on_foreign_pin")
UGLY = ("glyph_on_body", "glyph_on_glyph", "glyph_on_text", "wire_on_glyph", "text_on_pin", "text_on_text", "text_on_body",
        "wire_on_text")


def score(d: Drawing, b: Builder):
    """One number per finished sheet: legality first, then bends, short jogs, crossings, length, size, broken wishes."""
    m = metrics(d)["counts"]
    ws = tidy(b.cv.wires)
    at = defaultdict(list)
    for n, a, e in ws:
        at[(n, a)].append(e)
        at[(n, e)].append(a)
    pins = {q[3] for it in b.cv.items for q in it.pins if q[0]}
    outs = {q[3]: q[4] for it in b.cv.items for q in it.pins if q[0]}
    bend = lambda k: len(at[k]) == 2 and (at[k][0][0] == k[1][0]) != (at[k][1][0] == k[1][0])
    bends = sum(1 for k in at if bend(k))

    def turns(n, p, e):                                       # something leaves this end square to the piece
        lie = p[1] == e[1]
        return any((q[1] == p[1]) != lie for q in at[(n, p)]) or (p in outs and (outs[p][1] == 0) != lie)
    jogs = sum(1 for n, a, e in ws if abs(a[0] - e[0]) + abs(a[1] - e[1]) <= 2 and turns(n, a, e) and turns(n, e, a))
    four = sum(1 for k, v in at.items() if len(v) >= 4 or len(v) + (k[1] in pins) >= 4)
    length = sum(abs(a[0] - e[0]) + abs(a[1] - e[1]) for _n, a, e in ws)
    detour = 0.0                                              # a net that wraps round something instead of going there
    for n, comps in b.cv.comps.items():
        mine = [(a, e) for m_, a, e in ws if m_ == n]
        for s in comps:
            seg = [(a, e) for a, e in mine if a in s]
            ends = [p for p in s if p in outs]
            stops = ends + [p for p in s if p in b.cv.named]
            if seg and stops:                                 # a lane that swings out past everything it serves
                for ax in (0, 1):
                    lo, hi = min(p[ax] for p in stops), max(p[ax] for p in stops)
                    detour += 14 * sum(1 for v in (lo - min(p[ax] for w_ in seg for p in w_),
                                                   max(p[ax] for w_ in seg for p in w_) - hi) if v >= 2)
            if seg and len(ends) > 1:
                xs, ys = [p[0] for p in ends], [p[1] for p in ends]
                run = sum(abs(a[0] - e[0]) + abs(a[1] - e[1]) for a, e in seg)
                detour += max(0, run - 1.5 * (max(xs) - min(xs) + max(ys) - min(ys)) - 4)
    x0, y0, x1, y1 = b.cv.extent()
    w, h = x1 - x0, y1 - y0
    b.terms = dict(cross=m.get("crossing", 0), bends=bends, jogs=jogs, four=four, length=length, detour=detour, w=w, h=h, rule=b.cv.rule)
    return (sum(1000 * m.get(k, 0) for k in BAD) + sum(40 * m.get(k, 0) for k in UGLY) + 13 * m.get("crossing", 0)
            + 6 * bends + 5 * jogs + 3 * four + .3 * length + .5 * detour + .2 * (w + h) + .5 * max(0, h - .9 * w) + 1.3 * b.cv.rule
            + 50 * sum(1 for x in b.log if "labelled" in x))


def layout(spec: dict, budget: float = 120.0, tries: int = 90, debug=False) -> Drawing:
    supply = {r for n in spec["nets"] for r, _p in n["nodes"]
              if (Drawing.is_ground(n["name"]) or Drawing.is_rail(n["name"])) and not re.match(r"^(J|P|CN)\d", r)}
    boxed = any(p["ref"] in supply and re.match(r"^(U|IC)", p["ref"]) for p in spec["parts"])
    try:
        d = Sheet(spec, synth=boxed)
    except Exception:  # noqa: BLE001 - no box symbol for this part: draw the library symbol
        d = Sheet(spec)
    c = Circuit(d)
    best, t0 = None, time.time()
    keys = {}
    hist = []
    for i in range(2 * tries):
        if i >= tries and best:
            break
        if best and (time.time() - t0 > budget or i - best[2] > 32):
            break
        jit = 0.0 if i == 0 else (1.2 if i % 3 == 0 else .5)
        air = 0 if best or i < 4 else min(4, 1 + (i - 4) // 6)             # nothing legal so far: open the sheet up
        bl = Builder(c, seed=i, jitter=jit, keys=keys if i % 2 else {}, air=air, plain=not best and i >= 30)
        try:
            cv = bl.run()
        except Exception as ex:
            if debug:
                raise
            hist.append(repr(ex))
            continue
        if cv is None:
            hist.append(bl.log)
            continue
        s = float(score(bl.drawing(d), bl))
        hist.append(round(s, 1))
        if best is None or s < best[0]:
            best = (s, bl, i)
            keys = {k: v for k, v in bl.prio.items()}
    if best is None:
        raise RuntimeError(f"no legal sheet: {hist}")
    out = best[1].drawing(d)
    out.log = best[1].log + (["last resort: every net drawn by name"] if best[1].plain else [])
    out.hist, out.score = hist, round(best[0], 1)
    return out


def main(argv):
    out = Path(argv[0])
    for f in argv[1:]:
        t = time.time()
        d = layout(load_spec(f))
        r = verify(d, out, Path(f).stem if f.endswith(".json") else f)
        print(f"{f}: netlist={r['netlist_ok']} erc={len(r['erc_errors'])} {r['metrics']['counts']} "
              f"wire={r['metrics']['wire_mm']} size={r['metrics']['size_mm']} {time.time() - t:.0f}s "
              f"n={len(d.hist)} log={d.log} {'' if r['netlist_ok'] else r['netlist_diff']}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
