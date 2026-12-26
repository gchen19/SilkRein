"""Where one net's tracks end on nothing: the count prune_orphan_stubs.py gates on.

Adapted from KiCadRoutingTools' ``check_orphan_stubs.py`` (its checker reports on a
whole board file; the prune needs one net, in memory, before and after a removal).
KiCadRoutingTools: MIT License, Copyright (c) 2026 drandyhaas. The licence text is
in THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict

from copper_geometry import point_in_polygon, point_on_segment

_TOL = 0.02     # two ends this close (mm) are one junction
_NEAR = 0.15    # an end this close (mm) to a via or drilled pad's centre is on it
ORPHAN_LAYERS = ("F.Cu", "B.Cu", "In1.Cu", "In2.Cu")


class SpatialIndex:
    """A grid of points, for quick "is there one near here" questions."""

    def __init__(self, points: set[tuple[float, float]], cell_size: float = 0.5):
        self.cell_size = cell_size
        self.grid: dict[tuple[int, int], list[tuple[float, float]]] = defaultdict(list)
        for pt in points:
            self.grid[(int(pt[0] / cell_size), int(pt[1] / cell_size))].append(pt)

    def has_nearby(self, pt: tuple[float, float], tolerance: float = _NEAR) -> bool:
        """Whether any point is within ``tolerance`` of ``pt`` on both axes."""
        cx, cy = int(pt[0] / self.cell_size), int(pt[1] / self.cell_size)
        return any(
            abs(pt[0] - p[0]) < tolerance and abs(pt[1] - p[1]) < tolerance
            for dx in (-1, 0, 1) for dy in (-1, 0, 1)
            for p in self.grid.get((cx + dx, cy + dy), ()))


def _ends_on_track(x: float, y: float, segments) -> bool:
    """Whether the end lies on another track's body (a T-junction)."""
    for sx, sy, ex, ey, width in segments:
        if (abs(x - sx) < _TOL and abs(y - sy) < _TOL) or \
           (abs(x - ex) < _TOL and abs(y - ey) < _TOL):
            continue                    # the track this end belongs to
        if point_on_segment(x, y, sx, sy, ex, ey, max(width / 2.0, _TOL)):
            return True
    return False


def _layer_orphans(segments, anchors, pad_disks, zones) -> set[tuple[float, float]]:
    """The loose ends on one layer. ``anchors`` holds via and drilled pad centres."""
    ends: Counter = Counter()
    for sx, sy, ex, ey, _w in segments:
        ends[(sx, sy)] += 1
        ends[(ex, ey)] += 1

    orphans = set()
    for pt, count in ends.items():
        if count != 1:
            continue
        x, y = pt
        if anchors is not None and anchors.has_nearby(pt):
            continue
        # anywhere on a pad counts, not only its centre
        if any((x - px) ** 2 + (y - py) ** 2 <= r * r for px, py, r in pad_disks):
            continue
        # inside a pour of the same net
        if any(point_in_polygon(x, y, z.polygon) for z in zones):
            continue
        # a junction whose ends were written with slightly different coordinates
        if sum(c for (ex, ey), c in ends.items()
               if abs(ex - x) < _TOL and abs(ey - y) < _TOL) >= 2:
            continue
        if not _ends_on_track(x, y, segments):
            orphans.add(pt)
    return orphans


def find_net_orphans(net_pads, net_vias, net_segments, net_zones,
                     layers=ORPHAN_LAYERS) -> dict[str, set[tuple[float, float]]]:
    """``{layer: positions}`` of the track ends of one net that touch nothing.

    An end that no other track shares is loose only when it is on no via, pad, pour
    or other track of its net. Counting by the distance to a pad's centre alone
    calls real connections loose."""
    centres = {(v.x, v.y) for v in net_vias}
    centres |= {(p.global_x, p.global_y) for p in net_pads
                if p.drill > 0 or "*.Cu" in p.layers}
    anchors = SpatialIndex(centres) if centres else None
    by_layer: dict[str, list[tuple]] = defaultdict(list)
    for s in net_segments:
        by_layer[s.layer].append((s.start_x, s.start_y, s.end_x, s.end_y, s.width))

    results: dict[str, set[tuple[float, float]]] = {}
    for layer in layers:
        if not (segments := by_layer.get(layer)):
            continue
        disks = [(p.global_x, p.global_y,
                  max(math.hypot(p.size_x, p.size_y) / 2.0, _NEAR))
                 for p in net_pads if layer in p.layers or "*.Cu" in p.layers]
        zones = [z for z in net_zones if z.layer == layer]
        if orphans := _layer_orphans(segments, anchors, disks, zones):
            results[layer] = orphans
    return results
