"""Vector primitives of one datasheet page region (stdlib only).

``pdftocairo -svg`` writes every stroke and fill of the page as a ``<path>``
(text is ``<use>`` of glyph outlines and is read from ``pdftotext -bbox``
instead). This module flattens those paths into page-point coordinates
(origin top-left, y down: the same frame as ``pdftotext -bbox``) and keeps the
ones inside a region.

Run on an untrusted PDF only through ``python -I`` (no site, no cwd on the
path), from this directory, never from the download directory.
"""
from __future__ import annotations

import re
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_TOK = re.compile(rf"[MLCZHVmlczhv]|{_NUM}")
_SVG = "{http://www.w3.org/2000/svg}"


@dataclass
class Prim:
    """One drawn path: its subpaths as point lists, whether it is filled /
    stroked, and whether any piece was a curve."""

    subpaths: list[list[tuple[float, float]]]
    filled: bool
    stroked: bool
    curved: bool
    width: float = 0.0
    fill: str = ""
    stroke: str = ""
    order: int = 0
    closed: list[bool] = field(default_factory=list)

    @property
    def points(self) -> list[tuple[float, float]]:
        return [p for sp in self.subpaths for p in sp]

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        xs = [p[0] for p in self.points]
        ys = [p[1] for p in self.points]
        return (min(xs), min(ys), max(xs), max(ys))


def _matrix(tf: str | None) -> tuple[float, ...]:
    if not tf:
        return (1, 0, 0, 1, 0, 0)
    m = re.match(r"matrix\(([^)]*)\)", tf)
    if not m:
        return (1, 0, 0, 1, 0, 0)
    a, b, c, d, e, f = (float(v) for v in re.split(r"[ ,]+", m.group(1).strip()))
    return (a, b, c, d, e, f)


def _apply(m, x, y):
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def _parse_d(d: str, m) -> tuple[list[list[tuple[float, float]]], bool, list[bool]]:
    toks = _TOK.findall(d)
    i = 0
    subs: list[list[tuple[float, float]]] = []
    closed: list[bool] = []
    cur: list[tuple[float, float]] = []
    curved = False
    cmd = None
    x = y = 0.0

    def num():
        nonlocal i
        v = float(toks[i])
        i += 1
        return v

    while i < len(toks):
        t = toks[i]
        if re.fullmatch("[MLCZHVmlczhv]", t):
            cmd = t
            i += 1
            if cmd in "Zz":
                if cur:
                    subs.append(cur)
                    closed.append(True)
                cur = []
                continue
        if cmd in ("M", "m"):
            if cur:
                subs.append(cur)
                closed.append(False)
            x, y = num(), num()
            cur = [(x, y)]
            cmd = "L" if cmd == "M" else "l"
        elif cmd == "L":
            x, y = num(), num()
            cur.append((x, y))
        elif cmd == "C":
            pts = [(num(), num()) for _ in range(3)]
            x0, y0 = x, y
            for k in (1, 2, 3, 4):  # sample the cubic, keeps arcs/humps as polylines
                s = k / 4
                bx = ((1 - s) ** 3 * x0 + 3 * (1 - s) ** 2 * s * pts[0][0]
                      + 3 * (1 - s) * s * s * pts[1][0] + s ** 3 * pts[2][0])
                by = ((1 - s) ** 3 * y0 + 3 * (1 - s) ** 2 * s * pts[0][1]
                      + 3 * (1 - s) * s * s * pts[1][1] + s ** 3 * pts[2][1])
                cur.append((bx, by))
            x, y = pts[2]
            curved = True
        elif cmd == "H":
            x = num()
            cur.append((x, y))
        elif cmd == "V":
            y = num()
            cur.append((x, y))
        else:  # relative commands do not occur in pdftocairo output
            msg = f"unsupported path command {cmd!r}"
            raise ValueError(msg)
    if cur:
        subs.append(cur)
        closed.append(False)
    subs = [[_apply(m, px, py) for px, py in sp] for sp in subs]
    return subs, curved, closed


def page_prims(pdf: str, page: int, region: tuple[float, float, float, float]) -> list[Prim]:
    """Every path of ``page`` whose bbox lies inside ``region`` (x0, y0, x1, y1)."""
    svg = subprocess.run(["pdftocairo", "-svg", "-f", str(page), "-l", str(page), pdf, "-"],
                         check=True, capture_output=True).stdout
    root = ET.fromstring(svg)
    out: list[Prim] = []
    seen: list[Prim] = []  # paint order over the whole page

    def walk(node, inherited_tf):
        for child in node:
            tag = child.tag.replace(_SVG, "")
            if tag in ("defs", "clipPath", "mask"):
                continue
            if tag == "path":
                m = _matrix(child.get("transform"))
                subs, curved, closed = _parse_d(child.get("d", ""), m)
                if not subs:
                    continue
                fill = child.get("fill", "black")
                prim = Prim(subs, filled=fill not in ("none",), stroked=child.get("stroke")
                            not in (None, "none"), curved=curved,
                            width=float(child.get("stroke-width", 0) or 0) * abs(m[3] or 1),
                            fill=fill, stroke=child.get("stroke", "none"),
                            order=len(seen), closed=closed)
                seen.append(prim)
                x0, y0, x1, y1 = prim.bbox
                if (x0 >= region[0] and x1 <= region[2] and y0 >= region[1] and y1 <= region[3]):
                    out.append(prim)
            elif tag == "g":
                walk(child, inherited_tf)

    walk(root, None)
    return out


@dataclass
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


def page_words(pdf: str, page: int, region) -> list[Word]:
    """``pdftotext -bbox`` words of ``page`` inside ``region``, with adjacent
    pieces of one label (``V`` + ``IN1`` subscript, ``INTV`` + ``CC``) joined."""
    html = subprocess.run(["pdftotext", "-f", str(page), "-l", str(page), "-bbox", pdf, "-"],
                          check=True, capture_output=True, text=True).stdout
    words = []
    for m in re.finditer(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" '
                         r'yMax="([\d.]+)">([^<]*)</word>', html):
        x0, y0, x1, y1 = (float(m.group(k)) for k in range(1, 5))
        text = (m.group(5).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">"))
        # TI sets "kΩ" in a symbol font that pdftotext maps to "NŸ"
        text = text.replace("NŸ", "kΩ").replace("Ÿ", "Ω")
        if region[0] <= x0 and x1 <= region[2] and region[1] <= y0 and y1 <= region[3]:
            words.append(Word(text, x0, y0, x1, y1))
    words.sort(key=lambda w: (round(w.cy), w.x0))
    merged: list[Word] = []
    for w in sorted(words, key=lambda w: w.x0):
        for mw in merged:
            # a subscript piece starts where the previous piece ends and sits
            # within a few points of its baseline
            if abs(w.x0 - mw.x1) < 0.6 and abs(w.cy - mw.cy) < 3.0:
                mw.text += w.text
                mw.x1 = w.x1
                mw.y0, mw.y1 = min(mw.y0, w.y0), max(mw.y1, w.y1)
                break
        else:
            merged.append(Word(w.text, w.x0, w.y0, w.x1, w.y1))
    return merged
