"""Datasheet plots with known data for the curve reader's tests (#593): a small vector
PDF, written without a PDF library. Coordinates are points from the page's lower left."""
from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Sequence
from pathlib import Path

PAGE = (612, 792)
Rgb = tuple[float, float, float]
BLACK, GREY = (0.0, 0.0, 0.0), (0.6, 0.6, 0.6)
RED, BLUE, GREEN = (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.04, 0.6, 0.0)


class Sheet:
    """One page's content stream."""

    def __init__(self) -> None:
        self.ops: list[str] = []

    def line(self, points: Sequence[tuple[float, float]], colour: Rgb = BLACK, width: float = 0.4,
             dash: Sequence[float] = (), clip: tuple[float, ...] | None = None) -> None:
        way = " ".join(f"{x:.4f} {y:.4f} {'l' if i else 'm'}" for i, (x, y) in enumerate(points))
        cut = (f"{clip[0]:.2f} {clip[1]:.2f} {clip[2] - clip[0]:.2f} {clip[3] - clip[1]:.2f} "
               "re W n " if clip else "")
        self.ops.append(f"q {cut}{colour[0]} {colour[1]} {colour[2]} RG {width} w "
                        f"[{' '.join(map(str, dash))}] 0 d {way} S Q")

    def text(self, x: float, y: float, text: str, size: float = 7, *, up: bool = False,
             centre: bool = False, right: bool = False) -> None:
        # Courier: every letter is 0.6 of its size wide
        wide = 0.6 * size * len(text)
        shift = wide / 2 if centre else wide if right else 0
        x, y = (x, y - shift) if up else (x - shift, y)
        turn = "0 1 -1 0" if up else "1 0 0 1"
        raw = text.translate({ord("("): r"\(", ord(")"): r"\)"})
        self.ops.append(f"BT /F1 {size} Tf {turn} {x:.3f} {y:.3f} Tm ({raw}) Tj ET")

    def picture(self, x0: float, y0: float, x1: float, y1: float) -> None:
        self.ops.append(f"q {x1 - x0} 0 0 {y1 - y0} {x0} {y0} cm /Im1 Do Q")


def write(path: Path, *sheets: Sheet) -> Path:
    grey = bytes((x * 7 + y * 13) % 256 for y in range(40) for x in range(40))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
               (b"<< /Type /XObject /Subtype /Image /Width 40 /Height 40 /ColorSpace /DeviceGray "
                b"/BitsPerComponent 8 /Length %d >>\nstream\n%s\nendstream" % (len(grey), grey))]
    kids = []
    for s in sheets:
        stream = "\n".join(s.ops).encode("cp1252")
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
        kids.append(len(objects) + 1)
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
                       b"/Resources << /Font << /F1 3 0 R >> /XObject << /Im1 4 0 R >> >> >>"
                       % (*PAGE, len(objects)))
    objects[1] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (
        len(kids), b" ".join(b"%d 0 R" % k for k in kids))
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, xref)
    path.write_bytes(out)
    return path


class Axis:
    """``ticks`` is ``{value: label}``. A log axis also gets its minor gridlines."""

    def __init__(self, lo: float, hi: float, ticks: dict[float, str], *, log: bool = False) -> None:
        self.lo, self.hi, self.ticks, self.log = lo, hi, ticks, log

    def part(self, v: float) -> float:
        if self.log:
            return math.log10(v / self.lo) / math.log10(self.hi / self.lo)
        return (v - self.lo) / (self.hi - self.lo)

    def minor(self) -> list[float]:
        if not self.log:
            return []
        first, last = math.floor(math.log10(self.lo)), math.ceil(math.log10(self.hi))
        return [k * 10.0 ** d for d in range(first, last) for k in range(2, 10)
                if self.lo < k * 10.0 ** d < self.hi]

    def spread(self, n: int) -> list[float]:
        return [self.lo * (self.hi / self.lo) ** (i / (n - 1)) if self.log
                else self.lo + (self.hi - self.lo) * i / (n - 1) for i in range(n)]


def percent() -> Axis:
    return Axis(0, 100, {v: str(v) for v in range(0, 101, 20)})


def decades(lo: int, hi: int, labels: Sequence[str]) -> Axis:
    ticks = {10.0 ** e: t for e, t in zip(range(lo, hi + 1), labels, strict=True)}
    return Axis(10.0 ** lo, 10.0 ** hi, ticks, log=True)


class Chart:
    """A plot in ``box`` (x0, y0, x1, y1) of a sheet."""

    def __init__(self, sheet: Sheet, box: tuple[float, float, float, float], x: Axis, y: Axis,
                 x_title: str = "Load Current (A)", y_title: str = "Efficiency (%)",
                 caption: str = "Figure 1. Efficiency vs Load Current") -> None:
        self.s, self.box, self.x, self.y = sheet, box, x, y
        x0, y0, x1, y1 = box
        sheet.line([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], width=0.8)
        for v in [*x.ticks, *x.minor()]:
            at = self.at(v, y.lo)[0]
            sheet.line([(at, y0), (at, y1)], GREY, 0.3)
        for v in [*y.ticks, *y.minor()]:
            at = self.at(x.lo, v)[1]
            sheet.line([(x0, at), (x1, at)], GREY, 0.3)
        for v, t in x.ticks.items():
            self.x_label(self.at(v, y.lo)[0], y0 - 10, t)
        for v, t in y.ticks.items():
            sheet.text(x0 - 4, self.at(x.lo, v)[1] - 2.3, t, right=True)
        if x_title:
            sheet.text((x0 + x1) / 2, y0 - 21, x_title, centre=True)
        if y_title:
            sheet.text(x0 - 26, (y0 + y1) / 2, y_title, up=True, centre=True)
        if caption:
            sheet.text((x0 + x1) / 2, y0 - 38, caption, 8, centre=True)

    def x_label(self, x: float, y: float, text: str) -> None:
        """``10^-3`` is set as a power with a raised exponent."""
        base, _, power = text.partition("^")
        self.s.text(x, y, base, centre=True)
        if power:
            self.s.text(x + 0.3 * 7 * len(base) + 0.2, y + 3, power, 4.5)

    def at(self, x: float, y: float) -> tuple[float, float]:
        x0, y0, x1, y1 = self.box
        return x0 + self.x.part(x) * (x1 - x0), y0 + self.y.part(y) * (y1 - y0)

    def points(self, f: Callable[[float], float], n: int = 300) -> list[tuple[float, float]]:
        return [self.at(x, f(x)) for x in self.x.spread(n)]

    def curve(self, f: Callable[[float], float], colour: Rgb = BLACK, dash: Sequence[float] = (),
              *, pieces: bool = False, n: int = 300) -> None:
        """``pieces``: every chord is a stroke of its own."""
        pts = self.points(f, n)
        for run in itertools.pairwise(pts) if pieces else [pts]:
            self.s.line(run, colour, 1.0, dash, clip=self.box)

    def legend(self, entries: Sequence[tuple[str, Rgb, Sequence[float]]], x: float = 100,
               y: float = 50) -> None:
        for i, (text, colour, dash) in enumerate(entries):
            at = self.box[0] + x, self.box[1] + y - 10 * i
            self.s.line([(at[0], at[1] + 2.4), (at[0] + 20, at[1] + 2.4)], colour, 1.0, dash)
            self.s.text(at[0] + 24, at[1], text)


def efficiency(quiescent: float, resistance: float, drop: float) -> Callable[[float], float]:
    """A buck's efficiency in percent against its load in A, at 1.8 V out."""
    def f(i: float) -> float:
        out = 1.8 * i
        return 100 * out / (out + quiescent + drop * i + resistance * i * i)
    return f
