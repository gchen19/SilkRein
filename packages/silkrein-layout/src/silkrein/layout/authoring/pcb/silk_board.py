"""What a finished ``.kicad_pcb`` has that silkscreen text must keep clear of (#1153).

:func:`_read` gives the parts with their references, and per side the pads, holes and solder mask
openings, the silkscreen drawings and texts, and the outline, each as KiCad draws it.
:mod:`.silk_refs` finds the places.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import pairwise

from silkrein.core.sexpr import _sym, loads

Box = tuple[float, float, float, float]
Pt = tuple[float, float]

#: Width of a character over the text height, measured in KiCad's stroke font. The drawn text is
#: about 0.25 mm narrower than the sum, so a box made from it is on the safe side.
_ADVANCE = {
    char: width
    for width, chars in {
        0.476: "!',.:;Iij",
        0.571: "ft`^",
        0.667: "()[]{}\\lr",
        0.762: '"*J_Tvy',
        0.857: "?AFVYce",
        0.905: "Eabdghnopquks",
        0.952: "$0123456789SXZxz|~L",
        1.0: "#BCDGKPR",
        1.048: "/HNOQUw",
        1.143: "%MW",
        1.333: "&+-<=>@m",
    }.items()
    for char in chars
}
_OTHER_ADVANCE = 1.6  # the widest seen, in Cyrillic and Chinese
#: Half the drawn height over the text height, with a 0.15 mm stroke at 1.0 mm.
_PLAIN = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ012356789_-+.")
_HALF, _HALF_FOUR, _HALF_OTHER = 0.625, 0.675, 0.95


@dataclass
class _Shape:
    """What text keeps clear of: a box (``a`` and ``b`` are its corners), a drawn line (``half`` is
    half its width), or the inside of a filled shape (``area``, in the box ``a`` to ``b``)."""

    a: Pt
    b: Pt
    half: float | None = None
    area: list[tuple[Pt, Pt]] | None = None

    def reaches(self, zone: Box, gap: float) -> bool:
        if self.half is None:
            return _apart(zone, (*self.a, *self.b)) < gap - 1e-9
        far = gap + self.half
        return not _beyond(self.a, self.b, zone, far) and (
            _line_to_box(self.a, self.b, zone) < far - 1e-9
        )

    def near(self, t: Box, gap: float) -> bool:
        if self.area is None:
            return self.reaches(t, gap)
        return self.reaches(t, gap) and _inside(_middle(t), self.area)  # its edge is lines


@dataclass
class _Body:
    """A rectangle that is turned with its part."""

    rect: Box  # in the footprint
    at: tuple[float, float, float]
    box: Box  # around it, on the board

    @classmethod
    def around(cls, points: list[Pt], at: tuple[float, float, float]) -> _Body:
        """The rectangle around ``points`` of the board."""
        rect = _around([_local(p, at) for p in points])
        return cls(rect, at, _around([_place(c, at) for c in _corners(rect)]))

    @property
    def slanted(self) -> bool:
        return min(self.at[2] % 90, 90 - self.at[2] % 90) > 0.01

    def corners(self) -> list[Pt]:
        """In order round it, the first two along its top."""
        return (
            [_place(c, self.at) for c in _corners(self.rect)]
            if self.slanted
            else _corners(self.box)
        )

    def off(self, t: Box) -> float:
        """How far ``t`` is from it."""
        if not self.slanted:
            return _apart(t, self.box)
        x, y = _local(_middle(t), self.at)
        if self.rect[0] <= x <= self.rect[2] and self.rect[1] <= y <= self.rect[3]:
            return 0.0
        c = self.corners()
        return min(_line_to_box(a, b, t) for a, b in zip(c, [*c[1:], c[0]], strict=True))


@dataclass
class _Part:
    ref: str
    at: tuple[float, float, float]
    face: str  # the side it is fitted on
    side: str  # the side its reference is printed on
    text: Pt | None = None  # centre of the printed reference on the board
    angle: float = 0.0
    size: float = 1.0
    stretch: float = 1.0  # width of its characters over their height
    body: _Body | None = None
    own: _Body | None = None  # body, pads and drawings together
    on_fab: bool = False  # named on the assembly layer too

    def printed(self, at: Pt, angle: float, size: float) -> Box:
        return text_box(self.ref, at, angle, size, self.stretch)


@dataclass
class _Board:
    parts: list[_Part] = field(default_factory=list)
    solid: dict[str, list[_Shape]] = field(default_factory=lambda: {"F": [], "B": []})
    drawn: dict[str, list[_Shape]] = field(default_factory=lambda: {"F": [], "B": []})
    edges: list[tuple[Pt, Pt]] = field(default_factory=list)

    def draw(self, layers: list[str], pts: list[Pt], half: float, filled: bool) -> None:
        for name in layers:
            if name == "Edge.Cuts":
                self.edges += pairwise(pts)
            elif name in ("F.SilkS", "B.SilkS"):
                self.drawn[name[0]] += _shapes(pts, half, filled)
            elif name in ("F.Mask", "B.Mask"):  # an opening clips the text like a pad's
                self.solid[name[0]] += _shapes(pts, half, filled)


def text_box(text: str, at: Pt, angle: float, size: float, stretch: float = 1.0) -> Box:
    """What ``text`` covers when it is centred on ``at``; ``stretch`` is width over height."""
    w = sum(_ADVANCE.get(c, _OTHER_ADVANCE) for c in text) * size * stretch / 2
    chars = set(text) - _PLAIN
    h = (_HALF if not chars else _HALF_FOUR if chars == {"4"} else _HALF_OTHER) * size
    turn = angle % 180
    if 45 <= turn < 135:
        w, h = h, w
    if min(turn % 90, 90 - turn % 90) > 1:
        w = h = math.hypot(w, h)
    return at[0] - w, at[1] - h, at[0] + w, at[1] + h


def _middle(t: Box) -> Pt:
    return (t[0] + t[2]) / 2, (t[1] + t[3]) / 2


def _corners(b: Box) -> list[Pt]:
    return [(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])]


def _inside(p: Pt, edges: list[tuple[Pt, Pt]]) -> bool:
    inside = False
    for (ax, ay), (bx, by) in edges:
        if (ay > p[1]) != (by > p[1]) and p[0] < (bx - ax) * (p[1] - ay) / (by - ay) + ax:
            inside = not inside
    return inside


def _apart(a: Box, b: Box) -> float:
    return math.hypot(max(a[0] - b[2], b[0] - a[2], 0.0), max(a[1] - b[3], b[1] - a[3], 0.0))


def _around(points) -> Box:
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def _point_to_line(p: Pt, a: Pt, b: Pt) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    long = dx * dx + dy * dy
    k = 0.0 if long == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / long))
    return math.hypot(p[0] - a[0] - k * dx, p[1] - a[1] - k * dy)


def _enters(a: Pt, b: Pt, t: Box) -> bool:
    """Does the line from ``a`` to ``b`` touch the box?"""
    lo, hi = 0.0, 1.0
    for i in (0, 1):
        d = b[i] - a[i]
        if abs(d) < 1e-12:
            if not t[i] <= a[i] <= t[i + 2]:
                return False
            continue
        k, m = sorted(((t[i] - a[i]) / d, (t[i + 2] - a[i]) / d))
        lo, hi = max(lo, k), min(hi, m)
    return lo <= hi


def _beyond(a: Pt, b: Pt, t: Box, far: float) -> bool:
    """Is the line wholly on one side of the box and ``far`` from it or more? Most lines are, and
    this is a tenth of the work of :func:`_line_to_box`."""
    return (
        (a[0] - t[2] >= far and b[0] - t[2] >= far)
        or (t[0] - a[0] >= far and t[0] - b[0] >= far)
        or (a[1] - t[3] >= far and b[1] - t[3] >= far)
        or (t[1] - a[1] >= far and t[1] - b[1] >= far)
    )


def _line_to_box(a: Pt, b: Pt, t: Box) -> float:
    if _enters(a, b, t):
        return 0.0
    return min(
        *(_point_to_line(c, a, b) for c in _corners(t)), _apart((*a, *a), t), _apart((*b, *b), t)
    )


# --- reading the board -------------------------------------------------------------------------


def _plain(node):
    """The parsed file with its symbols as plain strings."""
    if isinstance(node, list):
        return [_plain(c) for c in node]
    return _sym(node) or node


def _kids(node: list, name: str) -> list[list]:
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def _numbers(node: list, name: str) -> list[float]:
    """The numbers of the first ``(name ...)`` in ``node``. ``(at 0 0 unlocked)`` has two."""
    found = _kids(node, name)
    return [float(v) for v in found[0][1:] if isinstance(v, (int, float))] if found else []


def _layers(node: list) -> list[str]:
    return [str(v) for c in (*_kids(node, "layer"), *_kids(node, "layers")) for v in c[1:]]


def _hidden(node: list) -> bool:
    places = (node, *_kids(node, "effects"))
    return any("hide" in n[3:] for n in places) or any(
        h[1:2] != ["no"] for n in places for h in _kids(n, "hide")
    )


def _place(p: Pt, at: tuple[float, float, float]) -> Pt:
    """A point of a footprint on the board: KiCad turns against the clock, with y down."""
    c, s = math.cos(math.radians(at[2])), math.sin(math.radians(at[2]))
    return at[0] + p[0] * c + p[1] * s, at[1] - p[0] * s + p[1] * c


def _local(p: Pt, at: tuple[float, float, float]) -> Pt:
    return _place((p[0] - at[0], p[1] - at[1]), (0.0, 0.0, -at[2]))


def _arc(a: Pt, m: Pt, b: Pt) -> list[Pt]:
    d = 2 * (a[0] * (m[1] - b[1]) + m[0] * (b[1] - a[1]) + b[0] * (a[1] - m[1]))
    if abs(d) < 1e-9:
        return [a, b]
    sa, sm, sb = (p[0] ** 2 + p[1] ** 2 for p in (a, m, b))
    c = (
        (sa * (m[1] - b[1]) + sm * (b[1] - a[1]) + sb * (a[1] - m[1])) / d,
        (sa * (b[0] - m[0]) + sm * (a[0] - b[0]) + sb * (m[0] - a[0])) / d,
    )
    r = math.hypot(a[0] - c[0], a[1] - c[1])
    t0, tm, t1 = (math.atan2(p[1] - c[1], p[0] - c[0]) for p in (a, m, b))
    turn = (t1 - t0) % math.tau
    if (tm - t0) % math.tau > turn:
        turn -= math.tau
    n = max(4, math.ceil(abs(turn) / 0.2))
    return [
        (c[0] + r * math.cos(t0 + turn * i / n), c[1] + r * math.sin(t0 + turn * i / n))
        for i in range(n + 1)
    ]


def _outline_of(node: list) -> list[Pt]:
    """The points of what ``node`` draws, joined in order."""
    kind = str(node[0]).split("_", 1)[1]
    if kind == "curve":
        c = [(float(p[1]), float(p[2])) for g in _kids(node, "pts") for p in _kids(g, "xy")]
        return [_bezier(c, k / 24) for k in range(25)] if len(c) == 4 else c
    if kind == "poly":
        pts = [(float(p[1]), float(p[2])) for g in _kids(node, "pts") for p in _kids(g, "xy")]
        return [*pts, pts[0]] if pts else []
    if kind == "circle":
        (cx, cy), (ex, ey) = _numbers(node, "center")[:2], _numbers(node, "end")[:2]
        r = math.hypot(ex - cx, ey - cy)
        return [
            (cx + r * math.cos(k * math.tau / 32), cy + r * math.sin(k * math.tau / 32))
            for k in range(33)
        ]
    a, b = _numbers(node, "start")[:2], _numbers(node, "end")[:2]
    if len(a) < 2 or len(b) < 2:
        return []
    if kind == "rect":
        return _rounded(_around([a, b]), (_numbers(node, "radius") or [0.0])[0])
    m = _numbers(node, "mid")[:2]
    return _arc(tuple(a), tuple(m), tuple(b)) if kind == "arc" and m else [tuple(a), tuple(b)]


def _bezier(c: list[Pt], k: float) -> Pt:
    weights = (1 - k) ** 3, 3 * k * (1 - k) ** 2, 3 * k * k * (1 - k), k**3
    return tuple(sum(w * p[i] for w, p in zip(weights, c, strict=True)) for i in (0, 1))


def _rounded(b: Box, r: float) -> list[Pt]:
    pts = []
    for (x, y), first in zip(_corners(b), (180, 270, 0, 90), strict=True):
        cx, cy = min(max(x, b[0] + r), b[2] - r), min(max(y, b[1] + r), b[3] - r)
        for a in range(first, first + 91, 15) if r else (0,):
            turn = math.radians(a)
            pts.append((cx + r * math.cos(turn), cy + r * math.sin(turn)))
    return [*pts, pts[0]]


_DRAWN = ("line", "rect", "circle", "arc", "poly", "curve")
_FILLED = ("rect", "circle", "poly")


def _drawings(node: list, prefix: str, at=(0.0, 0.0, 0.0)):
    """``(layers, points on the board, half width, filled)`` of everything drawn in ``node``."""
    for kind in _DRAWN:
        for g in _kids(node, f"{prefix}_{kind}"):
            pts = [_place(p, at) for p in _outline_of(g)]
            width = (
                [w for s in _kids(g, "stroke") for w in _numbers(s, "width")]
                or _numbers(g, "width")
                or [0.12]
            )
            filled = kind in _FILLED and any(
                k[1:2] in (["yes"], ["solid"]) for k in _kids(g, "fill")
            )
            if pts:
                yield _layers(g), pts, width[0] / 2, filled
    for g in _kids(node, f"{prefix}_text_box"):
        pts = [tuple(_numbers(g, "start")[:2]), tuple(_numbers(g, "end")[:2])]
        if not all(pts):
            pts = [(float(p[1]), float(p[2])) for q in _kids(g, "pts") for p in _kids(q, "xy")]
        if pts and not _hidden(g):
            yield _layers(g), _rounded(_around([_place(p, at) for p in pts]), 0.0), 0.0, True


def _shapes(pts: list[Pt], half: float, filled: bool) -> list[_Shape]:
    lines = list(pairwise(pts))
    box = _around(pts)
    inside = [_Shape(box[:2], box[2:], None, lines)] if filled else []
    return [_Shape(a, b, half) for a, b in lines] + inside


def _font_size(node: list) -> tuple[float, float]:
    """The height of a text and its width over that. KiCad writes the height first."""
    found = [_numbers(f, "size") for e in _kids(node, "effects") for f in _kids(e, "font")]
    height, width = (*(found[0] if found and found[0] else (1.0,)), None)[:2]
    return height, (width or height) / height


def _printed(node: list, text: str, at: Pt, angle: float) -> _Shape:
    """A text that is there already, as the box it covers. Its justification shifts it."""
    effects = (_kids(node, "effects") or [[]])[0]
    size, stretch = _font_size(node)
    just = {str(v) for j in _kids(effects, "justify") for v in j[1:]}
    lines = text.split("\n")
    b = text_box(max(lines, key=len), (0.0, 0.0), 0, size, stretch)
    w, h = b[2], b[3] + (len(lines) - 1) * 0.8 * size
    dx = w if "left" in just else -w if "right" in just else 0.0
    dy = h if "top" in just else -h if "bottom" in just else 0.0
    if "mirror" in just:
        dx = -dx
    corners = [_place((dx + x, dy + y), (*at, angle)) for x in (-w, w) for y in (-h, h)]
    box = _around(corners)
    return _Shape(box[:2], box[2:])


def _pad(pad: list, at: tuple[float, float, float], margin: float) -> tuple[list[Pt], str]:
    """The points round a pad on the board, with its hole, and the sides it is open on. ``margin``
    is how far the solder mask stays off it."""
    x, size, layers = (*_numbers(pad, "at"), 0.0)[:3], _numbers(pad, "size"), set(_layers(pad))
    drill = (_kids(pad, "drill") or [[]])[0]
    hole = [v for v in drill[1:] if isinstance(v, (int, float))]
    dx, dy = (_numbers(drill, "offset") or [0.0, 0.0])[:2]
    more = max(0.0, (_numbers(pad, "solder_mask_margin") or [margin])[0])
    flare = max(map(abs, _numbers(pad, "rect_delta") or [0.0])) / 2  # of a trapezoid
    w, h = (v / 2 + flare + more for v in size[:2])
    pts = [(dx + i * w, dy + j * h) for i in (-1, 1) for j in (-1, 1)]
    pts += [(i * hole[0] / 2, j * hole[-1] / 2) for i in (-1, 1) for j in (-1, 1) if hole]
    for shapes in _kids(pad, "primitives"):
        for _, drawn, half, _ in _drawings(shapes, "gr"):
            r = half + more
            pts += [(px + i * r, py + j * r) for px, py in drawn for i in (-1, 1) for j in (-1, 1)]
    c = _place(x[:2], at)
    return [_place(p, (*c, x[2])) for p in pts], "".join(  # a pad's angle is the one on the board
        s for s in "FB" if hole or {f"{s}.Mask", "*.Mask", f"{s}.Cu", "*.Cu"} & layers
    )


def _read_part(fp: list, board: _Board, margin: float) -> None:
    at = (*_numbers(fp, "at"), 0.0)[:3]
    face = "B" if _layers(fp)[:1] == ["B.Cu"] else "F"
    part = _Part("", at, face, face)
    margin = (_numbers(fp, "solder_mask_margin") or [margin])[0]
    pads, body, courtyard, drawn = [], [], [], []
    for pad in _kids(fp, "pad"):
        pts, sides = _pad(pad, at, margin)
        pads += pts
        box = _around(pts)
        for s in sides:
            board.solid[s].append(_Shape(box[:2], box[2:]))
    for layers, pts, half, filled in _drawings(fp, "fp", at):
        name = layers[0] if layers else ""
        if name.endswith(".SilkS"):
            drawn += pts
        elif name.endswith(".Fab"):
            body += pts
        elif name.endswith(".CrtYd"):
            courtyard += pts
        board.draw(layers, pts, half, filled)
    if body or courtyard or pads or drawn:
        body = body or courtyard or [*pads, *drawn]
        part.body = _Body.around(body, at)
        part.own = _Body.around([*body, *pads, *drawn], at)
    for t in (*_kids(fp, "property"), *_kids(fp, "fp_text")):
        _read_text(t, part, board)
    board.parts.append(part)


def _read_text(t: list, part: _Part, board: _Board) -> None:
    layer = (_layers(t) or [""])[0]
    x = (*_numbers(t, "at"), 0.0, 0.0)[:3]
    is_ref = t[:2] in (["property", "Reference"], ["fp_text", "reference"])  # KiCad 8 on, before
    if is_ref:
        part.ref = str(t[2])
    if _hidden(t):
        return
    if layer.endswith(".Fab"):
        part.on_fab |= is_ref or "${REFERENCE}" in str(t[2])
    if not layer.endswith(".SilkS"):
        return
    words = str(t[2]).replace("${REFERENCE}", part.ref)
    shape = _printed(t, words, _place(x[:2], part.at), x[2]) if words else None
    if not is_ref or part.own is None:
        board.drawn[layer[0]] += [shape] if shape else []
    elif shape:
        part.text = tuple(round(v, 4) for v in _middle((*shape.a, *shape.b)))
        part.angle, part.side = x[2], layer[0]
        part.size, part.stretch = _font_size(t)


def _read(text: str) -> _Board:
    root, board = _plain(loads(text)), _Board()
    setup = (_kids(root, "setup") or [[]])[0]
    margin = (_numbers(setup, "pad_to_mask_clearance") or [0.0])[0]
    for fp in _kids(root, "footprint"):
        _read_part(fp, board, margin)
    for drawing in _drawings(root, "gr"):
        board.draw(*drawing)
    for t in _kids(root, "gr_text"):
        layer = (_layers(t) or [""])[0]
        if layer in ("F.SilkS", "B.SilkS") and not _hidden(t):
            x = (*_numbers(t, "at"), 0.0, 0.0)[:3]
            board.drawn[layer[0]].append(_printed(t, str(t[1]), x[:2], x[2]))
    board.edges = list(dict.fromkeys(tuple(sorted(e)) for e in board.edges))  # drawn twice is once
    return board
