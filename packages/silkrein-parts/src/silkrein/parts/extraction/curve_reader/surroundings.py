"""#593 — what stands around a plot: axis titles, caption, and the conditions in them.

A curve's conditions come from three places, the nearer one first: its own label, the
plot's texts and caption, and the page's "unless otherwise noted" line. A nearer place
that gives a voltage in words that are not read (``12V VOUT Efficiency``) keeps the
page's line from filling in its own: the plot is known to differ then, only not how.
What differs from curve to curve is only the curve's own label's to say.

A page has its captions all under its plots or all over them. Where neither is clear, no
caption is taken.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace

from silkrein.parts.extraction.curve_reader.axes import Axis, Frame
from silkrein.parts.extraction.curve_reader.page import Page, Text
from silkrein.parts.extraction.curve_reader.text import DASHES, is_number, is_tick, lines_of
from silkrein.parts.footprints.triage_conditions import (
    CONDITION_UNITS,
    Given,
    read_conditions,
    to_unit,
)

__all__ = ["Caption", "Conditions", "axis_titles", "bare_voltages", "caption_of", "caption_side",
           "conditions_of", "figure_lines", "page_line", "told_apart_by"]

FIGURE = re.compile(r"(?:figure|fig\.?)\s*(\d+(?:[-.\u2010-\u2013]\d+)*[A-Za-z]?)", re.IGNORECASE)
# a caption, not a sentence that begins with "Figure 4 shows ..."
_CAPTION = re.compile(FIGURE.pattern + r"(?![-.\u2010-\u2013]?\d|[A-Za-z]|\s+"
                      r"(?:(?:show|illustrate|depict|describe|give|present|plot|compare)s?"
                      r"|is|are|and|to|through|for|in)\b)", re.IGNORECASE)
# the first word of one: that of the next plot can stand close to the end of this one's
_FIG = re.compile(r"fig(?:ure|\.)", re.IGNORECASE)
_BELOW = 75.0                   # how far from its frame a caption may stand
_OTHERWISE = re.compile(r"\bunless otherwise|\bexcept as noted", re.IGNORECASE)


@dataclass(frozen=True)
class Caption:
    """``notes`` are the lines between the plot and its caption."""

    figure: str | None
    title: str
    notes: tuple[str, ...] = ()


# --- axis titles ------------------------------------------------------------

def axis_titles(page: Page, frame: Frame, x: Axis, y: Axis) -> tuple[Text | None, str]:
    """The line under the x axis's numbers and the words along the y axis."""
    foot = max(k.box[3] for k in x.ticks)
    under = [t for t in lines_of(w for w in page.words if w.upright)
             if foot - 2 <= t.y0 <= foot + 14 and t.x1 > frame.x0 + 0.3 * frame.width
             and t.x0 < frame.x1 - 0.3 * frame.width
             and not is_tick(t.text)]
    left = min(k.box[0] for k in y.ticks)
    ticks = {k.box for k in y.ticks}
    beside = [w for w in page.words if left - 32 <= w.x0 and w.x1 <= left + 6 and w.box not in ticks
              and frame.y0 - 12 <= w.cy <= frame.y1 + 12 and not is_tick(w.text)]
    # the innermost column of words: a title set along the axis, from its foot up
    edge = max((w.x1 for w in beside), default=0.0)
    column = sorted((w for w in beside if w.x1 >= edge - 6), key=lambda w: -w.cy)
    title = ""
    for i, w in enumerate(column):
        close = i and column[i - 1].y0 - w.y1 <= 0.12 * (w.x1 - w.x0)
        title += ("" if close or not i else " ") + w.text
    return min(under, key=lambda t: t.y0, default=None), title


# --- captions ---------------------------------------------------------------

def _in_legend(page: Page, t: Text) -> bool:
    """Does a legend's sample, a short level stroke, stand in the line or beside it?"""
    return any(p.stroke and not p.closed and 6 <= p.box[2] - p.box[0] <= 50
               and p.box[3] - p.box[1] <= 0.4 and abs(p.box[1] - t.cy) <= 0.3 * t.height
               and t.x0 - 25 <= p.box[0] and p.box[2] <= t.x1 + 25 for p in page.paths)

def _begin(words: list[Text]) -> list[Text]:
    """The words "Figure" that a number with a stop goes after, as in a caption: "Figure
    5-16." and not "see Figure 34 shows" of a text with wide spaces."""
    return [w for w in words if _FIG.fullmatch(w.text) and any(
        0 <= n.x0 - w.x1 <= w.height and abs(n.cy - w.cy) < 2
        and re.fullmatch(r"\d[\d.\u2010-\u2013-]*[A-Za-z]?[.:]", n.text) for n in words)]


def _column(page: Page, frame: Frame, frames: list[Frame]) -> list[Text]:
    """The lines of text over and under a frame, but not those in any frame or legend."""
    free = [w for w in page.words if w.upright and not any(f.holds(w.cx, w.cy) for f in frames)]
    words = [w for w in free if frame.x0 - 45 <= w.cx <= frame.x1 + 30]
    # "Figure" of a caption that begins further left than the axis's numbers
    words += [w for w in free if w.cx < frame.x0 - 45 and _FIG.fullmatch(w.text) and any(
            0 <= n.x0 - w.x1 <= w.height and abs(n.cy - w.cy) < 2 for n in words)]
    lines = [t for t in lines_of(words, gap=1.6, starts=_begin(words))
             if not _in_legend(page, t) and not _FIG.fullmatch(t.text)]
    mine = [t for t in lines if _CAPTION.match(t.text)
            and min(t.x1, frame.x1) - max(t.x0, frame.x0) > 0.3 * frame.width]
    # in the row of its own caption: the end of the one to the left, the start of the next
    return [t for t in lines if t in mine or not any(
        abs(o.cy - t.cy) < 0.5 * o.height and (t.x1 <= o.x0 or _CAPTION.match(t.text))
        for o in mine)]


def _under(lines: list[Text], frame: Frame, frames: list[Frame]) -> list[Text]:
    """The lines from the frame down to the next one."""
    floor = min((f.y0 for f in frames if f.y0 > frame.y1 and f.x0 < frame.x1 and f.x1 > frame.x0),
                default=math.inf)
    return [t for t in lines if t.y0 >= frame.y1 - 2 and t.y1 <= floor - 1]


def _figure_under(lines: list[Text], frame: Frame, frames: list[Frame]) -> Text | None:
    return next((t for t in sorted(_under(lines, frame, frames), key=lambda t: t.cy)
                 if t.y0 <= frame.y1 + _BELOW and _CAPTION.match(t.text)), None)


def _figure_over(lines: list[Text], frame: Frame, frames: list[Frame]) -> Text | None:
    """The caption nearest above the frame, but not above the plot over it."""
    ceiling = max((f.y1 for f in frames if f.y1 < frame.y0 and f.x0 < frame.x1
                   and f.x1 > frame.x0), default=-math.inf)
    return next((t for t in sorted(lines, key=lambda t: -t.cy)
                 if max(ceiling, frame.y0 - _BELOW) <= t.y0 and t.y1 <= frame.y0 + 2
                 and _CAPTION.match(t.text)), None)


def _over(lines: list[Text], frame: Frame) -> list[Text]:
    """The block of lines that stands directly on the frame, from the top."""
    block: list[Text] = []
    top = frame.y0
    for t in sorted((t for t in lines if t.y1 <= frame.y0 + 2), key=lambda t: -t.cy):
        if is_tick(t.text) and top - t.y1 < 6:
            continue                                    # the topmost tick label
        if top - t.y1 > (12 if not block else 0.6 * t.height) or len(block) == 4:
            break
        block.insert(0, t)
        top = t.y0
    return block


def caption_side(page: Page, frames: list[Frame]) -> str:
    """``"under"`` or ``"over"``: where this page puts its captions, ``"unsure"`` when it
    could be either.

    One side is taken for the whole page. In a column of plots every caption but the first
    or the last stands between two of them, so the side that leaves the fewest plots
    without one is right. When both serve as many plots, the captions belong to what they
    stand clearly nearer to: the frame below them, or the axis title above."""
    room = {"under": [], "over": []}
    for f in frames:
        lines = _column(page, f, frames)
        if (t := _figure_under(lines, f, frames)) is not None:
            between = [o.y1 for o in lines if f.y1 < o.y1 <= t.y0 + 1]
            room["under"].append(max(0.0, t.y0 - max([f.y1, *between])))
        if (t := _figure_over(lines, f, frames)) is not None:
            below = sorted((o for o in lines if t.cy < o.cy and o.y0 < f.y0
                            and not is_tick(o.text)), key=lambda o: o.cy)
            foot = _flow([t, *below])[-1].y1            # a caption can take two lines
            between = [o.y0 for o in lines if foot - 1 <= o.y0 < f.y0]
            room["over"].append(max(0.0, min([f.y0, *between]) - foot))
    under, over = room["under"], room["over"]
    if len(under) != len(over) or not under:
        return "under" if len(under) > len(over) else "over"
    near, far = sorted((sum(under), sum(over)))
    if far <= 1.3 * near:
        return "unsure"
    return "under" if sum(under) == near else "over"


def _flow(lines: list[Text]) -> list[Text]:
    """The first line and those that go on from it without a break."""
    out = lines[:1]
    for t in lines[1:]:
        if t.y0 - out[-1].y1 > 0.7 * t.height or FIGURE.match(t.text):
            break
        out.append(t)
    return out


def _is_prose(text: str) -> bool:
    """A sentence of the page's own text rather than a title."""
    return len(text) > 160 or text.rstrip().endswith(".") or text.startswith("(")


def caption_of(page: Page, frame: Frame, frames: list[Frame], side: str,
               x_title: Text | None) -> Caption:
    if side == "unsure":
        return Caption(None, "")
    lines = _column(page, frame, frames)
    if side == "over":
        block = _over(lines, frame)
        if not any(_CAPTION.match(t.text) for t in block) and (
                head := _figure_over(lines, frame, frames)):
            block = _flow([t for t in sorted(lines, key=lambda t: t.cy)
                           if t.cy >= head.cy - 1 and t.y1 <= frame.y0 + 2])
        text = " ".join(t.text for t in block)
        if not block or _is_prose(text):
            foot = x_title.y1 if x_title else frame.y1 + 16
            block = [t for t in _under(lines, frame, frames)
                     if foot - 1 <= t.y0 <= foot + 20 and frame.x0 < t.cx < frame.x1]
            text = min(block, key=lambda t: t.y0).text if block else ""
            text = "" if _is_prose(text) or not re.search(r"[A-Za-z]{3}", text) else text
        m = FIGURE.search(text)
        return Caption(m[1] if m else None, text)
    head = _figure_under(lines, frame, frames)
    if head is None:
        return Caption(None, "")
    below = sorted(_under(lines, frame, frames), key=lambda t: t.cy)
    text = " ".join(t.text for t in _flow([t for t in below if t.cy >= head.cy - 1]))
    foot = x_title.y1 - 1 if x_title else frame.y1 + 16
    notes = tuple(t.text for t in below if foot <= t.cy < head.cy - 1 and not is_tick(t.text))
    return Caption(FIGURE.match(head.text)[1], text, notes)


def page_line(page: Page, frame: Frame) -> str | None:
    """The page's "unless otherwise noted" text nearest above the frame."""
    lines = lines_of((w for w in page.words if w.upright), gap=2.5)
    for hit in sorted((t for t in lines if t.y1 <= frame.y0 + 2 and _OTHERWISE.search(t.text)),
                      key=lambda t: -t.cy):
        block = [hit]
        for t in sorted((t for t in lines if t.cy > hit.cy + 1), key=lambda t: t.cy):
            if t.y0 - block[-1].y1 > 0.6 * hit.height or abs(t.x0 - hit.x0) > 40 or (
                    block[-1].text.rstrip().endswith((".", ")"))) or t.y1 > frame.y0:
                break
            block.append(t)
        for t in sorted((t for t in lines if t.cy < hit.cy - 1), key=lambda t: -t.cy):
            if block[0].y0 - t.y1 > 0.6 * hit.height or abs(t.x0 - hit.x0) > 40 or (
                    "=" not in t.text) or t.text.rstrip().endswith("."):
                break
            block.insert(0, t)
        return " ".join(t.text for t in block)
    return None


def figure_lines(page: Page) -> list[Text]:
    """The first line of every figure caption on the page."""
    words = [w for w in page.words if w.upright]
    return [t for t in lines_of(words, gap=1.6, starts=_begin(words))
            if _CAPTION.match(t.text)]


# --- conditions -------------------------------------------------------------

@dataclass(frozen=True)
class Conditions:
    """One series' conditions in words and, as far as they are read, in numbers."""

    text: str | None
    measured_at: dict
    warnings: tuple[str, ...] = ()


_DASHES = str.maketrans(dict.fromkeys(DASHES, "-"))
_FOR_DEVICE = re.compile(r"\s+for the [\w-]+ (?:device|package|version)s?\b", re.IGNORECASE)
_AROUND = re.compile(r"\(?\s*(?:unless otherwise [a-z]+|except as noted)\s*\)?[.:]?"
                     r"|^\s*\(?note:?\s",
                     re.IGNORECASE)
# any amount, however it goes on: "5V", "24-V", "3.3VOUT", "3V3", "1.8 volts", "-40°C"
_AMOUNT = re.compile(r"(?<![\w.])\d+(?:\.\d+)?[\s-]?"
                     r"(?:([mkµμ]?)([Vv])|([mkµμM]?(?:A|Hz)|°\s?C)(?![\w/]))")
# "8 VIN", "12VIN", "5-V Input", "3.3 V output": a voltage and which one it is
_NAMED = re.compile(r"(?<![\w.+±-])(\d+(?:\.\d+)?)[\s-]?(m?)V(\s?-?\s?)(IN|OUT)(PUT)?\b",
                    re.IGNORECASE)
# "5 V in, 3.3 V out", "12 V in to 5 V out", but not "3.3 V in PFM Mode": apart from its
# V, "in" is the input only where no sentence goes on from it
_ENDS = re.compile(r"\s*(?:$|[,;:)]|\.(?!\d)|to\s+\d)", re.IGNORECASE)
# what makes such an amount part of an equation, a range or a list
_JOINED = re.compile(r"(?:[=<>≤≥≈±+-]|\d[\s-]?(?:m?V)?\s?(?:to|and|or|[,/&-]))\s*$", re.IGNORECASE)
_GOES_ON = re.compile(r"\s*(?:voltage|current|ripple|power)?\s*=", re.IGNORECASE)


# "VOUT = 2.5V PULSE SKIP": how the part runs, after the last amount
_MODE = re.compile(r"(?<=[VAz])\s+(?=\(?(?:forced|pulse|pwm|pfm|fpwm|auto|burst|power[- ]save|"
                   r"skip|eco|ccm|dcm|sync)\b)", re.IGNORECASE)


# all of a clause: "400 kHz", "Efficiency with 2.5 MHz", "fS = 600 kHz"
_SWITCHES_AT = re.compile(r"(?:(?:[Ee]fficiency )?(?:with|at) |[fF\u0192]_?[sS][wW]?\s?=\s?)?"
                          r"(\d+(?:\.\d+)?)\s?([kKM]Hz)")
_HERTZ = re.compile(r"\d\s?-?[a-zA-Z]?Hz\b")


def _set_out(m: re.Match) -> str:
    """``8 VIN`` as ``VIN = 8 V``. An amount in an equation, a range or a list, or before
    the word "in" of a sentence, stays as it is, and so stays unread."""
    rest = m.string[m.end():]
    if _JOINED.search(m.string[:m.start()]) or _GOES_ON.match(rest) or (
            m[3] and not m[5] and not _ENDS.match(rest)):
        return m[0]
    return f"; V{m[4].upper()} = {m[1]} {m[2]}V; "


def _plain(text: str) -> str:
    """The text in the form :func:`read_conditions` takes, its words unchanged."""
    text = _NAMED.sub(_set_out, text.translate(_DASHES))
    text = _MODE.sub("; ", text)
    text = _AROUND.sub(" ", _FOR_DEVICE.sub("", text))
    text = re.sub(r"\.\s+(?=[A-Z])|\.\s*$|\(Circuit of [^,)]*,?", "; ", text)
    return re.sub(r"[()]", " ", text).strip()


def _kinds(given: Given) -> set[str]:
    """The units of the amounts in what was not read."""
    return {want for clause in given.unread for m in _AMOUNT.finditer(clause)
            for want in ("V", "A", "Hz", "degC")
            if to_unit(1.0, "V" if m[2] else m[3].replace(" ", ""), want) is not None}


def _switching(given: Given) -> Given:
    """``given`` of an efficiency plot, with a frequency that stands alone read as the
    switching frequency. Not where another one, or a number that may be the first of a
    list (``400, 700 kHz``), is there too."""
    said = [_SWITCHES_AT.fullmatch(c) for c in given.unread if _HERTZ.search(c)]
    if not said or None in said or "freq" in given.spans.keys() | given.unsure or any(
            is_number(c) for c in given.unread):
        return given
    found = {to_unit(float(m[1]), m[2].replace("K", "k"), "Hz") for m in said}
    return given if len(found) > 1 else replace(
        given, spans=given.spans | {"freq": (min(found),) * 2})


def _as_dict(given: Given, keys: set[str]) -> dict:
    return {k: {"min": None if math.isinf(lo) else lo, "max": None if math.isinf(hi) else hi,
                "unit": CONDITION_UNITS[k]}
            for k, (lo, hi) in sorted(given.spans.items()) if k in keys}


_BARE_VOLTAGE = re.compile(r"\d+(?:\.\d+)?[\s-]?V")


def bare_voltages(labels: list[str], plot_texts: list[str], shown: set[str]) -> str | None:
    """Which voltage the labels ``5V``, ``12V`` and ``24V`` of a converter's efficiency
    against its load are: the input where the plot's own texts give the output, and the
    reverse (#751). ``None`` where a label says anything else, or the plot gives neither,
    both, a range, or a voltage that is not understood."""
    if not labels or not {"efficiency_pct", "iout"} <= shown or not all(
            _BARE_VOLTAGE.fullmatch(t.strip().translate(_DASHES)) for t in labels):
        return None
    plot = read_conditions("; ".join(map(_plain, plot_texts)) or None)
    given = {k for k in ("vin", "vout") if k in plot.spans.keys() | plot.unsure}
    if len(given) != 1 or "V" in _kinds(plot):
        return None
    low, high = plot.spans.get(*given, (0.0, 1.0))
    return ({"vin", "vout"} - given).pop() if low == high else None


def told_apart_by(labels: list[str]) -> set[str]:
    """What differs from curve to curve, so that only a curve's own label can say it: the
    conditions that a plot's labels give, and the unit of each amount in them that does not
    say what it is of (``125°C``, ``24V``)."""
    given = [read_conditions(_plain(t)) for t in labels]
    return set().union(*(g.spans.keys() | g.unsure | _kinds(g) for g in given))


def conditions_of(label: str | None, plot_texts: list[str], page_text: str | None,
                  shown: set[str], differs: set[str], volts: str | None = None, *,
                  named: bool = True) -> Conditions:
    """The conditions of one series. ``shown`` are the quantities of the plot's own axes,
    which are no conditions, and ``differs`` what only the label can give
    (:func:`told_apart_by`): a unit in it keeps the page's conditions of that kind out.
    Where the label and the plot disagree neither is taken. A range in the page's header is
    that of its table of values: a curve is drawn at one point of it, so it is left out.
    ``volts`` is what the plot's labels are if they are all bare (:func:`bare_voltages`).
    ``named`` is false where several curves share a plot and nothing says in what they differ:
    it may be what the page's header gives, 25 °C for one and 125 °C for the other, so no
    curve takes the header's (#822)."""
    said = f"{volts.upper()} = {label}" if volts and label else label
    own, plot, page = (read_conditions("; ".join(map(_plain, t)) or None)
                       for t in ([said] if said else [], plot_texts,
                                 [page_text] if page_text else []))
    if "efficiency_pct" in shown and shown & {"iout", "vin"}:   # a converter's, no Bode plot
        own, plot = _switching(own), plot if "Hz" in differs else _switching(plot)
    text = "; ".join(t.strip().rstrip(".;") for t in (label, *plot_texts) if t) or None
    clash = {k for k in own.spans.keys() & plot.spans.keys() if own.spans[k] != plot.spans[k]}
    out = _as_dict(plot, plot.spans.keys() - own.spans.keys() - own.unsure
                   - shown - differs)
    out |= _as_dict(own, own.spans.keys() - clash - shown)
    vague = _kinds(own) | _kinds(plot) | differs
    points = {k for k, (low, high) in page.spans.items() if low == high and named}
    free = {k for k in points if k not in out and k not in clash | shown | differs
            | own.unsure | plot.unsure and CONDITION_UNITS[k] not in vague}
    if free:
        out |= _as_dict(page, free)
    if page_text:
        text = "; ".join(t for t in (text, f"page: {page_text}") if t)
    return Conditions(text, dict(sorted(out.items())), tuple(
        f"{label!r} and the plot's own text give {k} differently: it is left out"
        for k in sorted(clash)))
