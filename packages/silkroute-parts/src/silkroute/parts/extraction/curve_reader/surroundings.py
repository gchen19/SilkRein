"""#593 — what stands around a plot: axis titles, caption, and the conditions in them.

A curve's conditions come from three places, the nearer one first: its own label, the
plot's texts and caption, and the page's "unless otherwise noted" line. A nearer place
that gives a voltage in words that are not read (``12V VOUT Efficiency``) keeps the
page's line from filling in its own: the plot is known to differ then, only not how.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from silkroute.parts.extraction.curve_reader.axes import Axis, Frame
from silkroute.parts.extraction.curve_reader.page import Page, Text
from silkroute.parts.extraction.curve_reader.text import is_number, lines_of
from silkroute.parts.footprints.triage_conditions import (
    CONDITION_UNITS,
    Given,
    read_conditions,
    to_unit,
)

__all__ = ["Caption", "Conditions", "axis_titles", "caption_of", "caption_side", "conditions_of",
           "page_line", "told_apart_by"]

FIGURE = re.compile(r"(?:figure|fig\.?)\s*(\d+(?:[-.\u2010-\u2013]\d+)*[A-Za-z]?)", re.IGNORECASE)
_BELOW = 75.0                   # how far under its frame a caption may begin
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
             and not is_number(t.text)]
    left = min(k.box[0] for k in y.ticks)
    ticks = {k.box for k in y.ticks}
    beside = [w for w in page.words if left - 32 <= w.x0 and w.x1 <= left + 6 and w.box not in ticks
              and frame.y0 - 12 <= w.cy <= frame.y1 + 12 and not is_number(w.text)]
    # the innermost column of words: a title set along the axis, from its foot up
    edge = max((w.x1 for w in beside), default=0.0)
    column = sorted((w for w in beside if w.x1 >= edge - 6), key=lambda w: -w.cy)
    title = ""
    for i, w in enumerate(column):
        close = i and column[i - 1].y0 - w.y1 <= 0.12 * (w.x1 - w.x0)
        title += ("" if close or not i else " ") + w.text
    return min(under, key=lambda t: t.y0, default=None), title


# --- captions ---------------------------------------------------------------

def _column(page: Page, frame: Frame, frames: list[Frame]) -> list[Text]:
    """The lines of text over and under a frame, but not those in any frame."""
    words = [w for w in page.words if w.upright
             and frame.x0 - 45 <= w.cx <= frame.x1 + 30
             and not any(f.holds(w.cx, w.cy) for f in frames)]
    return lines_of(words, gap=1.6)


def _under(lines: list[Text], frame: Frame, frames: list[Frame]) -> list[Text]:
    """The lines from the frame down to the next one."""
    floor = min((f.y0 for f in frames if f.y0 > frame.y1 and f.x0 < frame.x1 and f.x1 > frame.x0),
                default=math.inf)
    return [t for t in lines if t.y0 >= frame.y1 - 2 and t.y1 <= floor - 1]


def _figure_under(lines: list[Text], frame: Frame, frames: list[Frame]) -> Text | None:
    return next((t for t in sorted(_under(lines, frame, frames), key=lambda t: t.cy)
                 if t.y0 <= frame.y1 + _BELOW and FIGURE.match(t.text)), None)


def _over(lines: list[Text], frame: Frame) -> list[Text]:
    """The block of lines that stands directly on the frame, from the top."""
    block: list[Text] = []
    top = frame.y0
    for t in sorted((t for t in lines if t.y1 <= frame.y0 + 2), key=lambda t: -t.cy):
        if is_number(t.text) and top - t.y1 < 6:
            continue                                    # the topmost tick label
        if top - t.y1 > (12 if not block else 0.6 * t.height) or len(block) == 4:
            break
        block.insert(0, t)
        top = t.y0
    return block


def caption_side(page: Page, frames: list[Frame]) -> str:
    """``"under"`` or ``"over"``: where this page puts its captions, by its majority."""
    under = over = 0
    for f in frames:
        lines = _column(page, f, frames)
        under += _figure_under(lines, f, frames) is not None
        over += any(FIGURE.match(t.text) for t in _over(lines, f))
    return "under" if under and under >= over else "over"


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
    lines = _column(page, frame, frames)
    if side == "over":
        block = _over(lines, frame)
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
    notes = tuple(t.text for t in below if foot <= t.cy < head.cy - 1 and not is_number(t.text))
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


# --- conditions -------------------------------------------------------------

@dataclass(frozen=True)
class Conditions:
    """One series' conditions in words and, as far as they are read, in numbers."""

    text: str | None
    measured_at: dict
    warnings: tuple[str, ...] = ()


_FOR_DEVICE = re.compile(r"\s+for the [\w-]+ (?:device|package|version)s?\b", re.IGNORECASE)
_AROUND = re.compile(r"\(?\s*(?:unless otherwise [a-z]+|except as noted)\s*\)?[.:]?"
                     r"|^\s*\(?note:?\s",
                     re.IGNORECASE)
_AMOUNT = re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s?([mkµμ]?(?:V|A|Hz)|°\s?C)(?![\w/])")


# "VOUT = 2.5V PULSE SKIP": how the part runs, after the last amount
_MODE = re.compile(r"(?<=[VAz])\s+(?=\(?(?:forced|pulse|pwm|pfm|fpwm|auto|burst|power[- ]save|"
                   r"skip|eco|ccm|dcm|sync)\b)", re.IGNORECASE)


def _plain(text: str) -> str:
    """The text in the form :func:`read_conditions` takes, its words unchanged."""
    text = _MODE.sub("; ", text)
    text = _AROUND.sub(" ", _FOR_DEVICE.sub("", text))
    text = re.sub(r"\.\s+(?=[A-Z])|\.\s*$|\(Circuit of [^,)]*,?", "; ", text)
    return re.sub(r"[()]", " ", text).strip()


def _kinds(given: Given) -> set[str]:
    """The units of the amounts in what was not read."""
    return {want for clause in given.unread for m in _AMOUNT.finditer(clause)
            for want in ("V", "A", "Hz", "degC")
            if to_unit(1.0, m[1].replace(" ", ""), want) is not None}


def _as_dict(given: Given, keys: set[str]) -> dict:
    return {k: {"min": None if math.isinf(lo) else lo, "max": None if math.isinf(hi) else hi,
                "unit": CONDITION_UNITS[k]}
            for k, (lo, hi) in sorted(given.spans.items()) if k in keys}


def told_apart_by(labels: list[str]) -> set[str]:
    """The conditions that a plot's labels give, in numbers or not: what differs from
    curve to curve, so that only a curve's own label can say it."""
    given = [read_conditions(_plain(t)) for t in labels]
    return set().union(*(g.spans.keys() | g.unsure for g in given))


def conditions_of(label: str | None, plot_texts: list[str], page_text: str | None,
                  shown: set[str], differs: set[str]) -> Conditions:
    """The conditions of one series. ``shown`` are the quantities of the plot's own axes,
    which are no conditions, and ``differs`` those only the label can give. Where the
    label and the plot disagree neither is taken."""
    own, plot, page = (read_conditions("; ".join(map(_plain, t)) or None)
                       for t in ([label] if label else [], plot_texts,
                                 [page_text] if page_text else []))
    text = "; ".join(t.strip().rstrip(".;") for t in (label, *plot_texts) if t) or None
    clash = {k for k in own.spans.keys() & plot.spans.keys() if own.spans[k] != plot.spans[k]}
    out = _as_dict(plot, plot.spans.keys() - own.spans.keys() - own.unsure
                   - shown - differs)
    out |= _as_dict(own, own.spans.keys() - clash - shown)
    vague = _kinds(own) | _kinds(plot)
    free = {k for k in page.spans if k not in out and k not in clash | shown | differs
            | own.unsure | plot.unsure and CONDITION_UNITS[k] not in vague}
    if free:
        out |= _as_dict(page, free)
    if page_text:
        text = "; ".join(t for t in (text, f"page: {page_text}") if t)
    return Conditions(text, dict(sorted(out.items())), tuple(
        f"{label!r} and the plot's own text give {k} differently: it is left out"
        for k in sorted(clash)))
