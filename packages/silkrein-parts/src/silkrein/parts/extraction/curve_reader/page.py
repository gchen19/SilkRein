"""#593 — what one datasheet page draws and prints, in one frame.

Poppler does the PDF work: ``pdftocairo -svg`` writes every stroke, fill and image
of a page with its colour, width, dash pattern and clip, and ``pdftotext -bbox``
every word with its box. This module flattens the first into polylines and joins
the second into lines of text. Everything is in points, from the page's top left
corner, y down.

The PDF is a stranger's: it is only ever read by poppler, with a time limit, and
nothing in it is run.
"""
from __future__ import annotations

import html
import math
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["Box", "Page", "PageError", "Path2D", "Text", "poppler", "read_page"]

Point = tuple[float, float]
Box = tuple[float, float, float, float]
Matrix = tuple[float, float, float, float, float, float]

TIMEOUT_S = 120
MAX_SVG_BYTES = 80 * 1024 * 1024
_IDENTITY: Matrix = (1, 0, 0, 1, 0, 0)
_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_TOKEN = re.compile(rf"[A-Za-z]|{_NUM}")
_HREF = "{http://www.w3.org/1999/xlink}href"


class PageError(RuntimeError):
    """A page that poppler cannot give us, with the reason."""


@dataclass(frozen=True)
class Path2D:
    """One drawn polyline. ``dash`` is its on/off pattern in points, ``()`` for a
    solid line; ``width`` is in points; ``path`` tells which drawn path it is part of."""

    points: tuple[Point, ...]
    stroke: str | None                # "#rrggbb"
    fill: str | None
    width: float
    dash: tuple[float, ...]
    closed: bool
    path: int
    clip: Box | None = None

    @property
    def box(self) -> Box:
        xs, ys = zip(*self.points, strict=True)
        return min(xs), min(ys), max(xs), max(ys)


@dataclass(frozen=True)
class Text:
    """A word, or a run of words on one line."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    upright: bool = True

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def box(self) -> Box:
        return self.x0, self.y0, self.x1, self.y1


@dataclass
class Page:
    """The strokes and fills, the images' boxes and the words of one page."""

    number: int
    width: float
    height: float
    paths: list[Path2D]
    images: list[Box]
    words: list[Text] = field(default_factory=list)


def poppler(tool: str) -> str:
    """The path of a poppler program, or :class:`PageError`."""
    exe = shutil.which(tool)
    if exe is None:
        msg = f"{tool} is not on PATH: reading curves needs poppler-utils"
        raise PageError(msg)
    return exe


def run_poppler(tool: str, *args: str | Path) -> bytes:
    """What ``tool`` writes to stdout. Its own words on failure are shortened."""
    try:
        done = subprocess.run([poppler(tool), *map(str, args)], capture_output=True,
                              stdin=subprocess.DEVNULL, check=False, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        msg = f"{tool} took more than {TIMEOUT_S} s"
        raise PageError(msg) from None
    if done.returncode != 0 or not done.stdout:
        said = done.stderr.decode("utf-8", "replace").strip().splitlines()
        msg = f"{tool} failed: {said[-1][:200] if said else 'no output'}"
        raise PageError(msg)
    return done.stdout


# --- drawing ----------------------------------------------------------------

def _matrix(text: str | None) -> Matrix:
    m = re.fullmatch(r"\s*matrix\(([^)]*)\)\s*", text or "")
    if not m:
        return _IDENTITY
    a, b, c, d, e, f = (float(v) for v in re.split(r"[ ,]+", m[1].strip()))
    return a, b, c, d, e, f


def _times(m: Matrix, n: Matrix) -> Matrix:
    """``m`` after ``n``: a point goes through ``n`` first."""
    a, b, c, d, e, f = m
    p, q, r, s, t, u = n
    return (a * p + c * q, b * p + d * q, a * r + c * s, b * r + d * s,
            a * t + c * u + e, b * t + d * u + f)


def _apply(m: Matrix, x: float, y: float) -> Point:
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


def _bezier(p0: Point, p1: Point, p2: Point, p3: Point) -> Iterator[Point]:
    """Eight chords of a cubic: on a curve an inch long that is within 0.1 pt."""
    for k in range(1, 9):
        s = k / 8
        w = ((1 - s) ** 3, 3 * (1 - s) ** 2 * s, 3 * (1 - s) * s * s, s ** 3)
        yield (sum(c * p[0] for c, p in zip(w, (p0, p1, p2, p3), strict=True)),
               sum(c * p[1] for c, p in zip(w, (p0, p1, p2, p3), strict=True)))


def _subpaths(d: str) -> list[tuple[list[Point], bool]]:
    """``(points, closed)`` for each subpath. Poppler writes only M, L, C, H, V, Z."""
    out: list[tuple[list[Point], bool]] = []
    tokens = _TOKEN.findall(d)
    i, cmd = 0, ""
    points: list[Point] = []

    def take(n: int) -> list[float]:
        nonlocal i
        i += n
        return [float(t) for t in tokens[i - n:i]]

    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
        if cmd in ("Z", "z"):
            if points:
                out.append(([*points, points[0]], True))
                points = points[:1]        # a path may go on from where it was closed
            cmd = ""
        elif cmd == "M":
            if len(points) > 1:
                out.append((points, False))
            x, y = take(2)
            points, cmd = [(x, y)], "L"
        elif cmd == "L":
            x, y = take(2)
            points.append((x, y))
        elif cmd == "H":
            points.append((take(1)[0], points[-1][1]))
        elif cmd == "V":
            points.append((points[-1][0], take(1)[0]))
        elif cmd == "C":
            a = take(6)
            points.extend(_bezier(points[-1], (a[0], a[1]), (a[2], a[3]), (a[4], a[5])))
        else:
            msg = f"a path command that is not read: {cmd or tokens[i]!r}"
            raise PageError(msg)
    if len(points) > 1:
        out.append((points, False))
    return out


def _colour(text: str | None) -> str | None:
    if text is None or text == "none":
        return None
    m = re.fullmatch(r"rgb\(([^)]*)\)", text)
    if not m:
        return "#000000" if text == "black" else text
    parts = [float(p.strip().rstrip("%")) for p in m[1].split(",")]
    scale = 2.55 if "%" in m[1] else 1.0
    return "#" + "".join(f"{min(255, max(0, round(p * scale))):02x}" for p in parts)


def _meet(a: Box | None, b: Box | None) -> Box | None:
    if a is None or b is None:
        return a or b
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _bounds(points: Iterable[Point]) -> Box:
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


class _Drawing:
    """Walks one page's SVG."""

    def __init__(self, root: ET.Element) -> None:
        self.paths: list[Path2D] = []
        self.images: list[Box] = []
        self._ids = {e.get("id"): e for e in root.iter() if e.get("id")}
        self._count = 0
        self._walk(root, _IDENTITY, None)

    def _clip(self, node: ET.Element, m: Matrix) -> Box | None:
        ref = re.fullmatch(r"url\(#([^)]*)\)", node.get("clip-path") or "")
        shape = self._ids.get(ref[1]) if ref else None
        points = [_apply(m, *p) for e in (shape if shape is not None else ())
                  if e.get("d") for sub, _ in _subpaths(e.get("d", "")) for p in sub]
        return _bounds(points) if points else None

    def _walk(self, node: ET.Element, m: Matrix, clip: Box | None) -> None:
        for child in node:
            tag = child.tag.rsplit("}", 1)[-1]
            if tag in ("defs", "clipPath", "mask", "pattern", "symbol"):
                continue
            here = _meet(clip, self._clip(child, m))
            inner = _times(m, _matrix(child.get("transform")))
            if tag == "g":
                self._walk(child, inner, here)
            elif tag == "path":
                self._path(child, inner, here)
            elif tag in ("use", "image"):
                self._image(child, inner, here)

    def _image(self, node: ET.Element, m: Matrix, clip: Box | None) -> None:
        target = self._ids.get((node.get(_HREF) or "").lstrip("#")) if (
            node.tag.endswith("use")) else node
        if target is None or not target.tag.endswith("image"):
            return                                      # a glyph
        w, h = (float(target.get(k) or 0) for k in ("width", "height"))
        box = _meet(_bounds([_apply(m, x, y) for x in (0, w) for y in (0, h)]), clip)
        if box and box[0] < box[2] and box[1] < box[3]:
            self.images.append(box)

    def _path(self, node: ET.Element, m: Matrix, clip: Box | None) -> None:
        self._count += 1
        # cairo draws a stroke in the pen's own units
        scale = math.sqrt(abs(m[0] * m[3] - m[1] * m[2]))
        stroke = _colour(node.get("stroke"))
        dash = tuple(float(v) * scale for v in re.findall(
            _NUM, node.get("stroke-dasharray") or "")) if stroke else ()
        for points, closed in _subpaths(node.get("d", "")):
            self.paths.append(Path2D(
                tuple(_apply(m, *p) for p in points), stroke, _colour(node.get("fill"))
                if node.get("fill") else (None if stroke else "#000000"),
                float(node.get("stroke-width") or 1) * scale if stroke else 0.0,
                dash if any(dash) else (), closed, self._count, clip))


# --- text -------------------------------------------------------------------

_WORD = re.compile(r'<word xMin="([-\d.]+)" yMin="([-\d.]+)" xMax="([-\d.]+)" '
                   r'yMax="([-\d.]+)">(.*?)</word>', re.DOTALL)
_PAGE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)"')


def _is_upright(text: str, width: float, height: float) -> bool:
    """Is a word set along x? Poppler does not say. A number always counts as upright:
    a narrow ``90`` is taller than it is wide, and rotated tick labels are rare."""
    if len(text) < 3 or re.fullmatch(r"[^A-Za-z]*\d[^A-Za-z]*", text):
        return True
    return width >= height


def _words(source: str) -> list[Text]:
    out = []
    for m in _WORD.finditer(source):
        x0, y0, x1, y1 = (float(v) for v in m.groups()[:4])
        text = html.unescape(m[5]).strip()
        if text and x1 > x0 and y1 > y0:
            out.append(Text(text, x0, y0, x1, y1, _is_upright(text, x1 - x0, y1 - y0)))
    return out


def read_page(pdf: Path | str, number: int) -> Page:
    """Page ``number`` (from 1) of ``pdf``, or :class:`PageError`."""
    pdf = Path(pdf).resolve()
    at = ("-f", str(number), "-l", str(number))
    svg = run_poppler("pdftocairo", "-svg", *at, pdf, "-")
    if len(svg) > MAX_SVG_BYTES:
        msg = f"page {number} draws too much to read ({len(svg) // 2 ** 20} MB)"
        raise PageError(msg)
    try:
        root = ET.fromstring(svg)
        drawing = _Drawing(root)
    except (ET.ParseError, ValueError, IndexError) as e:
        msg = f"page {number}: its drawing cannot be read: {type(e).__name__}"
        raise PageError(msg) from e
    text = run_poppler("pdftotext", "-bbox", *at, pdf, "-").decode("utf-8", "replace")
    size = _PAGE.search(text)
    box = [float(v) for v in (root.get("viewBox") or "0 0 0 0").split()]
    if not size or abs(float(size[1]) - box[2]) > 1 or abs(float(size[2]) - box[3]) > 1:
        msg = f"page {number}: its text and its drawing do not share one frame"
        raise PageError(msg)
    return Page(number, box[2], box[3], drawing.paths, drawing.images, _words(text))
