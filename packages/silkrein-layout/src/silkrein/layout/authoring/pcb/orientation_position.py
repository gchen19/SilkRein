"""Is a part's orientation mark at the end it must be at (#859, BF-07)?

:mod:`.orientation_silk` finds that a footprint HAS a mark: silk that a half turn
changes. A mark drawn at pin 11's corner passes that test, and it makes an assembler
fit the part backwards. This module compares where the mark is with pad 1, or with the
cathode pad of a two-pad diode or LED, in the footprint's own coordinates.

**The mark** is a small closed-off piece of silk (a dot, a triangle, a tick: at most
a third of the silk's diagonal) with no copy of itself after a half turn or across either
middle line. The last part matters: a corner bracket whose opposite corner was left
open to mark pin 1 has mirror copies at the two other corners, and it sits at the end
AWAY from pin 1. A two-pad diode's bracket is one piece as large as the part, so there
the corners of the silk with no copy after a half turn are the mark.

**Where it is** is a number: +1 at pad 1, -1 at the point half a turn from it, 0 in the
middle. Measured over KiCad 10.0's own libraries (``test_mark_position_859``).

What is judged, and what is not:

* a part with pads that look the same after a half turn and a body centred on them:
  ``ok``, ``wrong_end`` or ``unclear``. ``unclear`` is neither a pass nor a finding;
* a part that fits its pads one way only (SOT-23) is ``one_way``: a wrong mark cannot
  turn it, so there is nothing to judge;
* a body off the centre of its pads (a right-angle header) is ``not_judged``: its
  outline moves the silk more than any mark does;
* a diode, transistor or IC with through-hole leads in one row is ``not_judged``: its
  outline is not drawn round the middle of its leads (a standing diode's is round the
  anode lead, a TO-220's has the tab);
* anything but an IC, transistor, connector, diode, LED or capacitor is ``not_judged``;
* an LED or a bridge with more than two pads is ``not_judged``: a WS2812B's mark is at
  the corner away from pad 1, another maker's is at pad 1;
* a polarised capacitor is marked at ``+`` in one library and at ``-`` in another, so
  the end is ``reported``, never judged;
* a mark at a quarter turn or at a mirror corner is ``unclear`` on a square part. Which
  pin the silk's text or the fab layer names is not read, and neither is the symbol: the
  cathode is the pad whose pin function in the board says so, else pad 1 (KiCad's
  numbering).
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from .orientation_silk import _SYMMETRY_TOL_MM, Segment, asymmetric_points

Point = tuple[float, float]
Box = tuple[float, float, float, float]

OK, WRONG_END, UNCLEAR = "ok", "wrong_end", "unclear"
NOT_JUDGED, REPORTED, ONE_WAY = "not_judged", "reported", "one_way"

#: A mark this far towards one end is at that end. Stock ICs with a separate mark
#: measure at least 0.5 at pin 1 and none is below 0; the stock 0805 LED's bracket is
#: at 0.36, so the diode figure is the lower one.
_END_MARK, _END_BRACKET = 0.5, 0.2
#: Marks at both ends say nothing: how far past the middle one may be.
_BOTH_ENDS = 0.05
#: Largest mark, as a share of the diagonal of all the silk.
_MARK_SHARE = 0.35
_MARK_MAX_MM = 5.0
#: How far the courtyard's middle may be from the pads' middle, as a share of pad 1's
#: distance, before the body counts as off centre.
_BODY_OFFSET = 0.2
#: Strokes that end this close to each other are one piece.
_JOIN_MM = 0.02
_CATHODE = frozenset({"K", "CATHODE", "KATHODE"})
_CAP_TYPES = frozenset({"capacitor_polarized", "electrolytic", "tantalum"})
_DIODE_TYPES = frozenset({"diode", "led"})
_CONNECTOR, _LEADED = "connector", "leaded"
#: What a declared type, or else the letters of the reference, says the part is. A part
#: that is none of these (a display, a battery holder, an antenna) is not judged.
_KIND = {**dict.fromkeys(_DIODE_TYPES, "diode"), **dict.fromkeys(_CAP_TYPES, "capacitor"),
         "connector": _CONNECTOR,
         **dict.fromkeys(("ic", "transistor", "mosfet", "bjt"), _LEADED)}
_KIND_BY_REF = {"D": "diode", "LED": "diode", "C": "capacitor", "J": _CONNECTOR,
                "P": _CONNECTOR, "U": _LEADED, "IC": _LEADED, "Q": _LEADED}


@dataclass(frozen=True)
class LocalPad:
    """One numbered pad in footprint coordinates."""

    number: str
    x: float
    y: float
    smd: bool
    function: str = ""


@dataclass(frozen=True)
class MarkPosition:
    """Where the mark is, and what that says. ``why`` is a sentence for the reader."""

    verdict: str
    why: str = ""
    near_pad: str | None = None
    #: the pad the mark has to be at, in words, and its distance from the mark
    wanted: str = ""
    distance_mm: float | None = None


def _box(pts: list[Point]) -> Box:
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _corners(segs: list[Segment]) -> list[Point]:
    return [p for s in segs for p in s]


def _middle(b: Box) -> Point:
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def _pieces(segs: list[Segment]) -> list[Box]:
    """The boxes of the connected pieces of the silk."""
    parent = list(range(len(segs)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    cells: dict[tuple[int, int], list[tuple[int, Point]]] = {}
    for i, seg in enumerate(segs):
        for p in seg:
            cx, cy = round(p[0] / _JOIN_MM), round(p[1] / _JOIN_MM)
            for key in ((cx + a, cy + b) for a in (-1, 0, 1) for b in (-1, 0, 1)):
                for j, q in cells.get(key, ()):
                    if math.dist(p, q) <= _JOIN_MM:
                        parent[root(i)] = root(j)
            cells.setdefault((cx, cy), []).append((i, p))
    out: dict[int, list[Point]] = {}
    for i, seg in enumerate(segs):
        out.setdefault(root(i), []).extend(seg)
    return [_box(pts) for pts in out.values()]


def _has_copy(b: Box, boxes: list[Box]) -> bool:
    """Is there a copy of ``b`` after a half turn, or across either middle line?"""
    images = ((-b[2], -b[3], -b[0], -b[1]), (-b[2], b[1], -b[0], b[3]),
              (b[0], -b[3], b[2], -b[1]))
    return any(all(abs(u - v) <= _SYMMETRY_TOL_MM for u, v in zip(image, o, strict=True))
               for image in images for o in boxes if o is not b)


def _marks(segs: list[Segment]) -> tuple[list[Box], list[Box]]:
    """The pieces of silk that occur once: the small ones, which are marks, and the
    large ones, which are parts of an outline."""
    boxes = _pieces(segs)
    x0, y0, x1, y1 = _box(_corners(segs))
    limit = min(_MARK_SHARE * math.hypot(x1 - x0, y1 - y0), _MARK_MAX_MM)
    small: list[Box] = []
    large: list[Box] = []
    for b in boxes:
        size = math.hypot(b[2] - b[0], b[3] - b[1])
        # A stroke shorter than one is wide cannot be read. Length 0 is a drawn dot.
        if 0 < size < _SYMMETRY_TOL_MM or _has_copy(b, boxes):
            continue
        (small if size <= limit else large).append(b)
    return small, large


def _notch(asym: list[Point], silk: Box) -> Point | None:
    """The middle of a notch drawn into one end of the outline (a DIP's half circle):
    unmatched corners inside the outline, on a middle line of it."""
    inner = [p for p in asym if min(p[0] - silk[0], silk[2] - p[0],
                                    p[1] - silk[1], silk[3] - p[1]) > _SYMMETRY_TOL_MM]
    if not inner:
        return None
    x = sum(p[0] for p in inner) / len(inner)
    y = sum(p[1] for p in inner) / len(inner)
    return (x, y) if min(abs(x), abs(y)) <= _SYMMETRY_TOL_MM else None


def _spans(pads: list[LocalPad]) -> tuple[Point, Point]:
    x0, y0, x1, y1 = _box([(p.x, p.y) for p in pads])
    return (x0, x1), (y0, y1)


def _fits_both_ways(pads: list[LocalPad], c: Point) -> bool:
    at = [(p.x - c[0], p.y - c[1]) for p in pads]
    return all(any(abs(x + u) <= _SYMMETRY_TOL_MM and abs(y + v) <= _SYMMETRY_TOL_MM
                   for u, v in at) for x, y in at)


def _kind(ref: str, part_type: str | None) -> str | None:
    ptype = str(part_type or "").strip().lower()
    return _KIND.get(ptype) if ptype else _KIND_BY_REF.get(ref.rstrip("0123456789_").upper())


def _pad_to_mark(pads: list[LocalPad], *, cathode: bool, footprint: str) -> LocalPad | None:
    if cathode:
        # KiCad's "_AK" footprints number the anode 1.
        first = "2" if footprint.endswith("_AK") else "1"
        found = ([p for p in pads if p.function.upper() in _CATHODE]
                 or [p for p in pads if p.number.upper() in _CATHODE]
                 or [p for p in pads if p.number == first])
    else:
        found = [p for p in pads if p.number == "1"] or [p for p in pads if p.number == "A1"]
    return found[0] if len(found) == 1 else None


def _of_marks(small: list[Box], outlines: list[Box], share: Callable[[Point], float]) -> str:
    """The end the small pieces are at."""
    along = [share(_middle(b)) for b in small]
    # A piece of outline that is drawn at one end only is a mark too (KiCad's SMD pin
    # headers), so it speaks against the other answer.
    ends = [[share((x, y)) for x in (b[0], b[2]) for y in (b[1], b[3])] for b in outlines]
    here_only = any(min(e) > 0 for e in ends)
    there_only = any(max(e) < 0 for e in ends)
    if (max(along) >= _END_MARK and min(along) >= -_BOTH_ENDS
            and (here_only or not there_only)):
        return OK
    return WRONG_END if max(along) <= -_END_MARK and not here_only else UNCLEAR


def _has_shape(b: Box) -> bool:
    """A dot (length 0) or a drawn shape; one straight stroke may be a loose piece of
    outline, so it does not convict an IC or a connector."""
    return (b[0], b[1]) == (b[2], b[3]) or min(b[2] - b[0], b[3] - b[1]) > _SYMMETRY_TOL_MM


def _end_of(silk: list[Segment], end: Point, *, diode: bool) -> str:
    """``ok``, ``wrong_end`` or ``unclear``, for silk about the middle of the pads and
    ``end``, the place of the pad the mark belongs to."""
    def share(p: Point) -> float:
        return (p[0] * end[0] + p[1] * end[1]) / math.hypot(*end) ** 2

    small, outlines = _marks(silk)
    asym = asymmetric_points(_corners(silk))
    two_rows = min(map(abs, end)) > _SYMMETRY_TOL_MM
    if small:
        verdict = _of_marks(small, outlines, share)
        if verdict == WRONG_END and not (diode or any(map(_has_shape, small))):
            verdict = UNCLEAR
    elif two_rows and (notch := _notch(asym, _box(_corners(silk)))) is not None:
        # The end the notch is at, not how near a corner pad it is.
        axis = 0 if abs(notch[0]) > abs(notch[1]) else 1
        verdict = OK if notch[axis] * end[axis] > 0 else WRONG_END
    else:
        mean = sum(map(share, asym)) / len(asym) if asym else 0.0
        # A corner cut off at pin 1 leaves more silk at the other end, so an outline
        # alone never convicts a part with more than two pads.
        verdict = (OK if mean >= _END_BRACKET
                   else WRONG_END if mean <= -_END_BRACKET and diode
                   else UNCLEAR)
    return verdict


def _name(pad: LocalPad, *, cathode: bool) -> str:
    if not cathode:
        return f"pin {pad.number}"
    known = {pad.function.upper(), pad.number.upper()} & _CATHODE
    return (f"the cathode, pad {pad.number}" if known else
            f"pad {pad.number}, taken as the cathode because the board does not name it")


def mark_position(  # noqa: PLR0911 - one return per reason a part is not judged
    segs: list[Segment], pads: list[LocalPad], *, ref: str = "", part_type: str | None = None,
    footprint: str = "", courtyard: Box | None = None,
) -> MarkPosition:
    """Judge one footprint. Everything is in footprint coordinates; ``courtyard`` is
    ``None`` when the footprint has none (the body is then taken as centred)."""
    kind = _kind(ref, part_type)
    if kind is None:
        return MarkPosition(NOT_JUDGED, "not an IC, a connector, a diode or a capacitor")
    pads = [p for p in pads if p.number]
    segs = [s for s in segs if s]
    if not pads or not segs:
        return MarkPosition(NOT_JUDGED, "no numbered pad or no silkscreen")
    c = _middle(_box([(p.x, p.y) for p in pads]))
    diode = kind == "diode" and len(pads) == 2
    want = _pad_to_mark(pads, cathode=diode, footprint=footprint)
    if want is None:
        return MarkPosition(NOT_JUDGED, "no single pad 1 to compare the mark with")
    end = (want.x - c[0], want.y - c[1])
    reach = math.hypot(*end)
    if reach <= _SYMMETRY_TOL_MM:
        return MarkPosition(NOT_JUDGED, f"pad {want.number} is in the middle of the part")
    here = [((a[0] - c[0], a[1] - c[1]), (b[0] - c[0], b[1] - c[1])) for a, b in segs]
    use = [_middle(b) for b in _marks(here)[0]] or asymmetric_points(_corners(here))
    if not use:
        return MarkPosition(NOT_JUDGED, "no mark about the middle of the pads")
    mark = (sum(p[0] for p in use) / len(use), sum(p[1] for p in use) / len(use))
    near = min(pads, key=lambda p: math.dist(mark, (p.x - c[0], p.y - c[1])))
    found = {"near_pad": near.number, "wanted": _name(want, cathode=diode),
             "distance_mm": round(math.dist(mark, end), 2)}
    if kind == "capacitor":
        return MarkPosition(REPORTED, (
            f"the mark is at pad {near.number}{f' ({near.function})' if near.function else ''}; "
            "check that it is the end the part's own mark is at"), **found)
    if not _fits_both_ways(pads, c):
        return MarkPosition(ONE_WAY, "the part fits its pads one way only", **found)
    if kind == "diode" and not diode:
        return MarkPosition(NOT_JUDGED, "makers do not agree where the mark of an LED or "
                            "diode with more than two pads is", **found)
    if courtyard is not None and math.dist(_middle(courtyard), c) > _BODY_OFFSET * reach:
        return MarkPosition(NOT_JUDGED, "the body is not centred on its pads", **found)
    in_row = min(b - a for a, b in _spans(pads)) <= _SYMMETRY_TOL_MM
    if kind != _CONNECTOR and in_row and not all(p.smd for p in pads):
        return MarkPosition(NOT_JUDGED, "a through-hole part with its leads in one row",
                            **found)

    verdict = _end_of(here, end, diode=diode)
    why = f"the mark is not clearly at pad {want.number}" if verdict == UNCLEAR else ""
    return MarkPosition(verdict, why, **found)


__all__ = ["NOT_JUDGED", "OK", "ONE_WAY", "REPORTED", "UNCLEAR", "WRONG_END", "LocalPad",
           "MarkPosition", "mark_position"]
