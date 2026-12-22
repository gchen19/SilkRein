"""#559 — a two-pin part's lead drawn through a net label it does not end on.

A small part's body box stops where its pins start, and a two-pin part's pins are not
``PIN_STUB`` obstacles, so a lead (pin tip to body edge) was no obstacle to a label. On the
#455 spec C1's lower lead runs down through U2's ``VBUS`` flag: the reader sees the flag
cut by a line, on a sheet every lens called clean.

One HARD ``lead_through_label`` per (lead, label), where

* the lead is a pin line ``label_struck_by_own_wire._pin_lines`` infers, i.e. one whose
  tip has no ``PIN_STUB`` (a two-pin part's);
* the label (local, global or hierarchical, any net: two ``VBUS`` drawn over each other's
  part are as unreadable as two different names) is taken at the ink KiCad draws:
  ``label_text_ink.label_ink_zone`` along the text, ``label_struck_by_own_wire._ink_band``
  across it;
* at least :data:`MIN_RUN_MM` of the lead lies inside that ink. A lead straight across a
  plain label covers the 1.27 mm band, across a flag 2.54 mm; one that ends at the text's
  edge covers less;
* a label anchored on the lead's own tip is that pin's own name, and is left to
  ``label_struck_by_own_wire``.

HARD, the ``wire_through_lead`` / ``label_struck_by_own_wire`` rung: a line through a word.

REPORTER, their shape: on in the eyeball lens (``schematic_inspect.EYEBALL_SCORE_KWARGS``,
``corpus_render.diagnose``'s ink frame) and in the production REPORT
(``schematic_inspect._lens_kwargs``); off in ``score_schematic``'s default, in every
``diagnose(..., ink_overlaps=False)`` frame and in ``one_global_label``, so the selector
does not rank by it. The ship guard's ink clause reads the eyeball lens, so a step that
buys this HARD is refused there.
"""
from __future__ import annotations

from .boundary_score_model import _LABEL_KINDS, Tier, Violation, ViolationKind
from .connection_points import COINCIDENCE_TOL_MM
from .label_struck_by_own_wire import _horizontal, _ink_band, _pin_lines
from .label_text_ink import label_ink_zone
from .obstacle_pool import Kind, ObstaclePool

#: Less of a lead than this inside a label's ink is a touch (``STRUCK_MIN_MM``'s value).
MIN_RUN_MM = 0.5


def label_ink_rect(lab) -> tuple[float, float, float, float]:
    """The rectangle ``lab``'s glyphs (or its flag's outline) ink."""
    zone = label_ink_zone(lab)
    lo, hi = _ink_band(lab, zone)
    return (zone[0], lo, zone[2], hi) if _horizontal(lab) else (lo, zone[1], hi, zone[3])


def _run_inside(a, b, rect) -> tuple[float, tuple[float, float]] | None:
    """``(length, middle)`` of the part of the axis-aligned segment ``a``-``b`` inside
    ``rect``; None when it misses it."""
    x0, x1 = max(min(a[0], b[0]), rect[0]), min(max(a[0], b[0]), rect[2])
    y0, y1 = max(min(a[1], b[1]), rect[1]), min(max(a[1], b[1]), rect[3])
    if x1 < x0 or y1 < y0:
        return None
    return (x1 - x0) + (y1 - y0), ((x0 + x1) / 2.0, (y0 + y1) / 2.0)


def detect_leads_through_labels(pool: ObstaclePool) -> list[Violation]:
    """HARD ``lead_through_label`` per (two-pin lead, label drawn across it) — see the
    module docstring. Deterministic order (pool order of the leads, then of the labels)."""
    labels = [(o, label_ink_rect(o)) for o in pool.iter_obstacles() if o.kind in _LABEL_KINDS]
    if not labels:
        return []
    stubs = {s.uuid for s in pool.iter_kind(Kind.PIN_STUB)}
    out: list[Violation] = []
    for tip, root, uuid in _pin_lines(pool):
        if uuid in stubs:
            continue
        for lab, rect in labels:
            if (abs(tip[0] - lab.anchor[0]) <= COINCIDENCE_TOL_MM
                    and abs(tip[1] - lab.anchor[1]) <= COINCIDENCE_TOL_MM):
                continue
            hit = _run_inside(tip, root, rect)
            if hit is None or hit[0] < MIN_RUN_MM:
                continue
            pin = pool.get(uuid)
            out.append(Violation(
                tier=Tier.HARD,
                kind=ViolationKind.LEAD_THROUGH_LABEL,
                items=(uuid, lab.uuid),
                overlap_area_mm2=0.0,
                location=hit[1],
                description=(f"lead of {pin.name if pin else uuid} drawn through "
                             f"{lab.kind.value} '{lab.name}' ({hit[0]:.2f} mm)"),
            ))
    return out
