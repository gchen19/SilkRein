"""What a sheet looks like once drawn: KiCad's own plot of it, read back as strokes and boxes.

The measuring half of the caption pass (:mod:`.caption_place`). Nothing here models a font:
``kicad-cli sch export svg`` draws the sheet and :func:`plot` reads the strokes, the text
boxes and the closed shapes out of the drawing. :class:`SegIndex` answers "how near is the
nearest stroke to this box" from a grid, in plain Python (this package has no numpy).
"""
from __future__ import annotations

import html
import itertools
import math
import re
import subprocess
import tempfile
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from sexpdata import Symbol, dumps
from silkrein.core import sexpr

from .caption_sheet import CaptionPassError, circle_points

_CELL = 5.08
_NEAR = 1e-9

#: KiCad's default drawing sheet, mm: its two border lines from the paper's edge, and the
#: title block in the lower right corner of the inner one. The plots leave the drawing sheet
#: out (its texts carry the file name), so it is added here.
_BORDERS = (10.0, 12.0)
_TITLE_BLOCK = (108.0, 32.0)
_BORDER_HALF_WIDTH = 0.075


# ---------------------------------------------------------------- boxes
def gaps(a, b) -> tuple[float, float]:
    """(horizontal gap, vertical gap) of two boxes; negative = overlap on that axis."""
    return max(a[0] - b[2], b[0] - a[2]), max(a[1] - b[3], b[1] - a[3])


def box_dist(a, b) -> float:
    return math.hypot(*(max(0.0, g) for g in gaps(a, b)))


def hull(boxes) -> tuple:
    x0, y0, x1, y1 = zip(*boxes, strict=True)
    return min(x0), min(y0), max(x1), max(y1)


def center(b) -> tuple[float, float]:
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def in_ring(q, ring) -> bool:
    """Is the point inside the closed line?"""
    x, y = q
    inside = False
    for (ax, ay), (bx, by) in itertools.pairwise(ring):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
    return inside


def seg_dist(box, seg) -> float:
    """Distance from an axis-aligned box to a stroke's centre line (0 = crossing)."""
    x0, y0, x1, y1 = box
    ax, ay, bx, by = seg[:4]
    dx = max(x0 - max(ax, bx), min(ax, bx) - x1, 0.0)
    dy = max(y0 - max(ay, by), min(ay, by) - y1, 0.0)
    if abs(ax - bx) < _NEAR or abs(ay - by) < _NEAR:
        return math.hypot(dx, dy)
    return _slant_dist(box, ax, ay, bx, by)


def _slant_dist(box, ax, ay, bx, by) -> float:
    x0, y0, x1, y1 = box
    ux, uy = bx - ax, by - ay
    tx0, tx1 = (x0 - ax) / ux, (x1 - ax) / ux
    ty0, ty1 = (y0 - ay) / uy, (y1 - ay) / uy
    if (max(0.0, min(tx0, tx1), min(ty0, ty1))
            <= min(1.0, max(tx0, tx1), max(ty0, ty1))):
        return 0.0                                          # it passes through the box
    best = min(math.hypot(max(x0 - x, 0.0, x - x1), max(y0 - y, 0.0, y - y1))
               for x, y in ((ax, ay), (bx, by)))
    ln = ux * ux + uy * uy
    for cx, cy in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        t = min(1.0, max(0.0, ((cx - ax) * ux + (cy - ay) * uy) / ln))
        best = min(best, math.hypot(ax + t * ux - cx, ay + t * uy - cy))
    return best


def nearest(box, segs: list[tuple]) -> float:
    """Distance from the box to the nearest of the strokes' centre lines. Most of a round
    body is settled by the strokes' own boxes, without a slant distance."""
    x0, y0, x1, y1 = box
    rough = [math.hypot(max(x0 - bx if ax < bx else x0 - ax, ax - x1 if ax < bx else bx - x1, 0.0),
                        max(y0 - by if ay < by else y0 - ay, ay - y1 if ay < by else by - y1, 0.0))
             for ax, ay, bx, by in segs]
    first = min(range(len(segs)), key=rough.__getitem__)
    best = seg_dist(box, segs[first])
    for low, seg in zip(rough, segs, strict=True):
        if low < best:
            best = min(best, seg_dist(box, seg))
    return best


class BoxIndex:
    """Boxes on a grid; :meth:`near` gives the ones around a place, in their own order."""

    def __init__(self, boxes: Iterable[tuple]):
        self.boxes = list(boxes)
        self.cells: dict[tuple[int, int], list[int]] = {}
        for i, b in enumerate(self.boxes):
            for cell in _cells(b, 0.0):
                self.cells.setdefault(cell, []).append(i)

    def near(self, box, pad: float) -> list[int]:
        """Indices of the boxes whose cells the box, grown by ``pad``, covers."""
        found: set[int] = set()
        for cell in _cells(box, pad):
            found.update(self.cells.get(cell, ()))
        return sorted(found)


def _cells(box, pad: float) -> list[tuple[int, int]]:
    cols = range(int((box[0] - pad) // _CELL), int((box[2] + pad) // _CELL) + 1)
    rows = range(int((box[1] - pad) // _CELL), int((box[3] + pad) // _CELL) + 1)
    return [(cx, cy) for cy in rows for cx in cols]


class SegIndex(BoxIndex):
    """Strokes ``(x0, y0, x1, y1, half width)`` on a grid."""

    def __init__(self, segs: Iterable[tuple]):
        self.segs = list(segs)
        super().__init__((min(s[0], s[2]) - s[4], min(s[1], s[3]) - s[4],
                          max(s[0], s[2]) + s[4], max(s[1], s[3]) + s[4]) for s in self.segs)

    def distance(self, box, limit: float, skip: frozenset | set = frozenset()) -> float:
        """Ink-to-box distance of the nearest stroke, or ``limit`` when none is nearer."""
        best = limit
        x0, y0, x1, y1 = box
        for i in self.near(box, limit):
            b = self.boxes[i]
            if (b[0] - x1 < best and x0 - b[2] < best and b[1] - y1 < best and y0 - b[3] < best
                    and i not in skip):
                s = self.segs[i]
                best = min(best, max(seg_dist(box, s) - s[4], 0.0))
        return best

    def count(self, box, pad: float) -> int:
        """How many strokes come nearer than ``pad`` to the box."""
        x0, y0, x1, y1 = box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad
        n = 0
        for i in self.near(box, pad):
            b = self.boxes[i]
            if b[0] < x1 and b[2] > x0 and b[1] < y1 and b[3] > y0:
                s = self.segs[i]
                n += max(seg_dist(box, s) - s[4], 0.0) < pad
        return n


# ---------------------------------------------------------------- the plot
@dataclass
class Ink:
    """One plotted sheet."""
    segs: list[tuple]            # (x0, y0, x1, y1, half width); text strokes are not in here
    texts: list[tuple]           # (string, box)
    rings: list[tuple]         # (box, closed line): bodies, glyphs, title box; never a sheet frame
    page: tuple = (0.0, 0.0, 0.0, 0.0)       # the drawing area: inside the border lines


_SVG = re.compile(
    r'stroke-width:(?P<w>[\d.]+)|<g class="stroked-text"><desc>(?P<t>.*?)</desc>(?P<body>.*?)</g>'
    r'|<path (?:style="[^"]*?stroke-width:(?P<pw>[\d.]+)[^"]*"\s*)?d="(?P<d>[^"]*)"'
    r'|<rect x="(?P<x>[-\d.]+)" y="(?P<y>[-\d.]+)" width="(?P<rw>[\d.]+)" height="(?P<rh>[\d.]+)"'
    r'|<circle cx="(?P<cx>[-\d.]+)" cy="(?P<cy>[-\d.]+)" r="(?P<r>[\d.]+)"', re.DOTALL)
_PATH = re.compile(r' d="([^"]*)"')
_CMD = re.compile(r"([MLACZ])|(-?\d+(?:\.\d+)?)")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def _arc_points(start, args) -> list:
    rx, _ry, _phi, large, sweep, x, y = args[:7]
    (x0, y0), h = start, math.dist(start, (x, y)) / 2
    if h < 1e-6:
        return []
    k = math.sqrt(max(0.0, rx * rx - h * h)) * (1 if large != sweep else -1)
    cx, cy = (x0 + x) / 2 - k * (y - y0) / (2 * h), (y0 + y) / 2 + k * (x - x0) / (2 * h)
    t0, t1 = math.atan2(y0 - cy, x0 - cx), math.atan2(y - cy, x - cx)
    turn = (t1 - t0) % (2 * math.pi) - (0 if sweep else 2 * math.pi)
    r = math.dist((cx, cy), (x, y))
    return [(cx + r * math.cos(t0 + turn * i / 10), cy + r * math.sin(t0 + turn * i / 10))
            for i in range(1, 11)]


def _path_points(d: str) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    cmd: str | None = None
    args: list[float] = []

    def flush() -> None:
        if cmd in ("M", "L", "C"):
            out.extend(zip(args[::2], args[1::2], strict=False))
        elif cmd == "A" and out:
            out.extend(_arc_points(out[-1], args))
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


def _text_box(body: str, half: float) -> tuple | None:
    """The ink box of one drawn text."""
    xs: list[float] = []
    ys: list[float] = []
    for d in _PATH.findall(body):
        if "A" in d or "C" in d:
            pts = _path_points(d)
            xs += [p[0] for p in pts]
            ys += [p[1] for p in pts]
        else:
            nums = list(map(float, _NUMBER.findall(d)))
            xs += nums[::2]
            ys += nums[1::2]
    if not xs:
        return None
    box = (min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half)
    return tuple(round(v, 3) for v in box)


def _drawing_sheet(width: float, height: float) -> tuple[list[tuple], tuple, tuple]:
    """``(border strokes, drawing area, title block)`` of the default drawing sheet."""
    segs, area = [], (0.0, 0.0, width, height)
    for m in _BORDERS:
        area = (m, m, width - m, height - m)
        x0, y0, x1, y1 = area
        line = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        segs += [(*a, *b, _BORDER_HALF_WIDTH) for a, b in itertools.pairwise(line)]
    x1, y1 = area[2:]
    return segs, area, (x1 - _TITLE_BLOCK[0], y1 - _TITLE_BLOCK[1], x1, y1)


def read_svg(svg: str, frames=()) -> Ink:
    """The ink of a plotted sheet, with the drawing sheet's border and title block (one box)
    added. ``frames``: boxes drawn as outlines only."""
    page = [float(v) for v in re.search(r'viewBox="([^"]*)"', svg)[1].split()][2:]
    segs, area, title_block = _drawing_sheet(*page)
    texts: dict[tuple, None] = {("title block", title_block): None}   # KiCad plots some twice
    rings: list[tuple] = []
    width = 0.0
    for m in _SVG.finditer(svg):
        if m["w"]:
            width = float(m["w"])
            continue
        if m["t"] is not None:
            box = _text_box(m["body"], width / 2)
            if box:
                texts[html.unescape(m["t"]), box] = None
            continue
        hw, ring = float(m["pw"] or width) / 2, False
        if m["d"] is not None:
            c = _path_points(m["d"])
            ring = len(c) > 3 and math.dist(c[0], c[-1]) < 0.01
        elif m["x"] is not None:
            x, y, w, h = (float(m[k]) for k in ("x", "y", "rw", "rh"))
            if abs(w - page[0]) < 0.1 and abs(h - page[1]) < 0.1:
                continue                                  # the paper
            c = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
            box = (x, y, x + w, y + h)
            ring = not any(max(abs(a - b) for a, b in zip(f, box, strict=True)) < 0.05
                           for f in frames)
        else:
            c = circle_points(*(float(m[k]) for k in ("cx", "cy", "r")))
            ring = True
        if not c:
            continue
        segs += [(*a, *b, hw) for a, b in itertools.pairwise(c)] or [(*c[0], *c[0], hw)]
        if ring:
            rings.append((hull([(*q, *q) for q in c]), c))
    return Ink(segs, list(texts), rings, area)


def plot(cli: str, text: str, frames=(), timeout: float = 60.0) -> Ink:
    """Plot one sheet's text with kicad-cli and read the ink back."""
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_captions_") as td:
        src = Path(td, "s.kicad_sch")
        src.write_bytes(text.encode("utf-8"))
        proc = subprocess.run(
            [cli, "sch", "export", "svg", "--exclude-drawing-sheet", "-o", td, str(src)],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, check=False)
        out = Path(td, "s.svg")
        if proc.returncode != 0 or not out.is_file():
            why = proc.stderr.decode("utf-8", errors="replace").strip()[-200:]
            msg = f"kicad-cli could not plot the sheet: {why or proc.returncode}"
            raise CaptionPassError(msg)
        return read_svg(out.read_text(encoding="utf-8"), frames)


# ---------------------------------------------------------------- finished plots compared
def landed(full: Ink, bare: Ink) -> list[tuple]:
    """The captions of a plot: its texts minus the texts of the same sheet without captions."""
    def key(t, b):
        return t, tuple(round(v, 2) for v in b)
    rest = [key(t, b) for t, b in bare.texts]
    out = []
    for t, b in full.texts:
        if key(t, b) in rest:
            rest.remove(key(t, b))
        else:
            out.append((t, b))
    return out


def overlaps(full: Ink, bare: Ink, index: SegIndex) -> list[tuple[str, str]]:
    """Captions lying on something in a finished plot: ``(caption, what)``. ``index`` holds
    the strokes of ``bare``."""
    caps, out = landed(full, bare), []
    for i, (t, b) in enumerate(caps):
        c = center(b)
        if index.count(b, 1e-6):
            out.append((t, "line"))
        if any(in_ring(c, r) for box, r in bare.rings if box_dist(box, (*c, *c)) <= 0):
            out.append((t, "inside a shape"))
        out += [(t, f"text {u}") for u, v in [*bare.texts, *caps[i + 1:]] if max(gaps(b, v)) < 0]
    return out


def text_overlaps(sch_path: Path | str) -> list[tuple[str, str]]:
    """The pairs of texts of a sheet, of any kind, that KiCad plots over one another. Two pin
    texts that touch inside a symbol of KiCad's own touch on every sheet and are left out."""
    from silkrein.core.cli import find_kicad_cli
    text = Path(sch_path).read_text(encoding="utf-8")
    texts = plot(find_kicad_cli(), text).texts
    found = _touching(texts)
    if not found:
        return []
    own = Counter(_touching(plot(find_kicad_cli(), _symbols_alone(text)).texts))
    out = []
    for pair in found:
        if own[pair]:
            own[pair] -= 1
        else:
            out.append(pair)
    return out


def _touching(texts) -> list[tuple[str, str]]:
    return [(t, u) for (t, a), (u, b) in itertools.combinations(texts, 2) if max(gaps(a, b)) < 0]


def _symbols_alone(text: str) -> str:
    """The sheet with its symbols where they are, and nothing else a text could be part of."""
    root = sexpr.loads(text)
    drawn = {"wire", "bus", "bus_entry", "label", "global_label", "hierarchical_label", "text",
             "text_box", "junction", "no_connect", "sheet", "polyline", "rectangle"}
    kept = [k for k in root if not (isinstance(k, list) and sexpr.tag_of(k) in drawn)]
    for symbol in sexpr.find_all(kept, "symbol"):
        for prop in sexpr.find_all(symbol, "property"):
            prop.append([Symbol("hide"), Symbol("yes")])
    return dumps(kept)
