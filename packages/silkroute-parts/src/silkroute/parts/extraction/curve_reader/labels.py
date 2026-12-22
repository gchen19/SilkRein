"""#593 — which text belongs to which curve.

Three ways, tried in this order, and the way is kept with the curve:

``legend``
    A sample stroke beside the text has the colour and the dash of the curve. The samples
    of one legend stand all before or all after their texts.
``leader``
    A thin straight line leads from the text to the curve.
``position``
    The texts name one thing at different values (``VIN = 6 V``, ``VIN = 12 V``), there
    are as many of them as curves, and each has a different curve clearly nearest.

What does not come out one to one stays unmatched and is named: two legend entries
that look the same, a legend entry without a curve, a curve without a text, a text that
names what the legend's entries name but has no sample.
"""
from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field, replace

from silkroute.parts.extraction.curve_reader.axes import Frame
from silkroute.parts.extraction.curve_reader.page import Point, Text
from silkroute.parts.extraction.curve_reader.text import is_number, lines_of
from silkroute.parts.extraction.curve_reader.trace import DASH, Curve, Strokes, distance, turn

__all__ = ["Matched", "match_labels", "names_its_curves"]


#: This many small filled shapes are a curve's, not arrow heads.
_MARKERS = 20


@dataclass
class Matched:
    """``labels[i]`` and ``ways[i]`` belong to ``curves[i]``. ``missing`` are the labels
    without a curve, ``notes_text`` the texts in the frame that label none."""

    curves: list[Curve]
    labels: list[str | None]
    ways: list[str | None]
    entries: int = 0
    missing: list[str] = field(default_factory=list)
    notes_text: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Swatch:
    """A legend's sample stroke."""

    x0: float
    x1: float
    y: float
    curve: Curve


# --- legends ----------------------------------------------------------------

def _swatches(others: list[Curve]) -> list[_Swatch]:
    """Short level strokes, the pieces of a dashed one taken together."""
    flat = [c for c in others if c.box[3] - c.box[1] <= 0.4 and c.box[2] - c.box[0] >= 1]
    flat.sort(key=lambda c: (c.style, round(c.box[1], 1), c.box[0]))
    out: list[_Swatch] = []
    for c in flat:
        x0, y, x1, _ = c.box
        last = out[-1] if out else None
        if last and last.curve.style == c.style and abs(last.y - y) <= 0.4 and (
                0 <= x0 - last.x1 <= 6):
            out[-1] = _Swatch(last.x0, x1, y, replace(last.curve, pieces=True))
        else:
            out.append(_Swatch(x0, x1, y, c))
    return [s for s in out if 4 <= s.x1 - s.x0 <= 50]


def _beside(s: _Swatch, t: Text, *, left: bool) -> bool:
    """Is the sample beside this line of text?"""
    space = t.x0 - s.x1 if left else s.x0 - t.x1
    return -1 <= space <= 1.8 * t.height and abs(s.y - t.cy) <= 0.55 * t.height


def _paired(lines: list[Text], swatches: list[_Swatch], *, left: bool) -> list[
        tuple[Text, _Swatch]]:
    """Each text with the sample on that side of it, from the top."""
    own: dict[int, tuple[Text, _Swatch]] = {}
    for t, s in sorted(((t, s) for t in lines for s in swatches if _beside(s, t, left=left)),
                       key=lambda p: (abs(p[1].y - p[0].cy), p[0].cy, p[0].x0)):
        if id(s) not in {id(k[1]) for k in own.values()} and id(t) not in own:
            own[id(t)] = (t, s)
    return sorted(own.values(), key=lambda p: (p[0].cy, p[0].x0))


def _heads(lines: list[Text], swatches: list[_Swatch],
           problems: list[str]) -> list[tuple[Text, _Swatch]]:
    """The texts and their samples, all on one side of them. In a row of samples and texts
    either side has a sample for most texts; the right one has it for more."""
    before, after = (_paired(lines, swatches, left=left) for left in (True, False))
    if len(before) != len(after):
        return max(before, after, key=len)
    if [(id(t), id(s)) for t, s in before] == [(id(t), id(s)) for t, s in after]:
        return before
    problems.append("the legend's samples stand as well before as after their texts: which "
                    f"belongs to {', '.join(repr(t.text) for t, _ in before)} is not read")
    return []


def _entries(lines: list[Text], swatches: list[_Swatch],
             problems: list[str]) -> tuple[list[tuple[str, _Swatch]], list[Text]]:
    """``(text, sample)`` for each legend entry, and the lines that are in none. A line
    under an entry, flush with it, goes on with it."""
    heads = _heads(lines, swatches, problems)
    if not heads:
        return [], lines
    own = {id(t) for t, _ in heads}
    texts = {id(t): t.text for t, _ in heads}
    last = {id(t): t for t, _ in heads}
    rest = []
    for t in sorted((t for t in lines if id(t) not in own), key=lambda t: t.cy):
        above = [h for h, _ in heads if abs(h.x0 - t.x0) <= 2
                 and 0 < t.cy - last[id(h)].cy <= 1.6 * t.height]
        if above:
            head = max(above, key=lambda h: h.cy)
            texts[id(head)] += " " + t.text
            last[id(head)] = t
        else:
            rest.append(t)
    free = len(swatches) - len(heads)
    if free > 0 and len(heads) > 1:
        ends = [s for s in swatches if id(s) not in {id(k) for _, k in heads}
                and any(abs(s.x0 - k.x0) <= 2 for _, k in heads)]
        problems += [f"a legend sample ({s.curve.look}) has no text beside it" for s in ends]
    return [(texts[id(t)], s) for t, s in heads], rest


def _near_colour(a: str, b: str) -> bool:
    return all(abs(int(a[i:i + 2], 16) - int(b[i:i + 2], 16)) <= 4 for i in (1, 3, 5))


def _alike(a: Curve, b: Curve) -> bool:
    """The same colour and the same dash, a printer's rounding apart."""
    if not _near_colour(a.colour, b.colour) or a.pieces != b.pieces or len(a.dash) != len(b.dash):
        return False
    return all(abs(p - q) <= max(0.15, 0.1 * p) for p, q in zip(a.dash, b.dash, strict=True))


def _by_legend(entries: list[tuple[str, _Swatch]], curves: list[Curve], out: Matched) -> None:
    for k, (text, s) in enumerate(entries):
        twins = [t for j, (t, o) in enumerate(entries) if j != k and _alike(s.curve, o.curve)]
        mine = [i for i, c in enumerate(curves) if _alike(s.curve, c)]
        if twins:
            out.missing.append(text)
            out.problems.append(f"legend entry {text!r} looks like {', '.join(map(repr, twins))} "
                                f"({s.curve.look}): which curve is whose is not read")
        elif len(mine) == 1:
            out.labels[mine[0]], out.ways[mine[0]] = text, "legend"
        else:
            out.missing.append(text)
            out.problems.append(
                f"legend entry {text!r} ({s.curve.look}) has "
                + (f"{len(mine)} curves that look like it" if mine else "no curve that looks "
                   "like it"))


def _rejoin(entries: list[tuple[str, _Swatch]], found: Strokes,
            frame: Frame) -> tuple[list[Curve], list[Curve]]:
    """One legend entry and several pieces of its look that follow one another along x,
    short ones included: one curve. ``(curves, the short strokes used)``. A space as
    short as a dashed line's is drawn over, a longer one is a gap."""
    out, used = list(found.curves), []
    samples = [s for _, s in entries]
    short = [c for c in found.others if not any(
        abs(c.box[1] - s.y) <= 0.4 and c.box[0] >= s.x0 - 0.1 and c.box[2] <= s.x1 + 0.1
        for s in samples)]
    for s in samples:
        if sum(_alike(s.curve, o.curve) for o in samples) != 1:
            continue
        mine = sorted((c for c in out + short if _alike(
            replace(s.curve, pieces=False), replace(c, pieces=False))), key=lambda c: c.box[0])
        if len(mine) < 2 or any(b.box[0] < a.box[2] - 0.05 for a, b in itertools.pairwise(mine)) \
                or mine[-1].box[2] - mine[0].box[0] < 0.2 * frame.width:
            continue
        points, gaps = mine[0].points, mine[0].gaps
        for a, b in itertools.pairwise(mine):
            if math.dist(a.points[-1], b.points[0]) > DASH or turn(a, b) > 35:
                gaps += ((points[-1][0], b.points[0][0]),)
            gaps += b.gaps
            points += b.points
        out = [c for c in out if c not in mine]
        out.append(replace(mine[0], points=points, gaps=gaps, pieces=s.curve.pieces))
        used += [c for c in mine if c in short]
    return out, used


# --- texts beside curves ----------------------------------------------------

_SETS = re.compile(r"([A-Za-z][\w()+-]{0,11}?)\s*(=|≈|<=?|>=?|≤|≥)\s*(\S.*)")
_AMOUNT = re.compile(r"[+\-\u2013\u2212±]?\s?\d+(?:\.\d+)?\s?([A-Za-zµμ°Ω%/]+)")


def _without_sample(rest: list[Text], entries: list[tuple[str, _Swatch]]) -> list[Text]:
    """The texts that name what the legend's entries name, at another value (``VIN = 12 V``
    beside ``VIN = 5 V``): entries whose sample was not found, and no condition of the
    whole plot."""
    said = [got for text, _ in entries if (got := _names(_last_part(text)))]
    return [t for t in rest if (got := _names(_last_part(t.text)))
            and any(got[0] == what for what, _ in said) and got not in said]


def _last_part(text: str) -> str:
    """``PFM, 8 VIN`` → ``8 VIN``."""
    return text.rpartition(",")[2].strip()


def _names(text: str) -> tuple[str, str] | None:
    """``(what, value)`` of a text that could tell curves apart: ``VIN = 6V`` or ``25°C``."""
    if m := _SETS.fullmatch(text):
        return m[1].upper(), m[2] + m[3]
    m = _AMOUNT.fullmatch(text)
    return (m[1], text) if m else None


def _groups(lines: list[Text]) -> tuple[list[Text], list[Text]]:
    """The texts that name one thing at different values, and the others. Two such
    groups in one frame are too many: none is taken."""
    named: dict[str, list[tuple[str, Text]]] = {}
    for t in lines:
        got = _names(t.text)
        if got:
            named.setdefault(got[0], []).append((got[1], t))
    sets = [g for g in named.values() if len(g) > 1 and len({v for v, _ in g}) == len(g)]
    if len(sets) != 1:
        return [], lines
    mine = [t for _, t in sets[0]]
    return mine, [t for t in lines if t not in mine]


def _to_box(t: Text, p: Point) -> float:
    return math.hypot(max(t.x0 - p[0], 0, p[0] - t.x1), max(t.y0 - p[1], 0, p[1] - t.y1))


def _curve_to_text(c: Curve, t: Text) -> float:
    """From a curve to the letters of a text. Their box is taller than they are."""
    top, foot = t.y0 + 0.2 * t.height, t.y1 - 0.25 * t.height
    spots = [(t.x0 + (t.x1 - t.x0) * k / 8, y) for k in range(9) for y in (top, foot)]
    return min(distance(c.points, *s) for s in spots)


def _straight(c: Curve) -> bool:
    a, b = c.points[0], c.points[-1]
    return all(distance((a, b), *p) <= 0.3 for p in c.points)


def _tip(line: Curve, end: Point, found: Strokes) -> Point:
    """Where a leader points: its end, or the far point of the arrow head on it."""
    far = line.points[0] if end == line.points[-1] else line.points[-1]
    heads = [p for p in found.shapes if min(math.dist(q, end) for q in p) <= 2.5]
    heads += [c.points for c in found.others if c is not line and len(c.points) <= 4
              and min(math.dist(q, end) for q in c.points) <= 1]
    return max([end, *(q for h in heads for q in h)], key=lambda q: math.dist(q, far))


def _leaders(texts: list[Text], found: Strokes, frame: Frame) -> tuple[
        dict[int, list[Point]], list[Curve]]:
    """``{text: the points its leaders end on}`` and the strokes that are leaders. One
    belongs to the text that either of its ends is nearest to."""
    out: dict[int, list[Point]] = {}
    used: list[Curve] = []
    for c in found.others + [c for c in found.curves if _could_lead(c, frame)]:
        a, b = c.points[0], c.points[-1]
        if not _straight(c) or not 4 <= math.dist(a, b) <= 0.6 * frame.width:
            continue
        near = sorted((_to_box(t, p), i, p) for i, t in enumerate(texts) for p in (a, b))
        room, i, end = near[0]
        rival = next((n[0] for n in near if n[1] != i), math.inf)
        if room <= 1.4 * texts[i].height and rival > room + 1:
            out.setdefault(i, []).append(_tip(c, b if end == a else a, found))
            used.append(c)
    return out, used


def _could_lead(c: Curve, frame: Frame) -> bool:
    """A long stroke that is a leader if a text stands at its end: straight, a small part
    of the frame wide, and off its left and right edges."""
    x0, _, x1, _ = c.box
    return (not c.dash and not c.gaps and _straight(c) and x1 - x0 <= 0.35 * frame.width
            and x0 > frame.x0 + 1 and x1 < frame.x1 - 1)


def _nearest(gaps: list[tuple[float, int]], limit: float, factor: float,
             more: float = 1.0) -> int | None:
    """The nearest curve, when it is within ``limit`` and the next is clearly further:
    by ``factor`` and by ``more`` points."""
    gaps = sorted(gaps)
    if not gaps or gaps[0][0] > limit:
        return None
    if len(gaps) > 1 and gaps[1][0] < max(factor * gaps[0][0], gaps[0][0] + more):
        return None
    return gaps[0][1]


def _by_side(texts: list[Text], leaders: dict[int, list[Point]], out: Matched, *,
             unread: bool) -> None:
    """Match texts without a legend: leaders first, then what stands nearest. With
    curves ``unread`` a leader must end on its curve, and nearness says nothing."""
    left = []
    for k, t in enumerate(texts):
        tips = leaders.get(k)
        if not tips:
            left.append(t)
            continue
        hit = _nearest([(distance(c.points, *tips[0]), i) for i, c in enumerate(out.curves)],
                       1.0 if unread else 3.0, 2.0) if len(tips) == 1 else None
        if hit is None or out.labels[hit] is not None:
            out.missing.append(t.text)
            out.problems.append(f"the line from {t.text!r} does not end on one curve alone")
        else:
            out.labels[hit], out.ways[hit] = t.text, "leader"
    free = [i for i, label in enumerate(out.labels) if label is None]
    pairs = _one_to_one(left, free, out.curves) if (
        len(left) == len(free) and not unread) else None
    if left and pairs and not out.missing:
        for t, i in zip(left, pairs, strict=True):
            out.labels[i], out.ways[i] = t.text, "position"
    elif left:
        out.missing += [t.text for t in left]
        out.problems.append(
            f"{', '.join(repr(t.text) for t in left)}: which of the {len(free)} curves left is "
            "whose is not certain from where they stand")


def _one_to_one(texts: list[Text], free: list[int], curves: list[Curve]) -> list[int] | None:
    """The curve of each text, or ``None`` unless it comes out one to one. A text clearly
    nearest to one curve takes it, and the next text is held to the curves left: one that
    stands between two curves gets the one no other text can have."""
    got: dict[int, int] = {}
    while len(got) < len(texts):
        left = [i for i in free if i not in got.values()]
        claims = {k: hit for k, t in enumerate(texts) if k not in got and (hit := _nearest(
            [(_curve_to_text(curves[i], t), i) for i in left], 5 * t.height, 2.0,
            0.8 * t.height)) is not None}
        if not claims or len(set(claims.values())) < len(claims):
            return None
        got |= claims
    return [got[k] for k in range(len(texts))]


# --- the call ---------------------------------------------------------------

def _lines(words: list[Text]) -> list[Text]:
    return [t for t in lines_of((w for w in words if w.upright), gap=0.8)
            if not is_number(t.text)]


def names_its_curves(words: list[Text]) -> bool:
    """Do the words in a frame name one thing at different values, each at its curve?"""
    return bool(_groups(_lines(words))[0])


def match_labels(found: Strokes, outside: list[Curve], words: list[Text], frame: Frame,
                 beyond: list[Text]) -> Matched:
    """Give the curves of a frame their texts. ``words`` are those in the frame,
    ``beyond`` and ``outside`` the words and strokes around it, for a legend set there."""
    lines = _lines(words)
    problems: list[str] = []
    entries, rest = _entries(lines, _swatches(found.others), problems)
    if not entries and not _groups(lines)[0]:
        entries, _ = _entries(_lines(beyond), _swatches(outside), problems)
        rest = lines
    lost = _without_sample(rest, entries)
    texts, plain = ([], [t for t in rest if t not in lost]) if entries else _groups(lines)
    leaders, used = _leaders(texts, found, frame) if texts else ({}, [])
    curves, joined = _rejoin(entries, found, frame) if entries else (
        [c for c in found.curves if c not in used], [])
    used += joined
    curves = sorted(curves, key=lambda c: (c.points[0], c.style, c.points))
    many = found.markers >= _MARKERS
    out = Matched(curves, [None] * len(curves), [None] * len(curves),
                  len(entries or texts) + len(lost),
                  notes_text=[t.text for t in plain], problems=problems)
    if entries:
        _by_legend(entries, curves, out)
        out.missing += [t.text for t in lost]
        out.problems += [f"{t.text!r} stands without a legend sample" for t in lost]
    elif texts:
        _by_side(texts, leaders, out, unread=many)
    if many:
        out.problems.append(f"{found.markers} small filled shapes in the frame were not read: "
                            "a curve may be drawn with them")
    samples = [s.curve for _, s in entries]
    loose = [c for c in found.others if c not in used and c.box[2] - c.box[0] > 8
             and not any(_alike(c, s) and c.box[3] - c.box[1] <= 0.4 for s in samples)]
    if loose:
        out.problems.append(f"{len(loose)} short strokes in the frame were not read: "
                            f"{', '.join(sorted({c.look for c in loose}))}")
    return out
