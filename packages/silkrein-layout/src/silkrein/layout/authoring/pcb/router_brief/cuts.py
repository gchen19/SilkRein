"""Where the board is full: the congestion set of a router brief (#1054).

Two figures. A **cut** is a straight line across the board: the nets with pads on both sides
must cross it (a certain lower bound, so a net that has a pour of its own or a pad on the line
is left out), and the free stretches of the line, without pads, cutouts and rule areas, bound
the tracks of other nets that can: pads have their true shape, and a pad near the line but not
on it is left out, so no more than that number fits. The **map** spreads each connection of the
spanning trees over its two L-shaped paths and compares the track area with the free area of
the cell.
"""
from __future__ import annotations

import operator

import numpy as np
from silkrein.core.analysis.pdn_parse import copper_layers_on

from .access import tracks_that_fit
from .region import chord, spans
from .view import View

CUTS = 24
CELLS = 12


def _r(v: float, nd: int = 2) -> float:
    return round(float(v), nd)


def _free(spans, blocks) -> list[float]:
    """Lengths left of ``spans`` after ``blocks`` are taken out."""
    out = []
    for lo, hi in spans:
        at = lo
        for a, b in sorted(blocks):
            if b <= at or a >= hi:
                continue
            if a > at:
                out.append(a - at)
            at = max(at, b)
        if hi > at:
            out.append(hi - at)
    return out


def _on_pad(v: View, pad, axis: int, at: float, clear: float) -> list[tuple[float, float]]:
    """The stretch of the line closer than ``clear`` to a pad that it meets; no copper of
    another net crosses the line there."""
    polys, r = v.copper(pad)
    if not any(chord(p, r, axis, at) for p in polys):
        return []
    clear = min(clear, pad.own_clearance_mm or clear)
    if len(polys) == 1 and len(polys[0]) <= 4:
        return chord(polys[0], r + clear, axis, at)
    return [(a - clear, b + clear) for p in polys for a, b in chord(p, r, axis, at)]


def _rest(v: View, axis: int, at: float, layer: str) -> list[tuple[float, float]]:
    """The stretches that cutouts, holes and rule areas take."""
    rules = v.project["rules"]
    edge = rules["min_copper_edge_clearance"]
    out = [(a - edge, b + edge) for c in v.placed.cutouts for a, b in spans([c], axis, at)]
    for pad in v.bare_holes:
        need = max(rules["min_hole_clearance"], pad.own_clearance_mm or 0.0,
                   edge if v.is_open_slot(pad) else 0.0)
        (line,), r = v.hole(pad)
        out += chord(line, r + need, axis, at) if chord(line, r, axis, at) else []
    return out + [q for k in v.placed.keepouts if "tracks" in k.bars
                  and layer in copper_layers_on(k.layers, v.placed.copper_layers)
                  for q in spans(v.shape(k), axis, at)]


def _cut(v: View, axis: int, at: float, pads: dict, width: float, clear: float) -> dict:
    lo, hi = v.box[1 - axis], v.box[3 - axis]
    edge = v.project["rules"]["min_copper_edge_clearance"]
    must, joins = [], 0
    for net, ps in v.signals.items():
        below = [p.rect[2 + axis] < at for p in ps]
        above = [p.rect[axis] > at for p in ps]
        sure = net not in v.local_pours and all(map(operator.or_, below, above))
        if sure and any(below) and any(above):
            must.append(v.of(net))
        joins += sum((a[axis] < at) != (b[axis] < at) for a, b, _ in v.trees[net])
    # The certain bound takes each net at its own width, and all at the smallest clearance.
    least = min((c["clearance"] for c in must), default=clear)
    need = sum(c["track_width"] + least for c in must)
    fit, room = {}, 0.0
    outer = v.placed.outline_polygon
    line = [(a + edge, b - edge) for a, b in (spans([outer], axis, at) if outer else [(lo, hi)])]
    for layer in v.signal_layers:
        on = [p for p in pads[layer] if p.rect[axis] <= at <= p.rect[2 + axis]]
        rest = _rest(v, axis, at, layer)
        fit[layer] = sum(tracks_that_fit(g, width, clear) for g in _free(
            line, rest + [q for p in on for q in _on_pad(v, p, axis, at, clear)]))
        room += sum(g + least for g in _free(
            line, rest + [q for p in on for q in _on_pad(v, p, axis, at, least)]))
    most = sum(fit.values())
    return {"line": f"{'xy'[axis]}={_r(at)}", "nets_that_must_cross": len(must),
            "tree_connections_across": joins, "tracks_that_fit": most, "fit_by_layer": fit,
            "fill": _r(joins / most if most else float(joins > 0), 3),
            "least_fill": _r(need / room if room else float(bool(must)), 3)}


def usual_size(v: View) -> tuple[float, float]:
    """The track width and clearance most signal nets have."""
    kinds: dict = {}
    for net in v.signals:
        key = (v.of(net)["track_width"], v.of(net)["clearance"])
        kinds[key] = kinds.get(key, 0) + 1
    return max(kinds, key=lambda k: (kinds[k], k)) if kinds else (0.2, 0.2)


def cuts(v: View, n: int = CUTS) -> list[dict]:
    """``n`` cuts in each direction, counted in tracks of :func:`usual_size`."""
    width, clear = usual_size(v)
    pads = {ly: [p for p in v.pads if (p.through or ly in p.layers) and not v.is_bare_hole(p)]
            for ly in v.signal_layers}
    out = []
    for axis in (0, 1):
        lo, hi = v.box[axis], v.box[2 + axis]
        out += [_cut(v, axis, lo + (hi - lo) * (k + 0.5) / n, pads, width, clear)
                for k in range(n)]
    return out


def cell_axes(v: View, cells: int = CELLS) -> tuple[np.ndarray, np.ndarray]:
    """The cell borders: square cells, ``cells`` along the longer side."""
    x0, y0, x1, y1 = v.box
    size = max(x1 - x0, y1 - y0) / cells
    nx, ny = (max(1, round(d / size)) for d in (x1 - x0, y1 - y0))
    return np.linspace(x0, x1, nx + 1), np.linspace(y0, y1, ny + 1)


def _overlap(edges: np.ndarray, lo: float, hi: float) -> np.ndarray:
    return np.maximum(np.minimum(edges[1:], hi) - np.maximum(edges[:-1], lo), 0)


def _where(edges: np.ndarray, x: float) -> int:
    return int(np.clip(np.searchsorted(edges, x, side="right") - 1, 0, len(edges) - 2))


def demand_map(v: View, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Track length per cell, mm: each tree connection half on each of its two L paths."""
    out = np.zeros((len(ys) - 1, len(xs) - 1))
    for tree in v.trees.values():
        for (ax, ay), (bx, by), _ in tree:
            across = _overlap(xs, min(ax, bx), max(ax, bx)) / 2
            down = _overlap(ys, min(ay, by), max(ay, by)) / 2
            for y in (ay, by):
                out[_where(ys, y)] += across
            for x in (ax, bx):
                out[:, _where(xs, x)] += down
    return out


def pad_map(v: View, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Pad copper per cell, mm2, summed over the signal layers it blocks."""
    out = np.zeros((len(ys) - 1, len(xs) - 1))
    n = len(v.signal_layers)
    for p in v.pads:
        layers = n if p.through else len(set(p.layers) & set(v.signal_layers))
        out += layers * np.outer(_overlap(ys, p.rect[1], p.rect[3]),
                                 _overlap(xs, p.rect[0], p.rect[2]))
    return out


def congestion_set(v: View, max_rows: int = 10) -> dict:
    """The fullest cuts and a coarse map of demand against room."""
    rows = sorted(cuts(v), key=lambda c: (-c["fill"], c["line"]))
    xs, ys = cell_axes(v)
    pitch = np.mean([v.of(n)["track_width"] + v.of(n)["clearance"] for n in v.signals] or [0.4])
    cell = (xs[1] - xs[0]) * (ys[1] - ys[0]) * len(v.signal_layers)
    room = np.maximum(cell - pad_map(v, xs, ys), cell * 0.02)
    fill = demand_map(v, xs, ys) * pitch / room
    over = [c["line"] for c in rows if c["least_fill"] > 1]
    return {"fullest_cuts": rows[:max_rows], "cuts_measured": len(rows),
            "tracks_counted_at": dict(zip(("width", "clearance"), map(_r, usual_size(v)),
                                          strict=True)),
            "cuts_that_cannot_hold": over,
            "board_fill": _r(sum(e[2] for t in v.trees.values() for e in t) * pitch
                             / (v.board_area * len(v.signal_layers)), 3),
            "map": {"what": "track area the straight trees ask for over free area, all signal "
                            "layers",
                    "x_edges": [_r(x) for x in xs], "y_edges": [_r(y) for y in ys],
                    "rows_from_y0": [[_r(c) for c in row] for row in fill]}}
