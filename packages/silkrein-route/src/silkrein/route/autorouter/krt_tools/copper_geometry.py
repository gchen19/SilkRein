"""Plain geometry and board facts the KRT tools need, with no KRT import (#908).

These are a few lines each, so they live here rather than being imported from
KiCadRoutingTools, where they move around. Most are adapted from it and must keep
giving the same answers: :func:`point_in_polygon`, :func:`point_on_segment`,
:func:`point_to_rect_distance`, :func:`expand_pad_layers`, :func:`pad_is_fine_pitch`
and :class:`DisjointSets`.

KiCadRoutingTools: MIT License, Copyright (c) 2026 drandyhaas. The licence text is
in THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

import json
import math
import os
from typing import Any, NamedTuple

#: A pad with a neighbour of the same part this close (mm, centre to centre), or
#: with a side shorter than the second value, is fine-pitch. KRT's own values.
FINE_PITCH_MM = 0.65
FINE_PITCH_PAD_SIDE_MM = 0.35
_PITCH_SLACK_MM = 1e-3                  # so that a pitch of exactly 0.65 counts
#: KiCad's own copper-to-edge distance, for a board that states none (mm).
EDGE_CLEARANCE_MM = 0.5
#: KRT reads a rounded outline as chords, up to this far off the curve (mm).
_EDGE_CHORD_MM = 0.005


def point_in_polygon(x: float, y: float, polygon) -> bool:
    """Whether the point is inside the polygon (a list of ``(x, y)``)."""
    n = len(polygon)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def point_on_segment(px: float, py: float, x1: float, y1: float,
                     x2: float, y2: float, tolerance: float) -> bool:
    """Whether the point is within ``tolerance`` of the segment."""
    if not (min(x1, x2) - tolerance <= px <= max(x1, x2) + tolerance
            and min(y1, y2) - tolerance <= py <= max(y1, y2) + tolerance):
        return False
    dx, dy = x2 - x1, y2 - y1
    length_sq = dx * dx + dy * dy
    if length_sq < 1e-10:               # a point, not a segment
        return abs(px - x1) < tolerance and abs(py - y1) < tolerance
    t = max(0, min(1, ((px - x1) * dx + (py - y1) * dy) / length_sq))
    return (px - (x1 + t * dx)) ** 2 + (py - (y1 + t * dy)) ** 2 <= tolerance * tolerance


def point_to_rect_distance(px: float, py: float, cx: float, cy: float,
                           half_x: float, half_y: float,
                           corner_radius: float = 0.0) -> float:
    """Distance from a point to an upright rectangle with rounded corners, 0 inside."""
    rel_x, rel_y = abs(px - cx), abs(py - cy)
    if corner_radius > 0:
        dx = rel_x - (half_x - corner_radius)
        dy = rel_y - (half_y - corner_radius)
        if dx > 0 and dy > 0:           # nearest to the arc of a corner
            return max(0, math.sqrt(dx * dx + dy * dy) - corner_radius)
    dx, dy = max(0, rel_x - half_x), max(0, rel_y - half_y)
    return math.sqrt(dx * dx + dy * dy)


def point_segment_distance(px, py, ax, ay, bx, by) -> float:
    """Distance from the point P to the segment AB."""
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    if length_sq == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_sq))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def segment_distance(ax, ay, bx, by, cx, cy, dx, dy) -> float:
    """Distance between the segments AB and CD, 0 when they cross."""
    d1 = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
    d2 = (bx - ax) * (dy - ay) - (by - ay) * (dx - ax)
    d3 = (dx - cx) * (ay - cy) - (dy - cy) * (ax - cx)
    d4 = (dx - cx) * (by - cy) - (dy - cy) * (bx - cx)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)):
        return 0.0
    return min(point_segment_distance(cx, cy, ax, ay, bx, by),
               point_segment_distance(dx, dy, ax, ay, bx, by),
               point_segment_distance(ax, ay, cx, cy, dx, dy),
               point_segment_distance(bx, by, cx, cy, dx, dy))


def in_foreign_shape(x: float, y: float, net_id: int, segments) -> bool:
    """Whether the point lies inside a filled copper drawing that is not of net
    ``net_id``. The tracks KRT makes of a drawing are only its outline, which can be
    far away."""
    rings = {id(ring): ring for seg in segments
             if seg.net_id != net_id
             and (ring := getattr(seg, "graphic_ring", None)) is not None}
    return any(point_in_polygon(x, y, ring) for ring in rings.values())


class BoardEdge(NamedTuple):
    """The edge of a board and the distance copper keeps from it."""
    rings: list                 # every milled contour
    outer: list | None          # those that go around the board; None without an outline
    cutouts: list
    clearance: float            # mm; 0 when the board does not check it

    def clears(self, x1: float, y1: float, x2: float, y2: float, half: float) -> bool:
        """Whether copper reaching ``half`` around a line (or a point, given twice)
        is on the board and far enough from its edge."""
        for x, y in ((x1, y1), (x2, y2)):
            if (self.outer and not any(point_in_polygon(x, y, o) for o in self.outer)) or any(
                    point_in_polygon(x, y, c) for c in self.cutouts):
                return False
        need = half + self.clearance + _EDGE_CHORD_MM
        lo_x, hi_x = min(x1, x2) - need, max(x1, x2) + need
        lo_y, hi_y = min(y1, y2) - need, max(y1, y2) + need
        for ring in self.rings:
            ax, ay = ring[-1]
            for bx, by in ring:
                if (max(ax, bx) >= lo_x and min(ax, bx) <= hi_x
                        and max(ay, by) >= lo_y and min(ay, by) <= hi_y
                        and segment_distance(x1, y1, x2, y2, ax, ay, bx, by) < need):
                    return False
                ax, ay = bx, by
        return True


def expand_pad_layers(pad_layers, copper: list[str]) -> set[str]:
    """The copper layers a pad is on, with ``*.Cu`` and ``F&B.Cu`` written out."""
    out: set[str] = set()
    for layer in pad_layers:
        if layer == "*.Cu":
            out.update(copper)
        elif layer in ("F&B.Cu", "F&B"):
            out.update(("F.Cu", "B.Cu"))
        elif layer.endswith(".Cu"):
            out.add(layer)
    return out


def pad_is_fine_pitch(pad, pcb) -> bool:
    """Whether the pad is narrow, or has a close neighbour on the same part."""
    if min(pad.size_x, pad.size_y) < FINE_PITCH_PAD_SIDE_MM:
        return True
    footprint = pcb.footprints.get(pad.component_ref)
    if footprint is None:
        return False
    return any(
        0.0 < math.hypot(other.global_x - pad.global_x, other.global_y - pad.global_y)
        <= FINE_PITCH_MM + _PITCH_SLACK_MM
        for other in footprint.pads if other.pad_number != pad.pad_number)


class DisjointSets:
    """Groups of things that are joined two at a time.

    :meth:`find` names a group by one of its members: the larger tree wins, and on a
    tie the first argument of :meth:`union` does."""

    def __init__(self) -> None:
        self._parent: dict[Any, Any] = {}
        self._rank: dict[Any, int] = {}

    def find(self, x: Any) -> Any:
        parent = self._parent
        if x not in parent:
            parent[x] = x
            self._rank[x] = 0
            return x
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    def union(self, x: Any, y: Any) -> None:
        a, b = self.find(x), self.find(y)
        if a == b:
            return
        rank = self._rank
        if rank[a] < rank[b]:
            a, b = b, a
        self._parent[b] = a
        if rank[a] == rank[b]:
            rank[a] += 1


def _board_settings(pcb_path: str, key: str) -> dict[str, Any]:
    """One table of the design settings in the ``.kicad_pro`` beside the board; empty
    without a project or with one that does not parse."""
    try:
        with open(os.path.splitext(pcb_path)[0] + ".kicad_pro", encoding="utf-8-sig") as f:
            table = json.load(f)["board"]["design_settings"][key]
    except (OSError, ValueError, LookupError, TypeError):
        return {}
    return table if isinstance(table, dict) else {}


def board_rules(pcb_path: str) -> dict[str, float]:
    """The board's own minimums in mm (``min_via_diameter``, ...); empty when it
    states none."""
    items = _board_settings(pcb_path, "rules").items()
    return {key: float(value) for key, value in items
            if isinstance(value, (int, float))}


def edge_clearance(pcb_path: str | None) -> float:
    """What KiCad's DRC asks between copper and the board's edge (mm): the board's own
    figure, else KiCad's. 0 when the project turns the check off."""
    if not pcb_path:
        return EDGE_CLEARANCE_MM
    severity = _board_settings(pcb_path, "rule_severities").get("copper_edge_clearance")
    if severity == "ignore":
        return 0.0
    return max(0.0, board_rules(pcb_path).get("min_copper_edge_clearance", EDGE_CLEARANCE_MM))
