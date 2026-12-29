"""The copper of what :func:`~silkrein.core.analysis.pdn_parse._parse_pcb` read, as the
shapes :mod:`silkrein.core.copper_overlap` compares (#1048)."""
from __future__ import annotations

from dataclasses import replace

from ..copper_geometry import Shape, trapezoid_corners
from ..copper_overlap import Blob, blobs, chamfered
from .pdn_parse import _Pad, _Track, _Via, pad_rect_of

_CHORD_MM = 0.001


def pad_on_layer(pad: _Pad, layer: str) -> _Pad:
    """The pad as it is on ``layer``: itself, or what its stack has there (#659)."""
    stack = dict(getattr(pad, "stack", ()))
    own = stack.get(layer) or (stack.get("Inner") if layer.startswith("In") else None)
    return replace(pad, **{"copper": None, "chamfer": (0.0, ()), "corner_ratio": 0.0,
                           "rect_delta_mm": (0.0, 0.0), **own}) if own else pad


def track_copper(track: _Track) -> list[Blob]:
    return [Blob(track.path(_CHORD_MM), track.width_mm / 2)]


def via_span(via: _Via, copper_layers: list[str]) -> list[str]:
    """Every copper layer the barrel passes; the file names its two ends."""
    idx = [copper_layers.index(ly) for ly in via.layers if ly in copper_layers]
    return copper_layers[min(idx):max(idx) + 1] if idx else []


def _land_is_sure(item: _Pad | _Via, layer: str, ends: tuple[str, str]) -> bool:
    return not item.drops_unused_lands or (item.keeps_end_lands and layer in ends)


def via_copper(via: _Via, layer: str, copper_layers: list[str]) -> list[Blob]:
    """What is copper of the via for certain: its land, or only its hole where the land is
    one that KiCad takes off if nothing meets it."""
    span = via_span(via, copper_layers) or [layer]
    across = via.size_mm if _land_is_sure(via, layer, (span[0], span[-1])) else via.drill_mm
    return [Blob([via.at], across / 2)]


def pad_copper(pad: _Pad, layer: str, copper_layers: list[str]) -> list[Blob]:
    """As :func:`via_copper`, of a pad; a slot counts as the largest circle in it."""
    if _land_is_sure(pad, layer, (copper_layers[0], copper_layers[-1])):
        return pad_land(pad, layer)
    return [Blob([pad.world_at], min(pad.drill_mm) / 2)] if min(pad.drill_mm) else []


def pad_land(pad: _Pad, layer: str) -> list[Blob]:
    """The land of the pad on ``layer`` in its true shape."""
    pad = pad_on_layer(pad, layer)
    if pad.copper is not None:
        rect = pad.copper.rect
        anchor = (Shape("circle", (rect.cx, rect.cy, rect.w / 2)) if pad.copper.anchor_circle
                  else Shape("rrect", (rect.cx, rect.cy, rect.w, rect.h, 0.0, rect.angle_deg)))
        return blobs([anchor, *pad.copper.primitives])
    rect = pad_rect_of(pad)
    if pad.shape == "trapezoid" and any(pad.rect_delta_mm):
        return [Blob(trapezoid_corners(rect.cx, rect.cy, *pad.size_mm, pad.rect_delta_mm,
                                       rect.angle_deg), solid=True)]
    short = min(rect.w, rect.h)
    r = {"circle": 0.5, "oval": 0.5, "roundrect": min(pad.corner_ratio, 0.5)}.get(
        pad.shape, 0.0) * short
    box = (rect.cx, rect.cy, rect.w, rect.h, r, rect.angle_deg)
    cut, corners = pad.chamfer
    if cut and corners:
        return [chamfered(box, cut * short, corners)]
    return blobs([Shape("rrect", box)])


__all__ = ["pad_copper", "pad_land", "pad_on_layer", "track_copper", "via_copper", "via_span"]
