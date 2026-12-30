"""The surroundings of one part on a raster, for the escape set (#1054).

The raster lies in the frame of the part, so a part at any angle is read as one at none. Pads,
holes and drawn copper have their true shape at their true angle. The lines are about
:data:`STEP_MM` apart; :meth:`Window.fine` gives a small piece of it at a quarter of that.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from silkrein.core.analysis.pdn_parse import copper_layers_on

from ..placement_board import BoardPad, BoardPart, Rect
from .copper import Copper
from .region import FAR, edge_gap, inside
from .view import View

STEP_MM = 0.05
MARGIN_MM = 1.5
MAX_CELLS = 1_500_000
#: The fine raster has this many steps to one of the coarse.
FINER = 4


def turn(p, deg: float) -> tuple[float, float]:
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return p[0] * c - p[1] * s, p[0] * s + p[1] * c


@dataclass(frozen=True)
class Item:
    """Copper or a hole in the frame of the part. ``key`` is the same for all of one net."""

    key: object
    shape: Copper
    box: Rect
    upright: bool                       # ``box`` less the radius is the shape
    layers: tuple[str, ...] = ()        # empty: on every layer
    asks: float | None = None           # its own clearance, in place of the classes'
    clearance: float = 0.0              # its class's
    slot: bool = False                  # a hole that is not round and not plated

    @classmethod
    def at(cls, key, shape: Copper, deg: float, **more) -> Item:
        polys, r = [[turn(p, deg) for p in poly] for poly in shape[0]], shape[1]
        xs, ys = ([p[k] for poly in polys for p in poly] for k in (0, 1))
        box = min(xs), min(ys), max(xs), max(ys)
        upright = len(polys) == 1 and len(polys[0]) in (2, 4) and all(
            min(abs(p[0] - box[0]), abs(p[0] - box[2])) < 1e-6
            and min(abs(p[1] - box[1]), abs(p[1] - box[3])) < 1e-6 for p in polys[0])
        if upright and len(polys[0]) == 2:
            upright = min(box[2] - box[0], box[3] - box[1]) < 1e-6
        grown = box[0] - r, box[1] - r, box[2] + r, box[3] + r
        return cls(key, (polys, r), grown, upright, **more)


def _lines(lo: float, hi: float, h: float, centres: list[float], pitch: float) -> np.ndarray:
    """A line every ``h``, and one on each pad's centre and half a pitch to either side: the
    pads on two sides of a QFN need not lie on the lattice of those on the other two."""
    want = [c + k * pitch / 2 for c in centres for k in (-1, 0, 1)]
    every = np.sort(np.concatenate([np.arange(lo, hi, h), [w for w in want if lo < w < hi]]))
    return every[np.concatenate([[True], np.diff(every) > 1e-6])]


def _split(lines: np.ndarray) -> np.ndarray:
    at = np.arange((len(lines) - 1) * FINER + 1) / FINER
    return np.interp(at, np.arange(len(lines)), lines)


class Window:
    """The cells round a part, with the gap to the nearest copper and hole of each net."""

    def __init__(self, v: View, deg: float, lines, copper: list[Item], holes: list[Item],
                 reach: float) -> None:
        self.v, self.deg, (self.xs, self.ys) = v, deg, lines
        self.reach = reach
        near = (self.xs[0] - reach, self.ys[0] - reach, self.xs[-1] + reach, self.ys[-1] + reach)
        self.copper, self.holed = ([t for t in kind if t.box[0] < near[2] and t.box[2] > near[0]
                                    and t.box[1] < near[3] and t.box[3] > near[1]]
                                   for kind in (copper, holes))
        self.layer: dict = {}

    @classmethod
    def around(cls, v: View, part: BoardPart, pitch: float) -> Window:
        deg = part.rot
        lands = [Item.at(None, v.copper(p), deg).box for p in part.pads if p.layers]
        x0, y0 = (min(q[k] for q in lands) - MARGIN_MM for k in (0, 1))
        x1, y1 = (max(q[k] for q in lands) + MARGIN_MM for k in (2, 3))
        step = max(STEP_MM, ((x1 - x0) * (y1 - y0) / MAX_CELLS) ** 0.5)
        # The way between two pads can be exactly one track wide. An even number of steps to
        # the pitch, counted from a pad's centre, puts a cell on that line.
        h = pitch / (2 * math.ceil(pitch / step / 2)) if pitch > step else step
        mid = [((q[0] + q[2]) / 2, (q[1] + q[3]) / 2) for q in lands]
        x0, y0 = (c - math.ceil((c - o) / h) * h for c, o in zip(mid[0], (x0, y0), strict=True))
        lines = (_lines(x0, x1, h, [m[0] for m in mid], pitch),
                 _lines(y0, y1, h, [m[1] for m in mid], pitch))
        if len(lines[0]) * len(lines[1]) > 2 * MAX_CELLS:       # hundreds of pads in no order
            lines = _lines(x0, x1, step, [], 0.0), _lines(y0, y1, step, [], 0.0)
        sizes = [v.of(p.net) for p in part.pads if p.net] or [v.of("")]
        need = max(max(s["track_width"], s["via_diameter"]) / 2 for s in sizes)
        apart = max(s["via_drill"] for s in sizes) / 2 + v.floors["via_hole_to_hole"]
        rules = v.project["rules"]
        asks = max([s["clearance"] for s in sizes] + [v.widest_clearance, *(
            rules[k] for k in ("min_hole_clearance", "min_copper_edge_clearance"))])
        reach = max(need + asks, apart) + 0.1
        around = (math.hypot(x1 - x0, y1 - y0) / 2 + reach,
                  turn(((x0 + x1) / 2, (y0 + y1) / 2), -deg))
        return cls(v, deg, lines, *_items(v, deg, around), reach)

    def fine(self, box: Rect, margin: float) -> tuple[Window, int, int]:
        """The cells near ``box`` with :data:`FINER` steps to one, and where they begin."""
        i, j = ((max(0, int(np.searchsorted(a, lo - margin)) - 1),
                 min(len(a), int(np.searchsorted(a, hi + margin)) + 1))
                for a, lo, hi in ((self.ys, box[1], box[3]), (self.xs, box[0], box[2])))
        lines = _split(self.xs[slice(*j)]), _split(self.ys[slice(*i)])
        return Window(self.v, self.deg, lines, self.copper, self.holed, self.reach), i[0], j[0]

    def gap(self, item: Item) -> tuple[tuple[slice, slice], np.ndarray]:
        """The cells within reach of ``item``, and the space from each to it."""
        b, far = item.box, self.reach
        i0, i1 = np.searchsorted(self.ys, (b[1] - far, b[3] + far))
        j0, j1 = np.searchsorted(self.xs, (b[0] - far, b[2] + far))
        xs, ys, (polys, r) = self.xs[j0:j1], self.ys[i0:i1], item.shape
        if item.upright:
            dx = np.maximum(np.maximum(b[0] + r - xs, xs - b[2] + r), 0)[None, :]
            dy = np.maximum(np.maximum(b[1] + r - ys, ys - b[3] + r), 0)[:, None]
            out = np.hypot(dx, dy)
        else:
            out = np.full((len(ys), len(xs)), FAR)
            for poly in polys:
                out = np.minimum(out, np.where(inside([poly], xs, ys), 0,
                                               edge_gap([poly], xs, ys, far + r)))
        return (slice(i0, i1), slice(j0, j1)), np.maximum(out - r, 0)

    def _nearest(self, gaps):
        """``(least gap, whose it is, least gap to anybody else)`` over ``(key, where, gap)``."""
        shape = (len(self.ys), len(self.xs))
        first, second = np.full(shape, FAR), np.full(shape, FAR)
        owner, number = np.full(shape, -1), {}
        for key, at, g in gaps:
            k = number.setdefault(key, len(number))
            f, s, o = first[at], second[at], owner[at]
            same, closer = o == k, g < f
            second[at] = np.where(closer & ~same, f, np.where(~closer & ~same,
                                                              np.minimum(s, g), s))
            owner[at] = np.where(closer, k, o)
            first[at] = np.minimum(f, g)
        return first, owner, second, number

    def _others(self, name, net: str, gaps) -> np.ndarray:
        if name not in self.layer:
            self.layer[name] = self._nearest(gaps())
        first, owner, second, number = self.layer[name]
        return np.where(owner == number.get(net, -2), second, first)

    def foreign(self, side: str, net: str, clear: float | None = None) -> np.ndarray:
        """The gap to the nearest copper of another net on ``side``, ``*`` for every layer as a
        through via sees it. With ``clear`` it is less what that copper asks for above that: its
        own figure where it has one, else the larger of the two classes."""
        def gaps():
            least = self.v.project["rules"]["min_clearance"]
            for t in self.copper:
                if side == "*" or not t.layers or side in t.layers:
                    at, g = self.gap(t)
                    asks = max(t.asks, least) if t.asks else max(clear or 0.0, t.clearance)
                    yield t.key, at, g if clear is None else g - (asks - clear)
        return self._others(("copper", side, clear), net, gaps)

    def holes(self, net: str | None = None, clear: float | None = None) -> np.ndarray:
        """The gap from each cell to the nearest hole's wall; without the holes of ``net``. With
        ``clear`` it is less what a hole that is not plated asks for above that."""
        def gaps():
            for t in self.holed:
                at, g = self.gap(t)
                yield t.key, at, g if clear is None else g - max(0.0, (t.asks or 0.0) - clear)
        return self._others(("holes", clear), net, gaps)

    def lands(self, side: str, net: str) -> np.ndarray:
        """The gap from each cell to the nearest copper of ``net`` itself on ``side``."""
        out = np.full((len(self.ys), len(self.xs)), FAR)
        for t in self.copper:
            if t.key == net and (not t.layers or side in t.layers):
                at, g = self.gap(t)
                out[at] = np.minimum(out[at], g)
        return out

    def _frame(self, poly) -> list[tuple[float, float]]:
        return [turn(p, self.deg) for p in poly]

    def edge(self, need: float) -> np.ndarray:
        """Cells on the board and ``need`` away from its edge, its cutouts, and what else KiCad
        takes for board edge: each slot that is not plated, and :attr:`View.edge_lines`."""
        if "edge" not in self.layer:
            x0, y0, x1, y1 = self.v.box
            outer = self.v.placed.outline_polygon or [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            on = inside([self._frame(outer)], self.xs, self.ys)
            gap = edge_gap([self._frame(outer)], self.xs, self.ys, self.reach)
            for hole in map(self._frame, self.v.placed.cutouts):
                on &= ~inside([hole], self.xs, self.ys)
                gap = np.minimum(gap, edge_gap([hole], self.xs, self.ys, self.reach))
            far = self.reach
            lines = [ln for ln in map(self._frame, self.v.edge_lines)
                     if min(p[0] for p in ln) < self.xs[-1] + far
                     and max(p[0] for p in ln) > self.xs[0] - far
                     and min(p[1] for p in ln) < self.ys[-1] + far
                     and max(p[1] for p in ln) > self.ys[0] - far]
            if lines:
                gap = np.minimum(gap, edge_gap(lines, self.xs, self.ys, far))
            for t in self.holed:
                if t.slot:
                    at, g = self.gap(t)
                    gap[at] = np.minimum(gap[at], g)
            self.layer["edge"] = np.where(on, gap, -1.0)
        return self.layer["edge"] >= need - 1e-6

    def barred(self, what: str, side: str, reach: float) -> np.ndarray:
        """Cells where copper of half width ``reach`` meets a rule area that bars ``what``."""
        if (what, side, reach) in self.layer:
            return self.layer[what, side, reach]
        out = np.zeros((len(self.ys), len(self.xs)), bool)
        for k in self.v.placed.keepouts:
            on = copper_layers_on(k.layers, self.v.placed.copper_layers)
            if what in k.bars and (on if side == "*" else side in on):
                shape = [self._frame(p) for p in self.v.shape(k)]
                out |= (inside(shape, self.xs, self.ys)
                        | (edge_gap(shape, self.xs, self.ys, self.reach) < reach - 1e-6))
        self.layer[what, side, reach] = out
        return out

    def on(self, pad: BoardPad) -> list[tuple[int, int]]:
        """The cells on the copper of ``pad``."""
        (i, j), g = self.gap(Item.at(None, self.v.copper(pad), self.deg))
        return [(int(a) + i.start, int(b) + j.start) for a, b in zip(*np.nonzero(g <= 0),
                                                                     strict=True)]


def _items(v: View, deg: float, around: tuple[float, tuple]) -> tuple[list[Item], list[Item]]:
    """``(copper, holes)`` within ``around``, a radius and a centre on the board."""
    far, (cx, cy) = around
    copper, holes = [], []
    for k, pad in enumerate(v.placed.pads):
        q = pad.rect
        if q[0] > cx + far or q[2] < cx - far or q[1] > cy + far or q[3] < cy - far:
            continue
        key = pad.net or k
        if pad.layers and not v.is_bare_hole(pad):
            copper.append(Item.at(key, v.copper(pad), deg,
                                  layers=() if pad.through else tuple(pad.layers),
                                  asks=pad.own_clearance_mm,
                                  clearance=v.of(pad.net)["clearance"]))
        if pad.drill_mm:
            holes.append(Item.at(key, v.hole(pad), deg, slot=v.is_open_slot(pad),
                                 asks=pad.own_clearance_mm if pad.kind == "np_thru_hole"
                                 else None))
    copper += [Item.at(net or f"drawn {k}", shape, deg, layers=layers,
                       clearance=v.of(net)["clearance"] if net else 0.0)
               for k, (net, layers, shape) in enumerate(v.drawn)]
    return copper, holes
