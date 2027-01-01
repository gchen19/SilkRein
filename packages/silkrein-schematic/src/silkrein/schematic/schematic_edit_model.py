"""Sheet model behind the schematic symbol-edit tools (SR-1537).

``schematic_edit`` moves / rotates / mirrors ONE placed symbol in an emitted
``.kicad_sch``. This module is the part of it that knows the file: where each pin
of a placed symbol lands in world coordinates (KiCad's convention, mirror and
multi-unit included), which wire / label / glyph is on which net, and the small
re-router that reconnects a moved pin.

Pin convention (LIMITATIONS.md "Library pin Y must be flipped before rotation",
and ``authoring.sch.geometry.pin_world_position``, verified against kicad-cli):
the library pin ``(at lx ly)`` is Y-up, so the world offset is
``mirror(rotate_2d(lx, -ly, rot))`` — rotation FIRST, then the mirror in screen
space — added to the instance ``(at x y)``. The pin offsets live in the
``lib_symbols`` copy and are NEVER rewritten: an edit transforms the instance's
``(at …)`` / ``(mirror …)`` once and the pins follow, the schematic analogue of
"pad rotation is handled by the OUTER footprint" (no double rotation).

Everything here reads and writes the ``sexpdata`` tree that
``kicad_mcp.sexpr.loads`` returns, so a round trip changes whitespace only.
"""
from __future__ import annotations

import itertools
import math
import uuid as _uuid
from dataclasses import dataclass, field

import sexpdata
from silkrein.core.sexpr import tag_of

from .authoring.sch.geometry import rotate_2d

GRID_MM = 1.27
_Q = 100.0           # quantise to 0.01 mm — KiCad writes 4 decimals; far tighter than any pitch

_XY = tuple[float, float]


def q(pt: _XY) -> tuple[int, int]:
    return (round(pt[0] * _Q), round(pt[1] * _Q))


def fnum(v: float) -> float:
    """A coordinate as written: 4 decimals, no ``-0``."""
    r = round(float(v), 4)
    return 0.0 if r == 0 else r


def snap_half_up(v: float, grid: float = GRID_MM) -> float:
    """Grid snap that never coin-tosses on an exact half (SR-1531): ``floor(+0.5)``,
    not Python's banker's ``round``."""
    return math.floor(v / grid + 0.5) * grid


def on_grid(pt: _XY, grid: float = GRID_MM, tol: float = 1e-3) -> bool:
    return all(abs(c / grid - round(c / grid)) * grid < tol for c in pt)


def sym(name: str) -> sexpdata.Symbol:
    return sexpdata.Symbol(name)


def atom_str(v) -> str:
    return v.value() if isinstance(v, sexpdata.Symbol) else str(v)


def child(node: list, tag: str) -> list | None:
    for c in node:
        if isinstance(c, list) and tag_of(c) == tag:
            return c
    return None


def children(node: list, tag: str) -> list[list]:
    return [c for c in node if isinstance(c, list) and tag_of(c) == tag]


def xy_of(node: list) -> _XY:
    at = child(node, "at")
    return (float(at[1]), float(at[2]))


def rot_of(node: list) -> float:
    at = child(node, "at")
    return float(at[3]) if at is not None and len(at) >= 4 else 0.0


def set_at(node: list, xy: _XY, rot: float | None = None) -> None:
    at = child(node, "at")
    at[1], at[2] = fnum(xy[0]), fnum(xy[1])
    if rot is not None:
        r = round(rot) % 360
        if len(at) >= 4:
            at[3] = r
        else:
            at.append(r)


def prop(node: list, name: str) -> str | None:
    for c in children(node, "property"):
        if len(c) >= 3 and str(c[1]) == name:
            return str(c[2])
    return None


def lib_id_of(node: list) -> str | None:
    lid = child(node, "lib_id")
    return atom_str(lid[1]) if lid is not None and len(lid) >= 2 else None


def mirror_of(node: list) -> str | None:
    m = child(node, "mirror")
    if m is None or len(m) < 2:
        return None
    s = atom_str(m[1])
    return s if s in ("x", "y") else None


def set_mirror(node: list, mirror: str | None) -> None:
    """Write ``(mirror x|y)`` right after ``(at …)`` (KiCad's own order), or drop it."""
    old = child(node, "mirror")
    if old is not None:
        node.remove(old)
    if mirror in ("x", "y"):
        at = child(node, "at")
        node.insert(node.index(at) + 1, [sym("mirror"), sym(mirror)])


def int_child(node: list, tag: str, default: int) -> int:
    c = child(node, tag)
    try:
        return int(c[1]) if c is not None and len(c) >= 2 else default
    except (TypeError, ValueError):
        return default


def is_power(node: list) -> bool:
    lid = lib_id_of(node) or ""
    ref = prop(node, "Reference") or ""
    return lid.startswith("power:") or ref.startswith("#")


def new_uuid() -> str:
    return str(_uuid.uuid4())


# --- transforms ---------------------------------------------------------------

def place_offset(lx: float, ly: float, rot: float, mirror: str | None) -> _XY:
    """Library-local (Y-up) point → world offset from the instance origin."""
    rx, ry = rotate_2d(lx, -ly, rot)
    if mirror == "x":
        ry = -ry
    elif mirror == "y":
        rx = -rx
    return (rx, ry)


@dataclass(frozen=True)
class Linear:
    """An orthogonal 2×2 map in world (Y-down) coords: ``(a b; c d)``."""
    a: int
    b: int
    c: int
    d: int

    def __call__(self, v: _XY) -> _XY:
        return (self.a * v[0] + self.b * v[1], self.c * v[0] + self.d * v[1])

    @property
    def is_identity(self) -> bool:
        return (self.a, self.b, self.c, self.d) == (1, 0, 0, 1)


IDENTITY = Linear(1, 0, 0, 1)


def rotation_linear(deg: int) -> Linear:
    """Visual counter-clockwise rotation on screen, matching ``rotate_2d``."""
    ex = rotate_2d(1.0, 0.0, deg)
    ey = rotate_2d(0.0, 1.0, deg)
    return Linear(round(ex[0]), round(ey[0]), round(ex[1]), round(ey[1]))


def mirror_linear(axis: str) -> Linear:
    return Linear(1, 0, 0, -1) if axis == "x" else Linear(-1, 0, 0, 1)


def compose_instance(rot: float, mirror: str | None, op: str, arg) -> tuple[int, str | None]:
    """The ``(rot, mirror)`` an instance needs after a rigid ``op`` about its origin.

    World offset = ``M · R(rot) · v``. Rotating by ``deg`` gives ``R(deg)·M·R(rot)``,
    which is ``M·R(rot+deg)`` with no mirror and ``M·R(rot-deg)`` under one (a
    reflection conjugates a rotation to its inverse). Mirroring on axis ``a`` gives
    ``S_a·M·R``: no mirror → ``a``; the same mirror → none; the other mirror →
    ``S_x·S_y = R(180)``, i.e. no mirror and ``rot+180``.
    """
    r = round(rot)
    if op == "rotate":
        deg = int(arg)
        return ((r + deg) % 360 if mirror is None else (r - deg) % 360), mirror
    if op == "mirror":
        if mirror is None:
            return r % 360, arg
        if mirror == arg:
            return r % 360, None
        return (r + 180) % 360, None
    return r % 360, mirror


# --- the sheet ------------------------------------------------------------------

@dataclass
class Pin:
    number: str
    world: _XY
    outward: _XY
    owner: list            # the (symbol …) instance node
    length: float = 0.0    # of the drawn lead, from the tip back to the body

    @property
    def lead(self) -> tuple[float, float, float, float]:
        """The box of the drawn lead, half a millimetre on every side."""
        (x, y), (ox, oy) = self.world, self.outward
        bx, by = x - ox * self.length, y - oy * self.length
        return (min(x, bx) - 0.5, min(y, by) - 0.5, max(x, bx) + 0.5, max(y, by) + 0.5)


@dataclass
class Sheet:
    tree: list
    lib: dict = field(default_factory=dict)

    @classmethod
    def from_tree(cls, tree: list) -> Sheet:
        sh = cls(tree=tree)
        ls = child(tree, "lib_symbols")
        for blk in (ls or [])[1:]:
            if isinstance(blk, list) and tag_of(blk) == "symbol" and len(blk) >= 2:
                sh.lib[str(blk[1])] = blk
        return sh

    # top-level items
    def items(self, tag: str) -> list[list]:
        return children(self.tree, tag)

    def instances(self) -> list[list]:
        return [s for s in self.items("symbol") if child(s, "lib_id") is not None
                and child(s, "at") is not None]

    def instances_of(self, ref: str) -> list[list]:
        return [s for s in self.instances() if prop(s, "Reference") == ref]

    def lib_pins(self, lib_id: str, unit: int, style: int,
                 ) -> list[tuple[str, float, float, float, float]]:
        """``[(number, lx, ly, lrot, length)]`` of the pins KiCad draws for this unit/style:
        the sub-symbols ``<name>_<unit>_<style>`` with unit ∈ {0, unit} and
        style ∈ {0, style}."""
        top = self.lib.get(lib_id)
        out: list[tuple[str, float, float, float, float]] = []
        if top is None:
            return out
        for sub in children(top, "symbol"):
            name = str(sub[1]) if len(sub) >= 2 else ""
            parts = name.rsplit("_", 2)
            try:
                su, ss = int(parts[-2]), int(parts[-1])
            except (ValueError, IndexError):
                su, ss = 0, 0
            if su not in (0, unit) or ss not in (0, style):
                continue
            for pin in children(sub, "pin"):
                at, num = child(pin, "at"), child(pin, "number")
                if at is None or num is None or len(num) < 2:
                    continue
                length = child(pin, "length")
                out.append((str(num[1]), float(at[1]), float(at[2]),
                            float(at[3]) if len(at) >= 4 else 0.0,
                            float(length[1]) if length is not None else 0.0))
        return out

    def pins_of(self, inst: list) -> list[Pin]:
        lid = lib_id_of(inst) or ""
        unit = int_child(inst, "unit", 1)
        style = int_child(inst, "body_style", int_child(inst, "convert", 1))
        ox, oy = xy_of(inst)
        rot, mir = rot_of(inst), mirror_of(inst)
        pins = []
        for num, lx, ly, lrot, length in self.lib_pins(lid, unit, style):
            dx, dy = place_offset(lx, ly, rot, mir)
            ix, iy = place_offset(math.cos(math.radians(lrot)), math.sin(math.radians(lrot)),
                                  rot, mir)
            ox_, oy_ = -ix, -iy                         # outward = minus the pin line's inward
            outward = ((1.0 if ox_ > 0 else -1.0), 0.0) if abs(ox_) >= abs(oy_) \
                else (0.0, (1.0 if oy_ > 0 else -1.0))
            pins.append(Pin(num, (ox + dx, oy + dy), outward, inst, length))
        return pins


# --- connectivity -----------------------------------------------------------------

def wire_pts(w: list) -> list[_XY]:
    pts = child(w, "pts")
    return [(float(p[1]), float(p[2])) for p in children(pts, "xy")] if pts else []


def on_interior(pt: _XY, a: _XY, b: _XY, tol: float = 1e-3) -> bool:
    """``pt`` strictly inside the axis-aligned segment ``a``–``b`` (not at an end)."""
    if q(pt) in (q(a), q(b)):
        return False
    if abs(a[0] - b[0]) < tol and abs(pt[0] - a[0]) < tol:
        return min(a[1], b[1]) - tol < pt[1] < max(a[1], b[1]) + tol
    if abs(a[1] - b[1]) < tol and abs(pt[1] - a[1]) < tol:
        return min(a[0], b[0]) - tol < pt[0] < max(a[0], b[0]) + tol
    return False


class _UF:
    def __init__(self):
        self.p: dict = {}

    def find(self, k):
        self.p.setdefault(k, k)
        while self.p[k] != k:
            self.p[k] = self.p[self.p[k]]
            k = self.p[k]
        return k

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


_LABEL_TAGS = ("label", "global_label", "hierarchical_label")


@dataclass
class Anchor:
    kind: str              # pin | label | glyph | junction | no_connect
    node: list
    pt: _XY
    name: str = ""         # net name a label / power glyph carries ("" otherwise)
    pin: Pin | None = None


class NetModel:
    """Union-find connectivity of a sheet, in KiCad's rules as measured here:
    wire ends join at a shared vertex; a label, junction or pin on a wire's
    interior joins it; a bare wire end on another wire's interior does NOT
    (``feedback_a_dotless_t_does_not_connect_in_kicad``); labels / power glyphs
    join by name. Used to tell own-net copper from foreign copper when routing —
    the authoritative check is still ``kicad-cli sch export netlist``."""

    def __init__(self, sheet: Sheet):
        self.sheet = sheet
        self.uf = _UF()
        self.wires: list[tuple[list, _XY, _XY]] = []
        self.anchors: dict[tuple[int, int], list[Anchor]] = {}
        self.wire_ends: dict[tuple[int, int], list[list]] = {}
        for w in sheet.items("wire"):
            pts = wire_pts(w)
            for a, b in itertools.pairwise(pts):
                self.wires.append((w, a, b))
                self.uf.union(q(a), q(b))
            for p in (pts[0], pts[-1]) if pts else ():
                self.wire_ends.setdefault(q(p), []).append(w)
        for inst in sheet.instances():
            power = is_power(inst)
            for pin in sheet.pins_of(inst):
                if power:
                    val = prop(inst, "Value") or ""
                    flag = (lib_id_of(inst) or "").endswith("PWR_FLAG")
                    self._anchor(Anchor("glyph", inst, pin.world, "" if flag else val, pin))
                    if not flag and val:
                        self.uf.union(q(pin.world), ("G", val))
                else:
                    self._anchor(Anchor("pin", inst, pin.world, "", pin))
        for tag in _LABEL_TAGS:
            for lab in sheet.items(tag):
                name = str(lab[1])
                pt = xy_of(lab)
                self._anchor(Anchor("label", lab, pt, name))
                self.uf.union(q(pt), ("G" if tag == "global_label" else "L", name))
        for j in sheet.items("junction"):
            self._anchor(Anchor("junction", j, xy_of(j)))
        for nc in sheet.items("no_connect"):
            self._anchor(Anchor("no_connect", nc, xy_of(nc)))
        for key, lst in self.anchors.items():
            pt = lst[0].pt
            if all(a.kind == "no_connect" for a in lst):
                continue
            for _w, a, b in self.wires:
                if on_interior(pt, a, b):
                    self.uf.union(key, q(a))

    def _anchor(self, a: Anchor) -> None:
        self.anchors.setdefault(q(a.pt), []).append(a)
        self.uf.find(q(a.pt))

    def net(self, pt: _XY):
        return self.uf.find(q(pt))

    def interior_items(self, a: _XY, b: _XY) -> bool:
        """Anything (anchor or another wire's end) sitting inside segment a–b."""
        for lst in self.anchors.values():
            if on_interior(lst[0].pt, a, b):
                return True
        return any(on_interior((k[0] / _Q, k[1] / _Q), a, b) for k in self.wire_ends)

    def name_carriers(self, net_id) -> list[Anchor]:
        return [a for lst in self.anchors.values() for a in lst
                if a.name and self.net(a.pt) == net_id]


def private_chain(model: NetModel, start: _XY, own: set) -> tuple[_XY | None, list[list]]:
    """Walk the wires that serve ONLY the pin at ``start``.

    From the old pin tip, follow single wires through bare degree-2 corners and
    stop at the first point carrying anything else — a branch, a junction, a
    label, a glyph, another pin. Returns ``(terminal, wires_to_drop)``:
    ``terminal`` is where the moved pin must reconnect (``start`` itself when the
    pin sat on a branch), ``None`` when the chain dead-ends with nothing on it
    (the pin was connected to nothing). ``own`` holds the anchors of the pin being
    moved, which do not count as "something else" at ``start``."""
    pt, dropped, seen = start, [], set()
    while True:
        k = q(pt)
        if k in seen:
            return pt, dropped
        seen.add(k)
        ends = [w for w in model.wire_ends.get(k, []) if not any(w is d for d in dropped)]
        others = [a for a in model.anchors.get(k, []) if id(a) not in own]
        if not dropped:
            if len(ends) != 1 or others:
                return start, []
        else:
            if not ends and not others:
                return None, dropped
            if others or len(ends) != 1:
                return pt, dropped
        w = ends[0]
        pts = wire_pts(w)
        if len(pts) != 2 or model.interior_items(pts[0], pts[1]):
            return pt, dropped
        dropped.append(w)
        pt = pts[1] if q(pts[0]) == k else pts[0]
