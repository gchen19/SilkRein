"""Where the pin labels go on the finished board (#1155).

:func:`.silk_labels.pin_labels` sets each label off its own pad, on a side read from the pads
alone. It knows no outline, no body and no edge, so on a stock pin header a label began on the
header's own outline, and under a screw terminal it lay beneath the body.

:func:`place_pin_labels` reads the finished board as :mod:`.silk_refs` does for the references
and moves the labels that cannot be read where they are. A place holds a label when it is

* on the board, clear of the outline, cutouts and holes;
* clear of every pad, drawing and other text on its side;
* not under a part, its own included;
* nearer, by the middle of the word, to its own pin than to a pin of its part that says
  something else.

A part whose labels all read well already keeps them. The labels of the others go on one side of
the part together where one side holds them all, and one by one where none does (a little
beside its pin if need be). A label that no place holds stays where it was and is named in the
build's warnings.

The references are arranged after this and keep clear of the labels.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import product
from typing import NamedTuple

from silkrein.core.authoring.silk_references import LIBRARY, NONE

from .emit_geom import _rotate2
from .silk_board import Box, Pt, _apart, _Board, _Body, _middle, _Part, _place, _read, _Shape
from .silk_board import text_box as _text_box
from .silk_labels import PinLabel, readable_angle
from .silk_refs import _LINE_GAP, _asked, _on_board, silk_gap

#: From the part's own body, pads and drawings to the label, beyond the gap.
_MARGINS = (0.0, 0.3, 0.6, 1.0, 1.6)
#: Where along the outward direction a label starts: its emitted place (off the pad), or
#: beyond everything the part has there.
_LANES = (None, *_MARGINS)
_RIGHT, _BELOW, _LEFT, _ABOVE = (1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0)
#: ``None`` is the side the label was emitted on, ``"back"`` the one opposite it. The reference
#: usually stands above.
_SIDES = (None, "back", _RIGHT, _BELOW, _LEFT, _ABOVE)
_OTHER_SIDE = 0.5  # what leaving the emitted side costs, against mm of margin
_ACROSS = 2.0  # what text across the outward direction costs
#: How far along its side a label placed on its own may stand from its pin.
_SHIFTS = (0.0, 0.4, -0.4, 0.8, -0.8, 1.2, -1.2)
_NEAR_MM = 1e-6


class _Try(NamedTuple):
    """One way to set a part's labels: which side, along or across it, how far out, and how
    far along the side from the pin."""
    side: object
    across: bool
    lane: float | None
    shift: float = 0.0

    @property
    def cost(self) -> float:
        return ((_OTHER_SIDE if self.side is not None else 0.0)
                + (_ACROSS if self.across else 0.0)
                + (0.0 if self.lane is None else 0.1 + self.lane) + abs(self.shift))


_TRIES = sorted((_Try(*t) for t in product(_SIDES, (False, True), _LANES)), key=lambda t: t.cost)
_TRIES_ALONE = sorted((t._replace(shift=s) for t in _TRIES for s in _SHIFTS),
                      key=lambda t: t.cost)


class _Seat(NamedTuple):
    """A place for a label: its centre, its angle and what it covers."""
    at: Pt
    angle: float
    box: Box


@dataclass
class _Room:
    """What stands near one part, so that each place is tested against little."""

    part: _Part
    solid: list[_Shape]
    drawn: list[_Shape]
    bodies: list[_Body]
    refs: list[Box]  # references that will move if a label takes their place
    edges: list
    gap: float
    pins: list[tuple[Pt, str]]
    taken: list[Box] = field(default_factory=list)

    def holds(self, label: PinLabel, box: Box) -> bool:
        mid = _middle(box)
        own = math.dist(mid, label.pin)
        return (
            not any(b.off(box) <= 0 for b in self.bodies)
            and not any(_apart(box, t) < _LINE_GAP for t in self.taken)
            and not any(s.near(box, self.gap) for s in self.solid)
            and not any(s.near(box, _LINE_GAP) for s in self.drawn)
            and all(math.dist(mid, p) > own + _NEAR_MM for p, says in self.pins
                    if says != label.text)
            and _on_board(box, self.edges)
        )

    def doubts(self, box: Box) -> int:
        """What speaks against a place that holds: a reference there has to go elsewhere, or
        another part is as near as the label's own."""
        mine = self.part.body.off(box)
        return (sum(_apart(box, r) < _LINE_GAP for r in self.refs)
                + any(b is not self.part.body and b.off(box) <= mine for b in self.bodies))


def _room(part: _Part, labels: list[PinLabel], board: _Board, gap: float, mode: str) -> _Room:
    side = labels[0].side
    seats = [_emitted(label).box for label in labels]
    long = max(max(b[2] - b[0], b[3] - b[1]) for b in seats)
    reach = long + max(_MARGINS) + 2 * gap + 1.0
    boxes = [part.own.box, *seats]
    zone = (min(b[0] for b in boxes) - reach, min(b[1] for b in boxes) - reach,
            max(b[2] for b in boxes) + reach, max(b[3] for b in boxes) + reach)
    refs = [p.printed(p.text, p.angle, p.size) for p in board.parts
            if p.text and p.ref and p.side == side]
    drawn = list(board.drawn[side])
    if mode == LIBRARY:      # they stay where they are
        drawn += [_Shape(b[:2], b[2:]) for b in refs]
    return _Room(
        part,
        [s for s in board.solid[side] if s.reaches(zone, gap)],
        [s for s in drawn if s.reaches(zone, gap)],
        [p.body for p in board.parts
         if p.body and p.face == side and _apart(zone, p.body.box) <= 0],
        [] if mode in (LIBRARY, NONE) else [b for b in refs if _apart(zone, b) <= 0],
        board.edges, gap, labels[0].pins)


def _emitted(label: PinLabel) -> _Seat:
    return _Seat(label.at, label.angle,
                 _text_box(label.text, label.at, label.angle, label.size_mm))


def _seat(label: PinLabel, room: _Room, way: _Try) -> _Seat | None:
    """Where ``way`` puts ``label``."""
    if way == _TRIES[0]:
        return _emitted(label)
    side = way.side or label.out
    if way.side == "back":
        side = (-label.out[0], -label.out[1])
    turn = room.part.at[2]
    (sx, sy), half = label.pad_at, label.pad_half
    if way.lane is None:
        off = (half[0] if side[0] else half[1]) + label.gap_mm
    else:
        own = room.part.own.rect
        edge = (own[2] - sx, own[3] - sy) if side[0] + side[1] > 0 else (sx - own[0], sy - own[1])
        off = (edge[0] if side[0] else edge[1]) + room.gap + way.lane
    out = _rotate2(*side, turn)
    angle = readable_angle(*(_rotate2(side[1], side[0], turn) if way.across else out))
    w, h = _text_box(label.text, (0.0, 0.0), angle, label.size_mm)[2:]
    off += w * abs(out[0]) + h * abs(out[1])
    x, y = _place((sx + side[0] * off + side[1] * way.shift,
                   sy + side[1] * off + side[0] * way.shift), room.part.at)
    at = (round(x, 4), round(y, 4))
    return _Seat(at, angle, (at[0] - w, at[1] - h, at[0] + w, at[1] + h))


def _together(labels: list[PinLabel], room: _Room, way: _Try) -> tuple[dict[int, _Seat], int]:
    """The labels that ``way`` places, and the doubts about them."""
    got: dict[int, _Seat] = {}
    taken, doubts = room.taken, 0
    room.taken = list(taken)
    for i, label in enumerate(labels):
        seat = _seat(label, room, way)
        if room.holds(label, seat.box):
            got[i] = seat
            room.taken.append(seat.box)
            doubts += room.doubts(seat.box)
    room.taken = taken
    return got, doubts


def _seats(labels: list[PinLabel], room: _Room) -> dict[int, _Seat]:
    """A place for as many labels of one part as possible, by index."""
    best, rank = {}, None
    for way in _TRIES:
        got, doubts = _together(labels, room, way)
        now = (len(labels) - len(got), doubts, way.cost)
        if rank is None or now < rank:
            best, rank = got, now
    room.taken = [*room.taken, *(s.box for s in best.values())]
    for i, label in enumerate(labels):
        if i in best:
            continue
        alone = [(room.doubts(s.box), way.cost, k, s) for k, way in enumerate(_TRIES_ALONE)
                 for s in [_seat(label, room, way)] if room.holds(label, s.box)]
        if alone:
            best[i] = min(alone, key=lambda a: a[:3])[3]
            room.taken.append(best[i].box)
    return best


def place_pin_labels(lines: list[str], labels: list[tuple[int, PinLabel]], board,
                     warnings: list) -> None:
    """Move the pin labels of the emitted blocks ``lines`` to where they can be read, in place.
    ``labels`` is each label with the index of its block. Appends to ``warnings`` which labels
    have no such place."""
    if not labels:
        return
    mine = {i for i, _ in labels}
    read = _read("\n".join([*(b for i, b in enumerate(lines) if i not in mine), ")"]))
    mode, fab = _asked(board)
    by_ref: dict[str, _Part] = {}
    for p in read.parts:
        by_ref.setdefault(p.ref, p)
    groups: dict[str, list[tuple[int, PinLabel]]] = {}
    for i, label in labels:
        groups.setdefault(label.ref, []).append((i, label))

    rooms = {ref: _room(by_ref[ref], [la for _, la in got], read, silk_gap(fab), mode)
             for ref, got in groups.items()}
    taken: dict[str, list[Box]] = {"F": [], "B": []}
    left = []
    for ref, got in groups.items():      # those that read well stay, and go first
        room, mine_ = rooms[ref], [la for _, la in got]
        room.taken = taken[mine_[0].side]
        seats, _ = _together(mine_, room, _TRIES[0])
        if len(seats) == len(mine_):
            taken[mine_[0].side] += [s.box for s in seats.values()]
        else:
            left.append(ref)
    lost: list[PinLabel] = []
    for ref in left:
        room, mine_ = rooms[ref], [la for _, la in groups[ref]]
        room.taken = taken[mine_[0].side]
        seats = _seats(mine_, room)
        for k, (i, label) in enumerate(groups[ref]):
            seat = seats.get(k)
            if seat is None:
                lost.append(label)
                seat = _emitted(label)
            else:
                lines[i] = label.moved(lines[i], seat.at, seat.angle)
            taken[label.side].append(seat.box)
    if lost:
        warnings.append(_warning(lost, len(labels)))


def _warning(lost: list[PinLabel], count: int) -> str:
    named = ", ".join(f"{la.ref} pin {la.pad} {la.text!r}" for la in lost)
    return (f"silkscreen: {len(lost)} of {count} pin labels have no place beside their pin where "
            f"they can be read ({named}). They are printed at the pad all the same, over an "
            "outline, a pad, another text or the board edge, or under a part. More room beside "
            "the part, or a shorter text (pin_labels), helps.")


__all__ = ["place_pin_labels"]
