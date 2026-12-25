"""Which nets a route brought into the solder-mask openings drawn on a board (#143).

Some openings are drawn: a line, a shape or a pad without copper on the mask layer. Where two
nets meet in one, KiCad reports a ``solder_mask_bridge`` for some of the nets there, and which
ones, and how many, can change from one run to the next on the same file. So its rows can not
be compared one by one, nor counted. KiCad says which openings have a bridge; the board files
say whose copper is in them (:func:`new_bridges`).
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from itertools import pairwise
from pathlib import Path

_NET = re.compile(r"\[(.*)\]")
_CONDUCTOR = re.compile(r"(Track|Via|Zone|(\w+ )?pad )", re.IGNORECASE)
_ON_MASK = re.compile(r" on [FB]\.Mask$")
#: Spacing of the points a track or pad is tested by.
_STEP_MM = 0.04


def is_drawn(item: dict) -> bool:
    """A DRC item that opens the mask and has no copper: a drawing, or a pad on the mask only."""
    text = str(item.get("description", ""))
    if _ON_MASK.search(text):
        return True
    return not _CONDUCTOR.match(text) and _NET.search(text) is None


def drawn_opening(v: dict) -> dict | None:
    """The drawn opening a bridge is at; ``None`` for a pad's own opening, or two drawings."""
    items = v.get("items") or []
    drawn = [i for i in items if is_drawn(i)]
    one = v["type"] == "solder_mask_bridge" and len(drawn) == 1 and len(items) > 1
    return drawn[0] if one else None


def by_opening(violations: list[dict]) -> tuple[list[tuple[dict, list[dict]]], list[dict]]:
    """``([(drawn opening, its bridges)], every other violation)``."""
    found: dict[tuple, tuple[dict, list[dict]]] = {}
    rest = []
    for v in violations:
        opening = drawn_opening(v)
        if opening is None:
            rest.append(v)
        else:
            found.setdefault((opening.get("uuid"), _place(opening)), (opening, []))[1].append(v)
    return list(found.values()), rest


def _place(item: dict) -> tuple:
    p = item.get("pos") or {}
    return item.get("description"), round(p.get("x", 0.0), 3), round(p.get("y", 0.0), 3)


def _net_of(item: dict) -> str:
    m = _NET.search(str(item.get("description", "")))
    return "" if m is None or m[1] == "<no net>" else m[1]


# --- whose copper is in an opening -----------------------------------------------------------

def _gap(shape, p) -> float:
    """mm from ``p`` to an opening; 0 or less inside it."""
    from silkrein.core.region_geometry import point_segment_distance

    from .explain_board import to_polygon
    lines = [point_segment_distance(p, a, b) for line in shape.lines for a, b in pairwise(line)]
    lines += [math.dist(p, line[0]) for line in shape.lines if len(line) == 1]
    return min([*lines, *(to_polygon(p, ring) for ring in shape.rings)]) - max(shape.hw, 0.0)


def _strip(a, b, half: float) -> list[tuple[float, float]]:
    """Points over the strip ``a``-``b``, ``half`` to each side."""
    long = math.dist(a, b)
    ux, uy = ((b[0] - a[0]) / long, (b[1] - a[1]) / long) if long else (1.0, 0.0)
    along, aside = max(1, math.ceil(long / _STEP_MM)), math.ceil(2 * half / _STEP_MM)
    return [(a[0] + ux * s - uy * t, a[1] + uy * s + ux * t)
            for s in (long * i / along for i in range(along + 1))
            for t in ((-half + 2 * half * j / aside for j in range(aside + 1))
                      if aside else (0.0,))]


def _meets(shapes: list, reach: float, a, b, round_mm: float, half: float = 0.0) -> bool:
    """Whether the strip ``a``-``b``, ``half`` to each side and rounded off by ``round_mm``
    more, comes within ``reach`` of one of the openings."""
    far = reach + round_mm
    lo = [min(a[i], b[i]) - half - far for i in (0, 1)]
    hi = [max(a[i], b[i]) + half + far for i in (0, 1)]
    near = [s for s in shapes if s.bbox[0] <= hi[0] and s.bbox[2] >= lo[0]
            and s.bbox[1] <= hi[1] and s.bbox[3] >= lo[1]]
    return bool(near) and any(_gap(s, p) <= far + 1e-3 for p in _strip(a, b, half) for s in near)


def _pad_meets(shapes: list, reach: float, pad: dict) -> bool:
    half = pad["half"] or (0.0, 0.0)
    a, (x, y) = math.radians(pad["rot"] or 0.0), pad["pos"]
    ux, uy = math.cos(a) * half[0], -math.sin(a) * half[0]
    return _meets(shapes, reach, (x - ux, y - uy), (x + ux, y + uy), 0.0, half[1])


def _on(layers: list[str], layer: str) -> bool:
    return layer in layers or "*.Cu" in layers


class _Copper:
    """The two boards' copper, asked per opening."""

    def __init__(self, before: Path, pcb: Path):
        from silkrein.core import sexpr
        from silkrein.core.analysis.mask_openings import read_mask_openings
        from silkrein.core.copper_geometry import plot_rules_for

        from .autorouter.routability_locate import BoardGeometry
        from .explain_board import net_table, pour_outlines
        self.board = BoardGeometry.load(before, pcb)
        doc = sexpr.load(pcb)
        # KiCad reports copper this near to a drawn opening, not only copper in it
        setup = sexpr.first(doc, "setup") or []
        self.reach = max(0.0, float(sexpr.value_of(setup, "pad_to_mask_clearance", 0.0) or 0.0))
        self.pours = {side: pour_outlines(before, side) for side in ("F.Cu", "B.Cu")}
        self.sides = read_mask_openings(doc, rules=plot_rules_for(None)).by_side
        self.table = net_table({x["net"] for x in (*self.board.pads, *self.board.tracks,
                                                   *self.board.vias)})

    def shapes(self, item: dict) -> tuple[list, str]:
        """``(the shapes of a drawn opening, the copper layer under it)``."""
        side = "B.Mask" if "B.Mask" in str(item.get("description", "")) else "F.Mask"
        openings = self.sides[side]
        found = [o for o in openings if o.uuid and o.uuid == item.get("uuid")]
        if not found:                               # a file without ids: KiCad makes them up
            _, x, y = _place(item)
            found = [o for o in openings if o.uuid is None and o.net_id is None
                     and _gap(o, (x, y)) <= 0.01]
        return found, side.replace("Mask", "Cu")

    def nets_in(self, shapes: list, layer: str, *, laid: bool) -> dict[str, dict]:
        """``{net: its track or via there}`` of what the route laid, or with ``laid`` false of
        what was there before it: tracks, vias, pads, and a pour whose outline takes it in."""
        from silkrein.core.region_geometry import polygon_hits_rect
        origin = "probe_laid" if laid else "pre_existing"
        out: dict[str, dict] = {}
        for t in self.board.tracks:
            if t["origin"] == origin and t["layer"] == layer and t["net"] not in out and \
                    _meets(shapes, self.reach, t["a"], t["b"], t["width"] / 2):
                out[t["net"]] = {"description": f"Track [{t['net']}] on {layer}",
                                 "pos": {"x": t["a"][0], "y": t["a"][1]}}
        for v in self.board.vias:
            if v["origin"] == origin and v["net"] not in out and \
                    _meets(shapes, self.reach, v["pos"], v["pos"], v["size"] / 2):
                out[v["net"]] = {"description": f"Via [{v['net']}] on {layer}",
                                 "pos": {"x": v["pos"][0], "y": v["pos"][1]}}
        if laid:
            return out
        for p in self.board.pads:
            if p["net"] and p["net"] not in out and _on(p["layers"], layer) and \
                    _pad_meets(shapes, self.reach, p):
                out[p["net"]] = {}
        for net, rings in self.pours[layer].items():
            if net not in out and any(polygon_hits_rect([r], (
                    s.bbox[0] - self.reach, s.bbox[1] - self.reach,
                    s.bbox[2] - s.bbox[0] + 2 * self.reach,
                    s.bbox[3] - s.bbox[1] + 2 * self.reach)) for r in rings for s in shapes):
                out[net] = {}
        return out


def new_bridges(had: list[tuple[dict, list[dict]]], has: list[tuple[dict, list[dict]]],
                before: Path, pcb: Path) -> list[dict]:
    """One row for each net whose copper the route laid in a drawn opening where that net had
    none, of the openings KiCad says have a bridge."""
    if not has:
        return []
    copper = _Copper(before, pcb)
    named_before: dict[object, set[str]] = defaultdict(set)
    had_one = {key for o, _ in had for key in (o.get("uuid"), _place(o)) if key}
    for opening, rows in had:
        nets = {_net_of(i) for v in rows for i in v["items"] if not is_drawn(i)}
        for key in (opening.get("uuid"), _place(opening)):
            named_before[key] |= nets
    out = []
    for opening, rows in has:
        shapes, layer = copper.shapes(opening)
        laid = copper.nets_in(shapes, layer, laid=True) if shapes else {}
        said = {}                                   # {net: the row that names it}
        for v in rows:
            item = next(i for i in v["items"] if not is_drawn(i))
            is_laid = str(item.get("description", "")).startswith(("Track", "Via"))
            net = _net_of(item)
            if is_laid or net not in said:
                said[net] = v
            if is_laid and copper.table.get(net, net) not in laid:
                laid[copper.table.get(net, net)] = item
        old = {copper.table.get(n, n) for n in named_before[opening.get("uuid")]
               | named_before[_place(opening)]}
        if shapes and set(laid) - old:
            there = set(copper.nets_in(shapes, layer, laid=False))
            # with no bridge here before, the route made this one: a pour's outline may take in
            # an opening that its copper, cut back by another pour, does not reach
            if old or set(laid) - there:
                old |= there
        spelt = {copper.table.get(n, n): v for n, v in said.items()}
        new = [spelt.get(net) or {**rows[0], "items": [opening, laid[net]]}
               for net in sorted(set(laid) - old)]
        if not new and not shapes and not {opening.get("uuid"), _place(opening)} & had_one:
            new = rows[:1]      # its shape cannot be read, and there was no bridge at it before
        out += new
    return out
