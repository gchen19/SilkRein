"""Shared cross-cluster-wire acceptability predicate (Step 3 unification).

A wire connecting pins in two different clusters is normally replaced by net
labels — labels are the tool for cluster-SCALE routing. But a SHORT, CLEAN hop
between adjacent clusters is a legitimate drawn wire and the correct human
layout (e.g. a few-bit bus between two adjacent SOIC clusters).

Before this module that acceptability rule lived in TWO places that disagreed:

  - ``boundary_score._detect_cross_cluster_wires`` (the *scorer*) exempted a
    drawn cross-cluster wire from the HARD penalty when its span was
    ``<= 40 mm`` and it entered no body interior.
  - ``cluster_topology.classify_nets`` (the *classifier*) force-demoted EVERY
    cross-cluster net to a label regardless of span — so it would label a 10 mm
    adjacent-cluster hop that the scorer would happily allow as a wire.

This module is the single source of truth both now consult: the classifier uses
it to decide whether a 2-pad cross-cluster net may remain a drawn wire, and the
scorer uses it to decide whether a drawn cross-cluster wire is exempt from the
HARD. By construction they can no longer disagree on the *policy*. (They still
detect "cross-cluster" on stage-appropriate data — the classifier on net→cluster
topology pre-routing, the scorer on emitted-wire geometry — which is inherent and
fine; only the acceptability threshold + body test is unified here.)
"""
from __future__ import annotations

# A cross-cluster wire this short (Manhattan span, mm) merely hops the gap
# between adjacent clusters — a clean local connection that's fine to draw.
# Longer crossings sprawl across the sheet and should be labels. Tuned above the
# signal_bus_crossing bus (<= 28 mm) and well below sheet-spanning crossings.
CROSS_CLUSTER_SHORT_MM = 40.0

# Type aliases for clarity.
_XY = "tuple[float, float]"
_BBox = "tuple[float, float, float, float]"


def segment_enters_bbox_interior(
    a: tuple[float, float],
    b: tuple[float, float],
    bbox: tuple[float, float, float, float],
    *,
    edge_tol_mm: float = 0.1,
) -> bool:
    """True if the axis-aligned segment ``a``–``b`` passes through ``bbox``'s
    INTERIOR (not just grazes the edge).

    Discriminates interior crossing from edge graze by shrinking the bbox by
    ``edge_tol_mm`` and testing the segment against the shrunken interior. If the
    bbox is too thin to shrink, or the segment is diagonal/point-like, returns
    ``True`` (defer — the caller has already established proximity).

    This is the geometry core lifted out of
    ``boundary_score._wire_enters_bbox_interior`` so the classifier and scorer
    share one definition; that function now delegates here.
    """
    x0, y0, x1, y1 = bbox
    sx0 = x0 + edge_tol_mm
    sy0 = y0 + edge_tol_mm
    sx1 = x1 - edge_tol_mm
    sy1 = y1 - edge_tol_mm
    if sx0 >= sx1 or sy0 >= sy1:
        # bbox thinner than 2 × edge_tol — can't distinguish interior from graze.
        return True
    if abs(a[1] - b[1]) < 1e-6:  # horizontal
        y = a[1]
        if not (sy0 < y < sy1):
            return False
        lo, hi = sorted((a[0], b[0]))
        return hi > sx0 and lo < sx1
    if abs(a[0] - b[0]) < 1e-6:  # vertical
        x = a[0]
        if not (sx0 < x < sx1):
            return False
        lo, hi = sorted((a[1], b[1]))
        return hi > sy0 and lo < sy1
    return True  # diagonal — defer


def is_short_clean_crossing(
    a: tuple[float, float],
    b: tuple[float, float],
    body_bboxes,
) -> bool:
    """True if a cross-cluster connection ``a``–``b`` may stay a drawn wire.

    A crossing is acceptable when it is BOTH short (Manhattan span
    ``<= CROSS_CLUSTER_SHORT_MM``) AND clean (the straight segment enters no body
    interior). Otherwise it should be a label. ``body_bboxes`` is an iterable of
    ``(x0, y0, x1, y1)`` part-body boxes.
    """
    span = abs(a[0] - b[0]) + abs(a[1] - b[1])
    if span > CROSS_CLUSTER_SHORT_MM:
        return False
    return not any(segment_enters_bbox_interior(a, b, bb) for bb in body_bboxes)


# --- SR-3431: a recognised motif's own wiring is not a cluster-scale crossing ----
#
# The scorer reads a serialized sheet whose wires carry no net, so a caller that
# knows which wires a Layer-2 motif drew (``sch_gd.motif_cost``) hands their
# segments over and the cross-cluster rule skips a wire lying on them. Matched by
# geometry: a pass may split or merge collinear runs, which keeps both ends and
# the midpoint on the drawing.
_MOTIF_TOL_MM = 0.02

#: SR-3431 A/B switch (read at call time): ``False`` restores the pre-SR-3431
#: pricing everywhere — the cross-cluster rule, ``objective.wire_quality`` and
#: the in-memory pools all see motif wiring as ordinary wiring again.
MOTIF_AWARE = True


def motif_drawing_segments(geometry) -> tuple:
    """``((ax, ay), (bx, by))`` of every wire on a net a recognised motif drew
    (``Geometry.motif_nets``), in the geometry's own frame; ``()`` when the
    switch is off or no motif drew a net."""
    if not MOTIF_AWARE:
        return ()
    nets = getattr(geometry, "motif_nets", None)
    if not nets:
        return ()
    return tuple(((w.a[0], w.a[1]), (w.b[0], w.b[1]))
                 for w in getattr(geometry, "wires", ()) if w.net in nets)


def _on_segment(p, seg) -> bool:
    (ax, ay), (bx, by) = seg
    t = _MOTIF_TOL_MM
    if not (min(ax, bx) - t <= p[0] <= max(ax, bx) + t
            and min(ay, by) - t <= p[1] <= max(ay, by) + t):
        return False
    cross = (bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax)
    return abs(cross) / max(abs(bx - ax), abs(by - ay), 1e-9) <= t


def on_motif_drawing(a, b, segments) -> bool:
    """True when both ends and the midpoint of the drawn wire ``a``–``b`` lie on
    ``segments`` (the wires a recognised motif drew, SR-3431)."""
    if not segments:
        return False
    mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
    return all(any(_on_segment(p, s) for s in segments) for p in (a, b, mid))
