"""The pieces the solver moves: an element with its extents and ports, the nodes they belong to,
and the poses of a two-pin part."""

from __future__ import annotations

import math

from .grid import G, text_width

CLR = 1.0  # free rows between unrelated things
LANE = 2.0  # pitch of parallel wires
RAIL_H = 3.6  # height of a rail glyph with its name
GND_H = 2.0  # height of a ground glyph


def _stub_text(n):
    return math.ceil(text_width(n))


class Element:
    """One thing in one layer: a part, a tap row ("foot"), a passing wire. Origin row = y of the
    element."""

    __slots__ = (
        "cols",
        "dn",
        "draw",
        "dummy",
        "gnd",
        "name",
        "net",
        "node",
        "ports",
        "row",
        "sup",
        "tap",
        "up",
        "xl",
        "xr",
    )

    def __init__(
        self, up=0.0, dn=0.0, xl=0.0, xr=0.0, ports=(), draw=None, row=False, net=None, dummy=False
    ):
        self.up, self.dn, self.xl, self.xr, self.ports = up, dn, xl, xr, list(ports)
        self.draw, self.row, self.net, self.node, self.dummy = draw, row, net, None, dummy
        self.tap = {}  # {(bus, port dy, side of the port): net} where the port joins a bus
        self.name = None  # (x0, x1, y0, y1) of a name that sticks out beyond xl and xr
        self.cols = None  # [(x0, x1)] of the parts of a row of parts; None = the whole width
        self.gnd, self.sup = (
            [],
            [],
        )  # where a ground (dx, dy) / supply (net, dx, dy) glyph sits: ends of a rail lead


class Built:
    """Elements of one node, top to bottom, and the vertical wires (links) that tie them."""

    def __init__(self):
        self.el, self.links = [], []  # links: (i, j, dx, dyi, dyj, net, minsep)


class Node:
    """A part or string the search moves as one. ``kind``: ``D`` a many-pin part, ``V`` a hanging
    string, ``S`` a part lying in the signal path, ``O`` a crystal with its
    capacitors, ``T`` the open end of a net."""

    def __init__(self, name, kind, **kw):
        self.name, self.kind = name, kind
        self.__dict__.update(kw)

    def __repr__(self):
        return f"<{self.kind} {self.name}>"


class TwoPin:
    """Two-pin part poses: pin half length, body box, for the first net up (vertical) or left
    (horizontal)."""

    def __init__(self, d, ref):
        self.d, self.ref, self.cache = d, ref, {}
        self.value = d.parts[ref].value
        self.pins = [q.num for q in d.pins(ref)]
        self.nets = [d.net_of.get((ref, n)) for n in self.pins]

    def pose(self, first_pin, vertical):
        """``(rotation, centre, half length, body box)`` with ``first_pin`` up or left."""
        k = (first_pin, vertical)
        if k not in self.cache:
            want = (0, -1) if vertical else (-1, 0)
            for rot in (0, 90, 180, 270):
                self.d.place(self.ref, (0, 0), rot)
                q = {p.num: p for p in self.d.pins(self.ref)}
                a, b = q[first_pin], next(p for n, p in q.items() if n != first_pin)
                if a.out == want:
                    break
            bx = [v / G for v in self.d.body(self.ref)]
            cx, cy = (a.at[0] + b.at[0]) / 2 / G, (a.at[1] + b.at[1]) / 2 / G
            half = (abs(a.at[1] - b.at[1]) if vertical else abs(a.at[0] - b.at[0])) / 2 / G
            self.cache[k] = (rot, (cx, cy), half, (bx[0] - cx, bx[1] - cy, bx[2] - cx, bx[3] - cy))
        return self.cache[k]
