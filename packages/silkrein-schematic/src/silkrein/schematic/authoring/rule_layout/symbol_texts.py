"""The texts that a symbol draws itself, beside its reference, its value and its pins: the
``RotaryEncoder`` under a switch. Nobody can move them, so a wire has to go round."""

from __future__ import annotations

import re
from functools import lru_cache

from silkrein.parts.authoring.symbol_lib import select_body_style
from silkrein.schematic.authoring.sch.geometry import rotate_2d

from .grid import TEXT_H, drawn_width

_TEXT = re.compile(
    r'\(text\s+"((?:[^"\\]|\\.)*)"\s*\(at\s+(-?[\d.]+)\s+(-?[\d.]+)(?:\s+(-?[\d.]+))?\)'
    r"((?:(?!\(text\s|\(pin\s|\(symbol\s).)*)",
    re.DOTALL,
)
_SIZE = re.compile(r"\(size\s+([\d.]+)")
_JUSTIFY = re.compile(r"\(justify\s+([a-z ]+)\)")
_LINE = 1.62  # from one line to the next, by the height of a letter
_FONT = 1.27  # the height the widths of the letters are for


@lru_cache(maxsize=512)
def _local(block):
    """``[(text, its point, the way it runs, (from, to) along that way, (from, to) upward)]`` of
    one symbol, in the frame of the library, Y up."""
    out = []
    for said, x, y, turn, rest in _TEXT.findall(select_body_style(block)):
        if re.search(r"\(hide\b(?!\s+no)|\bhide\)", rest):
            continue
        size = float(m[1]) if (m := _SIZE.search(rest)) else _FONT
        just = m[1].split() if (m := _JUSTIFY.search(rest)) else ()
        lines, k = re.sub(r"(?:\\n)+$", "", said).split("\\n"), size / _FONT  # KiCad drops the last
        if not "".join(lines).strip():
            continue
        wide = max(map(drawn_width, lines)) * k
        tall = (len(lines) - 1) * _LINE * size + TEXT_H * k
        x0 = 0.0 if "left" in just else -wide if "right" in just else -wide / 2
        y0 = 0.0 if "bottom" in just else -tall if "top" in just else -tall / 2
        way = (0, 1) if turn and float(turn) % 1800 in (90, 900) else (1, 0)  # tenths of a degree
        out.append((" ".join(lines), (float(x), float(y)), way, (x0, x0 + wide), (y0, y0 + tall)))
    return out


def symbol_texts(d, ref):
    """``[(text, drawn box)]`` of the texts of a placed part that reach out of its body. Those of
    a package with several units on one body are not looked at."""
    part = d.parts[ref]
    if d.cat.is_multi_unit(part.symbol):
        return []

    def turned(x, y):
        x, y = rotate_2d(x, -y, part.rotation_deg)
        return (-x if part.mirror == "y" else x), (-y if part.mirror == "x" else y)

    x0, y0, x1, y1 = d.body(ref)
    out = []
    for text, at, way, along, over in _local(d.cat.block(part.symbol)):
        (x, y), (dx, dy) = turned(*at), turned(*way)
        x, y = x + part.at_mm[0], y + part.at_mm[1]
        run = sorted(v * round(dx + dy) for v in along)
        rise = (-over[1], -over[0])  # a turned text still reads from the left or from below
        if part.mirror and (round(dx) == 1 or (way == (0, 1) and round(dy) != 1)):
            rise = over  # so KiCad plots a mirrored part
        a, b = (run, rise) if round(dx) else (rise, run)
        box = (x + a[0], y + b[0], x + a[1], y + b[1])
        if box[0] < x0 or box[1] < y0 or box[2] > x1 or box[3] > y1:
            out.append((text, box))
    return out
