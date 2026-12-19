"""Which copper faces which: the rail / return plane pairs of a board (#273).

``analyze_ac_pdn`` used to take the rail pour's own area over the thinnest
dielectric anywhere in the stack. Here each rail pour is paired with the return
copper it actually faces, above and below, and every pair carries its own
overlap area, its own gap and its own permittivity.

The overlap is the intersection of the two layers' filled copper. It is
integrated in horizontal slabs: the slab edges are the polygons' own vertex
heights, and inside a slab every edge is a straight line, so the middle width
times the slab height is exact wherever no two edges cross in the slab. Uniform
extra slabs bound the error where they do. No geometry library is needed.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from silkroute.core.analysis.pdn_parse import zone_copper_polygons

_MIN_SLABS = 400       # uniform slabs added so crossing edges stay resolved
_MAX_SLABS = 20_000    # a busier fill has its vertex heights snapped to a grid
_MIN_OVERLAP_MM2 = 1e-4


@dataclass(frozen=True)
class PlanePair:
    """One rail layer facing one return layer."""

    rail_layer: str
    return_layer: str
    overlap_mm2: float
    gap_mm: float
    eps_r: float

    @property
    def weight(self) -> float:
        """Capacitance up to the constant ``ε0`` (ranks pairs)."""
        return self.eps_r * self.overlap_mm2 / self.gap_mm


class _Slabs:
    """Regions as x-intervals per horizontal slab: ``(slab, x0, x1)`` arrays."""

    def __init__(self, ys: np.ndarray, y_lo: float, y_hi: float):
        ys = np.unique(np.clip(ys, y_lo, y_hi))
        if ys.size > _MAX_SLABS:
            step = (y_hi - y_lo) / _MAX_SLABS
            ys = np.unique(y_lo + np.round((ys - y_lo) / step) * step)
        ys = np.union1d(ys, np.linspace(y_lo, y_hi, _MIN_SLABS + 1))
        self.mid = 0.5 * (ys[:-1] + ys[1:])
        self.height = np.diff(ys)

    def region(self, polygons) -> tuple:
        """Union of ``polygons``; each is filled even-odd, so a fractured ring
        (a hole joined to its outline by a zero-width slit) keeps its hole."""
        a, b, owner = [], [], []
        for k, poly in enumerate(polygons):
            pts = np.asarray(poly, float)
            a.append(pts)
            b.append(np.roll(pts, -1, axis=0))
            owner.append(np.full(len(pts), k))
        if not a:
            return _EMPTY
        p, q, own = np.concatenate(a), np.concatenate(b), np.concatenate(owner)
        first = np.searchsorted(self.mid, np.minimum(p[:, 1], q[:, 1]), "left")
        last = np.searchsorted(self.mid, np.maximum(p[:, 1], q[:, 1]), "left")
        n = last - first
        edge = np.repeat(np.arange(len(p)), n)
        if not edge.size:
            return _EMPTY
        slab = first[edge] + np.arange(edge.size) - np.repeat(np.cumsum(n) - n, n)
        p, q, own = p[edge], q[edge], own[edge]
        x = p[:, 0] + (self.mid[slab] - p[:, 1]) * (q[:, 0] - p[:, 0]) / (q[:, 1] - p[:, 1])
        order = np.lexsort((x, own, slab))
        # Each polygon crosses a slab's middle an even number of times, so the
        # crossings alternate enter / leave along the whole sorted array.
        step = np.where(np.arange(order.size) % 2 == 0, 1, -1)
        return _covered([(slab[order], x[order], step)], lambda c: c[0] > 0)

    def area(self, region: tuple) -> float:
        slab, x0, x1 = region
        return float(np.sum((x1 - x0) * self.height[slab]))


_EMPTY = (np.empty(0, int), np.empty(0), np.empty(0))


def _events(region: tuple) -> tuple:
    slab, x0, x1 = region
    one = np.ones(slab.size, int)
    return (np.concatenate([slab, slab]), np.concatenate([x0, x1]),
            np.concatenate([one, -one]))


def _covered(event_sets: list[tuple], keep) -> tuple:
    """The intervals where ``keep(coverage of each event set)`` holds."""
    slab = np.concatenate([e[0] for e in event_sets])
    x = np.concatenate([e[1] for e in event_sets])
    order = np.lexsort((x, slab))
    slab, x = slab[order], x[order]
    counts, at = [], 0
    for e in event_sets:
        step = np.zeros(slab.size, int)
        step[at:at + e[2].size] = e[2]
        at += e[2].size
        counts.append(np.cumsum(step[order])[:-1])
    if slab.size < 2:
        return _EMPTY
    ok = (slab[:-1] == slab[1:]) & (x[1:] > x[:-1]) & keep(counts)
    return slab[:-1][ok], x[:-1][ok], x[1:][ok]


def _intersect(a: tuple, b: tuple) -> tuple:
    return _covered([_events(a), _events(b)], lambda c: (c[0] > 0) & (c[1] > 0))


def _subtract(a: tuple, b: tuple) -> tuple:
    return _covered([_events(a), _events(b)], lambda c: (c[0] > 0) & (c[1] == 0))


class _LayerCopper:
    """The board's pour copper as slab regions, one per (layer, net group)."""

    def __init__(self, zones, rail_id: int, return_ids: set[int]):
        self.zones = zones
        self.groups = {"rail": {rail_id}, "return": set(return_ids), "any": None}
        rail_polys = [p for z in zones if z.net_id == rail_id
                      for ly in z.layers for p in zone_copper_polygons(z, ly)[0]]
        self.slabs = None
        if rail_polys:
            rail_y = np.concatenate([np.asarray(p, float)[:, 1] for p in rail_polys])
            all_y = np.concatenate([np.asarray(p, float)[:, 1] for z in zones
                                    for ly in z.layers
                                    for p in zone_copper_polygons(z, ly)[0]])
            if rail_y.max() > rail_y.min():
                self.slabs = _Slabs(all_y, float(rail_y.min()), float(rail_y.max()))
        self._cache: dict = {}

    def region(self, layer: str, group: str) -> tuple:
        """``(region, sources)`` of a group's copper on ``layer``; ``sources``
        is the set of ``"fill"`` / ``"outline"`` it was read from."""
        key = (layer, group)
        if key not in self._cache:
            nets = self.groups[group]
            polys, sources = [], set()
            for z in self.zones:
                if layer in z.layers and (nets is None or z.net_id in nets):
                    got, source = zone_copper_polygons(z, layer)
                    polys += got
                    sources.add(source)
            self._cache[key] = (self.slabs.region(polys), sources)
        return self._cache[key]


def _facing(copper: _LayerCopper, rail_layer: str, outward: list,
            warnings: list[str]) -> tuple[list[PlanePair], set[str]]:
    """Pairs on one side of ``rail_layer``: walk the stack outward, pairing the
    rail copper still in view with each return layer, and drop from view what
    any pour (of any net) on that layer covers."""
    view, sources = copper.region(rail_layer, "rail")
    pairs, used = [], set(sources)
    gap = eps_mm = eps_thick = 0.0
    for layer in outward:
        thick = float(layer.thickness_mm or 0.0)
        if layer.kind != "copper":
            gap += thick
            if layer.eps_r:
                # In series: the stack's εr is thickness over Σ(t/εr).
                eps_mm += thick / float(layer.eps_r)
                eps_thick += thick
            continue
        ret, ret_sources = copper.region(layer.name, "return")
        overlap = copper.slabs.area(_intersect(view, ret))
        if overlap >= _MIN_OVERLAP_MM2:
            if gap <= 0 or eps_mm <= 0:
                warnings.append(
                    f"plane pair {rail_layer}/{layer.name}: the stackup gives no "
                    "dielectric thickness or epsilon_r between them — pair omitted")
            else:
                pairs.append(PlanePair(rail_layer, layer.name, overlap, gap,
                                       eps_thick / eps_mm))
                used |= ret_sources
        view = _subtract(view, copper.region(layer.name, "any")[0])
        if copper.slabs.area(view) < _MIN_OVERLAP_MM2:
            break
        gap += thick      # etched away here: the laminate fills its thickness
    return pairs, used


def find_plane_pairs(zones, rail_id: int, return_ids: set[int], stackup,
                     warnings: list[str]) -> tuple[list[PlanePair], str | None]:
    """Every rail / return plane pair of a board, largest capacitance first.

    ``zones`` are the board's parsed pours, ``stackup`` its ordered copper +
    dielectric layers. Returns ``(pairs, basis)``; ``basis`` says what the
    copper was read from: ``"filled"``, ``"outline"`` (an upper bound),
    ``"mixed"``, or ``None`` when the rail has no pour."""
    rail_layers = {ly for z in zones if z.net_id == rail_id for ly in z.layers}
    if not rail_layers:
        return [], None
    copper = _LayerCopper(zones, rail_id, return_ids)
    if copper.slabs is None:
        return [], "filled"         # the filler left the rail's pours empty
    layers = list(stackup or [])
    index = {la.name: i for i, la in enumerate(layers) if la.kind == "copper"}
    pairs: list[PlanePair] = []
    sources: set[str] = set()
    for name in sorted(rail_layers, key=lambda n: index.get(n, len(layers))):
        if name not in index:
            warnings.append(f"rail pour on {name}: the stackup has no such copper "
                            "layer — its plane pairs are omitted")
            continue
        i = index[name]
        for outward in (layers[:i][::-1], layers[i + 1:]):
            got, used = _facing(copper, name, outward, warnings)
            pairs += got
            sources |= used
    pairs.sort(key=lambda p: p.weight, reverse=True)
    if len(sources) > 1:
        return pairs, "mixed"
    return pairs, "outline" if sources == {"outline"} else "filled"
