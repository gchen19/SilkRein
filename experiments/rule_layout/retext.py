"""Experimental control: move ONLY the visible Reference / Value text of a schematic's parts to the tidiest free place.

    retext.py OUT_DIR SHEET.kicad_sch [...]      writes OUT_DIR/<name>.kicad_sch, prints one JSON line per sheet
    retext.py --diff A.kicad_sch B.kicad_sch     every tree node that differs between two sheets, with its path

How much of a sheet's poor reading is just where the captions stand? Nothing else moves here: symbols, wires, junctions,
labels, rail glyphs (their net names too), frames, titles and text sizes keep their bytes. Per part:

  standing two-pin part   both lines beside it (right, else left), left-aligned and centred on the body
  lying two-pin part      reference above, value below, centred (else both above or both below)
  transistor and the like beside it, on the side without a pin
  chip                    both lines above the top-left corner of the body (else along the top, else below)
  no room for that        the corner between body and lead, one line, or (last) one line read upwards; never over anything

Everything measured comes from KiCad's own plot, not from a font model: the sheet is plotted once with the captions
hidden (all remaining ink is an obstacle) and once with every caption at a known place (its exact ink box). Candidates
are scored on their own, then all parts are chosen together so that captions clear each other and neighbours match.
The result is plotted again and each caption must have landed where it was put.
"""
from __future__ import annotations

import itertools
import json
import math
import random
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

PITCH = 2.03                 # line pitch of a two-line caption, mm (KiCad's own for 1.27 mm text)
GAP = 0.95                   # wanted ink-to-body gap
HARD = 0.22                  # ink closer than this to foreign ink counts as touching
SOFT = 0.75                  # wanted clearance to foreign ink
WORD = 1.7                   # wanted gap to other text on the same line, so two words do not read as one
FAR = 1e3                    # cost of an illegal choice: never taken while a legal one exists


# ---------------------------------------------------------------- s-expressions with source spans
class Node(list):
    """One parenthesised form; ``span`` is its [start, end) in the source text."""
    span = (0, 0)

    def all(self, tag):
        return [n for n in self if isinstance(n, Node) and n and n[0] == tag]

    def one(self, tag):
        return next(iter(self.all(tag)), None)


_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]|[^\s()"]+')


def parse(text: str) -> Node:
    stack, root = [], None
    for m in _TOKEN.finditer(text):
        t = m[0]
        if t == "(":
            n = Node()
            n.span = (m.start(), 0)
            if stack:
                stack[-1].append(n)
            stack.append(n)
        elif t == ")":
            root = stack.pop()
            root.span = (root.span[0], m.end())
        else:
            stack[-1].append(t)
    return root


def _s(tok: str) -> str:
    return re.sub(r"\\(.)", r"\1", tok[1:-1]) if tok.startswith('"') else tok


def _nums(node) -> list[float]:
    return [float(v) for v in node[1:] if not isinstance(v, Node)]


def _hidden(prop: Node) -> bool:
    for where in (prop, prop.one("effects") or Node()):
        h = where.one("hide")
        if "hide" in where[1:] or (h is not None and h[1:] != ["no"]):
            return True
    return False


# ---------------------------------------------------------------- the parts and their captions
@dataclass
class Caption:
    prop: Node
    text: str
    ink: dict = field(default_factory=dict)      # "left" | "right" | "center" -> ink box relative to the anchor


@dataclass
class Part:
    ref: str
    node: Node
    at: tuple
    rot: int
    mirror: str | None
    caps: list                                   # visible captions, reference first
    segs: np.ndarray = None                      # body outline
    rings: list = field(default_factory=list)    # closed body outlines
    box: tuple = None                            # body box
    pins: list = field(default_factory=list)     # (tip, unit vector away from the body)
    kind: str = "chip"
    cands: list = field(default_factory=list)


def _world(p: Part, x: float, y: float) -> tuple[float, float]:
    """Library point (Y up) -> sheet (Y down): turned first, then mirrored on the sheet, as KiCad does."""
    c, s = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[p.rot]
    wx, wy = c * x - s * y, -(s * x + c * y)
    if p.mirror == "x":
        wy = -wy
    elif p.mirror == "y":
        wx = -wx
    return p.at[0] + wx, p.at[1] + wy


def _arc(a, m, b, n=12):
    """Points on the circle through a, m, b."""
    d = 2 * (a[0] * (m[1] - b[1]) + m[0] * (b[1] - a[1]) + b[0] * (a[1] - m[1]))
    if abs(d) < 1e-9:
        return [a, m, b]
    sq = [q[0] ** 2 + q[1] ** 2 for q in (a, m, b)]
    cx = (sq[0] * (m[1] - b[1]) + sq[1] * (b[1] - a[1]) + sq[2] * (a[1] - m[1])) / d
    cy = (sq[0] * (b[0] - m[0]) + sq[1] * (a[0] - b[0]) + sq[2] * (m[0] - a[0])) / d
    r = math.hypot(a[0] - cx, a[1] - cy)
    t0, tm, t1 = (math.atan2(q[1] - cy, q[0] - cx) for q in (a, m, b))
    turn = (t1 - t0) % (2 * math.pi)
    if (tm - t0) % (2 * math.pi) > turn:
        turn -= 2 * math.pi
    return [(cx + r * math.cos(t0 + turn * i / n), cy + r * math.sin(t0 + turn * i / n)) for i in range(n + 1)]


def _outline(g: Node) -> list:
    """The point chain of one library graphic, in library coordinates."""
    if g[0] == "rectangle":
        (x0, y0), (x1, y1) = _nums(g.one("start"))[:2], _nums(g.one("end"))[:2]
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    if g[0] in ("polyline", "bezier"):
        return [tuple(_nums(q)[:2]) for q in g.one("pts").all("xy")]
    if g[0] == "circle":
        (x, y), r = _nums(g.one("center"))[:2], _nums(g.one("radius"))[0]
        return [(x + r * math.cos(i * math.pi / 12), y + r * math.sin(i * math.pi / 12)) for i in range(25)]
    if g[0] == "arc":
        return _arc(*(tuple(_nums(g.one(k))[:2]) for k in ("start", "mid", "end")))
    return []


def read_parts(tree: Node) -> list[Part]:
    libs = {_s(n[1]): n for n in tree.one("lib_symbols").all("symbol")}
    parts = []
    for n in tree.all("symbol"):
        lib = _s(n.one("lib_id")[1])
        props = {_s(q[1]): q for q in n.all("property")}
        if lib.startswith("power:") or _s(props["Reference"][2]).startswith("#"):
            continue                              # a rail glyph's text IS the glyph
        caps = [Caption(props[k], _s(props[k][2])) for k in ("Reference", "Value")
                if k in props and not _hidden(props[k]) and _s(props[k][2]).strip()]
        if not caps:
            continue                              # e.g. the supply unit drawn on top of its op-amp
        x, y, *a = _nums(n.one("at"))
        p = Part(_s(props["Reference"][2]), n, (x, y), round(a[0] if a else 0) % 360,
                 n.one("mirror")[1] if n.one("mirror") else None, caps)
        name = _s(n.one("lib_name")[1]) if n.one("lib_name") else lib
        unit, chains = int(n.one("unit")[1]) if n.one("unit") else 1, []
        for sub in libs[name].all("symbol"):
            u, style = map(int, _s(sub[1]).rsplit("_", 2)[1:])
            if u not in (0, unit) or style > 1:
                continue
            chains += [[_world(p, *q) for q in _outline(g)] for g in sub if isinstance(g, Node) and _outline(g)]
            for pin in sub.all("pin"):
                px, py, pa = _nums(pin.one("at"))
                t, u1 = _world(p, px, py), _world(p, px - math.cos(math.radians(pa)), py - math.sin(math.radians(pa)))
                if not (pin.one("hide") or "hide" in pin):
                    p.pins.append((t, (round(u1[0] - t[0]), round(u1[1] - t[1]))))
        if not chains:
            chains = [[p.at, p.at]]
        p.segs = np.array([(*a, *b, 0.127) for c in chains for a, b in itertools.pairwise(c)])
        p.rings = [np.array(c) for c in chains if len(c) > 3 and math.dist(c[0], c[-1]) < 0.01]
        q = np.array([v for c in chains for v in c])
        p.box = (*q.min(0), *q.max(0))
        outs = [u for _t, u in p.pins]
        if len(outs) == 2 and outs[0][0] == -outs[1][0] and outs[0][1] == -outs[1][1]:
            p.kind = "lying" if outs[0][0] else "standing"
        elif len(outs) <= 3 and not p.ref.startswith(("U", "J")):
            p.kind = "beside"
        parts.append(p)
    return parts


# ---------------------------------------------------------------- KiCad's own plot, read back
@dataclass
class Ink:
    segs: np.ndarray                             # (n, 5): x0 y0 x1 y1 half-width; text strokes are not in here
    texts: list                                  # (string, box)
    rings: list                                  # closed shapes (bodies, glyphs, title box); never a sheet frame


_SVG = re.compile(r'stroke-width:(?P<w>[\d.]+)|<g class="stroked-text"><desc>(?P<t>.*?)</desc>(?P<body>.*?)</g>'
                  r'|<path (?:style="[^"]*?stroke-width:(?P<pw>[\d.]+)[^"]*"\s*)?d="(?P<d>[^"]*)"'
                  r'|<rect x="(?P<x>[-\d.]+)" y="(?P<y>[-\d.]+)" width="(?P<rw>[\d.]+)" height="(?P<rh>[\d.]+)"'
                  r'|<circle cx="(?P<cx>[-\d.]+)" cy="(?P<cy>[-\d.]+)" r="(?P<r>[\d.]+)"', re.DOTALL)
_CMD = re.compile(r"([MLACZ])|(-?\d+(?:\.\d+)?)")


def _path_points(d: str) -> list:
    out, cmd, args = [], None, []

    def flush():
        if cmd in ("M", "L"):
            out.extend(zip(args[::2], args[1::2]))
        elif cmd == "A":
            rx, _ry, _phi, large, sweep, x, y = args[:7]
            (x0, y0), h = out[-1], math.dist(out[-1], (x, y)) / 2
            if h < 1e-6:
                return
            k = math.sqrt(max(0.0, rx * rx - h * h)) * (1 if large != sweep else -1)
            cx, cy = (x0 + x) / 2 - k * (y - y0) / (2 * h), (y0 + y) / 2 + k * (x - x0) / (2 * h)
            t0, t1 = math.atan2(y0 - cy, x0 - cx), math.atan2(y - cy, x - cx)
            turn = (t1 - t0) % (2 * math.pi) - (0 if sweep else 2 * math.pi)
            r = math.dist((cx, cy), (x, y))
            out.extend((cx + r * math.cos(t0 + turn * i / 10), cy + r * math.sin(t0 + turn * i / 10)) for i in range(1, 11))
        elif cmd == "C":
            out.extend(zip(args[::2], args[1::2]))
        elif cmd == "Z" and out:
            out.append(out[0])

    for m in _CMD.finditer(d):
        if m[1]:
            flush()
            cmd, args = m[1], []
        else:
            args.append(float(m[2]))
    flush()
    return out


def plot(text: str, frames=()) -> Ink:
    """Plot a sheet with kicad-cli and read the ink back. ``frames``: boxes drawn as outlines only."""
    with tempfile.TemporaryDirectory() as td:
        src = Path(td, "s.kicad_sch")
        src.write_text(text)
        subprocess.run(["kicad-cli", "sch", "export", "svg", "--exclude-drawing-sheet", "-o", td, str(src)],
                       check=True, capture_output=True)
        svg = Path(td, "s.svg").read_text()
    page = [float(v) for v in re.search(r'viewBox="([^"]*)"', svg)[1].split()][2:]
    segs, texts, rings, width = [], [], [], 0.0
    for m in _SVG.finditer(svg):
        if m["w"]:
            width = float(m["w"])
            continue
        if m["t"] is not None:
            q = np.array([p for d in re.findall(r'd="([^"]*)"', m["body"]) for p in _path_points(d)])
            if len(q):
                h = width / 2
                texts.append((m["t"], (*(q.min(0) - h), *(q.max(0) + h))))
            continue
        hw, ring = float(m["pw"] or width) / 2, False
        if m["d"] is not None:
            c = _path_points(m["d"])
            ring = len(c) > 3 and math.dist(c[0], c[-1]) < 0.01
        elif m["x"] is not None:
            x, y, w, h = (float(m[k]) for k in ("x", "y", "rw", "rh"))
            if abs(w - page[0]) < 0.1 and abs(h - page[1]) < 0.1:
                continue                          # the paper
            c = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
            ring = not any(max(abs(a - b) for a, b in zip(f, (x, y, x + w, y + h))) < 0.05 for f in frames)
        else:
            x, y, r = (float(m[k]) for k in ("cx", "cy", "r"))
            c = [(x + r * math.cos(i * math.pi / 12), y + r * math.sin(i * math.pi / 12)) for i in range(25)]
            ring = True
        segs += [(*a, *b, hw) for a, b in itertools.pairwise(c)] or [(*c[0], *c[0], hw)]
        if ring:
            rings.append(np.array(c))
    texts = list(dict.fromkeys((t, tuple(round(float(v), 3) for v in b)) for t, b in texts))   # KiCad plots some twice
    return Ink(np.array(segs, float).reshape(-1, 5), texts, rings)


# ---------------------------------------------------------------- geometry
def seg_dist(box, segs: np.ndarray) -> np.ndarray:
    """Distance from an axis-aligned box to each stroke (0 = touching)."""
    if not len(segs):
        return np.array([99.0])
    x0, y0, x1, y1 = box
    a, b = segs[:, :2], segs[:, 2:4]
    d = b - a

    def to_box(q):
        return np.hypot(np.maximum(np.maximum(x0 - q[:, 0], q[:, 0] - x1), 0),
                        np.maximum(np.maximum(y0 - q[:, 1], q[:, 1] - y1), 0))

    best = np.minimum(to_box(a), to_box(b))
    ln = np.maximum((d * d).sum(1), 1e-12)
    for c in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        t = np.clip(((np.array(c) - a) * d).sum(1) / ln, 0, 1)
        best = np.minimum(best, np.hypot(*(a + t[:, None] * d - c).T))
    lo, hi = np.zeros(len(segs)), np.ones(len(segs))          # clip each stroke against the box
    for i, (p0, p1) in enumerate(((x0, x1), (y0, y1))):
        with np.errstate(divide="ignore", invalid="ignore"):
            t0, t1 = (p0 - a[:, i]) / d[:, i], (p1 - a[:, i]) / d[:, i]
        flat = np.abs(d[:, i]) < 1e-9
        inside = (a[:, i] >= p0) & (a[:, i] <= p1)
        lo = np.maximum(lo, np.where(flat, np.where(inside, 0, 2), np.minimum(t0, t1)))
        hi = np.minimum(hi, np.where(flat, 1, np.maximum(t0, t1)))
    best[lo <= hi] = 0
    return np.maximum(best - segs[:, 4], 0)


def in_ring(q, ring) -> bool:
    x, y = ring[:, 0], ring[:, 1]
    x2, y2 = np.roll(x, -1), np.roll(y, -1)
    up = (y > q[1]) != (y2 > q[1])
    with np.errstate(divide="ignore", invalid="ignore"):
        return bool(np.count_nonzero(up & (q[0] < (x2 - x) * (q[1] - y) / (y2 - y) + x)) % 2)


def gaps(a, b):
    """(horizontal gap, vertical gap) of two boxes; negative = overlap on that axis."""
    return max(a[0] - b[2], b[0] - a[2]), max(a[1] - b[3], b[1] - a[3])


def box_dist(a, b):
    return math.hypot(*(max(0.0, g) for g in gaps(a, b)))


def hull(boxes):
    q = np.array(boxes)
    return (*q[:, :2].min(0), *q[:, 2:].max(0))


def body_dist(p: Part, box) -> float:
    c = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    return 0.0 if any(in_ring(c, r) for r in p.rings) else float(seg_dist(box, p.segs).min())


# ---------------------------------------------------------------- candidates
@dataclass
class Cand:
    puts: list                                   # per caption: (x, y, drawn justification)
    boxes: list                                  # per caption: ink box on the sheet
    cost: float
    style: str
    touch: int = 0


def _stack(p, x, y, just, one_line=False):
    """Every caption of `p`, reference first; (x, y) is the middle of the caption block at its aligned edge."""
    n = len(p.caps)
    if one_line and n == 2:
        adv = [c.ink["left"][2] - c.ink["right"][2] for c in p.caps]
        sp = 1.0
        x0 = x if just == "left" else x - sum(adv) - sp if just == "right" else x - (sum(adv) + sp) / 2
        return [(x0, y, "left"), (x0 + adv[0] + sp, y, "left")]
    return [(x, y + (i - (n - 1) / 2) * PITCH, just) for i in range(n)]


def _edge(p, just):
    """Blank between a caption's anchor and its first ink, so that a gap is measured from ink."""
    return min(abs(c.ink[just][0 if just == "left" else 2]) for c in p.caps)


def raw_candidates(p: Part):
    """(puts, cost of the arrangement itself, style)."""
    x0, y0, x1, y1 = p.box
    cx, cy, n = (x0 + x1) / 2, (y0 + y1) / 2, len(p.caps)
    half = (n - 1) / 2 * PITCH + 0.66             # half the ink height of the stack
    steps = [i * 0.3175 for i in range(-20, 21)]
    reach = [0, -0.35, 0.4, 0.8, 1.4, 2.2, 3.2, 4.4, 6.0]
    if p.kind in ("standing", "beside"):
        for just, sx, base in (("left", 1, 0.0), ("right", -1, 0.8)):
            for g in reach:
                x = (x1 if sx > 0 else x0) + sx * (GAP + g - _edge(p, just))
                for dy in steps:
                    c = base + 0.8 * abs(g) + 0.5 * abs(dy)
                    yield _stack(p, x, cy + dy, just), c, "side" + just
                    if n == 2:
                        yield _stack(p, x, cy + dy, just, True), c + 2.4, "line" + just
        if n == 2:
            for g in reach[:4]:
                for dy in steps[::2]:
                    a = (x0 - GAP - g + _edge(p, "right"), cy + dy, "right")
                    b = (x1 + GAP + g - _edge(p, "left"), cy + dy, "left")
                    yield [a, b], 2.6 + 0.8 * abs(g) + 0.5 * abs(dy), "flank"
    if p.kind == "standing":
        lead = p.pins[0][0][0]
        for just, sx in (("left", 1), ("right", -1)):         # in the corner between the body and its lead
            for g in reach[2:6]:
                x = lead + sx * (0.2 + g - _edge(p, just))
                for dy in np.arange(0, 3.9, 0.3175):
                    for y in (y1 + GAP + half + dy, y0 - GAP - half - dy):
                        yield _stack(p, x, y, just), 2.4 + 0.8 * abs(g - 0.4) + 0.5 * dy + (0.3 if sx < 0 else 0), "lead" + just
        adv = [c.ink["left"][2] - c.ink["right"][2] for c in p.caps]
        ln = sum(adv) + n - 1.0
        for sx in (1, -1):                        # one line read upwards, for a gap too narrow for level text
            for g in (0, -0.35, -0.55, 0.4, 0.8):
                x = (x1 if sx > 0 else x0) + sx * (GAP + g + 0.62)
                for dy in steps:
                    y, puts = cy + dy + ln / 2, []
                    for a in adv:
                        puts.append((x, y - a / 2, "upright"))
                        y -= a + 1.0
                    yield puts, 4.6 + 0.8 * abs(g) + 0.35 * abs(dy) + (0.3 if sx < 0 else 0), "upline"
    if p.kind == "lying":
        for dx in steps[::2]:
            for g in reach:
                c = 0.4 * abs(dx) + 0.8 * abs(g)
                up, dn = y0 - GAP - g, y1 + GAP + g
                if n == 2:
                    for g2 in reach[:6]:
                        yield [(cx + dx, up - 0.6, "center"), (cx + dx, y1 + GAP + g2 + 0.68, "center")], c + 0.8 * abs(g2), "around"
                    yield [(cx + dx, dn + 0.68, "center"), (cx + dx, up - 0.6, "center")], c + 3.0, "swapped"
                    yield _stack(p, cx + dx, up - 0.6, "center", True), c + 2.2, "lineup"
                    yield _stack(p, cx + dx, dn + 0.68, "center", True), c + 2.6, "linedown"
                yield _stack(p, cx + dx, up - half + 0.06, "center"), c + 1.3, "up"
                yield _stack(p, cx + dx, dn + half + 0.02, "center"), c + 1.7, "down"
    if p.kind in ("chip", "beside"):
        off = 0.0 if p.kind == "chip" else 1.6
        span = np.arange(-3.81, max(x1 - x0, 5.08) + 5.1, 0.635)
        for one in ((False, True) if n == 2 else (False,)):
            h = 0.66 if one else half
            for sgn, base in ((-1, 0.0), (1, 1.4)):
                edge = y0 if sgn < 0 else y1
                for g in [*reach, *([] if len(p.segs) < 4 else [-0.7, -1.0, -1.5, -2.0, -2.5, -3.0])]:
                    y = edge + sgn * (GAP + g + h)
                    for dx in span:             # left edge of the text against the left edge of the body
                        x = x0 + dx - _edge(p, "left")
                        c = off + base + (0.12 if dx > 0 else 0.35) * abs(dx) + (1.5 if one else 0) + 0.7 * abs(g)
                        yield _stack(p, x, y, "left", one), c, f"corner{sgn}{int(one)}"
                    x = x1 + _edge(p, "right")
                    yield _stack(p, x, y, "right", one), off + base + 1.0 + 0.7 * abs(g) + (1.5 if one else 0), f"rcorner{sgn}{int(one)}"
        for just, sx in (("left", 1), ("right", -1)):
            for g in reach:
                for dy in np.arange(-(y1 - y0) / 2, (y1 - y0) / 2 + 0.1, 0.635):
                    yield (_stack(p, (x1 if sx > 0 else x0) + sx * (GAP + g - _edge(p, just)), cy + dy, just),
                           off + 2.4 + 0.8 * abs(g) + 0.05 * abs(dy + (y1 - y0) / 2), "side" + just)
    if p.kind == "chip":
        for sx in (1, -1):                        # a long name in a narrow margin: read upwards along the body
            for g in reach[:5]:
                w = GAP + g + 0.66
                xs = [(x1 + w if sx > 0 else x0 - w - (n - 1) * PITCH) + i * PITCH for i in range(n)]
                for dy in np.arange(-(y1 - y0) / 2, (y1 - y0) / 2 + 0.1, 1.27):
                    yield [(x, cy + dy, "upright") for x in xs], 4.4 + 0.8 * abs(g) + 0.03 * abs(dy), "upright"
        if n == 2:                                # reference at the top corner, value on its own below the body
            for g in reach:
                for g2 in reach[:6]:
                    for dx in span:
                        c = 2.6 + 0.7 * (abs(g) + abs(g2)) + (0.12 if dx > 0 else 0.35) * abs(dx)
                        yield [(x0 - _edge(p, "left"), y0 - GAP - g - 0.6, "left"),
                               (x0 + dx - _edge(p, "left"), y1 + GAP + g2 + 0.68, "left")], c, "split"
    for dx in np.arange(x0 - 11, x1 + 11, 0.635):      # last resort: anywhere near
        for dy in np.arange(y0 - 11, y1 + 11, 0.635):
            just = "right" if dx < x0 else "left"
            yield _stack(p, dx, dy, just), 5.0 + 0.9 * box_dist((dx, dy, dx, dy), p.box), "far"


def boxes_of(p: Part, puts):
    return [(x + c.ink[j][0], y + c.ink[j][1], x + c.ink[j][2], y + c.ink[j][3]) for c, (x, y, j) in zip(p.caps, puts)]


class Field:
    """The fixed ink of one sheet as seen by one part."""

    def __init__(self, ink: Ink, p: Part, parts, frames):
        x0, y0, x1, y1 = p.box
        s = ink.segs
        own = np.ones(len(s), bool)
        for i in (0, 2):
            own &= (s[:, i] > x0 - .2) & (s[:, i] < x1 + .2) & (s[:, i + 1] > y0 - .2) & (s[:, i + 1] < y1 + .2)
        self.p, self.ink, self.foreign = p, ink, s[~own]
        self.others = [q for q in parts if q is not p]
        mid = ((x0 + x1) / 2, (y0 + y1) / 2)
        self.home = [f for f in frames if f[0] < mid[0] < f[2] and f[1] < mid[1] < f[3]]
        w = 26.0
        near = (np.minimum(s[:, 0], s[:, 2]) < x1 + w) & (np.maximum(s[:, 0], s[:, 2]) > x0 - w) & \
               (np.minimum(s[:, 1], s[:, 3]) < y1 + w) & (np.maximum(s[:, 1], s[:, 3]) > y0 - w)
        self.near, self.foreign = s[near], s[near & ~own]

    def touches(self, box, pad=HARD):
        """Number of foreign things the ink box lies on (own body included)."""
        c = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        n = int((seg_dist(box, self.near) < pad).sum())
        n += sum(max(gaps(box, b)) < pad for _t, b in self.ink.texts)
        n += sum(in_ring(c, r) for r in self.ink.rings)
        return n + sum(not (f[0] < box[0] and f[1] < box[1] and f[2] > box[2] and f[3] > box[3]) for f in self.home)

    def judge(self, puts, base, style) -> Cand:
        p = self.p
        bs = boxes_of(p, puts)
        n = sum(self.touches(b) for b in bs)
        cand = Cand(puts, bs, base + FAR * n, style, n)
        if n:
            return cand
        d = min(float(seg_dist(b, self.foreign).min()) for b in bs)
        cost = 2.5 * max(0.0, SOFT - d) / SOFT
        for b in bs:
            for _t, o in self.ink.texts:
                gx, gy = gaps(b, o)
                if gy < 0.1:
                    cost += 1.5 * max(0.0, WORD - gx) / WORD
                elif gx < 0.1:
                    cost += 1.2 * max(0.0, 0.7 - gy) / 0.7
        own = [body_dist(p, b) for b in bs]
        near = bs if style == "upline" else [bs[0]] if style.startswith("line") else [bs[i] for i in range(len(bs)) if own[i] < min(own) + 0.6]
        if style in ("around", "swapped", "flank", "split"):
            near = bs
        cost += 1.0 * max(0.0, max(own[bs.index(b)] for b in near) - 1.6)
        for b in near:                                    # a wire or a foreign part between caption and body
            if self._cut(b):
                cost += 3.4
        if len(bs) > 1 and style not in ("around", "swapped", "flank", "split") and \
                (seg_dist(hull(bs), self.near) <= 0).any():
            cost += 6.0                                   # a line runs between the two words
        worst = 0.0
        for q in self.others:
            f = min(body_dist(q, b) if box_dist(q.box, b) < 6 else 6.0 for b in bs)
            ratio = f / max(min(own), 0.8)
            worst = max(worst, 5.0 if ratio < 1 else 2.2 * max(0.0, 1.9 - ratio))
        cand.cost += cost + worst
        return cand

    def _cut(self, b) -> bool:
        """Does foreign ink cross the straight way from the caption to the body?"""
        x0, y0, x1, y1 = self.p.box
        ox, oy = (max(b[0], x0), min(b[2], x1)), (max(b[1], y0), min(b[3], y1))
        gx = (min(b[2], x1), max(b[0], x0)) if ox[0] > ox[1] else (sum(ox) / 2 - .1, sum(ox) / 2 + .1)
        gy = (min(b[3], y1), max(b[1], y0)) if oy[0] > oy[1] else (sum(oy) / 2 - .1, sum(oy) / 2 + .1)
        lane = (gx[0], gy[0], gx[1], gy[1])
        if lane[2] - lane[0] < 0.05 or lane[3] - lane[1] < 0.05:
            return False
        return bool((seg_dist(lane, self.foreign) <= 0).any()) or any(max(gaps(lane, t)) < 0 for _s, t in self.ink.texts)


def candidates(p: Part, fld: Field, per_style=14):
    raw = sorted(raw_candidates(p), key=lambda r: r[1])
    out, count, best = [], {}, math.inf
    for puts, base, style in raw:
        if base > best + 9:
            break
        if count.get(style, 0) >= (12 if style == "far" else 3) * per_style:
            continue
        c = fld.judge(puts, base, style)
        out.append(c)
        if not c.touch:
            count[style] = count.get(style, 0) + 1
            best = min(best, c.cost)
    kept, seen = [], {}
    for c in sorted(out, key=lambda c: c.cost):
        if seen.get(c.style, 0) < per_style and (not c.touch or len(kept) < 8):
            seen[c.style] = seen.get(c.style, 0) + 1
            kept.append(c)
    return kept[:90]


# ---------------------------------------------------------------- all parts together
def pair_cost(p: Part, a: Cand, q: Part, b: Cand, row: bool) -> float:
    cost = 0.0
    for u in a.boxes:
        for v in b.boxes:
            gx, gy = gaps(u, v)
            if max(gx, gy) < 0.3:
                cost += FAR
            elif gy < 0.1:
                cost += 2.0 * max(0.0, WORD - gx) / WORD
            elif gx < 0.1:
                cost += 1.5 * max(0.0, 1.0 - gy)
    if row:                                               # neighbours in one row or column look alike
        if a.style != b.style:
            cost += 0.8
        else:
            da, db = ((c.puts[0][0] - s.box[0], c.puts[0][1] - s.box[1]) for s, c in ((p, a), (q, b)))
            cost += 0.35 * min(2.0, abs(da[0] - db[0]) + abs(da[1] - db[1]))
    return cost


def _alike(p: Part, q: Part) -> bool:
    if p.kind != q.kind or p.kind == "chip":
        return False
    (px, py), (qx, qy) = (((s.box[0] + s.box[2]) / 2, (s.box[1] + s.box[3]) / 2) for s in (p, q))
    return (abs(px - qx) < 1.3 and abs(py - qy) < 26) or (abs(py - qy) < 1.3 and abs(px - qx) < 31)


def choose(parts, rounds=60):
    n = len(parts)
    own = [np.array([c.cost for c in p.cands]) for p in parts]
    pair = {}
    for i in range(n):
        for j in range(i + 1, n):
            if box_dist(parts[i].box, parts[j].box) > 60:
                continue
            row = _alike(parts[i], parts[j])
            m = np.array([[pair_cost(parts[i], a, parts[j], b, row) for b in parts[j].cands] for a in parts[i].cands])
            if m.any():
                pair[i, j], pair[j, i] = m, m.T
    nb = {i: [j for j in range(n) if (i, j) in pair] for i in range(n)}

    def pull(i, pick, skip=None):
        v = own[i].copy()
        for j in nb[i]:
            if j != skip:
                v += pair[i, j][:, pick[j]]
        return v

    def descend(pick):
        while True:
            moved = False
            for i in range(n):
                v = pull(i, pick)
                k = int(v.argmin())
                if v[k] < v[pick[i]] - 1e-9:
                    pick[i], moved = k, True
            if moved:
                continue
            for i in range(n):                            # then two neighbours at a time
                for j in nb[i]:
                    if j < i:
                        continue
                    t = pull(i, pick, j)[:, None] + pull(j, pick, i)[None, :] + pair[i, j]
                    a, b = np.unravel_index(int(t.argmin()), t.shape)
                    if t[a, b] < t[pick[i], pick[j]] - 1e-9:
                        pick[i], pick[j], moved = int(a), int(b), True
            if not moved:
                return pick

    def total(pick):
        return sum(own[i][pick[i]] for i in range(n)) + sum(m[pick[i], pick[j]] for (i, j), m in pair.items() if i < j)

    rng = random.Random(1)
    best = descend([0] * n)
    for _ in range(rounds):
        pick = list(best)
        for i in rng.sample(range(n), k=min(n, rng.randint(2, 5))):
            pick[i] = rng.randrange(min(len(own[i]), 25))
        pick = descend(pick)
        if total(pick) < total(best) - 1e-9:
            best = pick
    return [p.cands[k] for p, k in zip(parts, best)], float(total(best))


# ---------------------------------------------------------------- writing
def file_pose(p: Part, just: str) -> tuple[int, str]:
    """Stored (angle, justification) that DRAW level text growing the way `just` says, or centred text read upwards. The stored angle turns with the
    symbol, and a symbol turned 90 or 180 or mirrored in y swaps left and right (both plotted in all 96 poses)."""
    if just == "upright":
        return (0 if p.rot in (90, 270) else 90), "center"
    flip = (p.rot in (90, 180)) != (p.mirror == "y")
    if flip:
        just = {"left": "right", "right": "left"}.get(just, just)
    return (90 if p.rot in (90, 270) else 0), just


def rewrite(text: str, parts, puts) -> str:
    """`puts[i][k]` = (x, y, drawn justification) of caption k of part i. Touches only (at) and (justify)."""
    edits = []
    for p, row in zip(parts, puts):
        for c, (x, y, just) in zip(p.caps, row):
            ang, j = file_pose(p, just)
            edits.append((*c.prop.one("at").span, f"(at {x:.4f} {y:.4f} {ang})"))
            eff = c.prop.one("effects")
            old, new = eff.one("justify"), "" if j == "center" else f"(justify {j})"
            if old:
                a, b = old.span
                edits.append((a - (not new and text[a - 1] == " "), b, new))
            elif new:
                b = eff.one("font").span[1]
                edits.append((b, b, " " + new))
    for a, b, new in sorted(edits, reverse=True):
        text = text[:a] + new + text[b:]
    return text


def hide(text: str, parts) -> str:
    for a in sorted((c.prop.one("effects").span[1] - 1 for p in parts for c in p.caps), reverse=True):
        text = text[:a] + " (hide yes)" + text[a:]
    return text


def measure(text: str, parts):
    """Ink box of every caption, relative to its anchor, for text drawn left- and right-justified (and centred)."""
    caps = [(p, c) for p in parts for c in p.caps]
    for j, x in (("left", 2000.0), ("right", 3000.0)):
        rows, k = [], 0
        for p in parts:
            rows.append([(x, 1000.0 + 10 * (k + i), j) for i in range(len(p.caps))])
            k += len(p.caps)
        got = {round((b[1] + b[3]) / 20) * 10: b for _t, b in plot(rewrite(text, parts, rows)).texts if b[1] > 900}
        for i, (_p, c) in enumerate(caps):
            y, b = 1000 + 10 * i, got[1000 + 10 * i]
            c.ink[j] = (b[0] - x, b[1] - y, b[2] - x, b[3] - y)
    for _p, c in caps:
        a, s = c.ink["left"], (c.ink["left"][2] - c.ink["right"][2]) / 2
        c.ink["center"] = (a[0] - s, a[1], a[2] - s, a[3])
        c.ink["upright"] = (a[1], s - a[2], a[3], s - a[0])


def landed(full: Ink, bare: Ink) -> list:
    """The captions of a plot: its texts minus the texts of the same sheet with captions hidden."""
    rest = [(t, tuple(round(v, 2) for v in b)) for t, b in bare.texts]
    out = []
    for t, b in full.texts:
        key = (t, tuple(round(v, 2) for v in b))
        if key in rest:
            rest.remove(key)
        else:
            out.append((t, b))
    return out


def overlaps(full: Ink, bare: Ink, frames=()) -> list:
    """Captions lying on something in a finished plot: (caption, what)."""
    caps, out = landed(full, bare), []
    for i, (t, b) in enumerate(caps):
        c = ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
        if (seg_dist(b, bare.segs) <= 0).any():
            out.append((t, "line"))
        if any(in_ring(c, r) for r in bare.rings):
            out.append((t, "inside a shape"))
        out += [(t, f"text {u}") for u, v in bare.texts if max(gaps(b, v)) < 0]
        out += [(t, f"text {u}") for u, v in caps[i + 1:] if max(gaps(b, v)) < 0]
    return out


# ---------------------------------------------------------------- proof that nothing else changed
def differences(a, b, path="") -> list[str]:
    if not isinstance(a, Node) or not isinstance(b, Node):
        return [] if a == b else [path]
    if a[:1] == ["effects"] and b[:1] == ["effects"]:     # a missing (justify) means centred
        a, b = (Node([*(n for n in e if not (isinstance(n, Node) and n[0] == "justify")),
                      e.one("justify") if e.one("justify") and len(e.one("justify")) > 1 else Node(["justify"])]) for e in (a, b))
    if len(a) != len(b):
        return [f"{path} (length)"]
    out = []
    for i, (x, y) in enumerate(zip(a, b)):
        tag = ""
        if isinstance(x, Node) and x:
            tag = f"/{x[0]}" + (f"[{x[1]}]" if x[0] == "property" else f"[{i}]")
        out += differences(x, y, path + (tag or f"/#{i}"))
    return out


def caption_changes(a: Node, b: Node) -> tuple[int, list[str]]:
    """(captions moved, every difference that is NOT the place, angle or justification of a visible caption)."""
    moved, other = set(), []
    for d in differences(a, b):
        m = re.fullmatch(r'(/symbol\[(\d+)\]/property\["(?:Reference|Value)"\])/(?:at\[\d+\]/#[123]|effects\[\d+\]/justify\[\d+\].*)', d)
        sym = a[int(m[2])] if m else None
        prop = next(q for q in sym.all("property") if m[1].endswith(f"[{q[1]}]")) if m else None
        if m and not _hidden(prop) and not _s(sym.one("lib_id")[1]).startswith("power:"):
            moved.add(m[1])
        else:
            other.append(d)
    return len(moved), other


# ---------------------------------------------------------------- one sheet
def retext(text: str) -> tuple[str, dict]:
    tree = parse(text)
    parts = read_parts(tree)
    frames = []
    for r in tree.all("rectangle"):
        (ax, ay), (bx, by) = _nums(r.one("start"))[:2], _nums(r.one("end"))[:2]
        frames.append((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)))
    measure(text, parts)
    bare = plot(hide(text, parts), frames)
    for p in parts:
        p.cands = candidates(p, Field(bare, p, parts, frames))
    picks, cost = choose(parts)
    new = rewrite(text, parts, [c.puts for c in picks])
    full = plot(new, frames)
    got = landed(full, bare)
    for p, c in zip(parts, picks):                        # each caption must have been drawn where it was put
        for cap, b in zip(p.caps, c.boxes):
            if not any(max(abs(u - v) for u, v in zip(b, g)) < 0.13 for _t, g in got):
                raise RuntimeError(f"{p.ref} {cap.text!r}: not drawn at {b}")
    moved, other = caption_changes(tree, parse(new))
    return new, {"captions": sum(len(p.caps) for p in parts), "moved": moved, "unchanged_else": not other, "other": other,
                 "overlaps_before": overlaps(plot(text, frames), bare), "overlaps_after": overlaps(full, bare),
                 "cost": round(cost, 1), "styles": {p.ref: f"{p.kind}:{c.style}:{c.cost:.1f}" for p, c in zip(parts, picks)}}


def main(argv):
    if argv[0] == "--diff":
        a, b = (parse(Path(f).read_text()) for f in argv[1:3])
        moved, other = caption_changes(a, b)
        print(json.dumps({"captions_moved": moved, "other_differences": other}))
        return 1 if other else 0
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    for f in map(Path, argv[1:]):
        new, rep = retext(f.read_text())
        (out / f.name).write_text(new)
        print(json.dumps({"sheet": f.stem, **rep}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
