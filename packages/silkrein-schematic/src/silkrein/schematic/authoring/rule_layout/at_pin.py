"""A small group stands at the pin it serves: a button with its capacitor and its pull-up near the
reset pin, not at the end of a long branch far above the chip."""

from __future__ import annotations

import math
from collections import defaultdict

FAR = 3.0  # grid rows between the row of a pin and what hangs on its wire
_PRICE = 40.0


def pin_groups(sv):
    """``[AtPin]`` for each signal that ends at a side pin of one chip and has parts hanging on
    it, none of them on a header's wire or in a loop. A crystal comes first: a lone part
    on its side of the chip stays where it leaves the crystal at its pins."""
    m, inside, hung = sv.m, set(sv.names), defaultdict(list)
    for n in sv.names:
        nd = m.nodes[n]
        for k in {nd.nets[0], nd.nets[-1]} if nd.kind == "V" else ():
            if m.c(k) == "S":
                hung[k].append(n)
    clocks = {(r, side) for n in sv.names if m.nodes[n].kind == "O"
              for k in m.nodes[n].nets for r, side, _t in m.lr.get(k, ())}  # fmt: skip
    out = []
    for net, nodes in sorted(hung.items()):
        ends = sorted({(r, side) for r, side, _t in m.lr[net] if r in inside and not m.is_q(r)})
        chips = [e for e in ends if e[0] not in m.conn]
        if not len(chips) == len(ends) == 1 or net in sv.tapped or net in m.loops:
            continue
        if len(nodes) > 1 or chips[0] not in clocks:
            out.append(AtPin(net, sorted(nodes), *chips[0]))
    return out


class AtPin:
    """The wish that the parts on one signal stand near the row of its pin."""

    def __init__(self, net, nodes, chip, side):
        self.net, self.nodes, self.chip, self.left = net, nodes, chip, side in ("L", -1)

    def worth(self, _m, _s):
        return math.inf

    def miss(self, _m, s):
        """How many of the parts hang far from the pin; 0 when none does."""
        rows, pin = {}, None
        for i, k in enumerate(s.key):
            for n, _side, _dx, dy in s.els[i].ports if k[0] in {*self.nodes, self.chip} else ():
                if n == self.net and k[0] == self.chip:
                    pin = s.y[i] + dy
                elif n == self.net:
                    rows[k[0]] = s.y[i] + dy
        return 0 if pin is None else sum(abs(y - pin) > FAR for y in rows.values())

    def price(self, m, s):
        return _PRICE * self.miss(m, s)

    def starts(self, _m, lay, opt):
        """The parts in columns of their own beside the chip, right at it or beyond all else."""
        way = -1 if self.left else 1
        how = {n: {k: v for k, v in o.items() if n not in self.nodes or k != "loose"}
               for n, o in opt.items()}  # fmt: skip
        side = [v for n, v in lay.items() if n not in self.nodes and (v - lay[self.chip]) * way > 0]
        for base, step in ((lay[self.chip], 0.1), (max(side, key=lambda v: v * way), 1.0)) \
                if side else ((lay[self.chip], 1.0),):  # fmt: skip
            for row in (self.nodes, self.nodes[::-1]):
                yield {**lay, **{n: base + way * step * i for i, n in enumerate(row, 1)}}, how
