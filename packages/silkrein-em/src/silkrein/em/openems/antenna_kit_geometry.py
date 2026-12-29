"""A printed antenna as data: named lengths, copper drawn from them, one port (#1085).

The fixed synthesizers each know one structure. Here the caller draws the structure: a
*spec* is plain JSON in which every coordinate is a number or an expression over named
parameters, so one drawing stands for a family of antennas and a tuner can turn its
lengths. :func:`draw` evaluates a spec into a :class:`Drawing` of plain polygons and
refuses one that could not be built, naming the item; :mod:`.antenna_kit_board` writes it
as a board and :mod:`.antenna_kit_tune` tunes it.

**The frame.** Millimetres. The board is ``[0, W] x [0, L]``; ``W`` and ``L`` are its
``board_mm``. Two copper layers, ``F.Cu`` and ``B.Cu``.

**The spec** (unknown keys are refused)::

    {"board_mm": [30, 50], "substrate": "fr4",
     "params": {"g": 42,                                     # fixed
                "arm": {"value": 18, "min": 10, "max": 26},  # may be tuned
                "tip": "W/2 + arm"},                         # derived
     "copper": [{"role": "ground",   "layer": "B.Cu", "rect": ["edge", "edge", "W-edge", "g"]},
                {"role": "feed",     "layer": "F.Cu", "rect": [x0, y0, x1, y1]},
                {"role": "radiator", "layer": "F.Cu", "path": [[x, y], ...], "width": "w"},
                {"role": "pad", "net": "feed", "layer": "F.Cu", "rect": [...]}],
     "vias": [{"at": [x, y], "net": "ground"}],
     "port": {"at": [x, y], "width_mm": "w50", "axis": "x"},
     "keepout": [x0, y0, x1, y1]}

A shape is one of ``rect`` (two corners), ``path`` with ``width`` (square corners, flat
ends) and ``polygon``. **Roles.** ``ground`` is the reference; ``feed`` the 50 ohm line
from the port; ``radiator`` everything that is antenna, on either layer; ``pad`` the
short piece that joins a radiator to the ``feed`` or the ``ground``: a radiator touches
those two only through a pad, which is how DRC tells an antenna from a short.

**Names given**: ``W L`` the board, ``h`` the laminate, ``edge`` its copper-to-edge
clearance, ``w50`` the 50 ohm line's width, ``lam`` the free-space wavelength at the first
band's middle. Functions: ``min max abs sqrt sin cos tan``; ``pi``.
"""
from __future__ import annotations

import ast
import math
import operator
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from .antenna_kit_shape import bridged, too_narrow

__all__ = ["GAP_MM", "LAYERS", "Drawing", "Shape", "distance", "draw", "evaluate",
           "stroke_outline", "tunable"]

LAYERS = ("F.Cu", "B.Cu")
ROLES = ("ground", "feed", "radiator", "pad")
#: Copper of two conductors, and two pieces of one radiator that do not touch, are at least
#: this far apart: what every fab in the catalog etches, and what the zone's fill keeps.
GAP_MM = 0.2
#: Narrowest copper, mm.
MIN_WIDTH_MM = 0.1
MAX_ITEMS = 400
VIA_MM, DRILL_MM = 0.6, 0.3
#: Between two drilled holes, wall to wall.
HOLE_GAP_MM = 0.5
_SPEC_KEYS = {"board_mm", "substrate", "params", "copper", "vias", "port", "keepout", "note",
              "name"}
_SHAPES = ("rect", "path", "polygon")
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {"min": min, "max": max, "abs": abs, "sqrt": math.sqrt, "sin": math.sin,
          "cos": math.cos, "tan": math.tan}
_C_MM = 299_792_458e3


@dataclass(frozen=True)
class Shape:
    """One convex or simple polygon of copper. ``item`` is its place in the spec."""

    role: str
    layer: str
    pts: tuple[tuple[float, float], ...]
    item: str
    net: str = ""

    @property
    def box(self) -> tuple[float, float, float, float]:
        xs, ys = zip(*self.pts, strict=True)
        return min(xs), min(ys), max(xs), max(ys)


@dataclass(frozen=True)
class Drawing:
    """A spec with every length settled, checked against what can be built."""

    board_mm: tuple[float, float]
    substrate: dict
    values: dict[str, float]
    shapes: tuple[Shape, ...]
    vias: tuple[dict, ...]
    port: dict
    keepout: tuple[float, float, float, float]
    notes: tuple[str, ...] = field(default=())

    def of(self, role: str, layer: str | None = None) -> list[Shape]:
        return [s for s in self.shapes if s.role == role and layer in (None, s.layer)]


# --- expressions ---------------------------------------------------------------


def _refuse(msg: str) -> None:
    raise ValueError(msg)


def evaluate(expr: Any, names: dict[str, float], where: str) -> float:
    """A number, or arithmetic over ``names``: nothing else is read, so a spec from
    anywhere is safe to evaluate."""
    if isinstance(expr, bool) or not isinstance(expr, (int, float, str)):
        _refuse(f"{where}: must be a number or an expression, got {expr!r}")
    if not isinstance(expr, str):
        value = float(expr)
    else:
        if len(expr) > 300:
            _refuse(f"{where}: the expression is over 300 characters")
        try:
            tree = ast.parse(expr, mode="eval")
            value = float(_walk(tree.body, names))
        except (SyntaxError, RecursionError):
            _refuse(f"{where}: cannot read {expr!r} as arithmetic")
        except KeyError as exc:
            _refuse(f"{where}: {exc.args[0]!r} is not a parameter; known: {sorted(names)}")
        except (TypeError, ValueError, ArithmeticError) as exc:
            _refuse(f"{where}: {expr!r}: {exc}")
    if not math.isfinite(value) or abs(value) > 1e6:
        _refuse(f"{where}: {expr!r} is {value}")
    return value


def _walk(node: ast.AST, names: dict[str, float]) -> float:
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.Name):
        return names[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_walk(node.left, names), _walk(node.right, names))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_walk(node.operand, names))
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in _FUNCS and not node.keywords):
        return _FUNCS[node.func.id](*(_walk(a, names) for a in node.args))
    msg = f"only + - * / ( ), names and {sorted(_FUNCS)} are read"
    raise TypeError(msg)


def _given(spec: dict, sub: dict, f0_hz: float) -> dict[str, float]:
    from .dual_band_board import _line_width_mm
    coat = sub.get("coverlay")
    size = spec.get("board_mm")
    if not isinstance(size, (list, tuple)) or len(size) != 2:
        _refuse(f"board_mm must be [width, length] in mm, got {size!r}")
    w, length = (evaluate(v, {}, "board_mm") for v in size)
    if not (3 <= w <= 400 and 3 <= length <= 400):
        _refuse(f"board_mm must be 3 to 400 mm each way, got {size!r}")
    line = _line_width_mm(sub["thickness_mm"], sub["eps_r"],
                          tuple(sorted(coat.items())) if isinstance(coat, dict) else coat)
    return {"W": w, "L": length, "h": sub["thickness_mm"], "edge": sub["edge_mm"],
            "w50": round(line, 3), "lam": _C_MM / f0_hz, "pi": math.pi}


def tunable(spec: dict) -> dict[str, dict]:
    """The parameters a tuner may turn: those with ``min`` and ``max``."""
    out = {}
    for name, p in (spec.get("params") or {}).items():
        if isinstance(p, dict) and "min" in p and "max" in p:
            lo, hi = (evaluate(p[k], {}, f"params.{name}.{k}") for k in ("min", "max"))
            if not lo < hi:
                _refuse(f"params.{name}: min {lo:g} is not under max {hi:g}")
            out[name] = {"min": lo, "max": hi}
    return out


def _parameters(spec: dict, given: dict[str, float], moved: dict[str, float]) -> dict:
    """Every parameter's value; a derived one may name any other, in any order."""
    params = spec.get("params") or {}
    if not isinstance(params, dict):
        _refuse(f"params must be a dict of name to value, got {params!r}")
    if unknown := set(moved) - set(params):
        _refuse(f"no such parameter: {sorted(unknown)}; the drawing has {sorted(params)}")
    raw = {}
    for name, p in params.items():
        if not str(name).isidentifier() or name in given or name in _FUNCS:
            _refuse(f"params: {name!r} cannot be a parameter's name (a word, not one of "
                    f"{sorted([*given, *_FUNCS])})")
        value = p
        if isinstance(p, dict):
            if extra := set(p) - {"value", "min", "max", "note"}:
                _refuse(f"params.{name}: unknown {sorted(extra)}; known: value, min, max, note")
            if "value" not in p:
                _refuse(f"params.{name}: needs a value")
            value = p["value"]
        raw[name] = moved.get(name, value)
    values, left = dict(given), dict(raw)
    while left:
        ready = {}
        for name, expr in left.items():
            needs = _names_in(expr, f"params.{name}") & set(raw)
            if needs <= set(values):
                ready[name] = evaluate(expr, values, f"params.{name}")
        if not ready:
            _refuse(f"params: {sorted(left)} are defined through one another")
        values.update(ready)
        left = {k: v for k, v in left.items() if k not in ready}
    for name, lim in tunable(spec).items():
        if not lim["min"] - 1e-6 <= values[name] <= lim["max"] + 1e-6:
            _refuse(f"params.{name}: {values[name]:g} is outside its {lim['min']:g} to "
                    f"{lim['max']:g}")
    return values


def _names_in(expr: Any, where: str) -> set[str]:
    if not isinstance(expr, str):
        return set()
    try:
        return {n.id for n in ast.walk(ast.parse(expr[:301], mode="eval"))
                if isinstance(n, ast.Name)}
    except SyntaxError:
        _refuse(f"{where}: cannot read {expr!r} as arithmetic")
        return set()


# --- shapes ----------------------------------------------------------------------


def _point(p: Any, names: dict, where: str) -> tuple[float, float]:
    if not isinstance(p, (list, tuple)) or len(p) != 2:
        _refuse(f"{where}: must be [x, y], got {p!r}")
    return (round(evaluate(p[0], names, f"{where}[0]"), 4),
            round(evaluate(p[1], names, f"{where}[1]"), 4))


def _rect(r: Any, names: dict, where: str) -> tuple[float, float, float, float]:
    if not isinstance(r, (list, tuple)) or len(r) != 4:
        _refuse(f"{where}: must be [x0, y0, x1, y1], got {r!r}")
    x0, y0, x1, y1 = (round(evaluate(v, names, f"{where}[{i}]"), 4) for i, v in enumerate(r))
    if min(x1 - x0, y1 - y0) < MIN_WIDTH_MM - 1e-6:
        _refuse(f"{where}: [{x0:g}, {y0:g}, {x1:g}, {y1:g}] is under {MIN_WIDTH_MM:g} mm wide "
                "or its corners are swapped")
    return x0, y0, x1, y1


def _box_pts(r: tuple) -> tuple:
    x0, y0, x1, y1 = r
    return (x0, y0), (x1, y0), (x1, y1), (x0, y1)


def _path(pts: list, w: float, where: str) -> list[tuple]:
    """One rectangle a segment, each run half a width past an inner corner."""
    if w < MIN_WIDTH_MM:
        _refuse(f"{where}: width {w:g} mm is under {MIN_WIDTH_MM:g}")
    out = []
    for i, ((ax, ay), (bx, by)) in enumerate(pairwise(pts)):
        n = math.hypot(bx - ax, by - ay)
        if n < 1e-3:
            _refuse(f"{where}: points {i} and {i + 1} are the same place")
        ux, uy = (bx - ax) / n, (by - ay) / n
        a = w / 2 if i else 0.0
        b = w / 2 if i + 2 < len(pts) else 0.0
        x0, y0, x1, y1 = ax - a * ux, ay - a * uy, bx + b * ux, by + b * uy
        nx, ny = -uy * w / 2, ux * w / 2
        out.append(tuple((round(x, 4), round(y, 4)) for x, y in (
            (x0 - nx, y0 - ny), (x1 - nx, y1 - ny), (x1 + nx, y1 + ny), (x0 + nx, y0 + ny))))
    return out


def stroke_outline(legs: list[Shape]) -> tuple | None:
    """The legs of an open path as one polygon with square corners, or ``None`` for a path
    that is closed or turns too sharply for one. The board carries it so: forty small pieces
    of copper would read as a routed board, and share edges the mesh need not see."""
    if len(legs) < 2 or (distance(legs[0].pts, legs[-1].pts) == 0.0 and len(legs) > 2):
        return None
    left, right = [legs[0].pts[3]], [legs[0].pts[0]]
    for a, b in pairwise(legs):
        for side, (i, j) in ((left, (3, 2)), (right, (0, 1))):
            p = _meet(a.pts[i], a.pts[j], b.pts[i], b.pts[j])
            if p is None:
                return None
            side.append(p)
    left.append(legs[-1].pts[2])
    right.append(legs[-1].pts[1])
    ring = [*right, *reversed(left)]
    return None if _crosses_itself(ring) else tuple(ring)


def _meet(p: tuple, q: tuple, r: tuple, s: tuple) -> tuple | None:
    """Where two lines meet, or the middle between them when they are nearly one line; ``None``
    when they turn by over a right angle, where the corner would reach out of the copper that
    was checked."""
    ax, ay, bx, by = q[0] - p[0], q[1] - p[1], s[0] - r[0], s[1] - r[1]
    d = ax * by - ay * bx
    size = math.hypot(ax, ay) * math.hypot(bx, by)
    if ax * bx + ay * by < -1e-6 * size:
        return None
    if abs(d) < 0.02 * size:
        return round((q[0] + r[0]) / 2, 4), round((q[1] + r[1]) / 2, 4)
    t = ((r[0] - p[0]) * by - (r[1] - p[1]) * bx) / d
    return round(p[0] + t * ax, 4), round(p[1] + t * ay, 4)


def _item(it: Any, names: dict, where: str) -> list[Shape]:
    if not isinstance(it, dict):
        _refuse(f"{where}: must be a dict, got {it!r}")
    if extra := set(it) - {"role", "layer", "net", "width", "note", *_SHAPES}:
        _refuse(f"{where}: unknown {sorted(extra)}")
    role, layer = it.get("role", "radiator"), it.get("layer", "F.Cu")
    if role not in ROLES:
        _refuse(f"{where}: role must be one of {list(ROLES)}, got {role!r}")
    if layer not in LAYERS:
        _refuse(f"{where}: layer must be one of {list(LAYERS)}, got {layer!r}")
    kinds = [k for k in _SHAPES if k in it]
    if len(kinds) != 1:
        _refuse(f"{where}: give exactly one of {list(_SHAPES)}, got {kinds}")
    kind, net = kinds[0], ""
    if "width" in it and kind != "path":
        _refuse(f"{where}: copper of a {kind} has no width: that belongs to a path")
    if "net" in it and role != "pad":
        _refuse(f"{where}: only a pad has a net; what a {role} is on follows from its role")
    if role == "pad":
        net = it.get("net")
        if net not in ("feed", "ground") or kind != "rect":
            _refuse(f"{where}: a pad is a rect with net 'feed' or 'ground'")
    if kind == "rect":
        polys = [_box_pts(_rect(it["rect"], names, f"{where}.rect"))]
    else:
        raw, need = it[kind], 2 if kind == "path" else 3
        if not isinstance(raw, (list, tuple)) or len(raw) < need:
            _refuse(f"{where}.{kind}: needs {need} points or more")
        if len(raw) > MAX_ITEMS:
            _refuse(f"{where}.{kind}: over {MAX_ITEMS} points")
        pts = [_point(p, names, f"{where}.{kind}[{i}]") for i, p in enumerate(raw)]
        if kind == "path":
            if "width" not in it:
                _refuse(f"{where}: a path needs a width")
            polys = _path(pts, evaluate(it["width"], names, f"{where}.width"), where)
        else:
            _check_polygon(pts, f"{where}.polygon")
            polys = [tuple(pts)]
    return [Shape(role, layer, tuple(p), where, net) for p in polys]


# --- distances -------------------------------------------------------------------


def _cross(o: tuple, a: tuple, b: tuple) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _segments_cross(p: tuple, q: tuple, r: tuple, s: tuple) -> bool:
    return (_cross(p, q, r) * _cross(p, q, s) < 0) and (_cross(r, s, p) * _cross(r, s, q) < 0)


def _to_segment(p: tuple, a: tuple, b: tuple) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n)) if n else 0.0
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _edges(pts: tuple) -> list[tuple]:
    return list(zip(pts, (*pts[1:], pts[0]), strict=True))


def _crosses_itself(pts: list) -> bool:
    e = _edges(tuple(pts))
    return any(_segments_cross(*e[i], *e[j]) for i in range(len(e)) for j in range(i + 1, len(e)))


def _within(p: tuple, pts: tuple) -> bool:
    inside = False
    for (x0, y0), (x1, y1) in _edges(pts):
        if (y0 > p[1]) != (y1 > p[1]) and p[0] < (x1 - x0) * (p[1] - y0) / (y1 - y0) + x0:
            inside = not inside
    return inside


def distance(a: tuple, b: tuple) -> float:
    """Between two outlines, mm; 0 when they touch or overlap."""
    if _within(a[0], b) or _within(b[0], a):
        return 0.0
    best = math.inf
    for p, q in _edges(a):
        for r, s in _edges(b):
            if _segments_cross(p, q, r, s):
                return 0.0
            best = min(best, _to_segment(p, r, s), _to_segment(q, r, s),
                       _to_segment(r, p, q), _to_segment(s, p, q))
    return 0.0 if best < 1e-6 else best


def _contact(a: tuple, b: tuple) -> float:
    """How wide two outlines that touch are joined, mm: the longest way across the points they
    share. 0 for a corner on an edge."""
    at = [p for p in a if _on(p, b)] + [p for p in b if _on(p, a)]
    for p, q in _edges(a):
        for r, s in _edges(b):
            if _segments_cross(p, q, r, s):
                t = _cross(r, s, p) / (_cross(r, s, p) - _cross(r, s, q))
                at.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
    return max((math.dist(p, q) for i, p in enumerate(at) for q in at[i + 1:]), default=0.0)


def _on(p: tuple, pts: tuple) -> bool:
    return _within(p, pts) or min(_to_segment(p, a, b) for a, b in _edges(pts)) < 1e-6


def _joins(a: Shape, b: Shape) -> bool:
    return (a.layer == b.layer and _near(a, b, 1e-3) and distance(a.pts, b.pts) == 0.0
            and _contact(a.pts, b.pts) >= MIN_WIDTH_MM - 1e-6)


def _near(a: Shape, b: Shape, d: float) -> bool:
    (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = a.box, b.box
    return ax0 - d < bx1 and bx0 - d < ax1 and ay0 - d < by1 and by0 - d < ay1


# --- what can be built -------------------------------------------------------------


def _conductor(s: Shape) -> str:
    return s.net or s.role


def _check_spacing(shapes: list[Shape]) -> None:
    """Two conductors on one layer keep ``GAP_MM``; a pad may touch its own two."""
    for i, a in enumerate(shapes):
        for b in shapes[i + 1:]:
            if (a.layer != b.layer or _conductor(a) == _conductor(b)
                    or {a.role, b.role} == {"pad", "radiator"} or not _near(a, b, GAP_MM)):
                continue
            d = distance(a.pts, b.pts)
            if d == 0.0:
                _refuse(f"{a.item} ({a.role}) touches {b.item} ({b.role}) on {a.layer}: a "
                        "radiator meets the feed or the ground only through a 'pad' of that net")
            if d < GAP_MM - 1e-6:
                _refuse(f"{a.item} ({a.role}) is {d:.3f} mm from {b.item} ({b.role}) on "
                        f"{a.layer}, needs {GAP_MM:g}")


def _metals(shapes: list[Shape]) -> list[tuple[str, str, list[Shape]]]:
    """``(name, layer, pieces)`` of what must be sound as one: the antenna with its pads, and the
    feed and the ground each with theirs."""
    out = []
    for name in ("radiator", "feed", "ground"):
        for layer in LAYERS:
            on = [s for s in shapes if s.layer == layer]
            if any(s.role == name for s in on):
                out.append((name, layer, [s for s in on if s.role == name or (
                    s.role == "pad" and name in ("radiator", s.net))]))
    return out


def _check_metal(shapes: list[Shape]) -> None:
    """No slot under ``GAP_MM`` and no copper under ``MIN_WIDTH_MM`` in what the pieces make
    together: a fold, a taper, two corners that meet at a point."""
    for name, layer, own in _metals(shapes):
        found = too_narrow([s.pts for s in own], GAP_MM, MIN_WIDTH_MM)
        if found is None:
            continue
        what, at = found
        by = sorted({s.item for s in own if _off(at, s) < GAP_MM})
        _refuse(f"{' and '.join(by)} ({name}) on {layer}: near [{at[0]:.2f}, {at[1]:.2f}] there "
                f"is " + (f"a slot under {GAP_MM:g} mm wide: join the copper there or part it"
                          if what == "slot" else
                          f"copper under {MIN_WIDTH_MM:g} mm wide, or two pieces that meet at a "
                          f"point: overlap them by {MIN_WIDTH_MM:g} mm or more"))


def _check_polygon(pts: list, where: str) -> None:
    if _crosses_itself(pts):
        _refuse(f"{where}: its outline crosses itself")
    area = abs(sum(a[0] * b[1] - a[1] * b[0] for a, b in _edges(tuple(pts)))) / 2
    if area < MIN_WIDTH_MM ** 2:
        _refuse(f"{where}: it has no area")


def _as_written(shapes: list[Shape]) -> list[Shape]:
    """The shapes with each path as the one outline the board carries, where it has one."""
    out = []
    for item in dict.fromkeys(s.item for s in shapes):
        legs = [s for s in shapes if s.item == item]
        ring = stroke_outline(legs)
        out += legs if ring is None else [Shape(legs[0].role, legs[0].layer, ring, item,
                                                legs[0].net)]
    return out


def _check_board(shapes: list[Shape], w: float, length: float, edge: float) -> None:
    for s in shapes:
        x0, y0, x1, y1 = s.box
        room = min(x0, y0, w - x1, length - y1)
        if room < edge - 1e-6:
            _refuse(f"{s.item} ({s.role}) comes {room:.2f} mm from the board's edge "
                    f"(needs {edge:g}); it spans x {x0:g} to {x1:g}, y {y0:g} to {y1:g} on a "
                    f"{w:g} x {length:g} mm board")


def _check_pads(shapes: list[Shape], vias: list[dict]) -> None:
    for p in (s for s in shapes if s.role == "pad"):
        for role in ("radiator", p.net):
            on = [s for s in shapes if s.role == role and s.layer == p.layer]
            held = role == "ground" and any(
                v["net"] == "ground" and _within(tuple(v["at"]), p.pts) for v in vias)
            if not held and not any(_joins(p, s) for s in on):
                _refuse(f"{p.item} (pad to the {p.net}) touches no {role} copper on {p.layer}"
                        + (", and no via" if role == "ground" else ""))


def _reached(metal: list[Shape], vias: list[dict], start: set[int]) -> set[int]:
    """The pieces of ``metal`` that copper or a via joins to those of ``start``."""
    reached = set(start)
    todo = list(reached)
    while todo:
        a = metal[todo.pop()]
        through = [v for v in vias if _within(tuple(v["at"]), a.pts)]
        for i, b in enumerate(metal):
            if i in reached:
                continue
            if _joins(a, b) or any(_within(tuple(v["at"]), b.pts) for v in through):
                reached.add(i)
                todo.append(i)
    return reached


def _check_connected(shapes: list[Shape], vias: list[dict], port: dict) -> None:
    """Every piece of ground and of feed reaches the port: a short that ends on an island is
    another antenna, and no DRC says so."""
    at = tuple(port["at"])
    for role, layer in (("ground", "B.Cu"), ("feed", "F.Cu")):
        metal = [s for s in shapes if s.role == role]
        start = {i for i, s in enumerate(metal) if s.layer == layer and _off(at, s) < 1e-6}
        if "gap_mm" in port:               # no ground under a gap: its pieces are still one
            start = {0} if metal else set()
        lost = sorted({s.item for i, s in enumerate(metal)
                       if i not in _reached(metal, vias, start)})
        if lost:
            _refuse(f"{', '.join(lost)} ({role}) is not joined to the {role} at the port"
                    + (": it needs a via with net 'ground'" if role == "ground" else ""))


def _joined(shapes: list[Shape], vias: list[dict], port: dict) -> list[str]:
    """The radiator pieces neither a pad nor the port's gap reaches: parasitic, which may be
    meant."""
    metal = [s for s in shapes if s.role in ("radiator", "pad")]
    ends = _gap_ends(port) if "gap_mm" in port else []
    start = {i for i, s in enumerate(metal) if s.role == "pad" or (
        s.layer == "F.Cu" and any(_on(p, s.pts) for p in ends))}
    reached = _reached(metal, vias, start)
    return sorted({s.item for i, s in enumerate(metal) if i not in reached})


def _gap_ends(port: dict, by: float = 0.02, side: float = 0.0) -> list[tuple]:
    """A point ``by`` inside the copper on each side of a gap port, ``side`` off its middle."""
    (x, y), reach = port["at"], port["gap_mm"] / 2 + by
    return [(x + k * reach, y + side) if port["direction"] == "x" else (x + side, y + k * reach)
            for k in (-1, 1)]


def _check_ring(at: tuple, net: str, shapes: list[Shape], out: list[dict], where: str) -> None:
    """The via's own ring and hole: off the edge, off other holes, and not across a gap of the
    radiator it belongs to."""
    for v in out:
        if math.dist(at, v["at"]) < DRILL_MM + HOLE_GAP_MM - 1e-6:
            _refuse(f"{where}: {math.dist(at, v['at']):.2f} mm from another via, needs "
                    f"{DRILL_MM + HOLE_GAP_MM:g} between their centres")
    if net != "radiator":
        return
    for layer in LAYERS:
        own = [s for s in shapes if s.layer == layer and s.role in ("radiator", "pad")]
        if bridged([s.pts for s in own], at, VIA_MM / 2 + GAP_MM):
            near = sorted({s.item for s in own if _off(at, s) < VIA_MM / 2 + GAP_MM})
            _refuse(f"{where}: its ring comes within {GAP_MM:g} mm of another turn of the radiator "
                    f"on {layer} ({', '.join(near)}): that would bridge the gap between them")


def _vias(spec: dict, names: dict, shapes: list[Shape], keepout: tuple,
          room: tuple[float, float, float]) -> list[dict]:
    w, length, edge = room
    out, keep = [], Shape("keepout", "", _box_pts(keepout), "keepout")
    for i, v in enumerate(spec.get("vias") or []):
        where = f"vias[{i}]"
        if not isinstance(v, dict) or set(v) - {"at", "net", "note"} or "at" not in v:
            _refuse(f"{where}: must be {{'at': [x, y], 'net': 'ground' | 'radiator'}}")
        net, at = v.get("net", "ground"), _point(v["at"], names, f"{where}.at")
        if net not in ("ground", "radiator"):
            _refuse(f"{where}: net must be 'ground' or 'radiator', got {net!r}")
        for layer in LAYERS:
            on = [s for s in shapes if s.layer == layer and _within(at, s.pts)]
            wrong = next((s for s in on if _conductor(s) != net
                          and not (s.role == "pad" and net == "radiator")), None)
            if wrong or not on:
                _refuse(f"{where}: a {net} via at {list(at)} lands on "
                        f"{f'{wrong.item} ({wrong.role})' if wrong else 'no copper'} on {layer}; "
                        f"it joins {net} copper on both layers")
            near = [s for s in shapes if s.layer == layer and _conductor(s) != net
                    and s not in on]
            clash = next((s for s in near if _off(at, s) < VIA_MM / 2 + GAP_MM - 1e-6), None)
            if clash:
                _refuse(f"{where}: {_off(at, clash):.2f} mm from {clash.item} ({clash.role}) on "
                        f"{layer}, needs {VIA_MM / 2 + GAP_MM:g} from its centre")
        if net == "ground" and _off(at, keep) < VIA_MM / 2 - 1e-6:
            _refuse(f"{where}: a ground via at {list(at)} reaches into the keepout; its centre "
                    f"stays {VIA_MM / 2:g} mm out")
        if min(*at, w - at[0], length - at[1]) < VIA_MM / 2 + edge - 1e-6:
            _refuse(f"{where}: a via at {list(at)} is under {VIA_MM / 2 + edge:g} mm from the "
                    "board's edge")
        if net == "radiator" and any(s.role == "pad" and _within(at, s.pts) for s in shapes):
            _refuse(f"{where}: a radiator via lands in a pad: put it in the radiator beside it")
        _check_ring(at, net, shapes, out, where)
        out.append({"at": at, "net": net})
    return out


def _off(at: tuple, s: Shape) -> float:
    return 0.0 if _within(at, s.pts) else min(_to_segment(at, a, b) for a, b in _edges(s.pts))


def _port(spec: dict, names: dict, shapes: list[Shape]) -> dict:
    p = spec.get("port")
    if not isinstance(p, dict):
        _refuse("port: needed, {'at', 'width_mm', 'axis'} on the feed over ground or "
                "{'at', 'gap_mm', 'width_mm', 'direction'} across a gap on F.Cu")
    if extra := set(p) - {"at", "width_mm", "axis", "gap_mm", "direction"}:
        _refuse(f"port: unknown {sorted(extra)}")
    if "at" not in p or "width_mm" not in p:
        _refuse("port: needs 'at' and 'width_mm'")
    at, width = _point(p["at"], names, "port.at"), evaluate(p["width_mm"], names, "port.width_mm")
    if width < MIN_WIDTH_MM:
        _refuse(f"port.width_mm: {width:g} is under {MIN_WIDTH_MM:g}")
    out: dict[str, Any] = {"at": list(at), "width_mm": round(width, 4)}
    if "gap_mm" in p:
        way = p.get("direction")
        if way not in ("x", "y"):
            _refuse(f"port.direction: 'x' or 'y', the way across the gap; got {way!r}")
        gap = round(evaluate(p["gap_mm"], names, "port.gap_mm"), 4)
        if gap < MIN_WIDTH_MM:
            _refuse(f"port.gap_mm: {gap:g} is under {MIN_WIDTH_MM:g}")
        out |= {"gap_mm": gap, "direction": way, "signal_layer": "F.Cu"}
        top = [s for s in shapes if s.layer == "F.Cu"]
        ends = [_gap_ends(out, by, side) for by in (0.02, -0.02)
                for side in (-width / 2 + 0.02, 0.0, width / 2 - 0.02)]
        beside, inside = ends[:3], [[at], *ends[3:]]
        if any(_on(e, s.pts) for pair in inside for e in pair for s in top) or not all(
                any(_on(e, s.pts) for s in top) for pair in beside for e in pair):
            _refuse(f"port: at {list(at)} there is no gap just {gap:g} mm long along {way} between "
                    f"two pieces of F.Cu copper {width:g} mm wide or wider")
        sides = [{_conductor(s) for s in top if _on(e, s.pts)} for e in beside[1]]
        if any(sides[0] & sides[1] & {k} for k in ("ground", "feed")):
            _refuse("port: both sides of its gap are one net: one of them is the radiator's")
        return out
    if p.get("axis", "x") not in ("x", "y"):
        _refuse(f"port.axis: 'x' or 'y', the way width_mm runs; got {p['axis']!r}")
    on = {layer: [s.role for s in shapes if s.layer == layer and _off(at, s) < 1e-6]
          for layer in LAYERS}
    if "feed" not in on["F.Cu"] or "ground" not in on["B.Cu"]:
        _refuse(f"port: at {list(at)} there is {on['F.Cu'] or 'nothing'} on F.Cu over "
                f"{on['B.Cu'] or 'nothing'} on B.Cu; it goes on feed copper over ground")
    axis, half = p.get("axis", "x"), width / 2 - 1e-3
    for k in (-half, half):
        end = (at[0] + k, at[1]) if axis == "x" else (at[0], at[1] + k)
        if not any(_on(end, s.pts) for s in shapes if s.role == "feed" and s.layer == "F.Cu"):
            _refuse(f"port: {width:g} mm along {axis} at {list(at)} is wider than the feed there")
    return {**out, "axis": axis, "signal_layer": "F.Cu", "ref_layer": "B.Cu"}


def _keepout(spec: dict, names: dict, shapes: list[Shape]) -> tuple:
    """The rectangle kept free of pour on both layers: over every radiator, off the ground."""
    metal = [s for s in shapes if s.role == "radiator"]
    if not metal:
        _refuse("copper: no item has the role 'radiator'")
    if spec.get("keepout") is None:
        _refuse("keepout: needed, [x0, y0, x1, y1] over every radiator: the area where no pour "
                "may go on either layer")
    keep = _rect(spec["keepout"], names, "keepout")
    for s in metal:
        x0, y0, x1, y1 = s.box
        if x0 < keep[0] - 1e-6 or y0 < keep[1] - 1e-6 or x1 > keep[2] + 1e-6 or y1 > keep[3] + 1e-6:
            _refuse(f"keepout: {s.item} (radiator, x {x0:g} to {x1:g}, y {y0:g} to {y1:g}) is not "
                    f"inside {list(keep)}: ground under or beside a radiator shorts its field")
    box = _box_pts((keep[0] + 1e-4, keep[1] + 1e-4, keep[2] - 1e-4, keep[3] - 1e-4))
    for s in shapes:
        if s.role in ("ground", "feed") and distance(s.pts, box) == 0.0:
            _refuse(f"keepout: {s.item} ({s.role}) reaches into it")
    return keep


def draw(spec: dict, f0_hz: float, moved: dict[str, float] | None = None) -> Drawing:
    """``spec`` with ``moved`` in place of its own parameter values, as polygons.
    ``ValueError`` names the item that cannot be built."""
    from .planar_antenna import resolve_substrate
    if not isinstance(spec, dict):
        _refuse(f"a drawing must be a dict, got {type(spec).__name__}")
    if extra := set(spec) - _SPEC_KEYS:
        _refuse(f"drawing: unknown {sorted(extra)}; known: {sorted(_SPEC_KEYS)}")
    try:
        sub = resolve_substrate(spec.get("substrate", "fr4"))
    except TypeError as exc:
        _refuse(str(exc))
    given = _given(spec, sub, f0_hz)
    values = _parameters(spec, given, moved or {})
    items = spec.get("copper")
    if not isinstance(items, (list, tuple)) or not items or len(items) > MAX_ITEMS:
        _refuse(f"copper: needs a list of 1 to {MAX_ITEMS} shapes")
    shapes = [s for i, it in enumerate(items) for s in _item(it, values, f"copper[{i}]")]
    if len(shapes) > MAX_ITEMS:
        _refuse(f"copper: {len(shapes)} polygons, over {MAX_ITEMS}")
    if not any(s.role == "ground" for s in shapes):
        _refuse("copper: no item has the role 'ground'")
    room = given["W"], given["L"], given["edge"]
    _check_board(_as_written(shapes), *room)
    keep = _keepout(spec, values, _as_written(shapes))
    _check_spacing(_as_written(shapes))
    _check_metal(_as_written(shapes))
    vias = _vias(spec, values, shapes, keep, room)
    _check_pads(shapes, vias)
    port = _port(spec, values, shapes)
    _check_connected(shapes, vias, port)
    notes = [f"{item} is joined to neither the feed nor the ground: a parasitic element"
             for item in _joined(shapes, vias, port)]
    if "gap_mm" not in port and not any(s.net == "feed" for s in shapes):
        notes.append("no pad joins the feed to the radiator: it drives it across a gap only")
    return Drawing((given["W"], given["L"]), sub, {k: round(v, 4) for k, v in values.items()},
                   tuple(shapes), tuple(vias), port, keep, tuple(notes))
