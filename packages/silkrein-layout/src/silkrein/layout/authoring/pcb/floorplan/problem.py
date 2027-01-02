"""The placement problem of a board: parts, pads, nets, the outline and what is held."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

from ..footprint_geom import _rotate2
from ..mating_side import (
    contacts_of,
    is_terminal,
    opening_of,
    side_of,
    turn_along,
    turn_outward,
)
from ..placement_board import PlacedBoard, read_placed_board
from . import shapes
from .drawn import EDGE_MM, HOLE_MM, THROUGH, Drawn, as_drawn, is_bare, is_slot, ring_of

_GROUND = re.compile(
    r"(?i)(?:^|[/_])(?:[a-z]{0,4}gnd[a-z]*\d?|ground|vssa?|0v|earth|chassis|shield)(?:$|[^a-z])"
)
_RAIL = re.compile(
    r"(?i)(?:^|/)(?:[+-]?\d+v\d*\w*|[+-]?\d+\.\d+v\w*|\+\w+|v\d+v?\d*\w*|[advp]*v(?:cc|dd|ee|bus|bat|batt|sys|in|out|"
    r"ref|motor|mot|m|aa|io|reg|ext|usb)\w*|vcc|pwr\w*|power\w*|bat\w*)$"
)
#: ``PWR_GOOD`` says something of a supply and is none.
_TELLS = re.compile(r"(?i)(?:pwr|power)_?(?:good|gd|ok)(?:$|[\d_])")
#: Reference prefixes that mean what they say; ``CIN``, ``ROUT`` or ``LBST`` is none of them.
_PREFIXES = re.compile(
    r"A|AE|ANT|B|BAT|BT|BTN|BZ|C|CN|CON|CONN|CR|D|DS|F|FB|FID|H|IC|J|JP|K|KEY|L|LCD|LD|LED|LS|M|"
    r"MH|MK|MOD|NT|P|PS|Q|R|RL|RLY|RN|RV|S|SP|SW|T|TP|TR|TVS|U|VR|X|XTAL|Y|Z"
)
OUTWARD = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}
#: A courtyard keeps this much round the copper, and so does a part that draws a smaller one.
COURTYARD_MM = 0.25
#: What a lead keeps free on the side it comes out on.
GAP_MM = 0.15


def is_ground(net: str) -> bool:
    return bool(net) and bool(_GROUND.search(net))


def rail_name(net: str) -> bool:
    if not net or is_ground(net) or _TELLS.search(net):
        return False
    return bool(_RAIL.search(net))


@dataclass(frozen=True)
class Pad:
    num: str
    net: str
    x: float  # footprint frame
    y: float
    w: float
    h: float
    through: bool  # reaches the other side of the board
    kind: str = ""  # KiCad pin type, "" when the board does not say
    name: str = ""


@dataclass
class Part:
    ref: str
    footprint: str
    pads: list[Pad]
    box: tuple[float, float, float, float]  # courtyard, footprint frame
    at: tuple[float, float]
    rot: float
    side: str = "F"
    value: str = ""
    #: The drawn courtyard and the bare pads, where that is known: which side is which shows only
    #: in this one.
    body: tuple[float, float, float, float] | None = None
    #: The box of the areas its footprint keeps other parts out of: an antenna's, a card's slot.
    bars: tuple[float, float, float, float] | None = None
    #: The same on the other side of the board.
    bars_behind: tuple[float, float, float, float] | None = None
    #: What it takes of its own side and of the other one; ``None``: the box, and its leads.
    solids: list[tuple[float, float, float, float]] | None = None
    tails: list[tuple[float, float, float, float]] | None = None
    #: What has to be on the board and off its keepouts; ``None``: the solids.
    bounds: list[tuple[float, float, float, float]] | None = None
    #: The same of the other side; ``None``: the tails.
    bounds_behind: list[tuple[float, float, float, float]] | None = None
    #: The copper itself, for its distance to the edge; ``None``: the pads.
    copper: list[tuple[float, float, float, float]] | None = None
    #: ``library:name`` of its symbol, where the caller has one.
    symbol: str = ""
    #: What KiCad compares of two parts; ``None``: the body, or the box.
    drawn: Drawn | None = None
    #: The spec gives it ``role: "connector"``, whatever its reference is.
    connector: bool = False

    def __post_init__(self):
        if self.solids is None:
            self.solids = [self.box]
        if self.tails is None:
            self.tails = shapes.blocks([_land(q, GAP_MM) for q in self.pads if q.through])
        if self.bounds is None:
            self.bounds = self.solids
        if self.bounds_behind is None:
            self.bounds_behind = self.tails
        if self.copper is None:
            self.copper = [_land(q, 0.0) for q in self.pads]

    @property
    def taken(self) -> float:
        """The area it takes of its side: less than its box, for a round one."""
        return shapes.covered(self.bounds)

    @property
    def prefix(self) -> str:
        """What the reference says the part is. A two-terminal ``CIN1`` or ``R_FB`` is a ``C`` or
        an ``R``: only its first letter is the kind, the rest is its name."""
        told = re.match(r"[A-Za-z]*", self.ref).group().upper()
        if _PREFIXES.fullmatch(told) or told[:1] not in tuple("CRLD") or len(self.numbers) != 2:
            return told
        return told[0]

    @property
    def numbers(self) -> set[str]:
        return {p.num for p in self.pads}

    @property
    def area(self) -> float:
        x0, y0, x1, y1 = self.box
        return (x1 - x0) * (y1 - y0)

    def pad_at(self, pad: Pad, at=None, rot=None) -> tuple[float, float]:
        rx, ry = _rotate2(pad.x, pad.y, self.rot if rot is None else rot)
        ax, ay = at or self.at
        return ax + rx, ay + ry


def _land(q: Pad, more: float) -> tuple[float, float, float, float]:
    return (
        q.x - q.w / 2 - more,
        q.y - q.h / 2 - more,
        q.x + q.w / 2 + more,
        q.y + q.h / 2 + more,
    )


#: A row of contacts further than this off the middle of a part's box is on one side of it; the
#: room for a header's reference alone makes 0.8 mm (as in :mod:`..connector_edges`).
OFF_ROW_MM = 1.0
#: A connector that is plugged from above, by its name. That no mating side shows is no proof: it
#: does not for a right-angle push button either.
_UPRIGHT = re.compile(r"(?i)(?:pin_?(?:header|socket)|_vertical)(?!.*(?:horizontal|angle))")


def _facing(part: Part):
    """The body, the contacts and the mating side of ``part``, or ``None`` for that side."""
    body = part.body or part.box
    contacts = contacts_of([(p.num, (p.x, p.y)) for p in part.pads])
    return body, contacts, (
        opening_of(part.footprint, part.side == "B") or side_of(contacts, body)
    )


def facing_unknown(part: Part) -> bool:
    """A terminal block that does not show on which side its wires go in."""
    return is_terminal(part.footprint) and _facing(part)[2] is None


def edge_turns(part: Part) -> dict[str, float]:
    """The rotation that puts ``part`` at each edge with its mating side, the one away from its
    contacts, off the board; a part with no such side goes with its long side along it. The rule
    is :mod:`..mating_side`, the default placer's."""
    body, contacts, side = _facing(part)
    return {
        edge: turn_along(contacts, body, out) if side is None else turn_outward(side, out)
        for edge, out in OUTWARD.items()
    }


def turns_over(part: Part) -> bool:
    """Whether ``part`` stands at an edge as well the other way round: an upright pin header, which
    then has its pins in the order that does not cross the tracks to its chip. Never a terminal
    block or a button: that one has a front, known or not."""
    body, contacts, side = _facing(part)
    upright = _UPRIGHT.search(part.footprint) and not is_terminal(part.footprint)
    if len(contacts) < 2 or side is not None or not upright:
        return False
    # the row in the middle of what it takes, or it would stand elsewhere when turned
    k = 1 if turn_along(contacts, body, OUTWARD["top"]) == 0 else 0
    middle = sum(at[k] for at in contacts) / len(contacts)
    return abs(middle - (part.box[k] + part.box[k + 2]) / 2) <= OFF_ROW_MM


def length_along(part: Part, edge: str) -> float:
    """How much of ``edge`` the part takes when it is turned to face off it."""
    x0, y0, x1, y1 = part.box
    flat = (OUTWARD[edge][0] == 0) == (edge_turns(part)[edge] % 180 == 0)
    return x1 - x0 if flat else y1 - y0


@dataclass
class Problem:
    parts: list[Part]
    outline: list[tuple[float, float]]
    cutouts: list[list[tuple[float, float]]] = field(default_factory=list)
    keepouts: list[list[tuple[float, float]]] = field(default_factory=list)
    poured: frozenset[str] = frozenset()
    layers: int = 2
    edge_clearance: float = 0.5
    track_pitch: float = 0.4
    #: Keepouts of the back; ``None``: the same as of the front.
    keepouts_back: list[list[tuple[float, float]]] | None = None
    #: Lines copper keeps off as it does off the edge.
    lines: list[list[tuple[float, float]]] = field(default_factory=list)
    #: What is drawn in copper on each side: a part keeps off it, and so do another part's leads.
    art: dict[str, list[list[tuple[float, float]]]] = field(default_factory=dict)
    #: Parts nobody can name, so nobody can move them.
    stuck: frozenset[str] = frozenset()
    #: ``(x, y, radius)`` of the board's own mounting holes, which are among the keepouts.
    screws: list[tuple[float, float, float]] = field(default_factory=list)
    #: ``{capacitor: "U3.5"}`` where the schematic draws those the spec says nothing of (#1305).
    drawn: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        self.by_ref = {p.ref: p for p in self.parts}

    @property
    def rect(self) -> tuple[float, float, float, float]:
        xs, ys = zip(*self.outline, strict=True)
        return min(xs), min(ys), max(xs), max(ys)

    def nets(self) -> dict[str, list[tuple[str, int]]]:
        """``{net: [(ref, pad index)]}`` in part order."""
        out: dict[str, list[tuple[str, int]]] = {}
        for p in self.parts:
            for i, pad in enumerate(p.pads):
                if pad.net:
                    out.setdefault(pad.net, []).append((p.ref, i))
        return out


def problem_from_board(
    board: PlacedBoard | str,
    *,
    values: dict[str, str] | None = None,
    pins: dict[tuple[str, str], tuple[str, str]] | None = None,
) -> Problem:
    """Read a saved board. ``values`` and ``pins`` (``{(ref, pad): (type, name)}``) come from the
    spec or the schematic when there is one; a board KiCad wrote carries them itself."""
    if not isinstance(board, PlacedBoard):
        board = read_placed_board(board)
    values, pins = values or {}, pins or {}
    named = [(ref, board.parts[ref]) for ref in sorted(board.parts, key=_natural)]
    again = [(f"{bp.ref}#{n}", bp) for n, bp in enumerate(board.namesakes, 2)]
    seen: Counter = Counter()
    parts = []
    for ref, bp in (*again, *named):  # the last of a name has the plain one
        own = [k for k in board.keepouts if k.owner == bp.ref and k.nth == seen[bp.ref]]
        seen[bp.ref] += 1
        parts.append(_read(ref, bp, own, values, pins))
    parts = parts[len(again) :] + parts[: len(again)]
    if board.outline is None:
        bad = "the board has no Edge.Cuts outline"
        raise ValueError(bad)
    x0, y0, x1, y1 = board.outline
    outline = board.outline_polygon or [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    rules = board.classes["Default"]
    pitch = float(rules.get("track_width") or 0.2) + float(rules.get("clearance") or 0.2)
    art = {s: [p for ly, p in board.copper_art if ly == f"{s}.Cu"] for s in "FB"}
    front, back = (
        [list(k.outline) for k in board.keepouts if not k.owner and k.bars_footprints_on(side)]
        + art[side]
        for side in "FB"
    )
    return Problem(
        parts,
        list(outline),
        [list(c) for c in board.cutouts],
        front,
        frozenset(board.poured_nets()),
        len(board.copper_layers) or 2,
        max(board.edge_clearance_mm, 0.3),
        pitch,
        back,
        board.margin,
        art,
        frozenset(name for ref, bp in again for name in (ref, bp.ref)),
    )


def draws_no_courtyard(bp) -> bool:
    """None, or a stroke that says nothing of the part: far smaller than what its pads span."""
    if bp.courtyard_source == "pads" or not bp.pads:
        return bp.courtyard_source == "pads"
    drawn = shapes.area(bp.courtyard_local)
    lands = [(*q.copper_local_at, *q.local_size) for q in bp.pads]
    return 2 * drawn < shapes.area(
        _hull([(x - w / 2, y - h / 2, x + w / 2, y + h / 2) for x, y, w, h in lands])
    )


def _read(ref, bp, keepouts, values, pins) -> Part:
    here, there = ("B", "F") if bp.side == "B" else ("F", "B")
    other = f"{there}.Cu"
    pads = [
        Pad(
            q.num,
            q.net,
            *q.copper_local_at,
            *q.local_size,
            q.drill_mm > 0 or not {*THROUGH, other}.isdisjoint(q.layers),
            *pins.get((ref, q.num), (q.pintype, q.pinfunction)),
        )
        for q in bp.pads
    ]
    took = takes(bp, pads)
    bars = [
        [bp.to_local(*at) for k in keepouts if k.bars_footprints_on(side) for at in k.outline]
        for side in (here, there)
    ]
    return Part(
        ref,
        bp.footprint,
        pads,
        _hull(took["solids"]),
        tuple(bp.at),
        bp.rot % 360.0,
        bp.side,
        values.get(ref, ""),
        bars=shapes.around(bars[0]) if bars[0] else None,
        bars_behind=shapes.around(bars[1]) if bars[1] else None,
        **took,
    )


def takes(bp, pads, gap: float = GAP_MM, hole: float = HOLE_MM) -> dict:
    """What a part, read from a board or from a library, takes of each side: the shapes of a
    :class:`Part`. ``gap``: the room round a pad its courtyard does not cover; ``hole``: what the
    board keeps from a hole."""
    # a hole may ask for more room than any rule of the board, a screw's head for one: of the
    # other parts, not of the edge
    asks = [max(_least(q, hole), q.own_clearance_mm or 0.0) for q in bp.pads]
    most = max(asks, default=0.0)
    art = [r for r in (bp.drawn_copper_local, bp.copper_behind_local) if r is not None]
    # a hole without a ring is no copper: the board may end nearer to it
    copper = [_land(q, 0.0) for q, was in zip(pads, bp.pads, strict=True) if not is_bare(was)]
    return {
        "solids": _solids(bp, pads, [max(gap, a) for a in asks]),
        "bounds": _solids(bp, pads, [gap] * len(pads)) if most > gap else None,
        "copper": copper + art,
        "tails": _tails(bp, pads, [max(GAP_MM, a) for a in asks]),
        "bounds_behind": _tails(bp, pads, [GAP_MM] * len(pads)) if most > GAP_MM else None,
        "drawn": as_drawn(bp),
    }


def _least(q, hole: float) -> float:
    """What copper drawn next to a pad keeps from it for its hole, where that is more than KiCad's
    own clearance of one, which the room round a pad has."""
    if is_slot(q):
        return max(EDGE_MM, hole)
    return hole - ring_of(q) if q.drill_mm > 0 and hole > HOLE_MM else 0.0


def _tails(bp, pads, room) -> list[shapes.Rect]:
    """What a part takes of the other side: its leads, its copper and a courtyard there."""
    out = [_land(q, more) for q, more in zip(pads, room, strict=True) if q.through]
    if bp.copper_behind_local is not None:
        out.append(bp.copper_behind_local)
    behind = bp.courtyard_by_side.get("F" if bp.side == "B" else "B") or []
    return [
        *shapes.blocks(out),
        *(shapes.cover([list(map(tuple, p)) for p in behind]) if behind else []),
    ]


def _solids(bp, pads, room) -> list[shapes.Rect]:
    """What a part of a saved board takes of its own side: the courtyard as it is drawn; for a
    footprint that draws none, or next to none, its pads and its drawn body. Pads and copper drawn
    as graphics (a printed antenna) count whatever the courtyard says."""
    drawn = bp.courtyard_by_side.get(bp.side) or bp.courtyard_pieces_local
    out = shapes.cover([list(map(tuple, p)) for p in drawn]) if drawn else [bp.courtyard_local]
    lands = [_land(q, COURTYARD_MM) for q in pads]
    if draws_no_courtyard(bp):
        out = [_hull([*lands, *([bp.body_local] if bp.body_local else []), bp.courtyard_local])]
    bare = [_land(q, more) for q, more in zip(pads, room, strict=True)]
    if bp.drawn_copper_local is not None:
        bare.append(bp.drawn_copper_local)
    bare = [r for r in bare if not any(_within(r, one) for one in out)]
    return [*out, *(shapes.blocks(bare) if bare else [])]


def _hull(rects) -> shapes.Rect:
    return shapes.around([p for r in rects for p in ((r[0], r[1]), (r[2], r[3]))])


def _within(r, box, slack=0.02) -> bool:
    return all(r[k] >= box[k] - slack and r[k + 2] <= box[k + 2] + slack for k in (0, 1))


def _natural(ref: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", ref)]


def dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])
