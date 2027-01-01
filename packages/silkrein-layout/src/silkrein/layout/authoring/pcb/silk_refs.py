"""Where the references are printed on the finished board (#1153).

A library footprint brings its reference at a fixed place, which on a filled board is often the
neighbour's pad or outline. :func:`arrange_references` reads the finished ``.kicad_pcb`` and gives
every visible reference a place where it can be read once the board is fitted and where it can only
mean its own part:

* on the board, clear of the outline, cutouts and holes;
* clear of every pad, every silkscreen drawing and every other text;
* not under a part, its own included;
* nearer to its own part than to any other, and by the middle of the word too: always against parts
  of the same kind (R13 beside R11), against others (R13 beside C14) where there is a choice.

It never moves a part. A reference that has no such place is left off the silkscreen and named: half
a reference on a pad helps nobody. It stays on ``F.Fab``, from which the assembly drawing is made;
the few whose footprint has none there (solder jumpers) are named as well.

One that is well placed already stays where it is. The others are given out at once, not one after
the other, so that a part with many free places does not take the only one of its neighbour.
"""

from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass
from pathlib import Path

from silkrein.core.authoring.board_record import write_text
from silkrein.core.authoring.board_spec import FabProfile, get_fab_profile
from silkrein.core.authoring.fab_capabilities import is_stated
from silkrein.core.authoring.silk_references import ARRANGE, AUTO, DEFAULT, LIBRARY, MODES, NONE
from silkrein.core.authoring.silk_stroke import min_text_height_mm
from silkrein.core.npth_layers import _block_end

from .silk_board import (
    Box,
    Pt,
    _apart,
    _beyond,
    _Board,
    _Body,
    _inside,
    _line_to_box,
    _local,
    _middle,
    _Part,
    _read,
    _Shape,
    text_box,
)

_GAP = 0.15  # text to pad, unless the fab asks for more
_LINE_GAP = 0.1  # text to a drawing or another text
_EDGE = 0.3  # text to board edge
_MARGINS = (0.0, 0.1, 0.3, 0.6, 1.0, 1.6)  # beyond the gap, how far from the part a place may lie
_STEPS = 17  # places tried along each side of a part
_BEYOND = 0.8  # and how far past its corners, in lengths of the text
_CLEARLY = 1.15  # how much further from its middle another part should be
_DOUBT = 4.0  # what a place costs where a part of another kind is not
_ENOUGH = 0.5  # "auto": with a smaller share than this in place, print none
_STARTS = 12  # orders tried when the places are given out
_REFERENCE = re.compile(
    r'\((?:property "Reference"|fp_text "?reference"?) (?:"((?:[^"\\]|\\.)*)"|([^\s()"]+))'
)
_AT = re.compile(r"\(at [^()]*\)")
_SIZE = re.compile(r"\(size [^()]*\)")
_LAYER = re.compile(r"\(layer [^()]*\)")
_JUSTIFY = re.compile(r"\s*\(justify [^()]*\)")
#: Quoted text first: a footprint's description may say "(footprint from ...".
_FOOTPRINT = re.compile(r'"(?:[^"\\]|\\.)*"|\(footprint(?=\s)')


# --- finding the places --------------------------------------------------------------------------


def _on_board(t: Box, edges: list[tuple[Pt, Pt]]) -> bool:
    if not edges:
        return True
    clear = all(_beyond(a, b, t, _EDGE + 1e-9) or _line_to_box(a, b, t) >= _EDGE for a, b in edges)
    return clear and _inside(_middle(t), edges)


@dataclass
class _Room:
    """What stands near one part, so that each place is tested against little."""

    solid: list[_Shape]
    drawn: list[_Shape]
    bodies: list[tuple[str, _Body]]
    edges: list[tuple[Pt, Pt]]
    body: _Body
    kind: str
    gap: float

    def holds(self, t: Box) -> bool:
        mine = self.body.off(t)
        return (
            mine > 0
            and not any(s.near(t, self.gap) for s in self.solid)
            and not any(s.near(t, _LINE_GAP) for s in self.drawn)
            and all(b.off(t) > mine for _, b in self.bodies)
            and _on_board(t, self.edges)
        )

    def mistaken(self, t: Box) -> str | None:
        """Another part that is as near to the middle of the word, where a reader looks: ``"same"``
        when its reference begins alike (R13 beside R11), else ``"other"``."""
        c = _middle(t) * 2
        reach = _CLEARLY * self.body.off(c)
        near = {kind == self.kind for kind, b in self.bodies if b.off(c) <= reach}
        return "same" if True in near else "other" if near else None


def _kind(ref: str) -> str:
    return ref.rstrip("0123456789")


def _room(part: _Part, board: _Board, gap: float) -> _Room:
    reach = max(_MARGINS) + 2 + 1.1 * part.size * part.stretch * max(len(part.ref), 2)
    b, t = part.own.box, part.printed(part.text, part.angle, part.size)
    # where the library has it can be further out than any place tried
    zone = min(b[0] - reach, t[0]), min(b[1] - reach, t[1])
    zone += max(b[2] + reach, t[2]), max(b[3] + reach, t[3])
    return _Room(
        [s for s in board.solid[part.side] if s.reaches(zone, gap)],
        [s for s in board.drawn[part.side] if s.reaches(zone, gap)],
        [
            (_kind(p.ref), p.body)
            for p in board.parts
            if p is not part and p.body and p.face == part.side and _apart(zone, p.body.box) < reach
        ],
        board.edges,
        part.body,
        _kind(part.ref),
        gap,
    )


def _places(
    part: _Part, board: _Board, size: float, gap: float
) -> list[tuple[float, Box, Pt, float]]:
    """``(how bad, box, centre, angle)`` of every place that holds the reference, best first."""
    room = _room(part, board, gap)
    found = _tries(part, room, size, gap)
    if size == part.size:
        t = part.printed(part.text, part.angle, size)
        if room.holds(t) and not room.mistaken(t):
            found.insert(0, (0.0, t, part.text, part.angle))
    return found


def _sides(own: _Body) -> list[tuple[Pt, Pt, Pt, float, float]]:
    """``(start, along, outwards, length, how bad)`` of each side of a part. Above it is best."""
    corners, out = own.corners(), []
    for a, b in zip(corners, [*corners[1:], corners[0]], strict=True):
        long = math.hypot(b[0] - a[0], b[1] - a[1])
        along = ((b[0] - a[0]) / long, (b[1] - a[1]) / long) if long else (1.0, 0.0)
        outwards = along[1], -along[0]
        out.append(
            (
                a,
                along,
                outwards,
                long,
                0.0 if outwards[1] < -0.7 else 0.1 if outwards[1] > 0.7 else 0.2,
            )
        )
    return out


def _tries(part: _Part, room: _Room, size: float, gap: float) -> list:
    found, sides, mid = [], _sides(part.own), _middle(part.own.box)
    for angle in (0.0, 90.0):
        w, h = part.printed((0.0, 0.0), angle, size)[2:]
        for margin in _MARGINS:
            for a, u, n, long, side in sides:
                over = _BEYOND * (w * abs(u[0]) + h * abs(u[1]))
                away = gap + margin + w * abs(n[0]) + h * abs(n[1])
                for k in range(_STEPS):
                    f = k / (_STEPS - 1)
                    s = (long + 2 * over) * f - over
                    c = tuple(round(a[i] + s * u[i] + away * n[i], 3) for i in (0, 1))
                    t = (c[0] - w, c[1] - h, c[0] + w, c[1] + h)
                    if room.holds(t) and (doubt := room.mistaken(t)) != "same":
                        bad = margin + side + 0.3 * abs(f - 0.5) * long
                        bad += (0.35 if angle else 0.0) + (_DOUBT if doubt else 0.0)
                        found.append((round(bad, 6), t, c, angle))
    found.sort(key=lambda p: (p[0], abs(p[2][0] - mid[0]), p[2], p[3]))
    return found


def _give_out(places: dict[int, list], gap: float) -> dict[int, tuple]:
    """One place for as many as possible, then the best places. The same board gives the same
    answer: the orders tried come from a fixed seed."""
    rng, best = random.Random(1), None
    for start in range(_STARTS):
        order = sorted(
            places, key=lambda i: (len(places[i]) * (rng.uniform(0.3, 1.7) if start else 1), i)
        )
        got: dict[int, tuple] = {}
        for i in order:
            free = next(
                (p for p in places[i] if not any(_apart(p[1], q[1]) < gap for q in got.values())),
                None,
            )
            if free or _make_way(i, places, got, gap):
                got[i] = free or got[i]
        score = (len(got), -sum(p[0] for p in got.values()))
        if best is None or score > best[0]:
            best = (score, got)
        if best[0] == (len(places), 0.0):
            break
    return best[1] if best else {}


def _make_way(i: int, places: dict[int, list], got: dict[int, tuple], gap: float) -> bool:
    """Take a place that one other holds, if that one has another to go to."""
    for p in places[i]:
        holders = [j for j, q in got.items() if _apart(p[1], q[1]) < gap]
        if len(holders) != 1:
            continue
        j = holders[0]
        rest = [q for k, q in got.items() if k != j]
        other = next(
            (
                q
                for q in places[j]
                if _apart(q[1], p[1]) >= gap and all(_apart(q[1], r[1]) >= gap for r in rest)
            ),
            None,
        )
        if other:
            got[i], got[j] = p, other
            return True
    return False


# --- writing them ------------------------------------------------------------------------------


def _num(v: float) -> str:
    return f"{round(v, 4) + 0.0:g}" if abs(v) < 1e5 else str(v)


def _references(text: str):
    """``(start, end)`` of each footprint's Reference in the file, in the order of the parts."""
    for m in _FOOTPRINT.finditer(text):
        if m.group().startswith("("):
            ref = _REFERENCE.search(text, m.start(), _block_end(text, m.start()))
            yield (ref.start(), _block_end(text, ref.start())) if ref else (0, 0)


def _hide(block: str) -> str:
    lay = _LAYER.search(block)
    return f"{block[: lay.end()]} (hide yes){block[lay.end() :]}"


def _reset(block: str, part: _Part, centre: Pt, angle: float, size: float) -> str:
    x, y = _local(centre, part.at)
    block = _AT.sub(f"(at {_num(x)} {_num(y)} {_num(angle)})", block, count=1)
    if size != part.size:
        block = _SIZE.sub(f"(size {_num(size)} {_num(size * part.stretch)})", block, count=1)
    # the place is that of its middle
    return _JUSTIFY.sub(lambda m: " (justify mirror)" if "mirror" in m.group() else "", block)


def _rewrite(text: str, parts: list[_Part], moved: dict[int, tuple], off: set[int]) -> str:
    out, last = [], 0
    for i, (start, end) in enumerate(_references(text)):
        if i in moved or i in off:
            block = text[start:end]
            block = _hide(block) if i in off else _reset(block, parts[i], *moved[i])
            out += [text[last:start], block]
            last = end
    return "".join(out) + text[last:]


def _arrange_side(
    shown: dict[int, _Part], board: _Board, size: dict[int, float], least: float, gap: float
) -> dict[int, tuple]:
    """The places of one side's references; ``size`` is updated for those made smaller."""
    places = {i: _places(p, board, size[i], gap) for i, p in shown.items()}
    got = _give_out(places, _LINE_GAP)
    left = [i for i in shown if i not in got and size[i] > least + 1e-9]
    for i in left:
        size[i] = least
        places[i] = _places(shown[i], board, least, gap)
    return _give_out(places, _LINE_GAP) if left else got


def arrange_references(
    text: str, mode: str = ARRANGE, *, min_height_mm: float = 1.0, gap_mm: float = _GAP
) -> tuple[str, dict]:
    """The board file with its references arranged (or left off), and what was done:
    ``mode`` is one of :data:`~silkrein.core.authoring.silk_references.MODES`.

    ``min_height_mm`` is the smallest text the fab prints. A reference is only made smaller, down to
    that, when it finds no place at its own size; one that is smaller already is made that high.
    """
    if mode not in MODES:
        msg = f"silk_references {mode!r} is not one of {', '.join(MODES)}"
        raise ValueError(msg)
    report = {"mode": mode, "references": 0, "moved": [], "smaller": [], "left_off": []}
    report["not_on_fab"] = []
    if mode == LIBRARY:
        return text, report
    board = _read(text)
    shown = {i: p for i, p in enumerate(board.parts) if p.text and p.ref and p.own}
    report["references"] = len(shown)
    if mode == NONE:
        report["left_off"] = [p.ref for p in shown.values()]
        report["not_on_fab"] = [p.ref for p in shown.values() if not p.on_fab]
        return _rewrite(text, board.parts, {}, set(shown)), report
    gap = max(gap_mm, _GAP)
    size = {i: max(p.size, min_height_mm) for i, p in shown.items()}
    got: dict[int, tuple] = {}
    for side in "FB":
        got.update(
            _arrange_side(
                {i: p for i, p in shown.items() if p.side == side}, board, size, min_height_mm, gap
            )
        )
    if mode == AUTO:
        report["fit"] = len(got)
        if len(got) < _ENOUGH * len(shown):
            got = {}
    moved = {
        i: (c, angle, size[i])
        for i, (_, _, c, angle) in got.items()
        if (c, angle, size[i]) != (shown[i].text, shown[i].angle, shown[i].size)
    }
    off = {i for i in shown if i not in got}
    report["moved"] = [shown[i].ref for i in sorted(moved)]
    report["smaller"] = [shown[i].ref for i in sorted(moved) if size[i] < shown[i].size]
    report["left_off"] = [shown[i].ref for i in sorted(off)]
    report["not_on_fab"] = [shown[i].ref for i in sorted(off) if not shown[i].on_fab]
    return _rewrite(text, board.parts, moved, off), report


def _asked(board) -> tuple[str, FabProfile]:
    """What to do with the references of ``board``, and whose limits hold; ``None`` is a spec with
    no board block, which has the defaults."""
    mode = getattr(board, "silk_references", DEFAULT)
    return mode, get_fab_profile(getattr(board, "fab_profile", None))


def raise_references(lines: list[str], board) -> None:
    """Make every reference on the silkscreen at least as high as the fab prints, in the emitted
    blocks of ``board`` and in place, where the build is to arrange them."""
    mode, fab = _asked(board)
    if mode == LIBRARY:
        return
    least = min_text_height_mm(fab)
    for i, emitted in enumerate(lines):
        block = emitted
        for start, end in reversed(list(_references(block))):
            lay, size = (r.search(block, start, end) for r in (_LAYER, _SIZE))
            high, wide = map(float, size[0][6:-1].split()) if size else (least, least)
            if lay and "Silk" in lay[0] and 0 < high < least:
                new = f"(size {_num(least)} {_num(least * wide / high)})"
                block = block[: size.start()] + new + block[size.end() :]
        lines[i] = block


def silk_gap(fab: FabProfile) -> float:
    """How far silkscreen text is kept off a pad: what the fab asks for, else :data:`_GAP`."""
    return fab.min_silk_clearance_mm if is_stated(fab, "min_silk_clearance_mm") else _GAP


def references_for(board, text: str, warnings: list) -> tuple[str, dict]:
    """What a build does with the references: ``(board file, what to add to its result)``. Appends
    to ``warnings`` which references the silkscreen does not show for want of a place."""
    mode, fab = _asked(board)
    if mode == LIBRARY:
        return text, {}
    text, report = arrange_references(
        text, mode, min_height_mm=min_text_height_mm(fab), gap_mm=silk_gap(fab))
    warnings += _warnings(report)
    return text, {"silk_references": report}


def _warnings(report: dict) -> list[str]:
    left, mode = report["left_off"], report["mode"]
    if mode == NONE or not left:
        return []
    unnamed = report["not_on_fab"]
    fab = "They are still on the F.Fab / B.Fab layer, for the assembly drawing."
    if unnamed:
        fab = (
            f"The F.Fab / B.Fab layer names them, but for {', '.join(unnamed)}: named on no layer."
        )
    if mode == AUTO and len(left) == report["references"]:
        said = (
            f"silkscreen: only {report['fit']} of {report['references']} references have a place "
            f"where they can be read, so none is printed. {fab} A larger board, or "
            'board.silk_references "arrange", prints those that fit.'
        )
        return [said]
    said = (
        f"silkscreen: {len(left)} of {report['references']} references have no place where they "
        f"can be read, and are left off ({', '.join(left)}). {fab}"
    )
    return [said]


def references_again(path: Path, board, result: dict) -> None:
    """Arrange the references of a written board once more, after a step that moved parts.
    ``result`` is the build's: its warning is replaced, and its report says what both times did.
    A reference made smaller the first time stays so."""
    before = result.get("silk_references")
    if before is None or before["mode"] == NONE:
        return
    text, left = path.read_text(), set(before["left_off"])
    out, last = [], 0
    for start, end in _references(text):
        block = text[start:end]
        if end and "".join(filter(None, _REFERENCE.match(block).groups())) in left:
            out += [text[last:start], block.replace(" (hide yes)", "", 1)]
            last = end
    said = _warnings(before)
    warnings = [w for w in result.get("warnings") or [] if w not in said]
    text, report = references_for(board, "".join(out) + text[last:], warnings)
    write_text(path, text)
    now = report["silk_references"]
    for what in ("moved", "smaller"):
        earlier = [r for r in before[what] if r not in (*now[what], *now["left_off"])]
        now[what] = earlier + now[what]
    result.update(report)
    if warnings or "warnings" in result:
        result["warnings"] = warnings


__all__ = [
    "arrange_references",
    "raise_references",
    "references_again",
    "references_for",
    "text_box",
]
