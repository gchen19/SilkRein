"""#153 — the root page's hierarchical nets: which edge each sheet pin sits on,
and the wires between them.

Until #153 every sheet pin sat on the RIGHT edge of its box and a net was a
chain of pin-to-pin routes through the gutter to the right of each box. Two
boxes that share a net therefore never faced each other: the wire left one
box's right edge, ran around the other box and came back to *its* right edge,
and two such nets crossed (``sensor_node``: SCL over SDA).

This module plans the root for a build that has hierarchical nets:

* **the grid** — up to four sheets sit in ONE row (so two sheets that share a
  net can be neighbours), more wrap at three columns as before;
* **a trunk per net** — one column gutter in which the net runs vertically.
  Every box of the net puts its pin on the edge that faces that gutter. A box
  next to the gutter reaches it with a horizontal stub; two neighbours in one
  row meet in a straight wire. A box further away drops into its own gutter,
  rises to a band above row 0 and crosses there;
* **the order of the boxes** — spec order (:func:`root_layout.order_sub_sheets`)
  unless another order of the authored sheets draws fewer wire segments, e.g.
  it makes two sheets that share a net neighbours (at most six sheets are
  searched; pages of one authored sheet stay together);
* **the order of pins and lanes** — pins keep one order per row and lanes one
  order per gutter; those orders are swapped while that removes a crossing.

No two nets can touch: a net's horizontal runs sit on its own pin rows and its
own band lane, its vertical runs on its own lane of each gutter, and every wire
end is on one of those — so another net can only cross it at right angles, away
from any end, which KiCad does not join. :func:`crossings` counts what is left.

Pure geometry on plain dicts; ``hierarchy.py`` writes the S-expressions.
"""
from __future__ import annotations

from itertools import pairwise, permutations

from .constants import PLACEMENT_GRID, WIRE_GRID
from .geometry import snap
from .root_layout import LANE_PITCH, ROW_GAP, plan_root_layout, split_page_suffix

Point = tuple[float, float]
Segment = tuple[Point, Point]

#: One row holds up to this many sheets when the root has hierarchical nets.
SINGLE_ROW_MAX = 4
#: Box orders are searched up to this many authored sheets (6! = 720 plans).
ORDER_SEARCH_MAX = 6
#: Layouts scored while pin / lane orders are swapped.
SWAP_BUDGET = 2000
#: Sheet pins of one box edge sit this far apart — room for a net's name flag
#: (:func:`place_flags`) between two wires.
PIN_PITCH = 4 * WIRE_GRID
FLAG_HEIGHT = 2 * WIRE_GRID
FLAG_DROP = 2 * WIRE_GRID


def _pt(x: float, y: float) -> Point:
    """Wire ends are compared exactly, so every one is rounded the same way."""
    return (round(x, 4), round(y, 4))


def hier_columns(n: int) -> int:
    """One row for up to :data:`SINGLE_ROW_MAX` sheets, three columns beyond."""
    return n if n <= SINGLE_ROW_MAX else 3


def _nets_of(boxes: list[dict]) -> list[str]:
    return sorted({name for b in boxes for (name, _shape) in b.get("pins", [])})


def _topology(boxes: list[dict], ncols: int) -> dict[str, dict]:
    """Per net: its trunk gutter and, per box, the pin side and the gutter the
    pin opens on. Gutter ``g`` lies between columns ``g - 1`` and ``g``."""
    out: dict[str, dict] = {}
    for net in _nets_of(boxes):
        members = [b for b in boxes if any(n == net for (n, _s) in b.get("pins", []))]
        best = None
        for g in range(1, max(ncols, 2)):
            ends = []
            for b in members:
                side = "right" if b["col"] < g else "left"
                ends.append((b["name"], side, b["col"] + 1 if side == "right" else b["col"]))
            detours = sum(1 for (_n, _s, ga) in ends if ga != g)
            reach = sum(abs(ga - g) for (_n, _s, ga) in ends)
            key = (detours, reach, g)
            if best is None or key < best[0]:
                best = (key, g, ends)
        _key, g, ends = best
        band = any(ga != g for (_n, _s, ga) in ends)
        # A net whose boxes all sit in one row beside the trunk gutter is a
        # straight wire: it runs through the gutter and takes no lane of it.
        out[net] = {"trunk": g, "ends": {name: (side, ga) for (name, side, ga) in ends},
                    "band": band,
                    "straight": not band and len({b["row"] for b in members}) == 1}
    return out


def _initial_orders(boxes: list[dict], topo: dict[str, dict], ncols: int) -> dict:
    rows = sorted({b["row"] for b in boxes})
    slots = {r: sorted({n for b in boxes if b["row"] == r for (n, _s) in b.get("pins", [])})
             for r in rows}
    lanes = {g: sorted(n for n, t in topo.items() if not t["straight"]
                       and (g == t["trunk"] or any(ga == g for (_s, ga) in t["ends"].values())))
             for g in range(1, max(ncols, 2))}
    return {"slots": slots, "lanes": lanes, "band": sorted(n for n, t in topo.items() if t["band"])}


def pin_point(box: dict, side: str, slot: int) -> Point:
    """Where the ``slot``-th pin of ``box`` sits on its left or right edge."""
    x = box["at"][0] + (box["box_w"] if side == "right" else 0.0)
    return _pt(x, snap(box["at"][1] + PLACEMENT_GRID + slot * PIN_PITCH, WIRE_GRID))


def row_height(slots: int) -> float:
    """Box height that holds ``slots`` pins at :data:`PIN_PITCH`."""
    return snap(max(25.4, 2 * PLACEMENT_GRID + slots * PIN_PITCH), WIRE_GRID)


def _raw_segments(layout: dict, topo: dict[str, dict], orders: dict, net: str) -> list[Segment]:
    t = topo[net]

    def lane_x(g: int) -> float:
        lane = 0 if t["straight"] else orders["lanes"][g].index(net)
        return snap(layout["col_right"][g - 1] + LANE_PITCH * (1 + lane), WIRE_GRID)

    trunk_x = lane_x(t["trunk"])
    band_y = (snap(layout["bus_y0"] + LANE_PITCH * orders["band"].index(net), WIRE_GRID)
              if t["band"] else None)
    segs: list[Segment] = []
    attach: list[float] = []
    for b in layout["boxes"]:
        if b["name"] not in t["ends"]:
            continue
        side, ga = t["ends"][b["name"]]
        pin = pin_point(b, side, orders["slots"][b["row"]].index(net))
        if ga == t["trunk"]:
            segs.append((pin, _pt(trunk_x, pin[1])))
            attach.append(pin[1])
            continue
        x = lane_x(ga)
        segs += [(pin, _pt(x, pin[1])), (_pt(x, pin[1]), _pt(x, band_y)),
                 (_pt(x, band_y), _pt(trunk_x, band_y))]
        attach.append(band_y)
    if min(attach) != max(attach):
        segs.append((_pt(trunk_x, min(attach)), _pt(trunk_x, max(attach))))
    return segs


def _on(p: Point, seg: Segment) -> bool:
    """``p`` strictly inside the axis-aligned ``seg``."""
    (x1, y1), (x2, y2) = seg
    if x1 == x2:
        return p[0] == x1 and min(y1, y2) < p[1] < max(y1, y2)
    return p[1] == y1 and min(x1, x2) < p[0] < max(x1, x2)


def tidy(segs: list[Segment]) -> tuple[list[Segment], list[Point]]:
    """One net's wires as KiCad wants them: cut wherever another of its wires
    ends on them (an uncut T is not a connection), the collinear pieces of a
    plain run joined back, and a junction where three or more pieces meet."""
    ends = {p for s in segs for p in s}
    pieces: set[frozenset] = set()
    for s in segs:
        cuts = sorted({*s, *(p for p in ends if _on(p, s))})
        pieces |= {frozenset((a, b)) for a, b in pairwise(cuts) if a != b}
    merged = True
    while merged:
        merged = False
        at: dict[Point, list[frozenset]] = {}
        for piece in pieces:
            for p in piece:
                at.setdefault(p, []).append(piece)
        for p, pair in sorted(at.items()):
            if len(pair) != 2:
                continue
            (a,), (b,) = (tuple(q for q in piece if q != p) for piece in pair)
            if a[0] == p[0] == b[0] or a[1] == p[1] == b[1]:
                pieces -= set(pair)
                pieces.add(frozenset((a, b)))
                merged = True
                break
    degree: dict[Point, int] = {}
    for piece in pieces:
        for p in piece:
            degree[p] = degree.get(p, 0) + 1
    out = sorted(tuple(sorted(piece)) for piece in pieces)
    return out, sorted(p for p, d in degree.items() if d >= 3)


def crossings(wires: dict[str, list[Segment]]) -> list[dict]:
    """Every point where a wire of one net crosses a wire of another."""
    flat = [(net, s) for net, segs in sorted(wires.items()) for s in segs]
    found = []
    for i, (na, a) in enumerate(flat):
        for nb, b in flat[i + 1:]:
            if na == nb or (a[0][0] == a[1][0]) == (b[0][0] == b[1][0]):
                continue
            v, h = (a, b) if a[0][0] == a[1][0] else (b, a)
            p = (v[0][0], h[0][1])
            if (min(h[0][0], h[1][0]) <= p[0] <= max(h[0][0], h[1][0])
                    and min(v[0][1], v[1][1]) <= p[1] <= max(v[0][1], v[1][1])):
                found.append({"at": p, "nets": sorted((na, nb))})
    return found


def _route(layout: dict, topo: dict[str, dict], orders: dict) -> dict:
    wires, junctions = {}, {}
    for net in topo:
        wires[net], junctions[net] = tidy(_raw_segments(layout, topo, orders, net))
    return {"wires": wires, "junctions": junctions, "crossings": crossings(wires)}


def _swap_orders(layout: dict, topo: dict[str, dict], orders: dict) -> tuple[dict, dict]:
    """Swap neighbours in (or reverse) one pin or lane order at a time while
    that lowers the crossing count; deterministic, at most :data:`SWAP_BUDGET`
    layouts."""
    best = _route(layout, topo, orders)
    spent = 1
    improved = True
    while improved and best["crossings"] and spent < SWAP_BUDGET:
        improved = False
        keys = ([("slots", r) for r in sorted(orders["slots"])]
                + [("lanes", g) for g in sorted(orders["lanes"])] + [("band", None)])
        for kind, key in keys:
            seq = orders[kind] if key is None else orders[kind][key]
            tries = [list(reversed(seq))] + [
                [*seq[:i], seq[i + 1], seq[i], *seq[i + 2:]] for i in range(len(seq) - 1)]
            for cand in tries:
                if cand == seq or spent >= SWAP_BUDGET:
                    continue
                trial = {**orders, kind: cand if key is None else {**orders[kind], key: cand}}
                got = _route(layout, topo, trial)
                spent += 1
                if len(got["crossings"]) < len(best["crossings"]):
                    orders, best, seq, improved = trial, got, cand, True
    return orders, best


def _plan_one(ordered: list[dict], *, swap: bool, flag_room: float = 0.0,
              row_gap: float = ROW_GAP) -> dict:
    ncols = hier_columns(len(ordered))
    grid = [{**sub, "col": i % ncols, "row": i // ncols} for i, sub in enumerate(ordered)]
    topo = _topology(grid, ncols)
    orders = _initial_orders(grid, topo, ncols)
    layout = plan_root_layout(
        ordered, lane_count=max((len(v) for v in orders["lanes"].values()), default=0),
        columns=ncols, band_lanes=len(orders["band"]), gutter_extra=flag_room,
        row_gap=row_gap,
        row_heights={r: row_height(len(nets)) for r, nets in orders["slots"].items()})
    if swap:
        orders, routed = _swap_orders(layout, topo, orders)
    else:
        routed = _route(layout, topo, orders)
    pins = {
        b["name"]: {net: (topo[net]["ends"][b["name"]][0],
                          pin_point(b, topo[net]["ends"][b["name"]][0],
                                    orders["slots"][b["row"]].index(net)))
                    for (net, _shape) in b.get("pins", [])}
        for b in layout["boxes"]}
    return {"layout": layout, "pins": pins, **routed}


def _order_candidates(ordered: list[dict]):
    """``ordered`` first, then every other order of its authored sheets (the
    ``_pN`` pages of one sheet move as a block), in the order
    ``itertools.permutations`` gives — nearest the original first."""
    groups: dict[str, list[dict]] = {}
    for sub in ordered:
        groups.setdefault(split_page_suffix(sub["name"])[0], []).append(sub)
    blocks = list(groups.values())
    if len(blocks) > ORDER_SEARCH_MAX:
        yield ordered
        return
    for perm in permutations(blocks):
        yield [sub for block in perm for sub in block]


def plan_root_wires(ordered: list[dict], *, flags: bool = False,
                    row_gap: float = ROW_GAP) -> dict:
    """Plan the root for sub-sheets that carry hierarchical pins.

    ``ordered`` is :func:`root_layout.order_sub_sheets`'s list; ``flags`` asks
    for a name flag per net (:func:`place_flags`) and widens the gutters to
    hold one; ``row_gap`` as in ``plan_root_layout``. Returns ``{"layout",
    "pins", "wires", "junctions", "crossings",
    "reordered", "flags"}``:
    ``layout`` as :func:`root_layout.plan_root_layout` returns it (its boxes
    in the order drawn), ``pins[sheet][net] = (side, (x, y))``,
    ``wires[net]`` the net's segments, ``junctions[net]`` its junction points,
    ``crossings`` what :func:`crossings` finds, ``reordered`` whether the
    boxes left spec order to draw fewer wire segments, and ``flags[net]`` the
    flag's ``{"at", "hung"}`` (empty without ``flags``).
    """
    room = (max(flag_length(n) for n in _nets_of(ordered)) + LANE_PITCH) if flags else 0.0
    best_cost, best_order = None, ordered
    for cand in _order_candidates(ordered):
        plan = _plan_one(cand, swap=False, flag_room=room, row_gap=row_gap)
        cost = sum(len(segs) for segs in plan["wires"].values())
        if best_cost is None or cost < best_cost:
            best_cost, best_order = cost, cand
    plan = _plan_one(best_order, swap=True, flag_room=room, row_gap=row_gap)
    plan["reordered"] = [b["name"] for b in best_order] != [b["name"] for b in ordered]
    plan["flags"] = place_flags(plan) if flags else {}
    return plan


def flag_length(text: str) -> float:
    """Drawn length of a global label reading ``text``, on the generous side
    (KiCad's stroke font advances about 0.9 of the 1.27 mm size, plus the two
    pointed ends)."""
    return snap(len(text) * 1.27 + 3 * WIRE_GRID, WIRE_GRID)


def _clear(rect: tuple[float, float, float, float], plan: dict, host: Segment) -> bool:
    """No wire (bar ``host``), junction-free or not, and no sheet box inside
    or on the edge of ``rect``."""
    x1, y1, x2, y2 = rect
    for segs in plan["wires"].values():
        for seg in segs:
            if seg == host:
                continue
            (ax, ay), (bx, by) = seg
            if (min(ax, bx) <= x2 and max(ax, bx) >= x1
                    and min(ay, by) <= y2 and max(ay, by) >= y1):
                return False
    for b in plan["layout"]["boxes"]:
        bx, by = b["at"]
        if bx <= x2 and bx + b["box_w"] >= x1 and by <= y2 and by + b["box_h"] >= y1:
            return False
    return True


def place_flags(plan: dict) -> dict[str, dict]:
    """Hang each net's name flag under (else over) one of its horizontal wires.

    The flag is the one global label that makes KiCad call the net by its bare
    name (SR-1997). It used to sit ON the first sheet pin, over the wire. Here
    it hangs :data:`FLAG_DROP` below the wire on a stub of its own, in the
    space the pin pitch leaves between two wires, where neither a wire nor a
    box is in its way: ``{"at": (x, y), "hung": True}`` and the stub joins
    ``plan["wires"][net]``. A net with no such place keeps the old spot, the
    left end of its longest horizontal wire (``"hung": False``).
    """
    out: dict[str, dict] = {}
    taken: list[tuple[float, float, float, float]] = []
    for net in sorted(plan["wires"]):
        segs = plan["wires"][net]
        length = flag_length(net)
        spot = None
        horizontals = sorted((s for s in segs if s[0][1] == s[1][1]),
                             key=lambda s: (-abs(s[1][0] - s[0][0]), s[0][1], s[0][0]))
        for host in horizontals:
            (x1, y), (x2, _y) = sorted(host)
            tries = [(snap(x1 + k * LANE_PITCH, WIRE_GRID), drop)
                     for drop in (FLAG_DROP, -FLAG_DROP)
                     for k in range(1, int((x2 - x1 - length) / LANE_PITCH) + 1)]
            for x, drop in tries:
                if x + length + WIRE_GRID > x2:
                    continue
                ys = sorted((y + drop / 4, y + drop + (FLAG_HEIGHT / 2 if drop > 0
                                                       else -FLAG_HEIGHT / 2)))
                rect = (x - WIRE_GRID / 2, ys[0], x + length, ys[1])
                if _clear(rect, plan, host) and not any(
                        r[0] <= rect[2] and r[2] >= rect[0] and r[1] <= rect[3] and r[3] >= rect[1]
                        for r in taken):
                    spot = (x, y, drop)
                    taken.append(rect)
                    break
            if spot:
                break
        if spot is None:
            out[net] = {"at": root_label_anchor(segs), "hung": False}
            continue
        x, y, drop = spot
        stub = (_pt(x, y), _pt(x, y + drop))
        plan["wires"][net], plan["junctions"][net] = tidy([*segs, stub])
        out[net] = {"at": stub[1], "hung": True}
    return out


def root_label_anchor(segments: list[Segment]) -> Point:
    """Where a net's one root label hangs: the left end of its longest
    horizontal wire (ties: the topmost, then the leftmost)."""
    def key(seg: Segment):
        (x1, y1), (x2, y2) = seg
        return (y1 != y2, -abs(x2 - x1), y1, min(x1, x2))
    (x1, y1), (x2, _y2) = min(segments, key=key)
    return (min(x1, x2), y1)
