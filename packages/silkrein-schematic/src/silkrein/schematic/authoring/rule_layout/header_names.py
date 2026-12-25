"""The name of a net at a numbered header pin, which says nothing by itself, and names that two
pins facing each other do not need."""

from __future__ import annotations

import itertools
import re

from .grid import CHAR_W, G, drawn_width
from .net_use import is_auto_name

_NUMBERED = re.compile(r"(?:Pin_?)?\w{0,2}\d*|~?", re.IGNORECASE)


_TELLING = 3  # so many letters of a pin name are a word of their own


def _norm(s):
    return re.sub(r"[^A-Z0-9+-]", "", str(s).upper())


def _tells(name, net):
    """Does the name of a chip pin already say the net's? ``R`` says nothing of ``CAN_RX``."""
    if len(name) < _TELLING:
        return bool(name) and name in re.split(r"[^A-Z0-9+-]+", net.upper())
    return name in _norm(net) or _norm(net) in name


def name_pins(d, m, scene):
    """Name the wire at every header pin whose signal nothing else on the sheet names."""
    for r in m.conn:
        for q in d.pins(r):
            n = q.net
            if (
                n is None
                or m.cls.get(n) != "S"
                or q.out[1]
                or not _NUMBERED.fullmatch(q.name or "")
                or is_auto_name(n)
                or any(k == n for k, *_ in d.labels)
                or any(n in ms for ms, *_ in d.buses)
            ):
                continue
            shown = [
                _norm(k.name)
                for o in m.dev
                if o != r and o not in m.conn
                for k in d.pins(o)
                if k.net == n
            ]
            if any(_tells(s, n) for s in shown):
                continue
            sg = q.out[0]
            run = [
                max((b[0] - q.at[0]) * sg for b in (a, c))
                for k, a, c in d.wires
                if k == n and a[1] == c[1] == q.at[1]
            ]
            free = int(max([0, *run]) / G - drawn_width(n) / G)
            sc, side = scene(d), "right" if sg > 0 else "left"
            at = [
                (round(q.at[0] + sg * i * G, 4), q.at[1]) for i in range(max(1, min(free, 8) + 1))
            ]
            spots = [(p, side, 0.5) for p in at]
            for k, a, c in d.wires:  # further on, where the wire has room for its name
                if (
                    k == n
                    and a[1] == c[1]
                    and abs(a[0] - c[0]) > drawn_width(n) + CHAR_W
                    and abs(a[0] - q.at[0]) + abs(a[1] - q.at[1]) < 24 * G
                ):
                    x = min(a[0], c[0]) + G
                    spots.append(((round(x, 4), a[1]), "right", 0.5))
            for p, sd, pad in [*spots, *[(p, side, 0) for p in at]]:
                bx = d.label_box(n, p, sd)
                if sc.clear((bx[0] - pad, bx[1], bx[2] + pad, bx[3])) and not d.on_bus(p):
                    d.label(n, p, sd)
                    break


def join_facing(d, named, scene):
    """Wire the pins of a net of ``named`` that look at each other over free ground: it got its
    name for the sake of its long way elsewhere. One name stays on the wire while other pieces of
    the net need it."""
    for net in sorted(named):
        right = sorted(lb for lb in d.labels if lb[0] == net and lb[2] == "right")
        left = sorted(lb for lb in d.labels if lb[0] == net and lb[2] == "left")
        for one, two in itertools.product(right, left):
            (x0, y0), (x1, y1) = one[1], two[1]
            if y0 == y1 and x0 < x1 and scene(d).free(net, one[1], two[1]):
                d.wire(net, one[1], two[1])
                d.labels.remove(two)
        if sum(lb[0] == net for lb in d.labels) == 1:
            d.labels = [lb for lb in d.labels if lb[0] != net]
