"""Which of the spec's own symbols are redrawn as a box: those whose pins nobody can read, and
plain rectangles whose pins stand against the flow of the drawing.

A spec read from a KiCad sheet carries a copy of every symbol, KiCad's own included. Such a copy
is KiCad's symbol, not one of the project (:func:`stock_copy`), and is drawn as it is.
"""

from __future__ import annotations

import itertools
import re

from silkrein.parts.authoring.stock_symbols import parse_pins

from ..part_identity.contradictions import clash
from ..part_identity.kinds import TRANSISTORS
from ..part_identity.pin_names import pin_role
from .grid import drawn_width
from .outside import outside
from .values import AMPLIFIERS, REGULATORS

_HIDES = re.compile(r"\(pin_names[^)]*(\([^)]*\)\s*)*\(?hide")
_NAME_SIZE = re.compile(
    r'\(name\s+"(?:[^"\\]|\\.)*"\s*\(effects\s*\(font\s*\(size\s+([\d.]+)[^)]*\)'
    r'(?:(?!\(pin\s).)*?\(number\s+"([^"]*)"',
    re.DOTALL,
)
_LAMPS = ("led", "diode")
_CURVE = re.compile(r"\((?:arc|bezier|circle)\b")
_LINES = re.compile(r"\((rectangle|polyline)\b(.*?)\(stroke\b", re.DOTALL)
_XY = re.compile(r"\((?:xy|start|end)\s+(-?[\d.]+)\s+(-?[\d.]+)")
_OFFSET = re.compile(r"\(pin_names\s*\(offset\s+([\d.]+)")
_GAP = 0.508  # from the outline to a name, where the symbol does not say
_EDGE = 0.1
_MOTOR = re.compile(r'\(text\s+"M"')
_SUPPLY = re.compile(
    r'\(pin\s+power_in\s+\w+((?:(?!\(name\s|\(pin\s).)*)\(name\s+"([^"]*)"'
    r'(?:(?!\(pin\s).)*?\(number\s+"([^"]*)"',
    re.DOTALL,
)


def hides_names(block):
    """Does the symbol leave out the names of its pins?"""
    return bool(_HIDES.search(block[:400]))


def stock_copy(lib, block, index, kind="ic"):
    """Is the symbol ``lib`` that a spec carries a copy of one of the installed libraries? Under
    KiCad's own name an older version counts too: it has the same pads, and no pin does another
    job. Under the name of another library every pin must be the same and show its name."""
    try:
        mine = parse_pins(block)
    except Exception:  # an authored block that KiCad itself may refuse
        return False
    if lib in index:
        return _same_jobs(mine, index.pins(lib), kind)
    name = lib.partition(":")[2]
    return not hides_names(block) and any(
        mine and mine == index.pins(k) for k in index if k.partition(":")[2] == name
    )


def _same_jobs(mine, stock, kind):
    """The same pads, and none that does something else."""
    return mine.keys() == stock.keys() and not any(
        clash(pin_role(p.name, p.type, kind), pin_role(stock[q].name, stock[q].type, kind), kind)
        for q, p in mine.items()
    )


def is_picture(block, pins):
    """Does the symbol show what the part is without the names of its pins: the circle with an M
    of a motor, or anything with two pins?"""
    return pins <= 2 or ("(circle" in block and bool(_MOTOR.search(block)))


def hidden_supplies(block):
    """``{pin number: name}`` of the supply pins that a symbol hides. KiCad joins such a pin to
    the net of its name, whatever is wired to it."""
    return {num: name for hides, name, num in _SUPPLY.findall(block) if "hide" in hides}


def _name_sizes(block):
    """``{pin number: height of its name}``."""
    return {num: float(size) for size, num in _NAME_SIZE.findall(block)}


def _name_box(q, body, size, gap):
    """The place of a pin name inside the body."""
    x0, y0, x1, y1 = body
    w = drawn_width(re.sub(r"[~{}]", "", q.name)) * size / 1.27
    x, y = min(max(q.at[0], x0), x1), min(max(q.at[1], y0), y1)
    (dx, dy), half = q.out, size / 2
    near, far = gap, gap + w
    if dy == 0:
        return (*sorted((x - dx * near, x - dx * far)), y - half, y + half)
    return (x - half, x + half, *sorted((y - dy * near, y - dy * far)))


def cramped(d, r, block):
    """Pin names hidden, or two names over one another, or a pin that is wired at the outline and
    has its name outside, under the wire. Pins that a symbol stands on one point, as KiCad does
    with grounds, read as one: the sheet shows the first (:mod:`.stacked`)."""
    d.place(r, (0, 0))
    pins = d.pins(r)
    if len(pins) < 3:
        return False
    if hides_names(block):
        return True
    x0, y0, x1, y1 = body = d.body(r)
    sizes = _name_sizes(block)
    named = {q.at: q for q in reversed(pins) if q.name.strip("~")}.values()
    if any(
        x0 <= q.at[0] + q.out[0] * _EDGE <= x1 and y0 <= q.at[1] + q.out[1] * _EDGE <= y1
        for q in named
        if q.net
    ):
        return True
    said = _OFFSET.search(block[:400])
    gap = 0.25 + (float(said[1]) if said else _GAP)
    boxes = [_name_box(q, body, sizes.get(q.num, 1.27), gap) for q in named]
    return any(
        a[0] < b[1] and b[0] < a[1] and a[2] < b[3] and b[2] < a[3]
        for a, b in itertools.combinations(boxes, 2)
    )


def is_plain(block):
    """Does the symbol draw one rectangle and nothing else but text? Many tools write its outline
    as four lines."""
    if _CURVE.search(block):
        return False
    shapes = [(kind, [(float(x), float(y)) for x, y in _XY.findall(at)])
              for kind, at in _LINES.findall(block)]  # fmt: skip
    points = [p for _kind, ps in shapes for p in ps]
    if not points:
        return False
    xs, ys = ({min(v), max(v)} for v in zip(*points, strict=True))
    return all(
        {p[0] for p in ps} == xs and {p[1] for p in ps} == ys if kind == "rectangle"
        else all(
            (a[0] == b[0] and a[0] in xs) or (a[1] == b[1] and a[1] in ys)
            for a, b in itertools.pairwise(ps)
        )
        for kind, ps in shapes
    )  # fmt: skip


def against_the_flow(d, ref, reading, block):
    """Is this a plain rectangle of the project whose pins stand in the order of the package, where
    that order fights the drawing: one net leaves on both sides, or the chip is fed from the right,
    or what it feeds leaves on the left? It goes by the drawing being a plain rectangle: a symbol
    that draws more is a picture its reader knows. A part recognised as an amplifier, a regulator
    or a transistor keeps its symbol too, but a regulator or a comparator of the project that
    nobody recognises is a rectangle like any other. A chip that the project has twice looks the
    same twice."""
    if d.parts[ref].symbol in outside(d.spec).alike:
        return False
    kind = reading.parts[ref].kind
    if kind in REGULATORS | AMPLIFIERS | TRANSISTORS or not is_plain(block):
        return False
    pins = [q for q in d.pins(ref) if q.net and q.type != "no_connect"]
    side = {}

    def role(q):
        return reading.role(ref, q.num)

    for q in pins:
        side.setdefault(q.net, set()).add(q.out[0])
    if any({1, -1} <= s for n, s in side.items() if not d.is_ground(n)):
        return True
    fed = {q.out[0] for q in pins if role(q) == "supply" and d.is_supply(q.net) and q.out[0]}
    two = {r for r in d.parts if len(d.pins(r)) == 2}

    def far(q):
        return [
            (r, k.net)
            for (r, _p), n in d.net_of.items()
            if n == q.net and r in two
            for k in d.pins(r)
            if k.net != q.net
        ]

    def lamp(q):
        return any(
            d.kinds.get(r) in _LAMPS
            or any(d.kinds.get(r2) in _LAMPS for (r2, _p), n in d.net_of.items() if n == k)
            for r, k in far(q)
            if k
        )

    gives = {
        q.out[0]
        for q in pins
        if q.out[0]
        and (
            (role(q) in ("output", "switch") and d.is_supply(q.net))
            or role(q) == "switch"
            or (role(q) not in ("ground", "supply") and lamp(q))
        )
    }
    return fed == {1} or gives == {-1}
