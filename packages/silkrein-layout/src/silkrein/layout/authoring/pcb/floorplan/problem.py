"""The placement problem of a board: parts, pads, nets, the outline and what is held."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from ..footprint_geom import _rotate2
from ..placement_board import PlacedBoard, read_placed_board

_GROUND = re.compile(
    r"(?i)(?:^|[/_])(?:[a-z]{0,4}gnd[a-z]*\d?|ground|vssa?|0v|earth|chassis|shield)(?:$|[^a-z])"
)
_RAIL = re.compile(
    r"(?i)(?:^|/)(?:[+-]?\d+v\d*\w*|[+-]?\d+\.\d+v\w*|\+\w+|v\d+v?\d*\w*|[advp]*v(?:cc|dd|ee|bus|bat|batt|sys|in|out|"
    r"ref|motor|mot|m|aa|io|reg|ext|usb)\w*|vcc|pwr\w*|power\w*|bat\w*)$"
)
#: Reference prefixes that mean what they say; ``CIN``, ``ROUT`` or ``LBST`` is none of them.
_PREFIXES = re.compile(
    r"A|AE|ANT|B|BAT|BT|BTN|BZ|C|CN|CON|CONN|CR|D|DS|F|FB|FID|H|IC|J|JP|K|KEY|L|LCD|LD|LED|LS|M|"
    r"MH|MK|MOD|NT|P|PS|Q|R|RL|RLY|RN|RV|S|SP|SW|T|TP|TR|TVS|U|VR|X|XTAL|Y|Z"
)
OUTWARD = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}
#: How far a part's pads must sit off its centre before one of its sides is the mating side.
ASYMMETRY_MM = 0.5


def is_ground(net: str) -> bool:
    return bool(net) and bool(_GROUND.search(net))


def rail_name(net: str) -> bool:
    return bool(net) and not is_ground(net) and bool(_RAIL.search(net))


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
    #: The box without the room kept for the reference text, where that is known: which side is
    #: which shows only in this one.
    body: tuple[float, float, float, float] | None = None
    #: The box of the areas its footprint keeps other parts out of: an antenna's, a card's slot.
    bars: tuple[float, float, float, float] | None = None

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


def edge_turns(part: Part) -> dict[str, float]:
    """The rotation that puts ``part`` at each edge with its mating side, the one away from its
    pads, off the board; a part whose pads show no such side goes with its long side along it."""
    out = {}
    x0, y0, x1, y1 = part.body or part.box
    pads = [(p.x, p.y) for p in part.pads] or [((x0 + x1) / 2, (y0 + y1) / 2)]
    inward = (
        sum(x for x, _ in pads) / len(pads) - (x0 + x1) / 2,
        sum(y for _, y in pads) / len(pads) - (y0 + y1) / 2,
    )
    for edge, (nx, ny) in OUTWARD.items():
        keys = []
        for turn in (0.0, 90.0, 180.0, 270.0):
            w, h = x1 - x0, y1 - y0
            along, deep = (w, h) if (nx == 0) == (turn % 180 == 0) else (h, w)
            ix, iy = _rotate2(*inward, turn)
            out_by = ix * nx + iy * ny
            clear = round(out_by, 3) if abs(out_by) > ASYMMETRY_MM else 0.0
            keys.append((clear, max(deep - along, 0.0), turn))
        out[edge] = min(keys)[2]
    return out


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
    parts = []
    for ref in sorted(board.parts, key=_natural):
        bp = board.parts[ref]
        pads = []
        other = "F.Cu" if bp.side == "B" else "B.Cu"
        for q in bp.pads:
            kind, name = pins.get((ref, q.num), (q.pintype, q.pinfunction))
            pads.append(
                Pad(
                    q.num,
                    q.net,
                    *q.local_at,
                    *q.local_size,
                    q.drill_mm > 0 or "*.Cu" in q.layers or other in q.layers,
                    kind,
                    name,
                )
            )
        parts.append(
            Part(
                ref,
                bp.footprint,
                pads,
                _outline_box(bp),
                tuple(bp.at),
                bp.rot % 360.0,
                bp.side,
                values.get(ref, ""),
            )
        )
    if board.outline is None:
        bad = "the board has no Edge.Cuts outline"
        raise ValueError(bad)
    x0, y0, x1, y1 = board.outline
    outline = board.outline_polygon or [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    rules = board.classes["Default"]
    pitch = float(rules.get("track_width") or 0.2) + float(rules.get("clearance") or 0.2)
    keep = [list(k.outline) for k in board.keepouts if not k.owner and "footprints" in k.bars]
    return Problem(
        parts,
        list(outline),
        [list(c) for c in board.cutouts],
        keep,
        frozenset(board.poured_nets()),
        len(board.copper_layers) or 2,
        max(board.edge_clearance_mm, 0.3),
        pitch,
    )


def _outline_box(part) -> tuple[float, float, float, float]:
    """The courtyard; for a footprint that draws none, its pads and its drawn body. Copper drawn
    as graphics (a printed antenna) counts whatever the courtyard says."""
    body = part.body_local if part.courtyard_source == "pads" else None
    boxes = [b for b in (part.courtyard_local, body, part.drawn_copper_local) if b is not None]
    x0, y0, x1, y1 = zip(*boxes, strict=True)
    return min(x0), min(y0), max(x1), max(y1)


def _natural(ref: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", ref)]


def dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])
