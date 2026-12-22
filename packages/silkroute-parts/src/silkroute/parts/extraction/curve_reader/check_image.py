"""#593 — the picture a person checks a traced plot against.

The plot as it is printed, and under it the same again, faded, with the stored points
drawn over it: one colour per series. It is drawn from the stored numbers and not from
the strokes, so a wrong axis shows as well. It holds the vendor's drawing, so it is
written beside the cached file and nowhere else.
"""
from __future__ import annotations

import itertools
import re
import struct
import zlib
from pathlib import Path

from silkroute.parts.extraction.characteristic_curves import CurveAxis, Plot
from silkroute.parts.extraction.curve_reader.page import Box, PageError, run_poppler

__all__ = ["COLOURS", "colour_of", "write_check_image"]

COLOURS = {"red": (230, 0, 0), "blue": (0, 60, 255), "green": (0, 150, 0),
           "orange": (255, 140, 0), "purple": (150, 0, 200), "cyan": (0, 180, 200),
           "brown": (130, 70, 20), "pink": (255, 80, 180), "black": (0, 0, 0),
           "olive": (130, 130, 0)}
DPI = 180
_ROOM = (48, 24, 42, 62)                # points around the frame: tick labels and titles


def colour_of(i: int) -> str:
    """The colour of series ``i``. They repeat after the tenth."""
    return list(COLOURS)[i % len(COLOURS)]


def _crop(pdf: Path | str, page: int, box: Box) -> tuple[int, int, bytearray]:
    """``(width, height, rgb)`` of a part of a page."""
    k = DPI / 72
    x, y = round(box[0] * k), round(box[1] * k)
    data = run_poppler("pdftoppm", "-r", str(DPI), "-f", str(page), "-l", str(page),
                       "-x", str(x), "-y", str(y), "-W", str(round((box[2] - box[0]) * k)),
                       "-H", str(round((box[3] - box[1]) * k)), Path(pdf).resolve())
    head = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255\s", data)
    if head is None or len(data) - head.end() < int(head[1]) * int(head[2]) * 3:
        msg = f"page {page}: pdftoppm gave no picture"
        raise PageError(msg)
    return int(head[1]), int(head[2]), bytearray(data[head.end():])


def _place(axis: CurveAxis, value: float) -> float:
    """0 at the axis's low end, 1 at its high end."""
    lo, hi = axis.along(axis.min), axis.along(axis.max)
    return (axis.along(value) - lo) / (hi - lo)


def _draw(rgb: bytearray, size: tuple[int, int], a: tuple[float, float],
          b: tuple[float, float], colour: tuple[int, int, int]) -> None:
    """A line two pixels thick."""
    steps = max(1, int(max(abs(b[0] - a[0]), abs(b[1] - a[1]))))
    for i in range(steps + 1):
        x, y = (round(p + (q - p) * i / steps) for p, q in zip(a, b, strict=True))
        for px, py in ((x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)):
            if 0 <= px < size[0] and 0 <= py < size[1]:
                at = 3 * (py * size[0] + px)
                rgb[at:at + 3] = bytes(colour)


def _png(width: int, height: int, rgb: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    row = 3 * width
    lines = b"".join(b"\0" + rgb[i:i + row] for i in range(0, row * height, row))
    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(lines, 6))
            + chunk(b"IEND", b""))


def write_check_image(pdf: Path | str, plot: Plot, out: Path) -> Path:
    """Write ``plot``'s check image; :class:`PageError` when the page cannot be drawn."""
    x0, y0, x1, y1 = plot.box
    left, top = max(0.0, x0 - _ROOM[0]), max(0.0, y0 - _ROOM[1])
    width, height, rgb = _crop(pdf, plot.page, (left, top, x1 + _ROOM[2], y1 + _ROOM[3]))
    over = bytearray(255 - (255 - v) // 3 for v in rgb)
    k = DPI / 72
    for i, s in enumerate(plot.series):
        def spot(p: list[float]) -> tuple[float, float]:
            return ((x0 + _place(plot.x, p[0]) * (x1 - x0) - left) * k,
                    (y1 - _place(plot.y, p[1]) * (y1 - y0) - top) * k)
        for a, b in itertools.pairwise(s.points):
            if not any(lo <= a[0] and b[0] <= hi and lo < hi for lo, hi in s.gaps):
                _draw(over, (width, height), spot(a), spot(b), COLOURS[colour_of(i)])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(_png(width, 2 * height, bytes(rgb + over)))
    return out
