"""A free place for the label or power symbol a symbol edit falls back to (#1258).

When a pin has no clean wire back to its net, ``schematic_edit`` names it instead. The label or
symbol used to go on the pin whatever was there already. :func:`place_fallback` tries the places
round the pin in order, as it is first, then turned, then at the end of a short wire. It takes
the first that adds no LETHAL, HARD or SOFT finding of the eyeball lens and lies on no other
text, which the lens does not see everywhere; when there is none, the place with the least. A
fresh label at the other end of the net is placed the same way, and so are the names of
``connect_pins`` (#1312). :func:`free_carried` does it for a power symbol that rode along with a
part and collided.

The short wire touches nothing but its own start: no wire, no pin, no label.
"""
from __future__ import annotations

import copy
import itertools
from pathlib import Path

from .schematic_edit import (
    _face_glyph,
    _fallback_label,
    _insert_items,
    _junction,
    _orient_label,
    _translate_instance,
    _wire,
)
from .schematic_edit_drawing import _WORST, _added, _findings, _tiers
from .schematic_edit_model import (
    GRID_MM,
    NetModel,
    Pin,
    Sheet,
    child,
    children,
    fnum,
    is_power,
    on_interior,
    q,
    set_at,
    wire_pts,
    xy_of,
)
from .schematic_edit_names import drawn_boxes, meet, name_to_a_free_place, points_to, upright
from .schematic_edit_verify import dumps_kicad

_XY = tuple[float, float]
_LEFT, _RIGHT, _UP, _DOWN = (-1, 0), (1, 0), (0, -1), (0, 1)
#: Lengths of the short wire, grid steps.
_STEPS = (2, 4, 6)
#: What an item may not lie on, whatever the lens says.
_TEXTS = ("pin_text", "hier_label", "global_label", "label", "free_text", "power_symbol")
#: Clear paper round an item, mm: the text boxes are a model, and KiCad's run a little wider.
_CLEAR_MM = 0.4


def _back(d: tuple) -> tuple[int, int]:
    return (-d[0], -d[1])


def open_ways(model: NetModel, pin: Pin) -> list[tuple]:
    """The ways a name may leave ``pin``: on outward, and to the sides too where the wire that is
    there already takes that one."""
    out = (int(pin.outward[0]), int(pin.outward[1]))
    wired = model.wire_ends.get(q(pin.world))
    return [out, (out[1], out[0]), (-out[1], -out[0])] if wired else [out]


def _poses(node: list, exits: list[tuple]) -> list[tuple[list[tuple], tuple]]:
    """``[(legs, way)]`` in the order to try: the legs of the short wire as ``(way, steps)``, and
    the way the item points at the end of it. ``exits``: the ways that are open at the point."""
    rest = [upright(node)] if is_power(node) else []
    poses = [([], d) for d in exits]
    for d in exits:
        sides = [(d[1], d[0]), (-d[1], -d[0])]
        ways = [w for w in dict.fromkeys((*rest, d, *(() if rest else sides))) if w != _back(d)]
        poses += [([], w) for w in (*ways, *sides) if rest]
        poses += [([(d, n)], w) for n in _STEPS for w in ways]
        for n, side, m in itertools.product((*_STEPS[:2], 0), sides, _STEPS[:2]):
            legs = [(d, n), (side, m)] if n else [(side, m)]
            poses += [(legs, w) for w in dict.fromkeys((*rest, side)) if w != _back(side)]
    return [p for i, p in enumerate(poses) if p not in poses[:i]]


def _corners(at: _XY, legs: list[tuple]) -> list[_XY]:
    pts = [at]
    for (dx, dy), n in legs:
        x, y = pts[-1]
        pts.append((x + dx * n * GRID_MM, y + dy * n * GRID_MM))
    return pts


def _touches(model: NetModel, pts: list[_XY]) -> bool:
    """Whether a short wire along ``pts`` meets anything past its start."""
    start = q(pts[0])
    for a, b in itertools.pairwise(pts):
        if any(q(lst[0].pt) != start and (q(lst[0].pt) in (q(a), q(b))
                                          or on_interior(lst[0].pt, a, b))
               for lst in model.anchors.values()):
            return True
        lo, hi = q((min(a[0], b[0]), min(a[1], b[1]))), q((max(a[0], b[0]), max(a[1], b[1])))
        for _w, u, v in model.wires:
            x0, x1 = max(lo[0], min(q(u)[0], q(v)[0])), min(hi[0], max(q(u)[0], q(v)[0]))
            y0, y1 = max(lo[1], min(q(u)[1], q(v)[1])), min(hi[1], max(q(u)[1], q(v)[1]))
            if x0 <= x1 and y0 <= y1 and not (x0 == x1 and y0 == y1 and (x0, y0) == start):
                return True
    return False


def _needs_dot(model: NetModel, at: _XY) -> bool:
    here = model.anchors.get(q(at), [])
    arms = len(model.wire_ends.get(q(at), [])) + 1 + sum(a.kind == "pin" for a in here)
    mid = any(on_interior(at, a, b) for _w, a, b in model.wires)
    return (arms >= 3 or mid) and not any(a.kind == "junction" for a in here)


def _pose(node: list, first: list, to: _XY, way: tuple) -> None:
    """Put ``node``, whose bytes were ``first``, on ``to`` and point it ``way``."""
    node[:] = copy.deepcopy(first)
    if is_power(node):
        x, y = xy_of(node)
        _translate_instance(node, (to[0] - x, to[1] - y))
        if points_to(node) != way:
            _face_glyph(node, way)
        return
    (x, y), d = xy_of(node), (float(way[0]), float(way[1]))
    set_at(node, to)
    _orient_label(node, d)
    for p in children(node, "property"):
        px, py = xy_of(p)
        set_at(p, (px + to[0] - x, py + to[1] - y))


def _score(text: str) -> list[int] | None:
    found = _findings(Path("probe.kicad_sch"), text)
    return None if found is None else _tiers(found)


def _texts_under(text: str, node: list, at: _XY) -> int:
    """How many texts and power symbols ``node`` lies on, the text of the pin at ``at`` left
    out: its box reaches past the tip."""
    uuid, boxes = str(child(node, "uuid")[1]), drawn_boxes(text)
    own = next((b for _k, u, b in boxes if u == uuid), None)
    if own is None:
        return 0
    own = (own[0] - _CLEAR_MM, own[1] - _CLEAR_MM, own[2] + _CLEAR_MM, own[3] + _CLEAR_MM)
    return sum(
        k in _TEXTS and u.split("/")[0] != uuid and meet(own, b)
        and not (k == "pin_text" and b[0] <= at[0] <= b[2] and b[1] <= at[1] <= b[3])
        for k, u, b in boxes)


def _settle(sheet: Sheet, node: list, exits: list[tuple]) -> list[list]:
    """Put ``node`` at the first free place round the point it stands on; the corners of the
    short wire drawn to it, ``[]`` for none."""
    tree, at, first = sheet.tree, xy_of(node), copy.deepcopy(node)
    alone = Sheet.from_tree([c for c in tree if c is not node])
    base = dumps_kicad(alone.tree)
    clear, model = _score(base), NetModel(alone)
    if clear is None:
        return []
    best = None              # ((findings by tier, texts under it), added items, node, corners)
    for legs, way in _poses(node, exits):
        pts = _corners(at, legs)
        if legs and _touches(model, pts):
            continue
        _pose(node, first, pts[-1], way)
        extra = [_wire(a, b) for a, b in itertools.pairwise(pts)]
        if legs and _needs_dot(model, at):
            extra.append(_junction(at))
        # The rest of the sheet is written once: that takes longer than to score it.
        text = base.rstrip()[:-1] + "".join(map(dumps_kicad, (node, *extra))) + ")"
        tiers = _score(text)
        if tiers is None or (best is not None and tiers > best[0][0]):
            continue
        got = (tiers, _texts_under(text, node, at))
        if best is None or got < best[0]:
            best = (got, extra, copy.deepcopy(node), pts)
            if tiers <= clear and not got[1]:
                break
    if best is None:
        node[:] = first
        return []
    _tier, extra, node[:], pts = best
    _insert_items(tree, extra)
    return [[fnum(x), fnum(y)] for x, y in pts] if len(pts) > 1 else []


def place_new(sheet: Sheet, nodes: list[list], exits: list[list[tuple]]) -> dict:
    """Add the labels and power symbols ``nodes`` to the sheet, each at the first free place round
    the point it stands on, leaving that on one of its ``exits``. ``{"stub": corners}`` of the
    short wire to the first, where one is drawn."""
    _insert_items(sheet.tree, nodes)
    return _place(sheet, nodes, exits)


def _place(sheet: Sheet, nodes: list[list], exits: list[list[tuple]]) -> dict:
    info = {}
    for i, (node, ways) in enumerate(zip(nodes, exits, strict=False)):
        stub = _settle(sheet, node, ways)
        if is_power(node):
            name_to_a_free_place(sheet.tree, node)
        if stub and not i:
            info["stub"] = stub
    return info


def place_fallback(sheet: Sheet, ref: str, pin, terminal: _XY, to: Pin | None = None) -> dict:
    """Name ``pin`` onto the net at ``terminal``, on the finished wires of the edit. The entry
    for ``label_fallbacks``; ``stub`` has the corners of the short wire, where one is drawn.
    ``to``: the pin at ``terminal``, where the caller knows it; no name lies back over its part.
    ``shared``: nothing is drawn, for the name of a pin on the same point serves this one."""
    model = NetModel(sheet)
    joined = model.wire_ends.get(q(pin.world)) or any(
        a.name for a in model.anchors.get(q(pin.world), []))      # on a wire's middle is not
    if joined and model.net(pin.world) == model.net(terminal):
        has = next(iter(model.name_carriers(model.net(terminal))), None)
        kind = None if has is None else str(has.node[0]) if has.kind == "label" else "power_glyph"
        return {"label": has and has.name, "kind": kind, "shared": True}
    there = [a.node for a in model.anchors.get(q(terminal), [])]
    nodes, info = _fallback_label(sheet, model, ref, pin, terminal)
    _insert_items(sheet.tree, nodes)
    if info.get("moved"):
        nodes = there if len(there) == 1 else []      # several names on one pin stay together
    there_open = [_RIGHT, _LEFT, _UP, _DOWN] if to is None else open_ways(model, to)
    return {**info, **_place(sheet, nodes, [open_ways(model, pin), there_open])}


def free_carried(sheet: Sheet, before: str, rode: list[tuple]) -> None:
    """Give each power symbol that rode along with a part and now collides a free place at its
    pin (#1312). ``before``: the sheet before the edit. ``rode``: ``(pin, symbol, its stub
    wires, its entry in the report)``. The stub goes when the symbol was alone at the end of it.
    A symbol with no better place stays where it rode."""
    def findings(text: str) -> list[dict] | None:
        return _findings(Path("probe.kicad_sch"), text)

    had = findings(before) if rode else None
    now = findings(dumps_kicad(sheet.tree)) if had is not None else None
    if now is None:
        return
    for pin, node, stub, entry in rode:
        uuid = str(child(node, "uuid")[1])
        if not any(uuid in f["items"] and f["tier"] in _WORST for f in _added(had, now)):
            continue
        tree, first, (x, y) = list(sheet.tree), copy.deepcopy(node), xy_of(node)
        alone = len(NetModel(sheet).anchors.get(q((x, y)), [])) == 1
        out = (int(pin.outward[0]), int(pin.outward[1]))
        if stub and alone:
            sheet.tree[:] = [c for c in tree if not any(c is w for w in stub)]
            _translate_instance(node, (pin.world[0] - x, pin.world[1] - y))
        elif stub:
            far = next(p for p in wire_pts(stub[-1]) if q(p) != q((x, y)))
            out = ((x > far[0]) - (x < far[0]), (y > far[1]) - (y < far[1]))
        info = _place(sheet, [node], [[out]])
        got = findings(dumps_kicad(sheet.tree))
        if got is None or _tiers(got) >= _tiers(now):
            sheet.tree[:], node[:] = tree, first
            continue
        now = got
        entry.update(info, placed_anew=True)
        if stub and alone:
            entry.pop("with_stub_wires", None)


__all__ = ["free_carried", "open_ways", "place_fallback", "place_new"]
