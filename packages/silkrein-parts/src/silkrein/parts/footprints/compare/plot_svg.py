"""#597 — a comparison chart as SVG, drawn here and not in the browser.

Each chart comes in two widths, of which the page shows one, so that its text keeps its size
on a phone. Colours are CSS classes: the page has a light and a dark set.
"""
from __future__ import annotations

from html import escape
from itertools import pairwise

from .scales import Scale, scale_for, tick_texts

#: ``(width, height, left, right, top, bottom)`` of the wide and the narrow drawing.
WIDE = (600, 340, 52, 20, 36, 46)
NARROW = (340, 280, 50, 10, 36, 46)
_DASH = ("", "7 4", "2 4", "9 3 2 3")
_LABEL_ROOM = 96            # beside the curves, for the parts' names
_LONGEST_NAME = 13          # that room holds
_APART = 15                 # two names closer than this would overlap


def axes_of(chart: dict) -> tuple[Scale, Scale]:
    points = [p for s in chart["series"] for p in s["points"]]
    return (scale_for([p[0] for p in points], log=chart["x"]["scale"] == "log"),
            scale_for([p[1] for p in points], log=chart["y"]["scale"] == "log"))


def _runs(points: list[list[float]], gaps: list[list[float]]) -> list[list[list[float]]]:
    """The points in the pieces the curve was drawn in."""
    runs = [[points[0]]]
    for a, b in pairwise(points):
        middle = (a[0] + b[0]) / 2
        if any(lo <= middle <= hi for lo, hi in gaps):
            runs.append([])
        runs[-1].append(b)
    return [r for r in runs if len(r) > 1]


def _thin(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Without the points that are under half a unit from the last one kept."""
    out = [points[0]]
    for p in points[1:-1]:
        if abs(p[0] - out[-1][0]) + abs(p[1] - out[-1][1]) >= 0.8:
            out.append(p)
    return [*out, points[-1]]


class _Frame:
    def __init__(self, chart: dict, size: tuple[int, ...], *, names: bool) -> None:
        self.width, self.height, left, right, top, bottom = size
        self.x, self.y = axes_of(chart)
        self.x0, self.x1 = left, self.width - right - (_LABEL_ROOM if names else 0)
        self.y0, self.y1 = top, self.height - bottom

    def at(self, x: float, y: float) -> tuple[float, float]:
        return (self.x0 + self.x.part(x) * (self.x1 - self.x0),
                self.y1 - self.y.part(y) * (self.y1 - self.y0))


def _text(x: float, y: float, text: str, anchor: str = "middle", cls: str = "tick",
          turn: bool = False) -> str:
    spin = f' transform="rotate(-90 {x:.1f} {y:.1f})"' if turn else ""
    return (f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" class="{cls}"{spin}>'
            f'{escape(text)}</text>')


def _axis_name(name: str, unit: str) -> str:
    return f"{name}, {unit}" if unit else name


def _grid(f: _Frame, chart: dict) -> list[str]:
    out, room = [], 0.0
    y_texts, y_unit = tick_texts(f.y.ticks, chart["y"]["unit"])
    x_texts, x_unit = tick_texts(f.x.ticks, chart["x"]["unit"])
    out.append(_text(2, 12, _axis_name(chart["y"]["label"], y_unit), "start", "name"))
    for v, text in zip(f.y.ticks, y_texts, strict=True):
        y = f.at(f.x.low, v)[1]
        out.append(f'<line x1="{f.x0}" x2="{f.x1:.1f}" y1="{y:.1f}" y2="{y:.1f}" class="grid"/>')
        out.append(_text(f.x0 - 7, y + 4, text, "end"))
    for v, text in zip(f.x.ticks, x_texts, strict=True):
        x = f.at(v, f.y.low)[0]
        half = 3.4 * len(text)
        middle = min(x, f.width - half - 1)
        if middle - half >= room:           # a crowded label is left out
            out.append(_text(middle, f.y1 + 17, text))
            room = middle + half + 6
        out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{f.y1}" y2="{f.y1 + 4}" class="axis"/>')
    out.append(f'<line x1="{f.x0}" x2="{f.x1:.1f}" y1="{f.y1}" y2="{f.y1}" class="axis"/>')
    out.append(_text((f.x0 + f.x1) / 2, f.height - 8, _axis_name(chart["x"]["label"], x_unit),
                     cls="name"))
    return out


def _lines(f: _Frame, chart: dict) -> list[str]:
    out = []
    for s in chart["series"]:
        dash = _DASH[min(s["nth"], len(_DASH) - 1)]
        style = f' stroke-dasharray="{dash}"' if dash else ""
        for run in _runs(s["points"], s["gaps"]):
            way = " ".join(f"{x:.1f},{y:.1f}" for x, y in _thin([f.at(*p) for p in run]))
            out.append(f'<polyline points="{way}" class="line c{s["slot"]}"{style}/>')
    return out


def _end_names(f: _Frame, chart: dict) -> list[str] | None:
    """Each part's name at the right end of its curve, or ``None`` where they collide."""
    series = chart["series"]
    if len({s["mpn"] for s in series}) != len(series) or not 2 <= len(series) <= 4 \
            or any(len(s["mpn"]) > _LONGEST_NAME for s in series):
        return None
    ends = sorted((*reversed(f.at(*max(s["points"]))), s["mpn"]) for s in series)
    if any(b[0] - a[0] < _APART for a, b in pairwise(ends)):
        return None
    return [_text(x + 7, y + 4, name, "start", "end") for y, x, name in ends]


def _reference(f: _Frame, chart: dict) -> list[str]:
    ref = chart["reference"]
    if not ref or ref.get("outside"):
        return []
    x = f.at(ref["x"], f.y.low)[0]
    left = x > (f.x0 + f.x1) / 2
    return [f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{f.y0}" y2="{f.y1}" class="here"/>',
            _text(x + (4 if left else -4), f.y0 - 5, ref["label"], "end" if left else "start",
                  "end")]


def draw(chart: dict, number: int, *, narrow: bool = False) -> str:
    """The chart as an ``<svg>``. ``data-`` attributes tell the page's script the frame."""
    size = NARROW if narrow else WIDE
    f = _Frame(chart, size, names=not narrow)
    names = None if narrow else _end_names(f, chart)
    if names is None:
        f = _Frame(chart, size, names=False)
    about = (f"{chart['title']} at {chart['at']}: "
             f"{', '.join(dict.fromkeys(s['mpn'] for s in chart['series']))}. The values are in "
             f"the table below the chart.")
    body = [*_grid(f, chart), *_lines(f, chart), *(names or []), *_reference(f, chart)]
    return (
        f'<svg viewBox="0 0 {f.width} {f.height}" class="{"narrow" if narrow else "wide"}" '
        f'role="img" tabindex="0" aria-label="{escape(about, quote=True)}" data-chart="{number}" '
        f'data-x0="{f.x0}" data-x1="{f.x1}" data-y0="{f.y0}" data-y1="{f.y1}" '
        f'data-low="{f.x.low!r}" data-high="{f.x.high!r}" data-log="{int(f.x.log)}" '
        f'data-ylow="{f.y.low!r}" data-yhigh="{f.y.high!r}" data-ylog="{int(f.y.log)}">'
        f'{"".join(body)}<line class="cross" y1="{f.y0}" y2="{f.y1}" x1="0" x2="0"/></svg>')


__all__ = ["axes_of", "draw"]
