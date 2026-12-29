"""What the board queries answer, whichever board they read (#873).

:mod:`silkrein.core.queries` reads the board open in KiCad and
:mod:`silkrein.core.file_queries` a ``.kicad_pcb``. Each turns its items into the same
plain entries; what is made of an entry (does it match, does it reach into the
rectangle, how long is the net) is decided here, once, so the two cannot drift apart.
Every answer says which board was read: ``source`` is ``live`` or ``file``.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from . import region_geometry
from .arc_geometry import arc_circle
from .board_layers import resolve_layer

LIVE, FILE = "live", "file"

Rings = list[list[region_geometry.Point]]


def refused(source: str, reason: str, **fields: Any) -> dict:
    return {"ok": False, "source": source, "reason": reason, **fields}


def no_such_net(source: str, net_name: str) -> dict:
    return refused(source, f"net {net_name!r} not found")


# --- find_footprints ---


@dataclass(frozen=True)
class FootprintFilter:
    """The filters of ``find_footprints``, checked; a ``None`` one takes everything."""
    value: str | None = None
    ref_prefix: str | None = None
    layer_id: int | None = None
    rect: region_geometry.Rect | None = None
    on_net: str | None = None
    refs: frozenset[str] | None = None      # the refs under a placement constraint …
    fixed: bool = True                      # … and whether they are the ones wanted

    @classmethod
    def of(cls, *, value: str | None, ref_prefix: str | None, layer: str | None,
           in_rect_mm: list | None, on_net: str | None, fixed: bool | None,
           constraints_path: str | None) -> FootprintFilter:
        """``ValueError``, with the reason for the caller, when a filter is no filter."""
        return cls(value=value, ref_prefix=ref_prefix,
                   layer_id=None if layer is None else resolve_layer(layer),
                   rect=None if in_rect_mm is None else _rect(in_rect_mm),
                   on_net=on_net,
                   refs=None if fixed is None else _constrained_refs(constraints_path),
                   fixed=bool(fixed))

    def takes(self, ref: str, value: str, layer_id: int | None) -> bool:
        """The filters that need no geometry."""
        return ((self.value is None or self.value in value)
                and (self.ref_prefix is None or ref.startswith(self.ref_prefix))
                and (self.layer_id is None or layer_id == self.layer_id)
                and (self.refs is None or (ref in self.refs) == self.fixed))

    def reaches(self, bbox: dict | None) -> bool:
        return self.rect is None or box_overlaps(bbox, self.rect)


def _rect(in_rect_mm: list) -> region_geometry.Rect:
    try:
        x, y, w, h = (float(v) for v in in_rect_mm)
    except (TypeError, ValueError):
        msg = "in_rect_mm must be [x, y, w, h]"
        raise ValueError(msg) from None
    return x, y, w, h


def _constrained_refs(constraints_path: str | None) -> frozenset[str]:
    from . import constraints
    if not constraints_path:
        msg = "fixed=… requires constraints_path pointing at a .constraints.json sidecar"
        raise ValueError(msg)
    try:
        return frozenset(constraints.load_constraints(constraints_path).refs())
    except constraints.ConstraintsSchemaError as exc:
        msg = f"constraints file invalid: {exc}"
        raise ValueError(msg) from exc


def box_overlaps(bbox: dict | None, rect: region_geometry.Rect) -> bool:
    """Inclusive overlap of a ``bbox_mm`` with ``(x, y, w, h)``; no box overlaps nothing."""
    if bbox is None:
        return False
    x, y, w, h = rect
    return (bbox["x"] <= x + w and x <= bbox["x"] + bbox["w"]
            and bbox["y"] <= y + h and y <= bbox["y"] + bbox["h"])


def footprints_answer(source: str, footprints: list[dict]) -> dict:
    return {"ok": True, "source": source, "count": len(footprints), "footprints": footprints}


# --- describe_net ---


def track_length_mm(track: dict) -> float:
    """The length of a track entry's centre line, an arc along the arc."""
    start, end = track["start_mm"], track["end_mm"]
    if track["kind"] == "arc":
        circle = arc_circle(tuple(start), tuple(track["mid_mm"]), tuple(end))
        if circle is not None:
            return circle.length
    return math.dist(start, end)


def net_metrics(tracks: list[dict]) -> dict:
    """The figures a net's tracks add up to. ``None`` where there is no track: a net
    joined by a pour alone has no width, not a width of 0."""
    by_layer: dict[str, float] = defaultdict(float)
    for t in tracks:
        by_layer[t["layer"]] += track_length_mm(t)
    widths = [t["width_mm"] for t in tracks]
    return {
        "track_length_mm": round(sum(by_layer.values()), 4),
        "track_length_by_layer_mm": {k: round(v, 4) for k, v in sorted(by_layer.items())},
        "track_width_min_mm": min(widths, default=None),
        "track_width_max_mm": max(widths, default=None),
    }


def net_answer(source: str, net_name: str, *, pads: list[dict], tracks: list[dict],
               vias: list[dict], zones: list[dict], other: dict[str, int],
               copper_pieces: dict) -> dict:
    return {
        "ok": True,
        "source": source,
        "net": net_name,
        "counts": {
            "pads": len(pads), "tracks": len(tracks),
            "vias": len(vias), "zones": len(zones),
            "arcs": sum(t["kind"] == "arc" for t in tracks),
            "other": sum(other.values()),
        },
        "metrics": net_metrics(tracks),
        "copper_pieces": copper_pieces,
        "pads": pads,
        "tracks": tracks,
        "vias": vias,
        "zones": zones,
        "other": other,
    }


# --- describe_region ---


def _relation(inside: bool) -> str:
    return "inside" if inside else "crosses"


def track_in_region(track: dict, rect: region_geometry.Rect) -> dict | None:
    """The entry of a track or arc whose copper reaches ``rect``, with its ``relation``."""
    path = [tuple(track["start_mm"]), tuple(track["end_mm"])]
    if track["kind"] == "arc":
        path = region_geometry.arc_points(path[0], tuple(track["mid_mm"]), path[1])
    if not region_geometry.stroke_touches_rect(path, track["width_mm"], rect):
        return None
    inside = all(region_geometry.point_in_rect(p, rect) for p in path)
    return {**track, "relation": _relation(inside)}


def via_in_region(via: dict, rect: region_geometry.Rect) -> dict | None:
    """The entry of a via whose pad reaches ``rect``, with its ``relation``."""
    at = tuple(via["position_mm"])
    if region_geometry.point_rect_distance(at, rect) > via["diameter_nm"] / 2e6:
        return None
    return {**via, "relation": _relation(region_geometry.point_in_rect(at, rect))}


def zone_in_region(zone: dict, outline: Rings, fills: dict[str, list[Rings]],
                   rect: region_geometry.Rect) -> dict | None:
    """The entry of a zone whose outline or fill reaches ``rect``. ``outline`` and each
    filled polygon are rings: the boundary, then its holes."""
    filled = [layer for layer, polygons in fills.items()
              if any(region_geometry.polygon_hits_rect(rings, rect) for rings in polygons)]
    if not filled and not region_geometry.polygon_hits_rect(outline, rect):
        return None
    return {**zone, "filled_layers_in_region": filled}


def region_answer(source: str, rect: region_geometry.Rect, *, footprints: list[dict],
                  tracks: list[dict], vias: list[dict], zones: list[dict]) -> dict:
    x, y, w, h = rect
    found = {"footprints": footprints, "tracks": tracks, "vias": vias, "zones": zones}
    return {"ok": True, "source": source, "region_mm": {"x": x, "y": y, "w": w, "h": h},
            "counts": {kind: len(items) for kind, items in found.items()}, **found}


# --- board_summary ---


def drc_answer(report: dict | None, lost: str | None, *, refilled: bool) -> dict:
    """``drc_summary``. A board KiCad gave no report on has unknown counts, not 0 (#143);
    ``lost`` says why."""
    if report is None or lost:
        return {"checked": False, "violation_count": None, "unconnected_net_count": None,
                "refilled": refilled, "reason": lost}
    return {"checked": True,
            "violation_count": len(report.get("violations", [])),
            "unconnected_net_count": len(report.get("unconnected_items", [])),
            # graded against a fresh fill, not the one stored in the board (#248)
            "refilled": refilled}
