"""How a rail's pads, vias and tracks meet its poured copper (#270, #271, #347).

Everything here is read off the geometry the board file holds:

* a **pad** in a thermal relief reaches the pour through the spokes the filler
  drew. They are found by walking the relief gap half-way round the pad: each
  unbroken stretch of copper there is a spoke, and it is one resistor of
  ``R_sheet · gap / width``. A pad whose surround is copper is joined solidly,
  over its whole footprint. A pad the copper does not touch is not joined;
* a **via** is joined where its annular ring touches the copper, as a disc of
  its barrel's size;
* a **track** over the pour adds no copper of its own: the fill runs under it,
  so that stretch is the sheet. Off the pour, or where the grid has no node to
  stand for the copper, it stays a resistor.
"""
from __future__ import annotations

import itertools
import math
from collections.abc import Iterable
from dataclasses import dataclass, field

import networkx as nx
import numpy as np
from silkroute.core.analysis.pdn_constants import (
    _PLANE_STITCH_OHM,
    DEFAULT_VIA_PLATING_UM,
)
from silkroute.core.analysis.pdn_parse import _Pad, _Track, _Via, _Zone, pad_rect_of

from .pdn_mesh import (
    PourMesh,
    _nearest_on_poly,
    _node_xy,
    _points_in_poly,
    _qkey,
    _spans_inside,
    add_contact,
)

#: Spacing of the samples round a pad (mm); a spoke's width is read to this.
_CONTOUR_MM = 0.01
#: Copper round at least this much of a pad's relief gap means no relief.
_SOLID_FRACTION = 0.7
#: A track or via this close to a pad's copper touches it (mm).
_TOUCH_MM = 1e-3
#: Radius assumed for a via or pad the board gives no size (mm).
_UNSIZED_RADIUS_MM = 0.15


def pad_on_layer(pad: _Pad, layer: str) -> bool:
    return "*.Cu" in pad.layers or layer in pad.layers


# --- pad shape ---------------------------------------------------------------


def _pad_frame(pad: _Pad) -> tuple[float, float, float, float, float]:
    """``(half core w, half core h, corner radius, cos, sin)``: the pad as a
    rectangle grown by its corner radius, at the pad's angle."""
    rect = pad_rect_of(pad)
    short = min(rect.w, rect.h)
    if pad.shape in ("circle", "oval"):
        r = short / 2.0
    elif pad.shape == "roundrect":
        r = short * min(max(pad.corner_ratio, 0.0), 0.5)
    else:
        r = 0.0
    a = math.radians(rect.angle_deg)
    return rect.w / 2.0 - r, rect.h / 2.0 - r, r, math.cos(a), math.sin(a)


def pad_distance(pad: _Pad, xy: np.ndarray) -> np.ndarray:
    """Distance from each point to the pad's copper; 0 on it."""
    if pad.copper is not None:
        return np.array([pad.copper.distance(x, y) for x, y in xy])
    rect = pad_rect_of(pad)
    hw, hh, r, c, s = _pad_frame(pad)
    dx, dy = xy[:, 0] - rect.cx, xy[:, 1] - rect.cy
    # KiCad's y grows down, so a pad angle turns the pad clockwise.
    u, v = dx * c - dy * s, dx * s + dy * c
    out = np.hypot(np.maximum(np.abs(u) - hw, 0.0), np.maximum(np.abs(v) - hh, 0.0)) - r
    return np.maximum(out, 0.0)


#: A rectangle's logarithmic capacity over ``(w + h) / 4``, by its aspect
#: ratio: 1 for a strip (a strip of length L is a disc of L/4), 1.1808 for a
#: square. From a boundary-element solve of the rectangle.
_RECT_ASPECT = (0.0, 0.01, 0.05, 0.1, 0.2, 0.3, 0.5, 0.8, 1.0)
_RECT_FACTOR = (1.0, 1.0164, 1.0532, 1.0829, 1.1202, 1.1428, 1.1668, 1.1793, 1.1808)


def pad_radius(pad: _Pad) -> float:
    """The radius of the disc that spreads current like the pad does: exact for
    a circle and a rectangle; an oval is read as an ellipse, a custom pad as the
    box round its copper."""
    rect = pad_rect_of(pad)
    w, h = max(rect.w, rect.h), min(rect.w, rect.h)
    if w <= 0:
        return _UNSIZED_RADIUS_MM
    if pad.shape in ("circle", "oval"):
        return (w + h) / 4.0
    return (w + h) / 4.0 * float(np.interp(h / w, _RECT_ASPECT, _RECT_FACTOR))


def _contour(pad: _Pad, grow: float) -> tuple[np.ndarray, np.ndarray]:
    """``(points, outward normals)`` round the pad's copper at ``grow`` mm."""
    rect = pad_rect_of(pad)
    hw, hh, r, c, s = _pad_frame(pad)
    ring = r + grow
    pts, nor = [], []
    corners = [(1, 1), (-1, 1), (-1, -1), (1, -1)]
    for k, (sx, sy) in enumerate(corners):
        n = max(2, math.ceil(ring * math.pi / 2 / _CONTOUR_MM))
        t = math.pi / 2 * (k + (np.arange(n) + 0.5) / n)
        normal = np.column_stack([np.cos(t), np.sin(t)])
        pts.append(np.array([sx * hw, sy * hh]) + ring * normal)
        nor.append(normal)
        ex, ey = corners[(k + 1) % 4]
        side = np.array([(ex - sx) * hw, (ey - sy) * hh])
        m = math.ceil(np.hypot(*side) / _CONTOUR_MM)
        if m:
            t1 = math.pi / 2 * (k + 1)
            normal = np.tile([math.cos(t1), math.sin(t1)], (m, 1))
            f = (np.arange(m) + 0.5) / m
            pts.append(np.array([sx * hw, sy * hh]) + f[:, None] * side + ring * normal)
            nor.append(normal)
    p, n = np.concatenate(pts), np.concatenate(nor)
    back = np.array([[c, -s], [s, c]])      # (u, v) → (dx, dy), row vectors
    return p @ back + (rect.cx, rect.cy), n @ back


@dataclass
class Spoke:
    width_mm: float
    root: tuple[float, float]     # where it leaves the relief gap


def _ring_spokes(pts, normals, hit: np.ndarray, gap: float) -> list[Spoke]:
    """The unbroken stretches of copper in an ordered ring of samples taken
    half-way across the gap."""
    if not hit.any():
        return []
    start = int(np.nonzero(~hit)[0][0]) if not hit.all() else 0
    pts, normals, hit = (np.roll(a, -start, axis=0) for a in (pts, normals, hit))
    seg = np.hypot(*(np.roll(pts, -1, axis=0) - pts).T)
    edge = np.flatnonzero(np.diff(np.concatenate([[0], hit.astype(int), [0]])))
    out = []
    for a, b in zip(edge[::2], edge[1::2], strict=True):
        mid = (a + b - 1) // 2
        root = pts[mid] + normals[mid] * gap / 2.0
        out.append(Spoke(float(seg[a:b].sum()), (float(root[0]), float(root[1]))))
    return out


def _custom_spokes(pad: _Pad, gap: float, poly, covered) -> tuple[float, list[Spoke]]:
    """:func:`_ring_spokes` for a ``custom`` pad, whose outline has no simple
    walk: the cells of a fine raster lying half-way across the gap."""
    cell = max(0.04, gap / 10.0)
    rect = pad_rect_of(pad)
    reach = math.hypot(rect.w, rect.h) / 2.0 + gap
    ax = np.arange(-reach, reach + cell, cell)
    xy = np.stack(np.meshgrid(ax, ax), axis=-1).reshape(-1, 2) + np.array([rect.cx, rect.cy])
    d = pad_distance(pad, xy)
    band = xy[np.abs(d - gap / 2.0) <= cell / 2.0]
    if not len(band):
        return 0.0, []
    hit = _points_in_poly(band[:, 0], band[:, 1], poly) & ~covered(band)
    cells = band[hit]
    g = nx.Graph()
    g.add_nodes_from(range(len(cells)))
    for i, p in enumerate(cells):
        near = np.nonzero(np.hypot(*(cells - p).T) < 1.6 * cell)[0]
        g.add_edges_from((i, int(j)) for j in near)
    spokes = []
    for comp in sorted(nx.connected_components(g), key=min):
        mid = cells[sorted(comp)].mean(axis=0)
        spokes.append(Spoke(len(comp) * cell, (float(mid[0]), float(mid[1]))))
    return float(hit.mean()), spokes


# --- pads against one copper polygon ----------------------------------------


@dataclass
class PadJoint:
    """How one pad meets one copper polygon: ``solid``, or over ``spokes``."""
    pad: _Pad
    solid: bool
    gap_mm: float = 0.0
    spokes: list[Spoke] = field(default_factory=list)


def _relief_of(pad: _Pad, zone: _Zone) -> tuple[str, float]:
    """``(connection mode, gap)`` the zone was asked to use on this pad."""
    gap = zone.thermal_gap_mm if pad.thermal_gap_mm is None else pad.thermal_gap_mm
    mode = {0: "none", 1: "thermal", 2: "solid", 3: "thru_hole_only"}.get(
        pad.zone_connect, zone.connect_mode)
    if mode == "thru_hole_only":
        mode = "thermal" if pad.kind == "thru_hole" else "solid"
    return mode, gap


def _track_cover(tracks: list[_Track], layer: str):
    """``covered(xy)``: which points lie under a track. The track itself is in
    the graph there, so a spoke under one must not be counted twice."""
    segs = [(t.start, t.end, t.width_mm / 2.0) for t in tracks if t.layer == layer]

    def covered(xy: np.ndarray) -> np.ndarray:
        out = np.zeros(len(xy), dtype=bool)
        lo, hi = xy.min(axis=0), xy.max(axis=0)
        for a, b, half in segs:
            if (max(a[0], b[0]) + half < lo[0] or min(a[0], b[0]) - half > hi[0]
                    or max(a[1], b[1]) + half < lo[1] or min(a[1], b[1]) - half > hi[1]):
                continue
            a_, d = np.asarray(a), np.subtract(b, a)
            t = np.clip(((xy - a_) @ d) / max(float(d @ d), 1e-12), 0.0, 1.0)
            out |= np.hypot(*(xy - a_ - t[:, None] * d).T) <= half
        return out
    return covered


def join_pad(pad: _Pad, zone: _Zone, poly: np.ndarray, basis: str, covered) -> PadJoint | None:
    """How ``pad`` meets ``poly``, or ``None`` when the copper does not touch it.

    Only copper the filler drew counts: a pad in a split, or in a relief hole
    with no spoke left, is not joined, whatever the zone's settings ask for. An
    outline (a board never refilled) draws no reliefs, so there every pad on it
    is solid: the outline is an upper bound on the copper."""
    mode, gap = _relief_of(pad, zone)
    centre = np.array([[pad_rect_of(pad).cx, pad_rect_of(pad).cy]])
    if basis == "filled" and mode == "thermal" and gap > 0 and pad.size_mm[0] > 0:
        if pad.copper is not None:
            share, spokes = _custom_spokes(pad, gap, poly, covered)
        else:
            pts, normals = _contour(pad, gap / 2.0)
            copper = _points_in_poly(pts[:, 0], pts[:, 1], poly)
            share = float(copper.mean())
            spokes = _ring_spokes(pts, normals, copper & ~covered(pts), gap)
        if share < _SOLID_FRACTION:
            return PadJoint(pad, False, gap, spokes) if share > 0 else None
    elif mode == "none":
        return None
    xy = centre
    if pad.copper is None and pad.size_mm[0] > 0:
        xy = np.vstack([centre, _contour(pad, -_TOUCH_MM if pad.shape == "rect" else 0.0)[0]])
    if _points_in_poly(xy[:, 0], xy[:, 1], poly).any():
        return PadJoint(pad, True)
    return None


def pad_joints(pads, zone: _Zone, poly: np.ndarray, layer: str, basis: str,
               tracks: list[_Track]) -> list[PadJoint]:
    """Every pad of ``pads`` on ``layer`` that meets ``poly``."""
    lo, hi = poly.min(axis=0), poly.max(axis=0)
    covered = _track_cover(tracks, layer)
    out = []
    for pad in pads:
        if not pad_on_layer(pad, layer) or pad.kind in ("np_thru_hole", "connect"):
            continue
        rect = pad_rect_of(pad)
        reach = math.hypot(rect.w, rect.h) / 2.0
        if (rect.cx + reach < lo[0] or rect.cx - reach > hi[0]
                or rect.cy + reach < lo[1] or rect.cy - reach > hi[1]):
            continue
        joint = join_pad(pad, zone, poly, basis, covered)
        if joint is not None:
            out.append(joint)
    return out


def relief_void(joint: PadJoint):
    """The area of a relief to leave out of the grid: the pad and its gap. The
    spoke resistors stand for the copper in it."""
    rect = pad_rect_of(joint.pad)
    reach = math.hypot(rect.w, rect.h) / 2.0 + joint.gap_mm
    box = (rect.cx - reach, rect.cy - reach, rect.cx + reach, rect.cy + reach)
    limit = joint.gap_mm - _TOUCH_MM
    return box, lambda xy: pad_distance(joint.pad, xy) < limit


# --- joining the graph -------------------------------------------------------


def pad_node(pad: _Pad, layer: str) -> tuple[int, int, str]:
    return _qkey(pad.world_at[0], pad.world_at[1], layer)


def _attach_joint(graph: nx.Graph, mesh: PourMesh, joint: PadJoint, r_sheet: float) -> bool:
    """Join a pad's node to one mesh; note its spokes on the graph."""
    pad, node = joint.pad, pad_node(joint.pad, mesh.layer)
    if joint.solid:
        rect = pad_rect_of(pad)
        reach = math.hypot(rect.w, rect.h) / 2.0
        near = mesh.window(rect.cx - reach, rect.cy - reach, rect.cx + reach, rect.cy + reach)
        if len(near):
            near = near[pad_distance(pad, mesh.xy(near)) <= _TOUCH_MM]
        graph.add_node(node)
        return add_contact(mesh, node, rect.cx, rect.cy, pad_radius(pad), list(near))
    graph.add_node(node)
    row = graph.graph.setdefault("thermal_reliefs", {}).setdefault(
        (pad.ref, pad.number, pad.world_at),
        {"layers": {}, "gap_mm": joint.gap_mm})
    entry = row["layers"].setdefault(mesh.layer, {"widths_mm": [], "r_ohm": []})
    tied = True
    for spoke in joint.spokes:
        r = r_sheet * joint.gap_mm / spoke.width_mm
        root = _qkey(*spoke.root, mesh.layer)
        graph.add_edge(node, root, resistance=r, kind="spoke", layer=mesh.layer,
                       width_mm=spoke.width_mm, length_mm=joint.gap_mm)
        entry["widths_mm"].append(round(spoke.width_mm, 3))
        entry["r_ohm"].append(r)
        tied &= add_contact(mesh, root, *spoke.root, spoke.width_mm / 4.0)
    return tied


def attach_pads(
    graph: nx.Graph, net_pads: list[_Pad], half_widths: dict,
    joints: list[tuple[PourMesh, PadJoint, float]],
) -> tuple[set, set, list[tuple], int]:
    """Give each pad one node per layer, joined to every track end and via whose
    centre is on its copper (``half_widths``: node → half the item's width) and
    to the pour. Returns ``(the pads' nodes, the track and via nodes on them,
    (pad node, node) pairs that only graze, contacts the grid could not take)``."""
    by_layer: dict[str, list] = {}
    for n in half_widths:
        if n in graph:
            by_layer.setdefault(n[2], []).append(n)
    absorbed: set = set()
    grazing: list[tuple] = []
    own = {pad_node(j.pad, mesh.layer) for mesh, j, _r in joints}
    for pad in net_pads:
        if pad.kind in ("np_thru_hole", "connect"):
            continue
        for layer, nodes in by_layer.items():
            if not pad_on_layer(pad, layer):
                continue
            met, graze = _absorb(graph, pad, layer, nodes, half_widths)
            grazing += [(pad_node(pad, layer), n) for n in graze]
            if met:
                own.add(pad_node(pad, layer))
                absorbed |= met
    missed = sum(not _attach_joint(graph, mesh, j, r) for mesh, j, r in joints)
    return own, absorbed, grazing, missed


def join_grazing(graph: nx.Graph, grazing: list[tuple]) -> set:
    """Join a pad to a track end or via that overlaps its copper only by its
    rim, when nothing else connects the two. Where something does, the rim is a
    poor parallel path and a 0 Ω joint there would short the real one. Returns
    the pad nodes joined."""
    if not grazing:
        return set()
    piece: dict = {}
    for i, comp in enumerate(nx.connected_components(graph)):
        piece.update(dict.fromkeys(comp, i))
    joined = set()
    for pad, node in grazing:
        a, b = piece.get(pad, pad), piece.get(node, node)
        if a == b:
            continue
        graph.add_edge(pad, node, resistance=_PLANE_STITCH_OHM, kind="stitch")
        piece.update({k: b for k, v in piece.items() if v == a})
        piece[pad] = b
        joined.add(pad)
    return joined


def _absorb(graph, pad: _Pad, layer: str, nodes: list, half_widths: dict) -> tuple[set, list]:
    rect = pad_rect_of(pad)
    xy = np.array([_node_xy(n) for n in nodes])
    half = np.array([half_widths[n] for n in nodes])
    reach = math.hypot(rect.w, rect.h) / 2.0 + half
    near = np.nonzero(np.hypot(xy[:, 0] - rect.cx, xy[:, 1] - rect.cy) <= reach)[0]
    if not len(near):
        return set(), []
    gap = pad_distance(pad, xy[near])
    graze = [nodes[i] for i in near[(gap > _TOUCH_MM) & (gap <= half[near])]]
    near = near[gap <= _TOUCH_MM]
    node = pad_node(pad, layer)
    for i in near:
        if nodes[i] != node:
            graph.add_edge(node, nodes[i], resistance=_PLANE_STITCH_OHM, kind="stitch")
    return {nodes[i] for i in near}, graze


def attach_vias(graph: nx.Graph, vias: list[_Via], meshes: list[PourMesh],
                absorbed: set) -> int:
    """Join each via's layer nodes to the pour its ring touches. Returns how
    many touch copper the grid has no node for."""
    missed = 0
    for via in vias:
        x, y = via.at
        ring = max(via.size_mm, via.drill_mm) / 2.0 or _UNSIZED_RADIUS_MM
        barrel = (via.drill_mm / 2.0 + DEFAULT_VIA_PLATING_UM * 1e-3 if via.drill_mm > 0
                  else ring / 2.0)
        for mesh in meshes:
            node = _qkey(x, y, mesh.layer)
            if mesh.layer not in via.layers or node in absorbed or node not in graph:
                continue
            if _touches(mesh, x, y, ring):
                missed += not add_contact(mesh, node, x, y, barrel)
    return missed


def _touches(mesh: PourMesh, x: float, y: float, reach: float) -> bool:
    if not mesh.near_box(x - reach, y - reach, x + reach, y + reach):
        return False
    return mesh.holds(x, y) or _nearest_on_poly(x, y, mesh.poly)[0] <= reach


def attach_track_ends(graph: nx.Graph, half_widths: dict, meshes: list[PourMesh],
                      taken: set) -> None:
    """Join the ends of every track stretch that is a resistor to the pour it
    enters, as a strip of the track's width across the copper's edge."""
    for node, half in half_widths.items():
        if node in taken or node not in graph:
            continue
        x, y = _node_xy(node)
        for mesh in meshes:
            if mesh.layer == node[2] and _touches(mesh, x, y, half):
                add_contact(mesh, node, x, y, half / 2.0)


# --- tracks over the pour ----------------------------------------------------


@dataclass
class TrackPiece:
    """One stretch of a track. Off the pour: the resistor ``a → b``. On it:
    ``mesh`` is the copper it lies on, read at ``p`` and ``q``. ``r_ohm`` is the
    stretch's own copper, so ``Δv / r_ohm`` is the current inside the track's
    width either way."""
    p: tuple[float, float]
    q: tuple[float, float]
    r_ohm: float
    a: tuple | None = None
    b: tuple | None = None
    mesh: PourMesh | None = None
    #: Which of ``a`` and ``b`` may meet other copper. A cut at the edge of a
    #: pad the track runs onto is only a change of width.
    open_ends: list = field(default_factory=list)


def pour_strips(tracks: list[_Track], layer: str, poly: np.ndarray) -> list[np.ndarray]:
    """The tracks on ``layer`` as polygons of their own width, each only as far
    as its centre line is over ``poly``."""
    out = []
    (x0, y0), (x1, y1) = poly.min(axis=0), poly.max(axis=0)
    for tr in tracks:
        p, q = np.asarray(tr.start, float), np.asarray(tr.end, float)
        length = float(np.hypot(*(q - p)))
        (ax, ay), (bx, by) = np.minimum(p, q), np.maximum(p, q)
        if (tr.layer != layer or length <= 0 or tr.width_mm <= 0
                or ax > x1 or bx < x0 or ay > y1 or by < y0):
            continue
        u = (q - p) / length
        side = np.array([-u[1], u[0]]) * tr.width_mm / 2.0
        for t0, t1 in _spans_inside(p, q, poly):
            a, b = p + t0 * (q - p), p + t1 * (q - p)
            out.append(np.array([a + side, b + side, b - side, a - side]))
    return out


def split_track(tr: _Track, r_ohm: float, meshes: list[PourMesh],
                terminals: Iterable[_Pad] = (), pads: Iterable[_Pad] = ()) -> list[TrackPiece]:
    """Cut a track where it enters and leaves the pour (#347).

    A stretch on one of ``terminals`` has no piece: such a pad is one node over
    its whole copper, so what lies on it drops nothing (#270). A stretch on
    another of the rail's ``pads`` is as wide as that pad's short side."""
    p, q = np.asarray(tr.start, float), np.asarray(tr.end, float)
    length = float(np.hypot(*(q - p)))
    at = [tuple(np.minimum(p, q)), tuple(np.maximum(p, q))]
    carried: list[tuple[float, float, PourMesh | None]] = []
    for mesh in meshes:
        if mesh.layer == tr.layer and mesh.near_box(*at[0], *at[1]):
            carried += [(t0, t1, mesh) for t0, t1 in _carried_spans(p, q, length, mesh)]
    carried += [(t0, t1, None) for pad in terminals if pad_on_layer(pad, tr.layer)
                for t0, t1 in _pad_spans(p, q, length, pad)]
    carried.sort(key=lambda c: c[:2])
    pieces: list[TrackPiece] = []
    done = 0.0

    def where(t):
        # The ends keep the board's own coordinates, so shared nodes match.
        return tr.start if t <= 0 else tr.end if t >= 1 else tuple((p + t * (q - p)).tolist())

    wide = [(t0, t1, tr.width_mm / min(pad.size_mm)) for pad in pads
            if pad_on_layer(pad, tr.layer) and min(pad.size_mm) > tr.width_mm
            for t0, t1 in _pad_spans(p, q, length, pad)]

    def resistor(t0, t1):
        cuts = sorted({t0, t1, *(t for w in wide for t in w[:2] if t0 < t < t1)})
        for c0, c1 in itertools.pairwise(cuts):
            a, b = where(c0), where(c1)
            ka, kb = _qkey(*a, tr.layer), _qkey(*b, tr.layer)
            if ka == kb:
                continue
            share = min([w for w0, w1, w in wide if w0 <= (c0 + c1) / 2 <= w1], default=1.0)
            pieces.append(TrackPiece(a, b, r_ohm * (c1 - c0) * share, ka, kb,
                                     open_ends=[k for k, c in ((ka, c0), (kb, c1))
                                                if c in (t0, t1)]))

    for start, t1, mesh in carried:
        t0 = max(start, done)
        if t1 <= t0:
            continue
        if (t0 - done) * length > _TOUCH_MM:
            resistor(done, t0)
        done = t1
        if mesh is None:
            continue
        n = max(1, int((t1 - t0) * length / mesh.step))
        cuts = np.linspace(t0, t1, n + 1)
        pieces += [TrackPiece(where(a), where(b), r_ohm * (b - a), mesh=mesh)
                   for a, b in itertools.pairwise(cuts)]
    if (1.0 - done) * length > _TOUCH_MM or not carried:
        resistor(done, 1.0)
    return pieces


def _pad_spans(p, q, length: float, pad: _Pad) -> list[tuple[float, float]]:
    """The parts of a track's centre line on a pad's copper, read to 10 µm."""
    rect = pad_rect_of(pad)
    d = q - p
    t = min(max(float((np.array([rect.cx, rect.cy]) - p) @ d) / float(d @ d), 0.0), 1.0)
    reach = math.hypot(rect.w, rect.h) / 2.0
    if math.hypot(*(p + t * d - (rect.cx, rect.cy))) > reach:
        return []
    t0, t1 = max(t - reach / length, 0.0), min(t + reach / length, 1.0)
    ts = np.linspace(t0, t1, max(2, math.ceil((t1 - t0) * length / _CONTOUR_MM)) + 1)
    on = pad_distance(pad, p + ts[:, None] * d) <= 0
    edge = np.flatnonzero(np.diff(np.concatenate([[0], on.astype(int), [0]])))
    return [(float(ts[a]), float(ts[b - 1]))
            for a, b in zip(edge[::2], edge[1::2], strict=True) if b - a > 1]


def _carried_spans(p, q, length: float, mesh: PourMesh) -> list[tuple[float, float]]:
    """The parts of a track over copper that the grid itself joins up."""
    out: list[tuple[float, float]] = []
    for t0, t1 in _spans_inside(p, q, mesh.poly):
        n = max(1, math.ceil((t1 - t0) * length / (0.5 * mesh.step)))
        ts = np.linspace(t0, t1, n + 1)
        node = mesh.carrier(p + ts[:, None] * (q - p))
        void = mesh.in_void(p + 0.5 * (ts[:-1] + ts[1:])[:, None] * (q - p))
        for k in range(n):
            if void[k] or not mesh.joined(int(node[k]), int(node[k + 1])):
                continue
            if out and ts[k] - out[-1][1] < 1e-12:
                out[-1] = (out[-1][0], float(ts[k + 1]))
            else:
                out.append((float(ts[k]), float(ts[k + 1])))
    return out
