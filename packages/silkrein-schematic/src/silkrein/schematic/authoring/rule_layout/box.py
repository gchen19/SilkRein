"""The box drawn for a chip: its pins by side, its outline, and its symbol as library text."""

from __future__ import annotations

import math
import re
from collections import defaultdict

from silkrein.core import sexpr

from .grid import G, drawn_width
from .net_use import is_auto_name

FAMILY = re.compile(r"(.*?)(\d+)(\D*)")  # D0 D1 D2 ...
_CROSS = 0.635  # half of the cross at an open pin
_FONT = "(effects (font (size 1.27 1.27)))"


def box_id(value, ref):
    """The library name of the box of one part."""
    return "rule_layout:" + re.sub(r"[^A-Za-z0-9_.+-]", "_", f"{value or 'IC'}_{ref}")


class BoxPlan:
    """Role-sided box for an IC the catalog can only draw as a one-sided connector strip."""

    def __init__(self, ref, value, pads, left, right, top, bottom, gaps=None, names=None,
                 types=None):  # fmt: skip
        self.ref, self.value, self.pads, self.names = ref, value, pads, names or {}
        self.types = types or {}  # pad -> KiCad's electrical type, where a symbol or the spec says
        self.side = {
            "L": list(left),
            "R": list(right),
            "U": list(top),
            "D": list(bottom),
        }  # (pad, net)
        self.gaps = dict(gaps or {})  # (side, i) -> extra rows

    def changed(self, side, row):
        """The same box with the pins of one side in another order, evenly spaced."""
        rows = {**self.side, side: row}
        return BoxPlan(self.ref, self.value, self.pads, *(rows[s] for s in "LRUD"), {}, self.names,
                       self.types)  # fmt: skip

    def spaced(self, gaps):
        """The same box with other gaps between some pins."""
        rows = (self.side[s] for s in "LRUD")
        gaps = {**self.gaps, **gaps}
        return BoxPlan(self.ref, self.value, self.pads, *rows, gaps, self.names, self.types)

    def name(self, pad, net):
        """The function name shown inside the box: the real pin name when it is known, else the
        net. An open pin nobody names shows its number only, and so does one on a net that nobody
        named."""
        return self.names.get(pad) or ("" if is_auto_name(net) else net or "")

    def hidden(self):
        """The open pads without a name: in the symbol, so that the board keeps them, unseen."""
        drawn = {p for side in self.side.values() for p, _n in side}
        return tuple(p for p in self.pads if p not in drawn)

    def key(self):
        """Equal for two boxes that look the same."""
        return (tuple((s, tuple(self.side[s])) for s in "LRUD"), tuple(sorted(self.gaps.items())))

    def _rows(self, s):
        out, y = [], 0
        for i in range(len(self.side[s])):
            y += (2 + self.gaps.get((s, i), 0)) if i else 0
            out.append(y)
        return out

    def _cols(self, s):
        """x of the top / bottom pins: 2 apart inside one net, 4 between nets, centred on the
        box."""
        k, x, out = self.side[s], 0, []
        for i, (_p, n) in enumerate(k):
            x += (2 if n and n == k[i - 1][1] else 4) if i else 0
            out.append(x)
        return [v - x // 2 for v in out]

    def lead(self):
        """Length of the pins, in grid units: two, and more where a pin number is too long to
        stand between the outline and the cross of an open pin."""
        pads = [p for side in self.side.values() for p, _n in side if len(p) > 2]
        return max([2, *(math.ceil((drawn_width(p) + _CROSS) / G) for p in pads)])

    def geometry(self):
        """(pins, body): pins = [(pad, net, (x, y), out)] in grid units, Y down, origin at the
        body centre."""
        lead = self.lead()
        rl, rr = self._rows("L"), self._rows("R")
        h = max([0, *rl[-1:], *rr[-1:]])
        nt, nb = len(self.side["U"]), len(self.side["D"])
        ct, cb = self._cols("U"), self._cols("D")
        a, b = (max([len(self.name(*q)) for q in self.side[k]], default=0) * 0.95 + 1 for k in "LR")
        span = max([0, *map(abs, ct + cb)])
        mid = span + 1.2 if nt or nb else 1  # the rail names stand in a clear centre strip
        wl, wr = (math.ceil(max(4 if nt or nb else 5, v + mid, span + 3)) for v in (a, b))
        lt, lb = (max([len(self.name(*q)) for q in self.side[k]], default=0) * 0.95 for k in "UD")
        hh = max(4, h / 2 + 2 + (1 if nt else 0) + (1 if nb else 0), (lt + lb) / 2 + 1.6)
        hh = math.ceil(hh)
        top = -int(h // 2) + (1 if nt and not nb else 0) - (1 if nb and not nt else 0)
        pins = [
            (p, n, (-wl - lead, top + y), (-1, 0))
            for (p, n), y in zip(self.side["L"], rl, strict=False)
        ]
        pins += [
            (p, n, (wr + lead, top + y), (1, 0))
            for (p, n), y in zip(self.side["R"], rr, strict=False)
        ]
        pins += [
            (p, n, (x, -hh - lead), (0, -1)) for x, (p, n) in zip(ct, self.side["U"], strict=False)
        ]
        pins += [
            (p, n, (x, hh + lead), (0, 1)) for x, (p, n) in zip(cb, self.side["D"], strict=False)
        ]
        return pins, (-wl, -hh, wr, hh)

    def block(self, lib_id):
        """The symbol as library text."""
        pins, (x0, y0, x1, y1) = self.geometry()
        name = sexpr.escape(lib_id.split(":", 1)[1])
        way = {(-1, 0): 0, (1, 0): 180, (0, -1): 270, (0, 1): 90}

        def mm(v):
            return round(v * G, 2)

        def field(kind, text, hide=""):
            at = f"(at 0 {mm(-y0) + 2.54} 0)"
            head = f'\t\t(property "{sexpr.escape(kind)}" "{sexpr.escape(text)}"'
            return f"{head} {at} {hide}{_FONT})"

        def pin(kind, at, name, pad, hide=""):
            return (
                f"\t\t\t(pin {kind} line {at}{hide}\n"
                f'\t\t\t\t(name "{sexpr.escape(name)}" {_FONT})\n'
                f'\t\t\t\t(number "{sexpr.escape(pad)}" {_FONT}))'
            )

        return "\n".join(
            [
                f'\t(symbol "{sexpr.escape(lib_id)}"\n\t\t(pin_names (offset 1.016))',
                "\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n\t\t(on_board yes)",
                field("Reference", "U"),
                field("Value", self.value),
                *(field(k, "", "(hide yes) ") for k in ("Footprint", "Datasheet", "Description")),
                (
                    f'\t\t(symbol "{name}_0_1"\n\t\t\t(rectangle (start {mm(x0)} {mm(-y0)}) '
                    f"(end {mm(x1)} {mm(-y1)})\n"
                    "\t\t\t\t(stroke (width 0.254) (type default)) (fill (type background))))"
                ),
                f'\t\t(symbol "{name}_1_1"',
                *(
                    pin(
                        self.types.get(p, "passive"),
                        f"(at {mm(x)} {mm(-y)} {way[o]}) (length {mm(self.lead())})",
                        self.name(p, n),
                        p,
                    )
                    for p, n, (x, y), o in pins
                ),
                *(
                    pin("no_connect", "(at 0 0 0) (length 0)", "NC", p, " (hide yes)")
                    for p in self.hidden()
                ),
                "\t\t)\n\t)",
            ]
        )


def in_order(row):
    """The same pins with D0 D1 D2 ... sorted among the places they hold."""
    fam = defaultdict(list)
    for i, (_p, n) in enumerate(row):
        if n and (q := FAMILY.fullmatch(n)):
            fam[q[1], q[3]].append((int(q[2]), i))
    out = list(row)
    for v in fam.values():
        if len(v) > 2:
            for i, (_k, a) in zip(sorted(i for _k, i in v), sorted(v), strict=True):
                out[i] = row[a]
    return out
