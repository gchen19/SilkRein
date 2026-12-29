"""#914 — which side of its anchor a net label laid level reads to.

KiCad takes a level label's reading direction from ``justify``: at rotation 0
and at 180 alike, ``left`` reads to +X and ``right`` to -X. So the two poses to
compare are the two ``justify`` values; rotation 0 against 180 is one outline
twice (:func:`~..sch.label_geometry.bboxes_for_label_rotations`).

:class:`SideCosts` prices both for ``wire_label._horizontalize_net_labels``.
"""
from __future__ import annotations

from types import SimpleNamespace

from .._util import _BBox, _bbox_overlap_area

#: Price in mm² of one mm of wire drawn under a label's text. The other terms are
#: areas of overlap; a wire has no width worth the name, so it is given this one.
WIRE_MM2_PER_MM = 1.0
#: Whether a wire under the text counts when the side is chosen.
PRICE_WIRES = True


def drawn_segments(geometry) -> list[tuple]:
    """Every wire the sheet draws, as ``(a, b)``: the routed wires and the stubs
    that carry the power symbols."""
    segs = [(w.a, w.b) for w in geometry.wires]
    for ps in geometry.power_symbols:
        stub = list(ps.stub or ())
        segs.extend(zip(stub, stub[1:], strict=False))
    return segs


def length_inside(a, b, box: _BBox) -> float:
    """Length (mm) of segment ``a``-``b`` strictly inside ``box``. A segment along
    an edge has none: a level label's own upright wire ends on its text's edge."""
    (ax, ay), (bx, by) = a, b
    dx, dy = bx - ax, by - ay
    t0, t1 = 0.0, 1.0
    for p, d, lo, hi in ((ax, dx, box[0], box[2]), (ay, dy, box[1], box[3])):
        if abs(d) < 1e-9:
            if p <= lo + 1e-6 or p >= hi - 1e-6:
                return 0.0
            continue
        u, v = sorted(((lo - p) / d, (hi - p) / d))
        t0, t1 = max(t0, u), min(t1, v)
    return max(0.0, t1 - t0) * (dx * dx + dy * dy) ** 0.5


def level_pose(justify: str) -> tuple[int, str]:
    """``(rotation, justify)`` as written for a level label reading to that side:
    the pair the other label passes write (``label_uncross._outward_pose``)."""
    return (180, "right") if justify == "right" else (0, "")


def sides_of(lab) -> tuple[str, ...]:
    """The sides ``lab`` may read to, the one it has first, so that a tie keeps it.
    A boundary port was given its side on purpose: it has only that one."""
    now = "right" if (getattr(lab, "justify", "") or "left") == "right" else "left"
    if getattr(lab, "is_port", False):
        return (now,)
    return (now, "left" if now == "right" else "right")


class SideCosts:
    """What a pose of ``lab`` covers, in mm²: ``obstacles`` (bodies, power glyphs,
    other labels), pin-name text, and the wires under its text."""

    def __init__(self, lab, obstacles, pin_text, segments, hex_nets=()) -> None:
        self.lab, self.hex_nets = lab, hex_nets
        self.areas = [*obstacles, *(pin_text or ())]
        self.segments = segments if PRICE_WIRES else ()

    def __call__(self, rotation: int, justify: str) -> float:
        from ...sch.boundary_score_api import _label_text_zone
        from .wire_label import _label_bbox
        box = _label_bbox(self.lab.net, self.lab.at, rotation, justify, self.hex_nets)
        cost = sum(_bbox_overlap_area(box, ob) for ob in self.areas)
        if self.segments:
            text = _label_text_zone(SimpleNamespace(
                bbox=box, anchor=self.lab.at, rotation_deg=rotation, justify=justify))
            cost += WIRE_MM2_PER_MM * sum(length_inside(a, b, text) for a, b in self.segments)
        return cost
