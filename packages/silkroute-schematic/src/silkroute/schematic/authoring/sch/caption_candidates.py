"""Where the captions of ONE part could stand, and what each place costs.

The proposing half of the caption pass (:mod:`.caption_place`):

* standing two-pin part — both lines beside it (right, else left), left-aligned and
  centred on the body;
* lying two-pin part — reference above, value below, centred (else both above or below);
* transistor and the like — beside it, on the side without a pin;
* chip — both lines above the top-left corner of the body (else along the top, else below);
* no room for that — the corner between body and lead, one line, or (last) one line read
  upwards;
* no room for that either (a long value among other parts) — each caption on its own.

Never over anything while a free place exists. But a reference that stands far from its part
and nearer to another one names the wrong part (:meth:`Field.lost`), which is worse than one
that touches a line: such a place is only taken when there is no other.

Costs are in arbitrary units of "how much worse this reads"; the numbers come from the
prototype a blind comparison preferred 19 to 0 (``experiments/rule_layout/retext.py``).
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from .caption_ink import BoxIndex, Ink, SegIndex, box_dist, center, gaps, hull, in_ring, nearest
from .caption_sheet import PITCH, Part

GAP = 0.95                   # wanted ink-to-body gap, mm
HARD = 0.22                  # ink closer than this to foreign ink counts as touching
SOFT = 0.75                  # wanted clearance to foreign ink
WORD = 1.7                   # wanted gap to other text on the same line: two words, not one
FAR = 1e3                    # cost of an illegal choice: never taken while a legal one exists

_PER_STYLE = 14              # legal places kept of each arrangement
_KEEP = 90                   # and of all of them together
_MARGIN = 9                  # stop once the arrangement alone costs this much more than the best
_OTHER = 6.0                 # a part farther than this from a caption is not taken for its owner
_STRAY = 2.0                 # up to this far nobody asks what else is near a caption
_LOST = (3.5, 8.0)           # past the first it must not be nearer to another part, past the
                             # second it belongs to nobody

_GRID = 0.635                # raster of the places tried for a caption on its own
_STEPS = [i * 0.3175 for i in range(-20, 21)]
_REACH = [0, -0.35, 0.4, 0.8, 1.4, 2.2, 3.2, 4.4, 6.0]
#: Arrangements whose captions stand apart on purpose, each answerable to the body.
_APART = ("around", "swapped", "flank", "split", "apart")


@dataclass
class Cand:
    """One arrangement of a part's captions."""
    puts: list[tuple]        # per caption: (x, y, drawn justification)
    boxes: list[tuple]       # per caption: ink box on the sheet
    cost: float
    style: str
    touch: int = 0           # foreign things it lies on


def _span(a: float, b: float, step: float) -> list[float]:
    return [a + i * step for i in range(max(0, math.ceil((b - a) / step)))]


def _stack(p: Part, x: float, y: float, just: str, one_line: bool = False) -> list[tuple]:
    """Every caption of ``p``, reference first; (x, y) is the middle of the caption block at
    its aligned edge."""
    n = len(p.caps)
    if one_line and n == 2:
        adv = _advances(p)
        x0 = {"left": x, "right": x - sum(adv) - 1.0}.get(just, x - (sum(adv) + 1.0) / 2)
        return [(x0, y, "left"), (x0 + adv[0] + 1.0, y, "left")]
    return [(x, y + (i - (n - 1) / 2) * PITCH, just) for i in range(n)]


def _advances(p: Part) -> list[float]:
    return [c.ink["left"][2] - c.ink["right"][2] for c in p.caps]


def _edge(p: Part, just: str) -> float:
    """Blank between a caption's anchor and its first ink, so that a gap is measured from ink."""
    return min(abs(c.ink[just][0 if just == "left" else 2]) for c in p.caps)


_Raw = Iterator[tuple[list[tuple], float, str]]


def _beside(p: Part) -> _Raw:
    x0, y0, x1, y1 = p.box
    cy, two = (y0 + y1) / 2, len(p.caps) == 2
    for just, sx, base in (("left", 1, 0.0), ("right", -1, 0.8)):
        for g in _REACH:
            x = (x1 if sx > 0 else x0) + sx * (GAP + g - _edge(p, just))
            for dy in _STEPS:
                c = base + 0.8 * abs(g) + 0.5 * abs(dy)
                yield _stack(p, x, cy + dy, just), c, "side" + just
                if two:
                    yield _stack(p, x, cy + dy, just, True), c + 2.4, "line" + just
    if two:
        for g in _REACH[:4]:
            for dy in _STEPS[::2]:
                a = (x0 - GAP - g + _edge(p, "right"), cy + dy, "right")
                b = (x1 + GAP + g - _edge(p, "left"), cy + dy, "left")
                yield [a, b], 2.6 + 0.8 * abs(g) + 0.5 * abs(dy), "flank"


def _by_lead(p: Part) -> _Raw:
    """In the corner between a standing part's body and its lead, then read upwards."""
    x0, y0, x1, y1 = p.box
    cy, half = (y0 + y1) / 2, _half(p)
    lead = p.pins[0][0][0]
    for just, sx in (("left", 1), ("right", -1)):
        left = 0.3 if sx < 0 else 0
        for g in _REACH[2:6]:
            x = lead + sx * (0.2 + g - _edge(p, just))
            for dy in _span(0, 3.9, 0.3175):
                for y in (y1 + GAP + half + dy, y0 - GAP - half - dy):
                    yield (_stack(p, x, y, just), 2.4 + 0.8 * abs(g - 0.4) + 0.5 * dy + left,
                           "lead" + just)
    adv = _advances(p)
    ln = sum(adv) + len(p.caps) - 1.0
    for sx in (1, -1):              # one line read upwards, for a gap too narrow for level text
        left = 0.3 if sx < 0 else 0
        for g in (0, -0.35, -0.55, 0.4, 0.8):
            x = (x1 if sx > 0 else x0) + sx * (GAP + g + 0.62)
            for dy in _STEPS:
                y, puts = cy + dy + ln / 2, []
                for a in adv:
                    puts.append((x, y - a / 2, "upright"))
                    y -= a + 1.0
                yield puts, 4.6 + 0.8 * abs(g) + 0.35 * abs(dy) + left, "upline"


def _above_below(p: Part) -> _Raw:
    x0, y0, x1, y1 = p.box
    cx, half, two = (x0 + x1) / 2, _half(p), len(p.caps) == 2
    for dx in _STEPS[::2]:
        for g in _REACH:
            c = 0.4 * abs(dx) + 0.8 * abs(g)
            up, dn = y0 - GAP - g, y1 + GAP + g
            if two:
                for g2 in _REACH[:6]:
                    low = y1 + GAP + g2 + 0.68
                    yield ([(cx + dx, up - 0.6, "center"), (cx + dx, low, "center")],
                           c + 0.8 * abs(g2), "around")
                yield ([(cx + dx, dn + 0.68, "center"), (cx + dx, up - 0.6, "center")],
                       c + 3.0, "swapped")
                yield _stack(p, cx + dx, up - 0.6, "center", True), c + 2.2, "lineup"
                yield _stack(p, cx + dx, dn + 0.68, "center", True), c + 2.6, "linedown"
            yield _stack(p, cx + dx, up - half + 0.06, "center"), c + 1.3, "up"
            yield _stack(p, cx + dx, dn + half + 0.02, "center"), c + 1.7, "down"


def _corners(p: Part) -> _Raw:
    x0, y0, x1, y1 = p.box
    cy, half, n = (y0 + y1) / 2, _half(p), len(p.caps)
    off = 0.0 if p.kind == "chip" else 1.6
    reach = _REACH if len(p.segs) < 4 else [*_REACH, -0.7, -1.0, -1.5, -2.0, -2.5, -3.0]
    span = _top_span(p)
    for one in ((False, True) if n == 2 else (False,)):
        h = 0.66 if one else half
        for sgn, base in ((-1, 0.0), (1, 1.4)):
            for g in reach:
                y = (y0 if sgn < 0 else y1) + sgn * (GAP + g + h)
                c0 = off + base + (1.5 if one else 0) + 0.7 * abs(g)
                for dx in span:           # left edge of the text against the left edge of the body
                    yield (_stack(p, x0 + dx - _edge(p, "left"), y, "left", one),
                           c0 + (0.12 if dx > 0 else 0.35) * abs(dx), f"corner{sgn}{int(one)}")
                yield (_stack(p, x1 + _edge(p, "right"), y, "right", one), c0 + 1.0,
                       f"rcorner{sgn}{int(one)}")
    for just, sx in (("left", 1), ("right", -1)):
        for g in _REACH:
            x = (x1 if sx > 0 else x0) + sx * (GAP + g - _edge(p, just))
            for dy in _span(-(y1 - y0) / 2, (y1 - y0) / 2 + 0.1, 0.635):
                yield (_stack(p, x, cy + dy, just),
                       off + 2.4 + 0.8 * abs(g) + 0.05 * abs(dy + (y1 - y0) / 2), "side" + just)


def _chip_only(p: Part) -> _Raw:
    x0, y0, x1, y1 = p.box
    cy, n = (y0 + y1) / 2, len(p.caps)
    for sx in (1, -1):              # a long name in a narrow margin: read upwards along the body
        for g in _REACH[:5]:
            w = GAP + g + 0.66
            xs = [(x1 + w if sx > 0 else x0 - w - (n - 1) * PITCH) + i * PITCH for i in range(n)]
            for dy in _span(-(y1 - y0) / 2, (y1 - y0) / 2 + 0.1, 1.27):
                yield ([(x, cy + dy, "upright") for x in xs],
                       4.4 + 0.8 * abs(g) + 0.03 * abs(dy), "upright")
    if n == 2:                      # reference at the top corner, value on its own below the body
        for g in _REACH:
            ref = (x0 - _edge(p, "left"), y0 - GAP - g - 0.6, "left")
            for g2 in _REACH[:6]:
                for dx in _top_span(p):
                    yield ([ref, (x0 + dx - _edge(p, "left"), y1 + GAP + g2 + 0.68, "left")],
                           2.6 + 0.7 * (abs(g) + abs(g2)) + (0.12 if dx > 0 else 0.35) * abs(dx),
                           "split")


def _anywhere(p: Part) -> _Raw:
    """Last resort: any free place near the part."""
    x0, y0, x1, y1 = p.box
    for x in _span(x0 - 11, x1 + 11, 0.635):
        for y in _span(y0 - 11, y1 + 11, 0.635):
            yield (_stack(p, x, y, "right" if x < x0 else "left"),
                   5.0 + 0.9 * box_dist((x, y, x, y), p.box), "far")


def _half(p: Part) -> float:
    """Half the ink height of the caption stack."""
    return (len(p.caps) - 1) / 2 * PITCH + 0.66


def _top_span(p: Part) -> list[float]:
    return _span(-3.81, max(p.box[2] - p.box[0], 5.08) + 5.1, 0.635)


def raw_candidates(p: Part) -> _Raw:
    """``(puts, cost of the arrangement itself, style)``."""
    if p.kind in ("standing", "beside"):
        yield from _beside(p)
    if p.kind == "standing":
        yield from _by_lead(p)
    if p.kind == "lying":
        yield from _above_below(p)
    if p.kind in ("chip", "beside"):
        yield from _corners(p)
    if p.kind == "chip":
        yield from _chip_only(p)
    yield from _anywhere(p)


def body_dist(p: Part, box) -> float:
    """Distance from an ink box to the drawn body; 0 when it stands inside."""
    c = center(box)
    if any(in_ring(c, r) for r in p.rings):
        return 0.0
    return max(nearest(box, p.segs) - 0.127, 0.0)


@dataclass
class _Look:
    """What one ink box meets: :meth:`Field.look` fills it in once per place."""
    clear: float             # distance to the nearest foreign stroke, at most SOFT
    words: float             # cost of other text standing close
    own: float               # distance to its own body
    other: float             # distance to the nearest other part's body, at most _OTHER
    cut: bool | None = None  # foreign ink between caption and body (looked up when asked)


class Field:
    """The fixed ink of one sheet as seen by one part."""

    def __init__(self, ink: Ink, index: SegIndex, p: Part, parts: list[Part], frames: list[tuple]):
        x0, y0, x1, y1 = p.box
        self.p, self.index = p, index
        self.own = frozenset(
            i for i in index.near(p.box, 0.2)
            if all(x0 - .2 < x < x1 + .2 and y0 - .2 < y < y1 + .2
                   for x, y in (index.segs[i][:2], index.segs[i][2:4])))
        around = (x0 - 60, y0 - 60, x1 + 60, y1 + 60)
        self.texts = BoxIndex(b for _t, b in ink.texts if max(gaps(b, around)) < 0)
        self.rings = [r for r in ink.rings if max(gaps(r[0], around)) < 0]
        self.others = [q for q in parts if q is not p]
        self.bodies = BoxIndex(q.box for q in self.others)
        self.astray: dict[tuple, bool] = {}
        mid = center(p.box)
        self.home = [f for f in frames if f[0] < mid[0] < f[2] and f[1] < mid[1] < f[3]]
        if max(gaps(p.box, ink.page)) < 0:                # also for a body across the border
            self.home.append(ink.page)
        self.free: dict[tuple, bool] = {}
        self.seen: dict[tuple, _Look] = {}

    # -- lying on something ----------------------------------------------------
    def _outside_home(self, box) -> int:
        return sum(not (f[0] < box[0] and f[1] < box[1] and f[2] > box[2] and f[3] > box[3])
                   for f in self.home)

    def _in_rings(self, box) -> int:
        c = center(box)
        return sum(b[0] <= c[0] <= b[2] and b[1] <= c[1] <= b[3] and in_ring(c, r)
                   for b, r in self.rings)

    def touches(self, box) -> int:
        """Number of foreign things the ink box lies on (own body included)."""
        return (self.index.count(box, HARD)
                + sum(max(gaps(box, b)) < HARD for b in self._texts(box, HARD))
                + self._in_rings(box) + self._outside_home(box))

    def _texts(self, box, pad: float) -> list[tuple]:
        return [self.texts.boxes[i] for i in self.texts.near(box, pad)]

    def is_free(self, key: tuple, box) -> bool:
        """``touches(box) == 0``, once per place."""
        hit = self.free.get(key)
        if hit is None:
            hit = self.free[key] = not (
                any(max(gaps(box, b)) < HARD for b in self._texts(box, HARD))
                or self.index.distance(box, HARD) < HARD
                or self._in_rings(box) or self._outside_home(box))
        return hit

    # -- how a free place reads ------------------------------------------------
    def look(self, key: tuple, box) -> _Look:
        seen = self.seen.get(key)
        if seen is None:
            seen = self.seen[key] = _Look(
                self.index.distance(box, SOFT, self.own), self._words(box), body_dist(self.p, box),
                self._other(box))
        return seen

    def _other(self, box) -> float:
        best = _OTHER
        for i in self.bodies.near(box, _OTHER):
            if box_dist(self.bodies.boxes[i], box) < best:
                best = min(best, body_dist(self.others[i], box))
        return best

    def lost(self, key: tuple, box) -> bool:
        """Would a caption here be taken for another part's, or for nobody's?"""
        hit = self.astray.get(key)
        if hit is None:
            own, (near, far) = body_dist(self.p, box), _LOST
            hit = self.astray[key] = own > near and (own > far or bool(self.nearer_part([box])))
        return hit

    def nearer_part(self, boxes) -> str | None:
        """The other part these captions, none of them close to their own, stand nearer to."""
        own = min(body_dist(self.p, b) for b in boxes)
        if own <= _STRAY:
            return None
        near = [(body_dist(self.others[i], b), self.others[i].ref)
                for b in boxes for i in self.bodies.near(b, own)]
        dist, ref = min(near, default=(own, ""))
        return ref if dist < own else None

    def _words(self, box) -> float:
        cost = 0.0
        for o in self._texts(box, WORD):
            gx, gy = gaps(box, o)
            if gy < 0.1:
                cost += 1.5 * max(0.0, WORD - gx) / WORD
            elif gx < 0.1:
                cost += 1.2 * max(0.0, 0.7 - gy) / 0.7
        return cost

    def _cut(self, look: _Look, b) -> bool:
        if look.cut is None:
            look.cut = self._is_cut(b)
        return look.cut

    def _is_cut(self, b) -> bool:
        """Does foreign ink cross the straight way from the caption to the body?"""
        x0, y0, x1, y1 = self.p.box
        ox, oy = (max(b[0], x0), min(b[2], x1)), (max(b[1], y0), min(b[3], y1))
        mx, my = sum(ox) / 2, sum(oy) / 2
        gx = (min(b[2], x1), max(b[0], x0)) if ox[0] > ox[1] else (mx - .1, mx + .1)
        gy = (min(b[3], y1), max(b[1], y0)) if oy[0] > oy[1] else (my - .1, my + .1)
        lane = (gx[0], gy[0], gx[1], gy[1])
        if lane[2] - lane[0] < 0.05 or lane[3] - lane[1] < 0.05:
            return False
        return (self.index.distance(lane, 1e-6, self.own) <= 0
                or any(max(gaps(lane, t)) < 0 for t in self._texts(lane, 0.0)))

    def _confusion(self, looks: list[_Look], own: float) -> float:
        """How easily the captions read as another part's."""
        if not self.others:
            return 0.0
        ratio = min(k.other for k in looks) / max(own, 0.8)
        return 5.0 if ratio < 1 else 2.2 * max(0.0, 1.9 - ratio)

    def cost(self, keys, boxes, style: str) -> float:
        """What a free place costs beyond its arrangement."""
        looks = [self.look(k, b) for k, b in zip(keys, boxes, strict=True)]
        own = [k.own for k in looks]
        clear = min(k.clear for k in looks)
        cost = 2.5 * max(0.0, SOFT - clear) / SOFT + sum(k.words for k in looks)
        n = range(len(boxes))
        if style in _APART or style == "upline":
            near = list(n)
        elif style.startswith("line"):
            near = [0]
        else:
            near = [i for i in n if own[i] < min(own) + 0.6]
        cost += max(0.0, max(own[i] for i in near) - 1.6)
        cost += 3.4 * sum(self._cut(looks[i], boxes[i]) for i in near)
        if len(boxes) > 1 and style not in _APART and self.index.distance(hull(boxes), 1e-6) <= 0:
            cost += 6.0                                   # a line runs between the two words
        return cost + self._confusion(looks, min(own))


def _boxes(p: Part, puts) -> list[tuple]:
    return [(x + (k := c.ink[j])[0], y + k[1], x + k[2], y + k[3])
            for c, (x, y, j) in zip(p.caps, puts, strict=True)]


def candidates(p: Part, fld: Field, tick: Callable[[], None] = lambda: None) -> list[Cand]:
    """The places worth trying, cheapest first. ``tick`` is called as the work goes on; it
    may raise to stop it."""
    free: list[Cand] = []
    lost: list[Cand] = []
    taken: list[tuple] = []
    count: dict[str, int] = {}
    best = math.inf
    for i, (puts, base, style) in enumerate(sorted(raw_candidates(p), key=lambda r: r[1])):
        if not i % 256:
            tick()
        if base > best + _MARGIN:
            break
        if count.get(style, 0) >= (12 if style == "far" else 3) * _PER_STYLE:
            continue
        boxes = _boxes(p, puts)
        keys = [(k, *put) for k, put in enumerate(puts)]
        if not all(fld.is_free(k, b) for k, b in zip(keys, boxes, strict=True)):
            taken.append((puts, boxes, base, style))
            continue
        cost = base + fld.cost(keys, boxes, style)
        if fld.lost(keys[0], boxes[0]):
            lost.append(Cand(puts, boxes, cost, style))
            continue
        free.append(Cand(puts, boxes, cost, style))
        count[style] = count.get(style, 0) + 1
        best = min(best, cost)
    if not free:
        free = _apart(p, fld, tick)
    out = _shortlist(free) + _least_bad(fld, taken, 8 - len(free))
    return sorted(out, key=lambda c: c.cost) or _shortlist(lost)


def _alone(p: Part, fld: Field, k: int, tick: Callable[[], None]) -> list[Cand]:
    """The best places of caption ``k`` on its own, level or read upwards, the free ones
    first."""
    x0, y0, x1, y1 = p.box
    cy, ink = (y0 + y1) / 2, p.caps[k].ink
    free, taken = [], []
    for just in ("left", "upright"):
        a0, b0, a1, b1 = ink[just]
        w, h = a1 - a0, b1 - b0
        for left in _span(x1 + GAP - _GRID * math.ceil((x1 - x0 + 2 * GAP + w + 6) / _GRID),
                          x1 + 6, _GRID):
            tick()
            for mid in _span(cy - _GRID * math.ceil(((y1 - y0 + h) / 2 + 6) / _GRID),
                             y1 + h / 2 + 6, _GRID):
                put = (left - a0, mid - (b0 + b1) / 2, just)
                box = (left, put[1] + b0, left + w, put[1] + b1)
                key = (k, *put)
                if fld.lost(key, box):
                    continue
                base = 0.9 * box_dist(box, p.box) + 0.1 * abs(mid - cy) + 2.5 * (just == "upright")
                (free if fld.is_free(key, box) else taken).append((base, put, box, key))
    if len(free) >= _PER_STYLE:
        taken = []
    out = [Cand([put], [box], base + fld.cost([key], [box], "apart"), "apart")
           for base, put, box, key in free]
    for i, (base, put, box, _key) in enumerate(taken):
        if not i % 256:
            tick()
        n = fld.touches(box)
        out.append(Cand([put], [box], base + FAR * n, "apart", n))
    return sorted(out, key=lambda c: c.cost)[:3 * _PER_STYLE]


def _apart(p: Part, fld: Field, tick: Callable[[], None]) -> list[Cand]:
    """Each caption on its own near the body, for a value too long to stand by the reference."""
    out = [Cand([], [], 4.0, "apart")]
    for k in range(len(p.caps)):
        places = _alone(p, fld, k, tick)
        out = [Cand(a.puts + b.puts, a.boxes + b.boxes, a.cost + b.cost, "apart", a.touch + b.touch)
               for a in out for b in places
               if all(max(gaps(u, v)) >= 0.3 for u in a.boxes for v in b.boxes)]
    return out


def _shortlist(free: list[Cand]) -> list[Cand]:
    kept: list[Cand] = []
    seen: dict[str, int] = {}
    for c in sorted(free, key=lambda c: c.cost):
        if seen.get(c.style, 0) < (3 if c.style == "apart" else 1) * _PER_STYLE:
            seen[c.style] = seen.get(c.style, 0) + 1
            kept.append(c)
    return kept[:_KEEP]


def _least_bad(fld: Field, taken: list[tuple], want: int) -> list[Cand]:
    """The places that lie on the fewest things, when there is hardly a free one. None where
    the reference would be taken for another part's."""
    if want <= 0:
        return []
    taken = [t for t in taken if not fld.lost((0, *t[0][0]), t[1][0])]
    touch: dict[tuple, int] = {}
    out = []
    for puts, boxes, base, style in taken:
        for b in boxes:
            if b not in touch:
                touch[b] = fld.touches(b)
        n = sum(touch[b] for b in boxes)
        out.append(Cand(puts, boxes, base + FAR * n, style, n))
    return sorted(out, key=lambda c: c.cost)[:want]
