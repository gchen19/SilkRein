"""Where a footprint's own drawing says pin 1, or a diode's cathode, is (#575).

The board is assembled to the mark: a diode whose bar is drawn at the anode is
soldered in backwards although every pad is right. Three kinds of mark are read:

* a small dot or triangle on the silkscreen, next to a pad;
* on a two-pad part, silkscreen that reaches further round one of the pads;
* the cut corner of the body on the fabrication layer.

:func:`misplaced_mark` compares them with the pad they should be at. It is silent
when it finds no mark, or when a mark lies between two pads and could mean either.
"""
from __future__ import annotations

import itertools
import math
import re
from collections.abc import Mapping

from silkroute.core import sexpr
from silkroute.parts.footprints.parse import Footprint
from silkroute.parts.footprints.silk_geometry import SilkInk, silk_ink

Point = tuple[float, float]
Box = tuple[float, float, float, float]

_DRAWN = {"fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"}
# A pin-1 dot or triangle; anything larger is part of an outline.
_MARK_MM = 1.6
# Silk that reaches this much further round one pad of two is a cathode mark.
_LOPSIDED_MM = 0.25
# A corner is cut by a line that leans at least this much.
_CUT_MIN_MM = 0.08
_NEAR_MM = 0.25
# Share of the part's narrow side within which two lands are at one corner.
_SAME_CORNER = 0.25

_CATHODE = {"K", "C", "CAT", "CATH", "KATH"}
_ANODE = {"A", "AN", "ANOD", "ANODE"}


_PLUS = re.compile(r"\+|\b(POS(ITIVE)?|PLUS)\b")
# A dash between two characters is none: PIN-1
_MINUS = re.compile(r"^[\s(]*[-\u2212]|[-\u2212][\s)]*$|\b(NEG(ATIVE)?|MINUS)\b")


def polarity(label: str | None, *, signs: bool = False) -> str | None:
    """``K`` or ``A`` when a pin or pad label names that end of a diode, however it is
    written: ``K (cathode)``, ``Cathode band``, ``Kathode``, ``K1``. ``signs`` reads +
    and - too, which on any other part than a diode or a capacitor do not mean that."""
    text = (label or "").strip().upper()
    words = set(re.findall(r"[A-Z]+", text))
    cathode = bool(words & _CATHODE) or any(w.startswith(("CATHOD", "KATHOD")) for w in words)
    anode = bool(words & _ANODE)
    if signs and not cathode and not anode:
        cathode, anode = bool(_MINUS.search(text)), bool(_PLUS.search(text))
    if cathode == anode:                    # neither, or "A/K": it does not say
        return None
    return "K" if cathode else "A"


def cathode_pin(names: Mapping[str, str | None], *, diode: bool | None = None) -> str | None:
    """The cathode's number among a two-pin part's ``{number: name}``, or None when
    nothing says which it is. The builder draws the mark by this, and the verdict reads
    it by this.

    ``diode`` is what the package says. True: the names + and - count, a number may be
    the label (pads K and A), and one recognised end settles both. False: both ends have
    to be named, for a pin called C or A alone is no diode's. None: not known."""
    if len(names) != 2:
        return None
    signs = diode is True
    ends = {n: polarity(name, signs=signs)
            or (polarity(n, signs=signs) if diode is not None else None)
            for n, name in names.items()}
    said = [end for end in ends.values() if end]
    if not said or len(set(said)) != len(said) or (diode is False and len(said) < 2):
        return None
    return next(n for n, end in ends.items() if end == "K" or (end is None and "K" not in said))


def marked_pad(family: str | None, names: Mapping[str, str | None]) -> str | None:
    """The pad of a two-pad part that gets the polarity mark, or None when that is not
    known. ``family`` is the package name as printed, ``names`` is ``{pad number: pin
    name}``. The builder draws the mark by this; the verdict should ask the same.

    KiCad marks the cathode of a diode and the + end of a capacitor, so the names
    Anode and Cathode mean opposite ends. On a package that may hold either, no mark is
    drawn. Where a diode's or capacitor's names say nothing, this is None too and the
    builder assumes pad 1, with a warning."""
    from silkroute.parts.extraction.families import polar_kind
    kind = polar_kind(family)
    if len(names) != 2 or kind is None:
        return None
    cathode = cathode_pin(names, diode=kind in ("diode", "capacitor"))
    if kind == "capacitor":
        return next((n for n in names if n != cathode), None) if cathode else None
    # a bare 0603 is an LED or a tantalum; only a diode's cathode is called K
    if kind == "chip" and not any(
            "K" in re.findall(r"[A-Z]+", f"{n} {name or ''}".upper()) for n, name in names.items()):
        return None
    return cathode


def _inks(fp: Footprint, layer: str) -> list[SilkInk]:
    found = (silk_ink(node, layer) for node in fp.raw_body if sexpr.tag_of(node) in _DRAWN
             and str(sexpr.value_of(node, "layer", "")) == layer)
    return [ink for ink in found if ink is not None]


def _box(ink: SilkInk) -> Box:
    if ink.fill_disk or ink.ring:
        x, y, r = ink.fill_disk or ink.ring
        return x - r, y - r, x + r, y + r
    points = [*itertools.chain.from_iterable(ink.segments), *ink.fill_poly]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _middle(b: Box) -> Point:
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def _distance(p: Point, b: Box) -> float:
    return math.hypot(max(b[0] - p[0], p[0] - b[2], 0.0), max(b[1] - p[1], p[1] - b[3], 0.0))


def _dots(fp: Footprint) -> list[Point]:
    boxes = [_box(ink) for ink in _inks(fp, "F.SilkS") if ink.fill_disk or ink.ring
             or ink.fill_poly]
    return [_middle(b) for b in boxes if max(b[2] - b[0], b[3] - b[1]) <= _MARK_MM]


def _lopsided(fp: Footprint, lands: Mapping[str, Box]) -> str | None:
    """The land of two that the silkscreen reaches further round."""
    inks = _inks(fp, "F.SilkS")
    if len(lands) != 2 or not inks:
        return None
    (a, box_a), (b, box_b) = lands.items()
    areas = sorted((x[2] - x[0]) * (x[3] - x[1]) for x in (box_a, box_b))
    if areas[0] < 0.7 * areas[1]:
        return None                 # the silk goes round the larger land, whichever it is
    pa, pb = _middle(box_a), _middle(box_b)
    axis = 0 if abs(pa[0] - pb[0]) >= abs(pa[1] - pb[1]) else 1
    middle = (pa[axis] + pb[axis]) / 2
    drawn = [_box(ink) for ink in inks]
    low, high = min(d[axis] for d in drawn), max(d[axis + 2] for d in drawn)
    more = (high - middle) - (middle - low)
    if abs(more) < _LOPSIDED_MM:
        return None
    return a if (pa[axis] > pb[axis]) == (more > 0) else b


def _cut_corner(fp: Footprint) -> Point | None:
    """The one corner of the F.Fab outline that a slanted line cuts off."""
    segments = [s for ink in _inks(fp, "F.Fab") for s in ink.segments]
    if not segments:
        return None
    points = list(itertools.chain.from_iterable(segments))
    x0, x1 = min(p[0] for p in points), max(p[0] for p in points)
    y0, y1 = min(p[1] for p in points), max(p[1] for p in points)
    found = set()
    for a, b in segments:
        dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
        if min(dx, dy) < _CUT_MIN_MM or max(dx, dy) > 1.5 * min(dx, dy):
            continue
        for p, q in ((a, b), (b, a)):
            on_side = next((x for x in (x0, x1) if abs(p[0] - x) < 0.02), None)
            on_end = next((y for y in (y0, y1) if abs(q[1] - y) < 0.02), None)
            if on_side is not None and on_end is not None:
                found.add((on_side, on_end))
    return found.pop() if len(found) == 1 else None


def _corner_lands(lands: Mapping[str, Box]) -> set[str]:
    """The lands nearest to the four corners of the part, two for each corner."""
    boxes = lands.values()
    xs = min(b[0] for b in boxes), max(b[2] for b in boxes)
    ys = min(b[1] for b in boxes), max(b[3] for b in boxes)
    return {n for at in itertools.product(xs, ys)
            for n in sorted(lands, key=lambda n: _distance(at, lands[n]))[:2]}


def _elsewhere(at: Point, lands: Mapping[str, Box], wanted: str) -> str | None:
    """The land a mark at ``at`` clearly means when that is not ``wanted``. A mark at
    a corner is as near to the last pin as to the first; both are the right corner."""
    far = {n: _distance(at, b) for n, b in lands.items()}
    nearest = min(far, key=far.__getitem__)
    boxes = lands.values()
    across = min(max(b[i + 2] for b in boxes) - min(b[i] for b in boxes) for i in (0, 1))
    slack = max(_NEAR_MM, _SAME_CORNER * across)
    return nearest if far[wanted] > far[nearest] + slack else None


def misplaced_mark(fp: Footprint, lands: Mapping[str, Box], wanted: str) -> str | None:
    """What is wrong with the footprint's own mark: a phrase, or None. ``lands`` are
    the boxes of its leads, ``wanted`` the number the mark belongs to.

    The silkscreen is asked first, since that is what the assembler sees. Of several
    dots one at the right pad is enough: the others mark something else."""
    if wanted not in lands or len(lands) < 2:
        return None
    lopsided = _lopsided(fp, lands)
    dots = _dots(fp)
    if lopsided is not None:
        wrong = lopsided if lopsided != wanted else None
    elif dots:
        said = [_elsewhere(d, lands, wanted) for d in dots]
        wrong = None if None in said else said[0]
    else:
        corner = _cut_corner(fp)
        # a PLCC counts from the middle of a side: its cut corner is at no pin 1
        ends = _corner_lands(lands)
        wrong = _elsewhere(corner, lands, wanted) if corner and wanted in ends else None
    if wrong is None:
        return None
    return f"its own mark is at pad {wrong}, and pad {wanted} is the one to mark"


__all__ = ["cathode_pin", "marked_pad", "misplaced_mark", "polarity"]
