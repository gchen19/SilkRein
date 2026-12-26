"""The parts of one sheet and their visible captions, read and rewritten in place.

The reading and writing half of the caption pass (:mod:`.caption_place`). A sheet is parsed
into nodes that keep their position in the source text, so a rewrite replaces the
``(at …)`` and ``(justify …)`` of a caption and leaves every other character alone.
:func:`caption_changes` is the proof: it compares the two trees and names every
difference that is not the place, angle or justification of a visible caption.
"""
from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field
from typing import NoReturn

from silkrein.core.sexpr import unescape

#: Line pitch of a two-line caption, mm (KiCad's own for 1.27 mm text).
PITCH = 2.03

_FIELDS = ("Reference", "Value")


class CaptionPassError(ValueError):
    """The sheet cannot be handled; the caller keeps the original."""


def refuse(why: str) -> NoReturn:
    raise CaptionPassError(why)


class Node(list):
    """One parenthesised form; ``span`` is its [start, end) in the source text."""
    span = (0, 0)

    def all(self, tag: str) -> list[Node]:
        return [n for n in self if isinstance(n, Node) and n and n[0] == tag]

    def one(self, tag: str) -> Node | None:
        return next(iter(self.all(tag)), None)


_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]|[^\s()"]+', re.DOTALL)


def parse(text: str) -> Node:
    stack: list[Node] = []
    root: Node | None = None
    for m in _TOKEN.finditer(text):
        tok = m[0]
        if tok == "(":
            node = Node()
            node.span = (m.start(), 0)
            if stack:
                stack[-1].append(node)
            stack.append(node)
        elif tok == ")":
            if not stack:
                refuse("unbalanced parentheses")
            root = stack.pop()
            root.span = (root.span[0], m.end())
        elif stack:
            stack[-1].append(tok)
        else:
            refuse("text outside the sheet")
    if stack or root is None or root[:1] != ["kicad_sch"]:
        refuse("not a complete schematic sheet")
    return root


def unquote(tok: str) -> str:
    return unescape(tok[1:-1]) if tok.startswith('"') else tok


def _nums(node: Node) -> list[float]:
    return [float(v) for v in node[1:] if not isinstance(v, Node)]


def is_hidden(prop: Node) -> bool:
    for where in (prop, prop.one("effects") or Node()):
        h = where.one("hide")
        if "hide" in where[1:] or (h is not None and h[1:] != ["no"]):
            return True
    return False


@dataclass
class Caption:
    """One visible field. ``ink``: how it is justified -> its ink box, relative to the anchor."""
    prop: Node
    text: str
    ink: dict[str, tuple] = field(default_factory=dict)


@dataclass
class Part:
    """One placed symbol (one unit of a multi-unit part) with its visible captions."""
    ref: str
    node: Node
    at: tuple[float, float]
    rot: int
    mirror: str | None
    caps: list[Caption]                                     # reference first
    segs: list[tuple] = field(default_factory=list)         # body outline: (x0, y0, x1, y1)
    rings: list[list] = field(default_factory=list)         # closed body outlines
    box: tuple = (0.0, 0.0, 0.0, 0.0)                       # body box
    pins: list[tuple] = field(default_factory=list)         # (tip, unit vector towards the body)
    kind: str = "chip"                                      # standing | lying | beside | chip


_TURN = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}


def _world(p: Part, x: float, y: float) -> tuple[float, float]:
    """Library point (Y up) -> sheet (Y down): turned, then mirrored on the sheet, as in KiCad."""
    c, s = _TURN[p.rot]
    wx, wy = c * x - s * y, -(s * x + c * y)
    if p.mirror == "x":
        wy = -wy
    elif p.mirror == "y":
        wx = -wx
    return p.at[0] + wx, p.at[1] + wy


def circle_points(x: float, y: float, r: float) -> list[tuple[float, float]]:
    return [(x + r * math.cos(i * math.pi / 12), y + r * math.sin(i * math.pi / 12))
            for i in range(25)]


def _arc(a, m, b, n: int = 12) -> list:
    """Points on the circle through a, m, b."""
    d = 2 * (a[0] * (m[1] - b[1]) + m[0] * (b[1] - a[1]) + b[0] * (a[1] - m[1]))
    if abs(d) < 1e-9:
        return [a, m, b]
    sq = [q[0] ** 2 + q[1] ** 2 for q in (a, m, b)]
    cx = (sq[0] * (m[1] - b[1]) + sq[1] * (b[1] - a[1]) + sq[2] * (a[1] - m[1])) / d
    cy = (sq[0] * (b[0] - m[0]) + sq[1] * (a[0] - b[0]) + sq[2] * (m[0] - a[0])) / d
    r = math.hypot(a[0] - cx, a[1] - cy)
    t0, tm, t1 = (math.atan2(q[1] - cy, q[0] - cx) for q in (a, m, b))
    turn = (t1 - t0) % (2 * math.pi)
    if (tm - t0) % (2 * math.pi) > turn:
        turn -= 2 * math.pi
    return [(cx + r * math.cos(t0 + turn * i / n), cy + r * math.sin(t0 + turn * i / n))
            for i in range(n + 1)]


def _outline(g: Node) -> list:
    """The point chain of one library graphic, in library coordinates."""
    if g[0] == "rectangle":
        (x0, y0), (x1, y1) = _nums(g.one("start"))[:2], _nums(g.one("end"))[:2]
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    if g[0] in ("polyline", "bezier"):
        return [tuple(_nums(q)[:2]) for q in g.one("pts").all("xy")]
    if g[0] == "circle":
        (x, y), r = _nums(g.one("center"))[:2], _nums(g.one("radius"))[0]
        return circle_points(x, y, r)
    if g[0] == "arc":
        return _arc(*(tuple(_nums(g.one(k))[:2]) for k in ("start", "mid", "end")))
    return []


def _number(node: Node, *tags: str) -> int:
    """The integer of the first of ``tags`` on ``node``; 1 when it has none."""
    found = next((node.one(t) for t in tags if node.one(t)), None)
    return int(found[1]) if found else 1


def _add_body(p: Part, lib: Node) -> None:
    """Fill in the drawn body, the visible pins and the kind of ``p``."""
    unit, style = _number(p.node, "unit"), _number(p.node, "body_style", "convert")
    chains: list[list] = []
    for sub in lib.all("symbol"):
        u, st = map(int, unquote(sub[1]).rsplit("_", 2)[1:])
        if u not in (0, unit) or st not in (0, style):
            continue
        outlines = (_outline(g) for g in sub if isinstance(g, Node) and g)
        chains += [[_world(p, *q) for q in line] for line in outlines if line]
        for pin in sub.all("pin"):
            if pin.one("hide") or "hide" in pin:
                continue
            px, py, pa = _nums(pin.one("at"))
            tip = _world(p, px, py)
            inner = _world(p, px - math.cos(math.radians(pa)), py - math.sin(math.radians(pa)))
            p.pins.append((tip, (round(inner[0] - tip[0]), round(inner[1] - tip[1]))))
    chains = chains or [[p.at, p.at]]
    p.segs = [(*a, *b) for c in chains for a, b in itertools.pairwise(c)]
    p.rings = [c for c in chains if len(c) > 3 and math.dist(c[0], c[-1]) < 0.01]
    xs, ys = zip(*(q for c in chains for q in c), strict=True)
    p.box = (min(xs), min(ys), max(xs), max(ys))
    outs = [u for _t, u in p.pins]
    if len(outs) == 2 and outs[0][0] == -outs[1][0] and outs[0][1] == -outs[1][1]:
        p.kind = "lying" if outs[0][0] else "standing"
    elif len(outs) <= 3 and not p.ref.startswith(("U", "J")):
        p.kind = "beside"


def _movable(prop: Node | None) -> bool:
    """A visible field with text and an explicit font, so its place can be rewritten."""
    if prop is None or is_hidden(prop) or not unquote(prop[2]).strip():
        return False
    effects = prop.one("effects")
    return prop.one("at") is not None and effects is not None and effects.one("font") is not None


def is_rail(symbol: Node, ref: str) -> bool:
    """A power glyph or flag: its text IS the glyph, never a caption."""
    lib = symbol.one("lib_id")
    return ref.startswith("#") or (lib is not None and unquote(lib[1]).startswith("power:"))


def read_parts(tree: Node) -> tuple[list[Part], list[str]]:
    """``(parts with a caption to place, refs left alone)``. A part is left alone when its
    symbol or pose cannot be read; its captions then count as ink like any other."""
    lib_block = tree.one("lib_symbols") or Node()
    libs = {unquote(n[1]): n for n in lib_block.all("symbol")}
    parts: list[Part] = []
    left: list[str] = []
    for n in tree.all("symbol"):
        props = {unquote(q[1]): q for q in n.all("property")}
        ref = unquote(props["Reference"][2]) if "Reference" in props else ""
        if is_rail(n, ref):
            continue
        caps = [Caption(props[k], unquote(props[k][2])) for k in _FIELDS if _movable(props.get(k))]
        if not caps:
            continue                              # e.g. the supply unit drawn on top of its op-amp
        name = n.one("lib_name") or n.one("lib_id")
        lib = libs.get(unquote(name[1])) if name else None
        x, y, *a = _nums(n.one("at"))
        mirror = n.one("mirror")
        rot = round(a[0] if a else 0) % 360
        if lib is None or rot not in _TURN or (mirror and mirror[1:] not in (["x"], ["y"])):
            left.append(ref)
            continue
        p = Part(ref, n, (x, y), rot, mirror[1] if mirror else None, caps)
        _add_body(p, lib)
        parts.append(p)
    return parts, left


def read_frames(tree: Node) -> list[tuple]:
    """The boxes drawn on the sheet: a part inside one keeps its captions inside it."""
    out = []
    for r in tree.all("rectangle"):
        (ax, ay), (bx, by) = _nums(r.one("start"))[:2], _nums(r.one("end"))[:2]
        out.append((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)))
    return out


# ---------------------------------------------------------------- writing
def _file_pose(p: Part, just: str) -> tuple[int, str]:
    """Stored (angle, justification) that DRAW level text growing the way ``just`` says, or
    centred text read upwards. The stored angle turns with the symbol, and a symbol turned
    90 or 180 or mirrored in y swaps left and right."""
    if just == "upright":
        return (0 if p.rot in (90, 270) else 90), "center"
    if (p.rot in (90, 180)) != (p.mirror == "y"):
        just = {"left": "right", "right": "left"}.get(just, just)
    return (90 if p.rot in (90, 270) else 0), just


def _mm(v: float) -> str:
    out = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if out == "-0" else out


def rewrite(text: str, parts: list[Part], puts: list[list[tuple]]) -> str:
    """``puts[i][k]`` = (x, y, drawn justification) of caption k of part i. Touches only
    ``(at …)`` and ``(justify …)``."""
    edits: list[tuple[int, int, str]] = []
    for p, row in zip(parts, puts, strict=True):
        for cap, (x, y, just) in zip(p.caps, row, strict=True):
            ang, j = _file_pose(p, just)
            edits.append((*cap.prop.one("at").span, f"(at {_mm(x)} {_mm(y)} {ang})"))
            effects = cap.prop.one("effects")
            old, new = effects.one("justify"), "" if j == "center" else f"(justify {j})"
            if old:
                a, b = old.span
                while not new and text[a - 1].isspace():
                    a -= 1
                edits.append((a, b, new))
            elif new:
                b = effects.one("font").span[1]
                edits.append((b, b, " " + new))
    for a, b, new in sorted(edits, reverse=True):
        text = text[:a] + new + text[b:]
    return text


# ---------------------------------------------------------------- proof that nothing else changed
def _with_justify(effects: Node) -> Node:
    """``effects`` with its justification last and never absent: a missing one means centred."""
    just = effects.one("justify")
    rest = [n for n in effects if not (isinstance(n, Node) and n and n[0] == "justify")]
    return Node([*rest, just if just and len(just) > 1 else Node(["justify"])])


def _differences(a, b, path: str = "") -> list[str]:
    if not isinstance(a, Node) or not isinstance(b, Node):
        return [] if a == b else [path]
    if a[:1] == ["effects"] and b[:1] == ["effects"]:
        a, b = _with_justify(a), _with_justify(b)
    if len(a) != len(b):
        return [f"{path} (length)"]
    out: list[str] = []
    for i, (x, y) in enumerate(zip(a, b, strict=True)):
        tag = f"/#{i}"
        if isinstance(x, Node) and x:
            tag = f"/{x[0]}[{i}]"
        out += _differences(x, y, path + tag)
    return out


_PLACE = re.compile(r"/symbol\[(\d+)\]/property\[(\d+)\]"
                    r"/(?:at\[\d+\](?:/#[123]| \(length\))|effects\[\d+\]/justify\[\d+\].*)")


def caption_changes(a: Node, b: Node) -> tuple[int, list[str]]:
    """``(captions moved, every difference that is NOT the place, angle or justification of
    a visible Reference or Value of a part)``."""
    moved: set[tuple[str, str]] = set()
    other: list[str] = []
    for d in _differences(a, b):
        m = _PLACE.fullmatch(d)
        sym = a[int(m[1])] if m else None
        prop = sym[int(m[2])] if m else None
        refs = [unquote(q[2]) for q in (sym.all("property") if m else ())
                if unquote(q[1]) == "Reference"]
        if (m and unquote(prop[1]) in _FIELDS and not is_hidden(prop)
                and not is_rail(sym, refs[0] if refs else "")):
            moved.add((m[1], m[2]))
        else:
            other.append(d)
    return len(moved), other
