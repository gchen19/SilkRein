"""The drawn-sheet model the composition detectors read (:mod:`composition_report`).

One ``.kicad_sch`` as a reader sees it: parts (bodies, pins, captions), the
power glyphs and labels, and which pins are joined by DRAWN WIRE as opposed to
by a shared name. The distinction is the whole point: KiCad's netlist treats a
decoupler on its own ``+3V3`` glyph and one wired to the pin it decouples as
the same circuit, and a reader does not.

Two groupings of pin tips:

* a **wire component** — pins, label anchors and glyph pins joined by wire
  (shared vertices, an anchor on a wire's interior, an explicit junction dot).
  A wire that merely ends on another wire's interior does NOT join it without
  a junction item: measured on kicad-cli 10.0.0, a dotless T stays two nets.
* a **net** — wire components merged by a shared label text or power-glyph
  name. Plain, global and hierarchical labels of one text are treated as one
  net (true on every sheet this repo emits; a hand sheet that reuses a local
  name for two nets would be read as one).

Coordinates are matched after rounding to :data:`SNAP_MM`. Read-only: nothing
here is imported by the scorer, the selector or the emitter.
"""
from __future__ import annotations

import itertools
import re
import uuid as _uuid
from dataclasses import dataclass, field
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.sexpr import tag_of

from .obstacle_pool import Kind, Obstacle, ObstaclePool

#: Two coordinates closer than this are one point (KiCad's own grid is 0.01 mm
#: at its finest; the emitter writes two decimals).
SNAP_MM = 0.01

BBox = tuple[float, float, float, float]
Point = tuple[float, float]

_LABEL_KINDS = (Kind.LABEL, Kind.GLOBAL_LABEL, Kind.HIER_LABEL)
_GROUND = re.compile(r"^(A|D|P|S)?(GND|VSS|GNDA|GNDD|GNDPWR|EARTH|0V)\w*$", re.IGNORECASE)


def is_ground_name(name: str) -> bool:
    return bool(_GROUND.match(name.strip().lstrip("/")))


def _key(p: Point) -> tuple[int, int]:
    # a turned pin comes out as 193.67499999999998: without its tail first, it and the end of its
    # wire at 193.675 would be rounded to two places
    return (round(round(p[0], 6) / SNAP_MM), round(round(p[1], 6) / SNAP_MM))


def gap(a: BBox, b: BBox) -> float:
    """Blank distance between two boxes (0 where they touch or overlap)."""
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return (dx * dx + dy * dy) ** 0.5


def band(ob: Obstacle) -> BBox:
    """The drawn glyph band of a text obstacle, not its padded keep-out."""
    return ob.glyph_ink_bbox or ob.ink_bbox or ob.bbox


@dataclass
class Pin:
    ref: str
    number: str
    xy: Point
    uuid: str
    body: BBox | None
    etype: str = ""          # KiCad electrical type (``power_in`` …), "" if unknown
    comp: int = -1           # wire component
    net: int = -1

    @property
    def name(self) -> str:
        return f"{self.ref}.{self.number}"


@dataclass
class Part:
    ref: str
    lib_id: str = ""
    bodies: list[Obstacle] = field(default_factory=list)
    pins: list[Pin] = field(default_factory=list)
    captions: list[Obstacle] = field(default_factory=list)

    @property
    def bbox(self) -> BBox:
        bs = [b.bbox for b in self.bodies]
        return (min(b[0] for b in bs), min(b[1] for b in bs),
                max(b[2] for b in bs), max(b[3] for b in bs))

    @property
    def centre(self) -> Point:
        b = self.bbox
        return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


@dataclass
class Net:
    names: set[str] = field(default_factory=set)
    label_names: set[str] = field(default_factory=set)
    glyph_names: set[str] = field(default_factory=set)
    pins: list[Pin] = field(default_factory=list)
    comps: set[int] = field(default_factory=set)

    @property
    def name(self) -> str:
        return min(self.names) if self.names else ""

    @property
    def is_rail(self) -> bool:
        return bool(self.glyph_names)

    @property
    def is_ground(self) -> bool:
        return any(is_ground_name(n) for n in self.names)


@dataclass
class Sheet:
    parts: dict[str, Part]
    nets: list[Net]
    glyphs: list[tuple[Obstacle, int]]        # (power glyph, wire component)
    labels: list[tuple[Obstacle, int]]        # (label, wire component)
    wires: list[tuple[Point, Point, int]]     # (start, end, wire component)
    comp_net: dict[int, int]                  # wire component -> index into nets
    obstacles: dict[str, Obstacle]
    pool: ObstaclePool                        # its bus lines and entries (``bus_ink``)
    glyph_names: dict[str, BBox]              # power glyph uuid -> visible name text
    hidden_fields: set[str]                   # obstacle uuids of undrawn captions

    def pin(self, name: str) -> Pin | None:
        ref, _, num = name.partition(".")
        part = self.parts.get(ref)
        if part is None:
            return None
        return next((p for p in part.pins if p.number == num), None)

    def comp_pins(self, comp: int) -> list[Pin]:
        return [p for part in self.parts.values() for p in part.pins if p.comp == comp]


class _UF:
    def __init__(self) -> None:
        self.p: dict = {}

    def find(self, k):
        self.p.setdefault(k, k)
        while self.p[k] != k:
            self.p[k] = self.p[self.p[k]]
            k = self.p[k]
        return k

    def union(self, a, b) -> None:
        self.p[self.find(a)] = self.find(b)


def _on_interior(p: Point, a: Point, b: Point) -> bool:
    """Is ``p`` on segment ``a-b``, strictly between its ends?"""
    if _key(p) in (_key(a), _key(b)):
        return False
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    cross = (bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax)
    length = ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5
    if length <= SNAP_MM or abs(cross) / length > SNAP_MM:
        return False
    dot = (p[0] - ax) * (bx - ax) + (p[1] - ay) * (by - ay)
    return 0.0 < dot < length * length


def _tree_wires_and_junctions(tree: list) -> tuple[list[tuple[Point, Point]], list[Point]]:
    wires, junctions = [], []
    for node in tree[1:]:
        if not isinstance(node, list) or not node:
            continue
        head = tag_of(node)
        if head == "wire":
            pts = sexpr.first(node, "pts")
            xy = [(float(c[1]), float(c[2])) for c in (pts or [])[1:]
                  if isinstance(c, list) and tag_of(c) == "xy" and len(c) >= 3]
            wires.extend(itertools.pairwise(xy))
        elif head == "junction":
            at = sexpr.first(node, "at")
            if at is not None and len(at) >= 3:
                junctions.append((float(at[1]), float(at[2])))
    return wires, junctions


def _pin_types(tree: list) -> dict[tuple[str, str], str]:
    """``{(lib_id, pin number): electrical type}`` from ``lib_symbols``."""
    out: dict[tuple[str, str], str] = {}

    def walk(node, lib_id):
        for child in node[1:]:
            if not isinstance(child, list) or not child:
                continue
            if tag_of(child) == "pin" and len(child) >= 2:
                num = sexpr.first(child, "number")
                etype = child[1].value() if hasattr(child[1], "value") else str(child[1])
                if num is not None and len(num) >= 2:
                    out.setdefault((lib_id, str(num[1])), etype)
            elif tag_of(child) == "symbol":
                walk(child, lib_id)

    lib = sexpr.first(tree, "lib_symbols")
    for entry in (lib or [])[1:]:
        if isinstance(entry, list) and tag_of(entry) == "symbol" and len(entry) >= 2:
            walk(entry, str(entry[1]))
    return out


def load_tree(sch_path: Path | str) -> list:
    """Parse a ``.kicad_sch`` — or a canonical golden, whose ``<UUID>``
    placeholders get distinct uuids first (else every item shares one)."""
    txt = Path(sch_path).read_text()
    if "<UUID>" in txt:
        n = itertools.count(1)
        txt = re.sub(r"<UUID>", lambda _m: str(_uuid.UUID(int=next(n))), txt)
    return sexpr.loads(txt)


def _parts_of(pool, types: dict) -> tuple[dict[str, Part], dict[str, Point]]:
    """``({ref: Part}, {power glyph uuid: its pin point})`` from the pool."""
    bodies = {o.uuid: o for o in pool.iter_kind(Kind.BODY)}
    fields = [o for o in pool.iter_kind(Kind.FREE_TEXT) if "/prop/" in o.uuid]
    ref_of = {o.uuid.rsplit("/prop/", 1)[0]: o.name.split("] ", 1)[-1].strip()
              for o in fields if o.uuid.endswith("/prop/reference")}

    parts: dict[str, Part] = {}
    glyph_pin: dict[str, Point] = {}
    for o in pool.iter_kind(Kind.PIN_TIP):
        if o.uuid.endswith("/pwrpin"):
            glyph_pin[o.uuid.rsplit("/", 1)[0]] = o.anchor
            continue
        owner = o.uuid.rsplit("/", 2)[0]
        ref, _, num = o.name.rpartition(".")
        ref = ref_of.get(owner, ref)
        if owner not in bodies or not ref or ref.startswith("#"):
            continue
        part = parts.setdefault(ref, Part(ref, lib_id=bodies[owner].name))
        part.pins.append(Pin(ref, num, o.anchor, o.uuid, bodies[owner].bbox,
                             types.get((bodies[owner].name, num), "")))
    for u, b in bodies.items():
        ref = ref_of.get(u)
        if ref and not ref.startswith("#"):
            parts.setdefault(ref, Part(ref, lib_id=b.name)).bodies.append(b)
    for o in fields:
        owner, fld = o.uuid.rsplit("/prop/", 1)
        ref = ref_of.get(owner)
        if fld in ("reference", "value") and ref in parts and owner in bodies:
            parts[ref].captions.append(o)
    return {r: p for r, p in parts.items() if p.bodies}, glyph_pin


def _wire_components(segs, junctions, attach: list[Point]):
    """A ``point -> wire component id`` function over the drawn wires."""
    uf = _UF()
    for a, b in segs:
        uf.union(_key(a), _key(b))
    for p in [*attach, *junctions]:
        uf.find(_key(p))
        for a, b in segs:
            if _on_interior(p, a, b):
                uf.union(_key(p), _key(a))
    ids: dict = {}

    def comp(p: Point) -> int:
        return ids.setdefault(uf.find(_key(p)), len(ids))

    return comp


def _nets_of(parts: dict[str, Part], comp, named: list[tuple[int, str, bool]]) -> list[Net]:
    """Merge wire components into nets by name; ``named`` is ``(component,
    name, is_power_glyph)`` per label / glyph. Sets every pin's comp and net."""
    net_uf = _UF()
    by_name: dict[str, int] = {}
    for c, name, _is_glyph in named:
        net_uf.union(c, by_name.setdefault(name, c))
    nets: dict[int, Net] = {}

    def net_at(c: int) -> Net:
        return nets.setdefault(net_uf.find(c), Net())

    for part in parts.values():
        for p in part.pins:
            p.comp = comp(p.xy)
            net_at(p.comp).pins.append(p)
            net_at(p.comp).comps.add(p.comp)
    for c, name, is_glyph in named:
        net = net_at(c)
        net.comps.add(c)
        net.names.add(name)
        (net.glyph_names if is_glyph else net.label_names).add(name)
    out = list(nets.values())
    for i, net in enumerate(out):
        for p in net.pins:
            p.net = i
    return out


def _hidden_fields(tree: list) -> set[str]:
    """``{symbol uuid}/prop/{field}`` of every hidden Reference / Value. KiCad 10 writes
    ``(hide yes)`` on the property; the pool parser reads it only in ``(effects …)``
    and registers such a text as if it were drawn."""
    from .netclass_flags import _hidden

    return {f"{uid[1]}/prop/{prop[1].lower()}"
            for node in tree[1:]
            if isinstance(node, list) and node and tag_of(node) == "symbol"
            and (uid := sexpr.first(node, "uuid"))
            for prop in node[1:]
            if isinstance(prop, list) and len(prop) >= 3 and tag_of(prop) == "property"
            and prop[1] in ("Reference", "Value") and _hidden(prop)}


def _glyph_name_boxes(tree: list, hidden: set[str]) -> dict[str, BBox]:
    """``{power glyph uuid: box of its name text as drawn}``, visible names only. The
    pool models the name at the emitter's own place, inside the glyph's keep-out."""
    from .obstacle_pool_parser_register import _power_value_text_bbox
    from .obstacle_pool_parser_sexpr import _find_atom, _xyr

    out: dict[str, BBox] = {}
    for node in tree[1:]:
        if not isinstance(node, list) or not node or tag_of(node) != "symbol":
            continue
        lib, at, uid = (_find_atom(node, t) for t in ("lib_id", "at", "uuid"))
        if not (lib and at and uid) or not str(lib[1]).startswith("power:"):
            continue
        box = (None if f"{uid[1]}/prop/value" in hidden
               else _power_value_text_bbox(node, _xyr(at)[2]))
        if box is not None:
            out[str(uid[1])] = box
    return out


def build_sheet(tree: list) -> Sheet:
    from .obstacle_pool_parser import build_pool_from_sch

    pool = build_pool_from_sch(tree=tree, drop_hidden_pin_names=True)
    hidden = _hidden_fields(tree)
    parts, glyph_pin = _parts_of(pool, _pin_types(tree))
    segs, junctions = _tree_wires_and_junctions(tree)
    glyphs = list(pool.iter_kind(Kind.POWER_SYMBOL))
    labels = [o for k in _LABEL_KINDS for o in pool.iter_kind(k)]
    glyph_at = {g.uuid: glyph_pin.get(g.uuid, g.anchor) for g in glyphs}
    comp = _wire_components(segs, junctions, (
        [p.xy for part in parts.values() for p in part.pins]
        + list(glyph_at.values()) + [lab.anchor for lab in labels]))

    glyph_rows = [(g, comp(glyph_at[g.uuid])) for g in glyphs]
    label_rows = [(lab, comp(lab.anchor)) for lab in labels]
    named = [(c, g.name, True) for g, c in glyph_rows
             if g.name and "PWR_FLAG" not in g.lib_id]       # a flag names nothing
    named += [(c, lab.name, False) for lab, c in label_rows if lab.name]
    nets = _nets_of(parts, comp, named)
    return Sheet(parts=parts, nets=nets, glyphs=glyph_rows, labels=label_rows,
                 wires=[(a, b, comp(a)) for a, b in segs],
                 comp_net={c: i for i, net in enumerate(nets) for c in net.comps},
                 obstacles={o.uuid: o for o in pool.iter_obstacles()},
                 pool=pool, glyph_names=_glyph_name_boxes(tree, hidden),
                 hidden_fields=hidden)
