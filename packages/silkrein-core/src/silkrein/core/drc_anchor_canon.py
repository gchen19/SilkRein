"""Canonical anchors for kicad-cli's ``unconnected_items`` (SR-2692).

kicad-cli 10 reports the same opens on the same bytes from run to run, but it
names a DIFFERENT pair of endpoint items for some of them (``C23 pad 1 <-> R13
pad 1`` in one run, ``C23 pad 1 <-> Track [Net-(U4-EN)]`` in the next), and in
a different order. KRT's plane-finalize oracle routes exactly the endpoints it
is handed, so its copper forks on that noise (SR-2512 / SR-2478 "source B").

This module takes the report and the board it was graded on (the refilled one:
``--refill-zones --save-board``) and rewrites every open it can place as:

* ``(net, cluster A, cluster B)`` — each reported item is found by its uuid (a
  zone item by uuid + layer + position, since one zone has many fill islands)
  and mapped to its copper cluster through our own connectivity: pads, tracks,
  arcs, vias and the stored zone fills, union-found per net;
* the NEAREST anchor pair between the two clusters (pad centres, via centres,
  track endpoints; a fill-only cluster anchors on its nearest fill vertex), ties
  broken by a fixed key, with a description in kicad-cli's own wording.

The verdict is untouched: the number of entries, their nets and which clusters
they join all stay KiCad's. Only the anchor KiCad happened to pick inside a
cluster is replaced. An entry we cannot place (an item we cannot find, both
sides in one cluster by our model — we would be overruling KiCad — or both sides
bare fill) is kept as KiCad wrote it, and counted in ``stats["raw"]`` with the
reason — except for two things that are KiCad's run-dependent picks, not its
verdict (SR-2983): its two sides go in a fixed order, and a zone side whose layer
has all its fill islands in one cluster is named by that cluster's first such
zone layer in stack order (kicad-cli puts a zone sub-item at its outline's first
corner, so it names a zone layer, never an island; solar's GND opens named
In1.Cu in one refill and In2.Cu in the next). The entries are then put in one
canonical order.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

from . import sexpr
from .copper_raster import rot
from .pad_copper import PadCopper, copper_box, is_custom_pad, pad_node_copper

#: Description of a pair entry, as kicad-cli writes it.
PAIR_DESCRIPTION = "Missing connection between items"
#: Report key that carries this module's counts.
STATS_KEY = "kicad_mcp_anchor_canon"

_EPS = 1e-3          # mm: contact tolerance on top of an item's own extent
_NET_RE = re.compile(r"\[(.*)\]")
_LAYER_RE = re.compile(r"\bon ([A-Za-z0-9_.]+\.Cu)\b(?!\s*-)")


@dataclass
class Item:
    """One copper item of the board, as the connectivity sees it."""
    kind: str                       # pad | via | track | zone
    net: str
    layers: tuple[str, ...]
    uuid: str
    desc: str = ""
    # pad: centre, size, rotation, shape; via: centre + radius;
    # track: polyline + half width; zone: fill polygon (N, 2)
    cx: float = 0.0
    cy: float = 0.0
    w: float = 0.0
    h: float = 0.0
    angle: float = 0.0
    shape: str = "rect"
    radius: float = 0.0
    pts: list = field(default_factory=list)
    poly: Any = None
    bbox: tuple = (0.0, 0.0, 0.0, 0.0)
    #: a ``custom`` pad's copper (#311): ``(cx, cy)`` stays its ratsnest anchor
    #: (the pad's position) and connectivity reads this shape instead of the
    #: few-µm anchor rectangle
    copper: PadCopper | None = None

    def anchors(self) -> list[tuple[float, float]]:
        """The points a ratsnest line may start from on this item."""
        if self.kind in ("pad", "via"):
            return [(self.cx, self.cy)]
        if self.kind == "track":
            return [self.pts[0], self.pts[-1]]
        return []


# -- reading the board ---------------------------------------------------------

def _s(x: Any) -> str:
    return x.value() if hasattr(x, "value") else str(x)


def _num(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _xy(node: list | None) -> tuple[float, float] | None:
    if node is None or len(node) < 3:
        return None
    return _num(node[1]), _num(node[2])


def _uuid(node: list) -> str:
    return _s(sexpr.value_of(node, "uuid", "") or sexpr.value_of(node, "tstamp", ""))


def _copper_layers(doc: list) -> list[str]:
    return [_s(layer[1]) for layer in (sexpr.first(doc, "layers") or [])[1:]
            if isinstance(layer, list) and len(layer) >= 3 and
            _s(layer[2]) in ("signal", "power", "mixed", "jumper")]


def _net_table(doc: list) -> dict[int, str]:
    table = {}
    for node in doc:
        if sexpr.tag_of(node) == "net" and len(node) >= 3:
            table[int(_num(node[1]))] = _s(node[2])
    return table


def _net_of(node: list, table: dict[int, str]) -> str:
    n = sexpr.first(node, "net")
    if n is None or len(n) < 2:
        return ""
    if len(n) >= 3 or isinstance(n[1], str) or hasattr(n[1], "value"):
        return _s(n[-1])
    return table.get(int(_num(n[1])), "")


def _expand(names: list[str], copper: list[str]) -> tuple[str, ...]:
    out: list[str] = []
    for name in names:
        if name in ("*.Cu", "F&B.Cu"):
            pick = copper if name == "*.Cu" else [c for c in copper if c in ("F.Cu", "B.Cu")]
            out.extend(c for c in pick if c not in out)
        elif name in copper and name not in out:
            out.append(name)
    return tuple(out)


def _layer_names(node: list) -> list[str]:
    lay = sexpr.first(node, "layers")
    if lay is not None:
        return [_s(x) for x in lay[1:]]
    one = sexpr.value_of(node, "layer")
    return [_s(one)] if one is not None else []


def _track(node: list, table) -> Item | None:
    a, b = _xy(sexpr.first(node, "start")), _xy(sexpr.first(node, "end"))
    width = _num(sexpr.value_of(node, "width", 0.0))
    if not (a and b):
        return None
    pts = [a, b]
    if sexpr.tag_of(node) == "arc":
        m = _xy(sexpr.first(node, "mid"))
        if m:
            pts = [a, m, b]
    layer = _s(sexpr.value_of(node, "layer", ""))
    net = _net_of(node, table)
    length = sum(math.dist(p, q) for p, q in pairwise(pts))
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    hw = width / 2.0
    return Item("track", net, (layer,), _uuid(node),
                desc=f"Track [{net}] on {layer}, length {length:.4f} mm",
                radius=hw, pts=pts,
                bbox=(min(xs) - hw, min(ys) - hw, max(xs) + hw, max(ys) + hw))


def _via(node: list, table, copper: list[str]) -> Item | None:
    at = _xy(sexpr.first(node, "at"))
    span = [_s(x) for x in (sexpr.first(node, "layers") or [])[1:]]
    idx = [copper.index(n) for n in span if n in copper]
    if at is None or len(idx) < 2:
        return None
    layers = tuple(copper[min(idx):max(idx) + 1])
    r = _num(sexpr.value_of(node, "size", 0.0)) / 2.0
    net = _net_of(node, table)
    return Item("via", net, layers, _uuid(node),
                desc=f"Via [{net}] on {layers[0]} - {layers[-1]}",
                cx=at[0], cy=at[1], radius=r,
                bbox=(at[0] - r, at[1] - r, at[0] + r, at[1] + r))


def _reference(fp: list) -> str:
    for p in fp:
        if sexpr.tag_of(p) == "property" and len(p) >= 3 and _s(p[1]) == "Reference":
            return _s(p[2])
    for t in fp:                               # pre-KiCad-8 boards
        if sexpr.tag_of(t) == "fp_text" and len(t) >= 3 and _s(t[1]) == "reference":
            return _s(t[2])
    return ""


def _pad(node: list, fp_at, ref: str, table, copper: list[str]) -> Item | None:
    if len(node) < 4:
        return None
    layers = _expand(_layer_names(node), copper)
    net = _net_of(node, table)
    if not layers or not net:
        return None
    fx, fy, frot = fp_at
    at = sexpr.first(node, "at")
    px, py = _num(at[1]), _num(at[2])
    prot = _num(at[3]) if len(at) > 3 else 0.0
    ox, oy = rot(px, py, -frot)
    cx, cy = fx + ox, fy + oy
    drill = sexpr.first(node, "drill")
    off = _xy(sexpr.first(drill, "offset")) if drill is not None else None
    if off:
        du, dv = rot(off[0], off[1], -prot)
        cx, cy = cx + du, cy + dv
    size = sexpr.first(node, "size")
    w = _num(size[1]) if size is not None and len(size) > 1 else 0.0
    h = _num(size[2]) if size is not None and len(size) > 2 else w
    num, ptype = _s(node[1]), _s(node[2])
    if ptype == "smd" or ptype == "connect":
        desc = f"Pad {num} [{net}] of {ref} on {layers[0]}"
    else:
        desc = f"{'NPTH' if ptype == 'np_thru_hole' else 'PTH'} pad {num} [{net}] of {ref}"
    r = math.hypot(w, h) / 2.0
    bbox = (cx - r, cy - r, cx + r, cy + r)
    copper = pad_node_copper(fp_at, node) if is_custom_pad(node) else None
    if copper is not None:
        x0, y0, x1, y1 = copper_box(copper).aabb()
        bbox = (min(x0, bbox[0]), min(y0, bbox[1]), max(x1, bbox[2]), max(y1, bbox[3]))
    return Item("pad", net, layers, _uuid(node), desc=desc, cx=cx, cy=cy, w=w, h=h,
                angle=prot, shape=_s(node[3]), radius=r, bbox=bbox, copper=copper)


def _zone_polys(node: list, table, copper: list[str]) -> list[Item]:
    if sexpr.first(node, "keepout") is not None:
        return []
    net = _net_of(node, table) or _s(sexpr.value_of(node, "net_name", "") or "")
    if not net:
        return []
    zlayers = _expand(_layer_names(node), copper)
    prio = int(_num(sexpr.value_of(node, "priority", 0)))
    corner = _outline_corner(node)
    out = []
    for fp in node:
        if sexpr.tag_of(fp) != "filled_polygon":
            continue
        layer = _s(sexpr.value_of(fp, "layer", zlayers[0] if zlayers else ""))
        ptsn = sexpr.first(fp, "pts")
        pts = [(_num(p[1]), _num(p[2])) for p in (ptsn or [])[1:]
               if sexpr.tag_of(p) == "xy"]
        if len(pts) < 3 or layer not in copper:
            continue
        poly = np.asarray(pts, dtype=float)
        out.append(Item("zone", net, (layer,), _uuid(node),
                        desc=f"Zone [{net}] on {layer}, priority {prio}", poly=poly,
                        cx=corner[0], cy=corner[1],
                        bbox=(*poly.min(axis=0), *poly.max(axis=0))))
    return out


def _outline_corner(node: list) -> tuple[float, float]:
    """The zone outline's first vertex: where kicad-cli puts a zone sub-item's
    ``pos`` (``ZONE::GetPosition``), whichever fill island it means (SR-2983)."""
    pts = sexpr.first(sexpr.first(node, "polygon") or [], "pts") or []
    for p in pts[1:]:
        if sexpr.tag_of(p) == "xy":
            return _num(p[1]), _num(p[2])
    return 0.0, 0.0


def read_items(pcb: Path | str) -> list[Item]:
    """Every copper item of ``pcb`` that carries a net."""
    doc = sexpr.load(pcb)
    copper = _copper_layers(doc)
    table = _net_table(doc)
    items: list[Item] = []
    for node in doc:
        tag = sexpr.tag_of(node)
        it = None
        if tag in ("segment", "arc"):
            it = _track(node, table)
        elif tag == "via":
            it = _via(node, table, copper)
        elif tag == "zone":
            items.extend(_zone_polys(node, table, copper))
        elif tag == "footprint":
            at = sexpr.first(node, "at")
            fp_at = (_num(at[1]), _num(at[2]), _num(at[3]) if len(at) > 3 else 0.0)
            ref = _reference(node)
            for child in node:
                if sexpr.tag_of(child) == "pad":
                    p = _pad(child, fp_at, ref, table, copper)
                    if p is not None:
                        items.append(p)
        if it is not None and it.net:
            items.append(it)
    return items


# -- geometry ------------------------------------------------------------------

def _in_pad(pad: Item, xs: np.ndarray, ys: np.ndarray, tol: float = _EPS) -> np.ndarray:
    """Mask of points inside ``pad``'s shape (``tol`` grown); a custom pad's
    shape is its copper, anchor ∪ primitives (#311)."""
    if pad.copper is not None:
        return np.array([pad.copper.distance(float(x), float(y)) <= tol
                         for x, y in zip(np.ravel(xs), np.ravel(ys), strict=True)],
                        dtype=bool).reshape(np.shape(xs))
    a = math.radians(pad.angle)
    c, s = math.cos(a), math.sin(a)
    dx, dy = xs - pad.cx, ys - pad.cy
    # inverse of rot(u, v, -angle): local = rot(d, +angle)
    u = dx * c - dy * s
    v = dx * s + dy * c
    hw, hh = pad.w / 2.0, pad.h / 2.0
    if pad.shape == "circle":
        return np.hypot(u, v) <= hw + tol
    if pad.shape == "oval":
        half, rad = abs(hw - hh), min(hw, hh)
        if hw >= hh:
            return np.hypot(np.maximum(np.abs(u) - half, 0.0), v) <= rad + tol
        return np.hypot(u, np.maximum(np.abs(v) - half, 0.0)) <= rad + tol
    return (np.abs(u) <= hw + tol) & (np.abs(v) <= hh + tol)


def _seg_dist(xs: np.ndarray, ys: np.ndarray, pts: list) -> np.ndarray:
    """Distance of each point to the polyline ``pts``."""
    best = np.full(xs.shape, np.inf)
    for (x1, y1), (x2, y2) in pairwise(pts):
        dx, dy = x2 - x1, y2 - y1
        L2 = dx * dx + dy * dy
        t = np.zeros(xs.shape) if L2 == 0 else \
            np.clip(((xs - x1) * dx + (ys - y1) * dy) / L2, 0.0, 1.0)
        best = np.minimum(best, np.hypot(xs - (x1 + t * dx), ys - (y1 + t * dy)))
    return best


def _pip(poly: np.ndarray, x: float, y: float) -> bool:
    """Even-odd point-in-polygon on a (fractured) KiCad fill outline."""
    xi, yi = poly[:, 0], poly[:, 1]
    xj, yj = np.roll(xi, 1), np.roll(yi, 1)
    cross = (yi > y) != (yj > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        xint = (xj - xi) * (y - yi) / (yj - yi) + xi
    return bool(np.count_nonzero(cross & (x < xint)) % 2)


def _bbox_hit(a: tuple, b: tuple, grow: float = _EPS) -> bool:
    return not (a[2] + grow < b[0] or b[2] + grow < a[0] or
                a[3] + grow < b[1] or b[3] + grow < a[1])


def _touch(a: Item, b: Item) -> bool:
    """Do two items of one net share copper on a common layer?"""
    if not set(a.layers) & set(b.layers) or not _bbox_hit(a.bbox, b.bbox):
        return False
    if a.kind > b.kind:                       # pad < track < via < zone
        a, b = b, a
    if b.kind == "zone":
        return _touch_zone(a, b)
    if a.kind == "track":
        return _touch_track(a, b)
    if a.kind == "pad":
        return _touch_pad(a, b)
    return False                              # via-via


def _touch_track(a: Item, b: Item) -> bool:
    """Track ``a`` against a track or via ``b``."""
    ends = np.asarray(a.anchors())
    if b.kind == "track":
        ends_b = np.asarray(b.anchors())
        return bool((_seg_dist(ends[:, 0], ends[:, 1], b.pts) <= b.radius + _EPS).any() or
                    (_seg_dist(ends_b[:, 0], ends_b[:, 1], a.pts) <= a.radius + _EPS).any())
    return bool((np.hypot(ends[:, 0] - b.cx, ends[:, 1] - b.cy) <= b.radius + _EPS).any())


def _touch_pad(a: Item, b: Item) -> bool:
    """Pad ``a`` against a pad, track or via ``b``."""
    if b.kind == "pad":                       # stacked / overlapping pads (USB-C A1+B12)
        return bool(_in_pad(a, np.array([b.cx]), np.array([b.cy])).any() or
                    _in_pad(b, np.array([a.cx]), np.array([a.cy])).any())
    if b.kind == "track":
        ends = np.asarray(b.anchors())
        return bool(_in_pad(a, ends[:, 0], ends[:, 1]).any())
    return bool(_in_pad(a, np.array([b.cx]), np.array([b.cy])).any())


def _touch_zone(a: Item, z: Item) -> bool:
    """``a`` (pad / track / via) against one fill polygon ``z``."""
    if a.kind == "zone":
        return False
    for x, y in a.anchors():
        if _pip(z.poly, x, y):
            return True
    V = z.poly
    m = ((V[:, 0] >= a.bbox[0] - _EPS) & (V[:, 0] <= a.bbox[2] + _EPS) &
         (V[:, 1] >= a.bbox[1] - _EPS) & (V[:, 1] <= a.bbox[3] + _EPS))
    if not m.any():
        return False
    xs, ys = V[m, 0], V[m, 1]
    if a.kind == "pad":                       # a thermal spoke ends inside the pad
        return bool(_in_pad(a, xs, ys).any())
    if a.kind == "via":
        return bool((np.hypot(xs - a.cx, ys - a.cy) <= a.radius + _EPS).any())
    return bool((_seg_dist(xs, ys, a.pts) <= a.radius + _EPS).any())


# -- clusters ------------------------------------------------------------------

def clusters(items: list[Item]) -> list[int]:
    """Cluster id per item (index of its union-find root)."""
    parent = list(range(len(items)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_net: dict[str, list[int]] = {}
    for i, it in enumerate(items):
        by_net.setdefault(it.net, []).append(i)
    for idx in by_net.values():
        for k, i in enumerate(idx):
            for j in idx[k + 1:]:
                if find(i) != find(j) and _touch(items[i], items[j]):
                    parent[find(i)] = find(j)
    return [find(i) for i in range(len(items))]


# -- canonicalisation ----------------------------------------------------------

def _locate(rep: dict, items: list[Item], by_uuid: dict[str, list[int]]) -> int | None:
    """Index of the board item a report sub-item names, or ``None``."""
    cand = by_uuid.get(rep.get("uuid", ""), [])
    if len(cand) == 1:
        return cand[0]
    if not cand:
        return None
    pos = rep.get("pos") or {}
    x, y = _num(pos.get("x")), _num(pos.get("y"))
    lm = _LAYER_RE.search(rep.get("description", ""))
    zones = [i for i in cand if items[i].kind == "zone" and
             (lm is None or items[i].layers[0] == lm.group(1))] or cand
    inside = [i for i in zones if items[i].poly is not None and _pip(items[i].poly, x, y)]
    if len(inside) == 1:
        return inside[0]
    pool = inside or zones

    def dist(i: int) -> float:
        p = items[i].poly
        return float(np.hypot(p[:, 0] - x, p[:, 1] - y).min()) if p is not None else math.inf
    return min(pool, key=lambda i: (dist(i), i))


def _anchor_table(members: list[int], items: list[Item]) -> list[tuple]:
    """``(x, y, desc, item)`` per anchor point of a cluster, in a fixed order."""
    out = []
    for i in members:
        for x, y in items[i].anchors():
            out.append((round(x, 6), round(y, 6), items[i].desc, i))
    return sorted(set(out))


def _nearest_vertex(members: list[int], items: list[Item], x: float, y: float) -> tuple:
    best = None
    for i in members:
        p = items[i].poly
        d = np.hypot(p[:, 0] - x, p[:, 1] - y)
        k = int(d.argmin())
        key = (round(float(d[k]), 6), round(float(p[k, 0]), 6), round(float(p[k, 1]), 6),
               items[i].desc)
        if best is None or key < best[0]:
            best = (key, (key[1], key[2], items[i].desc, i))
    return best[1]


def _nearest_pair(A: list[tuple], B: list[tuple]) -> tuple[tuple, tuple]:
    a = np.asarray([(t[0], t[1]) for t in A])
    b = np.asarray([(t[0], t[1]) for t in B])
    d = np.round(np.hypot(a[:, None, 0] - b[None, :, 0], a[:, None, 1] - b[None, :, 1]), 6)
    ia, ib = np.nonzero(d == d.min())
    best = min(zip(ia.tolist(), ib.tolist(), strict=True), key=lambda k: (A[k[0]], B[k[1]]))
    return A[best[0]], B[best[1]]


def _canon_pair(ra: int, rb: int, members: dict[int, list[int]], items: list[Item]):
    """Canonical ``(anchor_a, anchor_b)`` between clusters, or ``None`` (both bare fill)."""
    A, B = _anchor_table(members[ra], items), _anchor_table(members[rb], items)
    if A and B:
        return _nearest_pair(A, B)
    if not A and not B:
        return None
    if not A:
        b = min(B)
        return _nearest_vertex(members[ra], items, b[0], b[1]), b
    a = min(A)
    return a, _nearest_vertex(members[rb], items, a[0], a[1])


def _sub_item(anchor: tuple, items: list[Item]) -> dict:
    x, y, desc, i = anchor
    return {"description": desc, "pos": {"x": x, "y": y}, "uuid": items[i].uuid}


def _item_key(it: dict) -> tuple:
    pos = it.get("pos") or {}
    return (round(_num(pos.get("x")), 6), round(_num(pos.get("y")), 6),
            it.get("description", ""), it.get("uuid", ""))


def _entry_key(entry: dict) -> tuple:
    subs = entry.get("items") or []
    net = ""
    for it in subs:
        m = _NET_RE.search(it.get("description", ""))
        if m:
            net = m.group(1)
            break
    return (net, tuple(_item_key(it) for it in subs), entry.get("description", ""))


def _entry_roots(entry: dict, items, roots, by_uuid) -> tuple[tuple[int, int] | None, str | None]:
    """``((root_a, root_b), None)`` for a pair we can place, else ``(None, reason)``."""
    subs = entry.get("items") or []
    if len(subs) != 2:
        return None, "not_a_pair"
    ia, ib = (_locate(s, items, by_uuid) for s in subs)
    if ia is None or ib is None:
        return None, "item_not_found"
    if roots[ia] == roots[ib]:
        return None, "same_cluster_in_our_model"
    return (roots[ia], roots[ib]), None


def _pair_weight(pair) -> tuple:
    (ax, ay, *_), (bx, by, *_) = pair
    return (round(math.hypot(ax - bx, ay - by), 6), pair[0][:3], pair[1][:3])


def _spanning_pairs(verts: list[int], members, items, roots) -> list | None:
    """Kruskal over every cluster pair of one joined group: the canonical joins.

    ``None`` when bare-fill-only pairs leave the group unspannable."""
    cand = []
    for k, ra in enumerate(verts):
        for rb in verts[k + 1:]:
            pair = _canon_pair(ra, rb, members, items)
            if pair is not None:
                cand.append((_pair_weight(pair), pair))
    cand.sort(key=lambda c: c[0])
    parent = {v: v for v in verts}

    def find(v):
        while parent[v] != v:
            v = parent[v]
        return v
    picked = []
    for _, pair in cand:
        a, b = find(roots[pair[0][3]]), find(roots[pair[1][3]])
        if a != b:
            parent[a] = b
            picked.append(pair)
    return picked if len(picked) == len(verts) - 1 else None


def _groups(placed: list[tuple[int, tuple[int, int]]]) -> list[tuple[list[int], list[int]]]:
    """Split placed entries into joined groups: ``(entry indices, cluster roots)``."""
    parent: dict[int, int] = {}

    def find(v):
        parent.setdefault(v, v)
        while parent[v] != v:
            v = parent[v]
        return v
    for _, (a, b) in placed:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    out: dict[int, tuple[list[int], set[int]]] = {}
    for idx, (a, b) in placed:
        g = out.setdefault(find(a), ([], set()))
        g[0].append(idx)
        g[1].update((a, b))
    return [(e, sorted(v)) for e, v in out.values()]


def _rewrite(entry: dict, pair, items) -> dict:
    new = sorted((_sub_item(a, items) for a in pair), key=_item_key)
    out = {k: v for k, v in entry.items() if k != "items"}
    out["items"] = new
    return out


def _canon_group(idxs, verts, entries, ctx, out, raw) -> None:
    """Rewrite one joined group's entries in ``out`` (by index), or count it raw."""
    if len(idxs) != len(verts) - 1:              # KiCad's joins are not a tree
        raw["not_a_tree"] = raw.get("not_a_tree", 0) + len(idxs)
        return
    members, items, roots = ctx
    pairs = _spanning_pairs(verts, members, items, roots)
    if pairs is None:
        raw["both_sides_bare_fill"] = raw.get("both_sides_bare_fill", 0) + len(idxs)
        return
    pairs.sort(key=_pair_weight)
    for idx, pair in zip(sorted(idxs), pairs, strict=True):
        out[idx] = _rewrite(entries[idx], pair, items)


# -- entries left raw (SR-2983) --------------------------------------------------

def _layer_rank(layer: str) -> tuple[int, str]:
    """Copper stack order: F.Cu, In1.Cu, In2.Cu, ..., B.Cu."""
    if layer == "F.Cu":
        return 0, layer
    m = re.fullmatch(r"In(\d+)\.Cu", layer)
    if m:
        return int(m.group(1)), layer
    return (10_000 if layer == "B.Cu" else 9_999), layer


def _zone_names(items: list[Item], roots: list[int]) -> dict[tuple[str, str], int]:
    """``(zone uuid, layer) -> item index`` of the canonical name, for every zone
    layer whose fill islands all lie in ONE cluster: every such layer of a cluster
    names it equally well, so the canonical one is the first in stack order (then
    uuid). A layer with islands in two clusters is ambiguous and not listed."""
    spans: dict[tuple[str, str], set[int]] = {}
    first: dict[tuple[str, str], int] = {}
    for i, it in enumerate(items):
        if it.kind == "zone":
            key = (it.uuid, it.layers[0])
            spans.setdefault(key, set()).add(roots[i])
            first.setdefault(key, i)
    sole = {key: next(iter(rs)) for key, rs in spans.items() if len(rs) == 1}
    best: dict[int, tuple[str, str]] = {}
    for key, r in sorted(sole.items(), key=lambda kv: (_layer_rank(kv[0][1]), kv[0][0])):
        best.setdefault(r, key)
    return {key: first[best[r]] for key, r in sole.items()}


def _rename_zone(sub: dict, names: dict[tuple[str, str], int], items: list[Item]) -> dict:
    """A zone sub-item renamed to its cluster's canonical zone layer, else as is.

    kicad-cli places a zone sub-item at its outline's first corner, so the item
    names a (zone, layer) and no fill island. When that layer's fills all lie in
    one cluster, which of that cluster's zone layers KiCad named is its pick, and
    it moves with the refill (In1.Cu in one run, In2.Cu in the next, SR-2983)."""
    lm = _LAYER_RE.search(sub.get("description", ""))
    if lm is None or not sub.get("description", "").startswith("Zone"):
        return sub
    i = names.get((sub.get("uuid", ""), lm.group(1)))
    if i is None:
        return sub
    z = items[i]
    return {**sub, "description": z.desc, "pos": {"x": z.cx, "y": z.cy}, "uuid": z.uuid}


def _canon_raw(entry: dict, names, items) -> tuple[dict, int]:
    """A pair left raw: zone sides renamed (see :func:`_rename_zone`) and the two
    sides in a fixed order. Returns the entry and how many sides were renamed."""
    subs = entry.get("items") or []
    if len(subs) != 2:
        return entry, 0
    new = [_rename_zone(sub, names, items) for sub in subs]
    renamed = sum(a != b for a, b in zip(subs, new, strict=True))
    return {**entry, "items": sorted(new, key=_item_key)}, renamed


def canonicalize(report: dict, pcb: Path | str) -> dict:
    """Return ``report`` with canonical anchors and order in ``unconnected_items``.

    ``pcb`` is the board the report was graded on — after a refill, so its stored
    fills are the ones KiCad's connectivity saw. Counts land under ``STATS_KEY``.

    KiCad's entries say WHICH clusters of a net are apart; within each group of
    clusters they join, which cluster PAIRS it lists is also run-dependent (a
    spanning tree has many shapes). So each group's joins are re-derived as the
    canonical (Kruskal, nearest-anchor) spanning tree over the same clusters:
    same entry count, same clusters joined, one answer.
    """
    entries = list(report.get("unconnected_items") or [])
    items = read_items(pcb)
    roots = clusters(items)
    members: dict[int, list[int]] = {}
    by_uuid: dict[str, list[int]] = {}
    for i, it in enumerate(items):
        members.setdefault(roots[i], []).append(i)
        by_uuid.setdefault(it.uuid, []).append(i)
    out, raw, placed = list(entries), {}, []
    for idx, entry in enumerate(entries):
        rr, reason = _entry_roots(entry, items, roots, by_uuid)
        if reason:
            raw[reason] = raw.get(reason, 0) + 1
        else:
            placed.append((idx, rr))
    for idxs, verts in _groups(placed):
        _canon_group(idxs, verts, entries, (members, items, roots), out, raw)
    names, renamed = _zone_names(items, roots), 0
    for idx, entry in enumerate(entries):
        if out[idx] is entry:                    # left raw (SR-2983)
            out[idx], n = _canon_raw(entry, names, items)
            renamed += n
    out.sort(key=_entry_key)
    rep = dict(report)
    rep["unconnected_items"] = out
    rep[STATS_KEY] = {"entries": len(out), "canonical": len(out) - sum(raw.values()),
                      "raw": dict(sorted(raw.items())), "raw_zone_sides_renamed": renamed}
    return rep
