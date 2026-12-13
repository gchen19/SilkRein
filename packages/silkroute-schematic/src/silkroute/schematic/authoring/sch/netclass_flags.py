"""SR-1799: give every ``length_class`` net a ``(netclass_flag …)`` on the emitted sheet.

The spec's ``nets[].length_class`` is routing intent, and KiCad's own carrier for
it is a directive label whose ``Netclass`` field names the class: KiCad puts the
net in that class (``kicad-cli sch export netlist`` writes
``(class "<class>,Default")``) and ``sch_extractor`` reads it back. sch_gd used to
emit nothing for it.

This is a POST-PASS over the written file, not part of the serializer, for two
reasons. It must see the ink exactly as shipped — the SR-1797 one-global-label
promotion rewrites labels into wider hex glyphs after ``serialize_to_file`` — and
no scoring frame, golden or corpus emit may move (none of them carry a class).

A directive label CONNECTS: KiCad joins it to any wire it sits on, end or middle.
So the anchor is a point of the net's own copper that nothing foreign touches —
not a foreign wire (a crossing, a dotless T), pin, label, power pin or
no-connect. Candidates, best first, all on the 1.27 mm grid:

1. a free end or corner of one of the net's wires (not a pin tip),
2. a grid point along one of its wires,
3. one of its label / power-pin anchors,
4. one of its pin tips.

The flag is also ink — a 2.54 mm stem and a 0.508 mm-radius circle — so each
candidate is tried UP, DOWN, LEFT, RIGHT against the obstacle pool parsed from
the file (the parser the scorer reads the shipped sheet with) and the first
direction whose ink box, plus a clearance margin, touches nothing wins. When
nothing is clear the least-overlapping spot is used: the flag IS the class, and
dropping it would lose the intent.
"""
from __future__ import annotations

import math
from pathlib import Path

from silkroute.core import sexpr

from .bbox_touch import overlap_area
from .emit import NETCLASS_FLAG_LENGTH_MM, NETCLASS_FLAG_RADIUS_MM, emit_netclass_flag
from .obstacle_pool import Kind
from .uuids import deterministic_uuid

_GRID_MM = 1.27
_DIRECTIONS = ("up", "down", "left", "right")
_UNIT = {"up": (0.0, -1.0), "down": (0.0, 1.0), "left": (-1.0, 0.0), "right": (1.0, 0.0)}
# The ink box starts this far from the anchor, so the copper the flag sits on
# (a wire ending there, the pin tip, a label's own anchor) is not an obstacle.
_ANCHOR_CLEAR_MM = 0.3
# Clearance kept between the flag's ink and anything else.
_MARGIN_MM = 0.25
# A subsystem box is a frame the flag may sit inside; its title is free text.
_IGNORED_KINDS = frozenset({Kind.SUBSYSTEM_REGION})
_EPS = 1e-3


def flag_uuid(net: str) -> str:
    return deterministic_uuid(f"netclass-flag/{net}")


def flag_ink_box(anchor, direction: str, *, margin: float = _MARGIN_MM):
    """The flag's drawn extent (plus ``margin``), excluding the anchor itself."""
    ux, uy = _UNIT[direction]
    x, y = anchor
    near = _ANCHOR_CLEAR_MM
    far = NETCLASS_FLAG_LENGTH_MM + NETCLASS_FLAG_RADIUS_MM + margin
    half = NETCLASS_FLAG_RADIUS_MM + margin
    if ux == 0.0:
        ys = (y + uy * near, y + uy * far)
        return (x - half, min(ys), x + half, max(ys))
    xs = (x + ux * near, x + ux * far)
    return (min(xs), y - half, max(xs), y + half)


_overlap = overlap_area  # SR-2400: the shared, touch-tolerant overlap


def _touches(a, b) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _on_grid(p) -> bool:
    return all(abs(v / _GRID_MM - round(v / _GRID_MM)) < _EPS for v in p)


def _snap(p):
    return (round(round(p[0] / _GRID_MM) * _GRID_MM, 4),
            round(round(p[1] / _GRID_MM) * _GRID_MM, 4))


def _on_segment(p, a, b) -> bool:
    """``p`` on the closed segment ``a``–``b``."""
    if not (min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
            and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS):
        return False
    cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    return abs(cross) <= _EPS * max(abs(b[0] - a[0]), abs(b[1] - a[1]), 1.0)


def _grid_points(a, b) -> list:
    """1.27 mm grid points strictly inside an axis-aligned segment."""
    horizontal = abs(a[1] - b[1]) <= _EPS
    if not horizontal and abs(a[0] - b[0]) > _EPS:
        return []
    axis = 0 if horizontal else 1
    lo, hi = sorted((a[axis], b[axis]))
    fixed = a[1 - axis]
    out = []
    for i in range(math.ceil(lo / _GRID_MM - _EPS), math.floor(hi / _GRID_MM + _EPS) + 1):
        v = round(i * _GRID_MM, 4)
        if lo + _EPS < v < hi - _EPS:
            out.append((v, fixed) if horizontal else (fixed, v))
    return out


def _net_root(graph, net: str, nodes):
    """The component a spec net lives in on this sheet: by one of its pins
    (a bare-wire net has no label, so the file names it ``Net-(R1-Pad2)``),
    else by name."""
    find, pins = graph["find"], graph["pin_world"]
    for node in nodes or ():
        ref, pad = (str(node[0]), str(node[1])) if not isinstance(node, dict) \
            else (str(node.get("ref")), str(node.get("pin")))
        if (ref, pad) in pins:
            return find((ref, pad))
    return graph["root_of"].get(net)


def _candidates(graph, root, q, quant: float) -> list:
    """Anchor points on ``root``'s copper that nothing foreign touches. ``q``
    quantizes a point the way the graph keys it (``quant`` mm per unit)."""
    find = graph["find"]
    own, foreign = [], []
    for a, b in graph["segments"]:
        (own if find(q(a)) == root else foreign).append((a, b))
    tips = {q(p): find(rp) for rp, p in graph["pin_world"].items()}
    blocked = {pos for pos, name in graph["label_at"].items() if find(pos) != root}
    blocked |= set(graph["nc_positions"])
    blocked |= {k for k, r in tips.items() if r != root}
    ends = {q(p): p for ab in own for p in ab}
    free = [p for k, p in ends.items() if k not in tips]
    mid = [p for a, b in own for p in _grid_points(a, b)]
    named = [(pos[0] * quant, pos[1] * quant) for pos in graph["label_at"]
             if find(pos) == root]
    on_pin = [p for rp, p in graph["pin_world"].items() if find(rp) == root]

    out, seen = [], set()
    for tier in (free, mid, named, on_pin):
        for p in sorted(set(tier)):
            k = q(p)
            if k in seen or k in blocked or not _on_grid(p):
                continue
            if any(_on_segment(p, a, b) for a, b in foreign):
                continue
            seen.add(k)
            out.append((round(p[0], 4), round(p[1], 4)))
    return out


def _hidden(prop) -> bool:
    """``(hide yes)`` on the property or inside its ``effects`` (both forms ship)."""
    for holder in (prop, sexpr.first(prop, "effects") or []):
        for c in holder[1:]:
            if isinstance(c, list) and sexpr.tag_of(c) == "hide":
                return str(c[1]) == "yes" if len(c) > 1 else True
            if not isinstance(c, list) and str(c) == "hide":
                return True
    return False


def _field_text_boxes(tree) -> list:
    """A conservative box for every VISIBLE symbol field (Reference, Value …).

    The pool registers a part's fields, but a power symbol's Value only as part
    of a glyph box that misses it once the symbol is rotated (a 90° VCC draws
    its name vertically below the arrow, outside that box). The flag only needs
    to stay clear, so each field gets its full text length on BOTH sides of its
    anchor along the drawn axis — whatever the justification."""
    out = []
    for node in tree[1:]:
        if not (isinstance(node, list) and sexpr.tag_of(node) == "symbol"):
            continue
        at = sexpr.first(node, "at")
        sym_rot = float(at[3]) if at is not None and len(at) > 3 else 0.0
        for prop in node:
            if not (isinstance(prop, list) and sexpr.tag_of(prop) == "property"):
                continue
            lits = [c for c in prop[1:] if not isinstance(c, list)]
            pat = sexpr.first(prop, "at")
            if len(lits) < 2 or not str(lits[1]) or pat is None or len(pat) < 3:
                continue
            if _hidden(prop):
                continue
            x, y = float(pat[1]), float(pat[2])
            ang = (float(pat[3]) if len(pat) > 3 else 0.0) + sym_rot
            half_len = len(str(lits[1])) * 1.27 * 0.85
            half_h = 1.27 * 0.6
            if round(ang) % 180 == 90:
                out.append((x - half_h, y - half_len, x + half_h, y + half_len))
            else:
                out.append((x - half_len, y - half_h, x + half_len, y + half_h))
    return out


def _place(cands, boxes):
    best = None
    for p in cands:
        for d in _DIRECTIONS:
            box = flag_ink_box(p, d)
            cost = sum(_overlap(box, b) + (1e-3 if _touches(box, b) else 0.0)
                       for b in boxes)
            if best is None or cost < best[0]:
                best = (cost, p, d, box)
            if cost == 0.0:
                return best
    return best


def add_netclass_flags(sch_path: Path | str, net_classes) -> list[dict]:
    """Write one ``(netclass_flag …)`` per ``(net, length_class, nodes)`` whose
    net has clean copper on this sheet. Returns ``[{net, netclass, at, direction,
    overlap_mm2}]`` — ``overlap_mm2`` > 0 means no clear spot existed. Idempotent:
    a net already carrying its flag is skipped. No class ⇒ the file is untouched.
    """
    todo = [(n, c, nodes) for n, c, nodes in (net_classes or ()) if c]
    if not todo:
        return []
    from silkroute.parts.authoring.symbol_lib import lib_symbols_body_style

    from ..sch_extractor import (
        _QUANT,
        _parse_lib_symbol_pins,
        _q,
        extract_nets,
        extract_parts,
    )
    from .obstacle_pool_parser_build import build_pool_from_sch

    path = Path(sch_path)
    text = path.read_text()
    tree = sexpr.loads(text)
    lib_block = sexpr.first(tree, "lib_symbols")
    lib_pins = (_parse_lib_symbol_pins(lib_symbols_body_style(lib_block))
                if lib_block is not None else {})
    graph: dict = {}
    extract_nets(tree, extract_parts(tree), lib_pins, graph_out=graph)
    try:
        boxes = [o.bbox for o in build_pool_from_sch(tree=tree).iter_obstacles()
                 if o.kind not in _IGNORED_KINDS]
    except Exception:
        boxes = []  # never block emission on the clearance model
    boxes += _field_text_boxes(tree)
    placed, blocks = [], []
    for net, cls, nodes in sorted(todo, key=lambda t: t[0]):
        if f'(uuid "{flag_uuid(net)}")' in text:
            continue
        root = _net_root(graph, net, nodes)
        if root is None:
            continue
        best = _place(_candidates(graph, root, _q, _QUANT), boxes)
        if best is None:
            continue
        cost, p, d, box = best
        boxes.append(box)  # the next net's flag keeps clear of this one
        blocks.append(emit_netclass_flag(cls, p, flag_uuid(net), direction=d))
        placed.append({"net": net, "netclass": cls, "at": list(p), "direction": d,
                       "overlap_mm2": round(cost, 3)})
    if blocks:
        cut = text.rfind("\t(sheet_instances")
        if cut < 0:
            cut = text.rstrip().rfind(")")
        path.write_text(text[:cut] + "\n".join(blocks) + "\n" + text[cut:])
    return placed
